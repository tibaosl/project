"""NCUXplore 的 FastAPI 後端。平常用專案根目錄的 `python run.py` 跟前端一起開，
只開後端的話在專案根目錄執行 `python -m backend.main`。
"""

import sys
import json
import asyncio
import mimetypes
import uuid
from contextlib import asynccontextmanager
from datetime import datetime

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from urllib.parse import parse_qs, quote, unquote, urlparse

from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from backend.agent.supervisor_agent import (
    _iterate_sync_generator_in_thread,
    run_ncuxplore_agent,
    run_ncuxplore_agent_stream,
)
from backend.ncu.action_tools import NCUSession
from backend.agent.agent_tools import (
    adopt_session,
    authenticate_and_get_session,
    issue_session_token,
    resolve_session_token,
    revoke_session_token,
    has_active_tokens,
    reset_session,
    get_or_create_session,
    fetch_schedule_and_registrations,
    load_calendar_safely,
    start_prewarm,
)
from backend.agent import reminder_prep
from backend.ncu import eeclass, eeclass_uploads, oauth_portal
from backend.agent.suggestions import pick_starter_questions
from backend import feedback_log, offline, paths, usage_log
from backend.analysis.academic_calendar import load_calendar
from backend.analysis.calendar_export import build_ics, export_summary
from backend.analysis.overview import build_overview
from backend.analysis.reminders import PARTS, build_reminders
from backend.logging_config import make_print_logger
from backend.rag import academic_agent, answer_cache
from backend.security import LocalOnlyMiddleware

print = make_print_logger(__name__)


def warm_up():
    """預先載入法規文件目錄、初篩索引跟校曆（1,900 份文件約 6 秒），第一個問題就不用多等。
    失敗也沒關係，第一次查詢時會再載入一次。"""
    try:
        catalog = academic_agent.get_catalog()
        if catalog:
            academic_agent.search_index(catalog)
        load_calendar()
        print(f"[main API] 已預先載入法規文件目錄（{len(catalog)} 份）跟校曆。")
    except Exception as e:
        print(f"[main API] 預先載入失敗，第一次查詢時會再載入：{e}")


@asynccontextmanager
async def lifespan(_app):
    # 丟到背景 thread 跑，不擋住後端啟動（還沒載完就有人問的話，查詢會等同一把鎖、不會重複載入）
    asyncio.get_running_loop().run_in_executor(None, warm_up)
    yield


app = FastAPI(title="NCUXplore Agent System", lifespan=lifespan)
# 只接受本機的 Host、擋掉其他網站送來的請求，並加上安全標頭（見 backend/security.py）
app.add_middleware(LocalOnlyMiddleware)

# 一則訊息的長度上限。正常的問題遠低於這個長度，太長的多半是貼錯東西，
# 送進模型只會白花錢、拖慢回答。
MAX_MESSAGE_CHARS = 2000
TOO_LONG_MESSAGE = f"訊息太長了（上限 {MAX_MESSAGE_CHARS} 字），請精簡一下問題再送出。"

# ⚠️ data/ 底下是爬蟲抓回來的校園法規文件，直接掛在 /files 下對外提供，
# 沒有做任何驗證。目前只靠 uvicorn.run(host="127.0.0.1", ...)（見檔案最下面）
# 限制成只有本機能連得到，所以還算安全。如果之後要把這支服務開放到
# 127.0.0.1 以外（校內網路、雲端主機...），這裡要先加上驗證，不要只是把
# host 改成 "0.0.0.0"。
# 爬蟲把網頁內容存成 .md，當純文字送出瀏覽器才會直接顯示（text/markdown 會被當成下載）。
mimetypes.add_type("text/plain", ".md")
# check_dir=False：還沒跑過爬蟲、沒有 data/ 的時候後端照樣能啟動（/files 回 404）
app.mount("/files", StaticFiles(directory=paths.DATA_DIR, check_dir=False), name="files")

@app.get("/api/health")
async def health():
    """給前端判斷「有沒有連得上後端」用的輕量端點，不做任何實際工作。"""
    return {"status": "ok", **offline.status()}


def _after_login(username: str, session: NCUSession):
    """登入成功後在背景先做的事：預熱 iNCU（第一個問題不用等授權），接著準備開場畫面的「最近要注意」。"""
    start_prewarm(username, session)
    reminder_prep.start(username)


class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/api/login")
async def login(req: LoginRequest):
    """驗證 Portal 帳密（一定會真的重新跑一次登入，不會因為這個帳號剛好
    已經有現成 session 就跳過密碼檢查——否則只要知道別人的帳號、隨便帶一組
    密碼就能拿到那個人現成 session 的 token，見 agent_tools.
    authenticate_and_get_session() 的說明），成功後發一個 session token
    給前端。前端登入成功後只會存這個 token，不會再存密碼，之後每一輪對話
    也只帶 token，不會再把密碼傳過來。
    """
    if not req.username or not req.password:
        return {"status": "error", "message": "請輸入帳號和密碼。"}

    try:
        session = await authenticate_and_get_session(req.username, req.password)
    except Exception as e:
        print(f"[main API] 登入失敗（{req.username}）：{e}")
        return {"status": "error", "message": f"登入失敗，請確認帳號密碼是否正確。（{e}）"}

    if session is None:
        return {"status": "error", "message": "登入失敗，請確認帳號密碼是否正確。"}

    token = issue_session_token(req.username)
    _after_login(req.username, session)
    print(f"[main API] {req.username} 登入成功，已核發 session token。")
    return {"status": "success", "token": token, "username": req.username}


@app.get("/api/oauth/callback")
async def oauth_callback():
    """Chrome 登入時 Portal 授權完會把 Chrome 導回這裡（REDIRECT_URI 是跟電算中心
    登記好的，不能改）。code 已經由 NCUSession.start_via_chrome 從網址讀走、在
    /api/login/chrome 裡換身分，這裡刻意不處理 code，只回一個提示頁。"""
    return HTMLResponse("<p>NCUXplore 登入完成，這個視窗會自動關閉。</p>")


# Chrome 設定檔同一時間只能被一個 Chrome 使用，登入流程一次只跑一個。
_chrome_login_lock = asyncio.Lock()
# 登入在背景 task 裡跑（使用者中途關掉網頁也會跑完、把 Chrome 關好），留著參考免得被回收
_chrome_login_tasks: set = set()


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def _run_chrome_login(report) -> dict:
    """完成 Chrome 登入，回傳要給前端的最後一個事件（result 或 error）。report(文字) 回報進度。"""
    async with _chrome_login_lock:
        session = NCUSession(username="", password="")
        try:
            authorization_url = oauth_portal.build_authorization_url()
            redirect_url = await session.start_via_chrome(authorization_url, oauth_portal.REDIRECT_URI, report=report)

            query = parse_qs(urlparse(redirect_url).query)
            code = query.get("code", [""])[0]
            if query.get("error") or not code:
                raise RuntimeError("Portal 授權失敗或已取消。")
            if not oauth_portal.consume_state(query.get("state", [""])[0]):
                raise RuntimeError("登入驗證逾時或無效，請重新登入一次。")

            identity = await oauth_portal.exchange_code_for_identity(code)
        except Exception as e:
            await session.close()
            print(f"[main API] Chrome 登入失敗：{e}")
            return {"type": "error", "message": f"登入失敗：{e}"}

        username = identity["identifier"]
        session.username = username
        await adopt_session(username, session)

    token = issue_session_token(username)
    _after_login(username, session)
    print(f"[main API] {username}（{identity.get('chinese_name') or '未知姓名'}）透過 Chrome 登入成功。")
    return {
        "type": "result",
        "token": token,
        "username": username,
        "chinese_name": identity.get("chinese_name", ""),
    }


@app.post("/api/login/chrome")
async def login_with_chrome():
    """一次完成「確認身分」跟「啟用課表/時數/學業分析等功能」，我們的網站全程不經手密碼：

    1. 在跑後端的這台電腦開一個真正的 Chrome 登入 Portal。Portal「記住我」記得帳號時在看不到的
       視窗自動登入，要使用者自己輸入密碼或過人機驗證時才開看得到的視窗。Playwright 內建瀏覽器
       常常連真人都過不了驗證，一般 Chrome 沒這問題。
    2. 同一個 Chrome 接著走 Portal 官方 OAuth，已經登入所以不用再輸入帳密；
       拿導回的 code 跟官方 API 換身分——帳號以官方 API 為準，不是使用者自己填的。
    3. Chrome 裡的登入狀態接到背景爬蟲，之後的查詢都用它。

    回應是 SSE 串流，邊做邊回報進度（記得帳號時約 5 秒，要自己登入的話最多約 3 分鐘）：
      {type: "status", text}   目前在做什麼，登入頁顯示給使用者看
      {type: "result", token, username, chinese_name}
      {type: "error", message}

    ⚠️ Chrome 視窗開在「跑後端的電腦」上，只適用於在自己電腦跑 run.py 的情況。
    """
    queue: asyncio.Queue = asyncio.Queue()

    if _chrome_login_lock.locked():
        queue.put_nowait({"type": "error", "message": "已經有一個登入在進行中，請先在那個 Chrome 視窗完成登入。"})
        queue.put_nowait(None)
    else:
        async def run():
            try:
                final = await _run_chrome_login(lambda text: queue.put_nowait({"type": "status", "text": text}))
            except Exception as e:
                final = {"type": "error", "message": f"登入失敗：{e}"}
            queue.put_nowait(final)
            queue.put_nowait(None)

        task = asyncio.create_task(run())
        _chrome_login_tasks.add(task)
        task.add_done_callback(_chrome_login_tasks.discard)

    async def events():
        while (event := await queue.get()) is not None:
            yield _sse(event)

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


class LogoutRequest(BaseModel):
    token: str
    username: str = ""  # 舊版前端會帶，現在不採用（見下面）


@app.post("/api/logout")
async def logout(req: LogoutRequest):
    """登出：讓這個 token 失效。只有在這個帳號已經沒有其他分頁/裝置持有的
    有效 token 時，才順手關掉共用的背景瀏覽器 session（避免長時間掛著沒人
    用的 Playwright session 占資源）——如果貿然一律關掉，會把同一個帳號
    在其他分頁還在用的 session 也一起弄斷。

    帳號一律用 token 換回來的，不信任請求裡的 username：不然任何人帶一個
    無效 token 加上別人的帳號，就能把別人的登入狀態關掉。
    """
    username = resolve_session_token(req.token)
    revoke_session_token(req.token)
    if username and not has_active_tokens(username):
        reminder_prep.clear(username)
        await reset_session(username)
    return {"status": "success"}


class ChatRequest(BaseModel):
    user_message: str
    # 登入後只會帶 token，不會再帶明文密碼（訪客模式 token 是空字串）。
    # ⚠️ 這裡刻意不接受 username/password：get_or_create_session() 對「已有
    # 現成 session 的帳號」不會比對密碼，如果這裡還留著 username/password
    # 當作沒有 token 時的備援，等於任何人只要猜到/知道一個已經登入過的
    # 帳號，就能不帶任何憑證直接冒用該帳號的對話與 Playwright session
    # （曾經因為「相容舊呼叫端」的理由留著這個備援，但唯一會用到它的舊版
    # 前端 ui.py 在這個分支已經刪掉了，沒有理由再冒這個風險）。
    token: str = ""
    # 前端每個瀏覽器分頁會各自帶一個獨立的 thread_id，讓不同使用者的對話
    # 歷史、pending_action 不會共用同一份 LangGraph 對話狀態（伺服器端還會
    # 再加上帳號，見 _thread_key）。沒帶的話這一輪當成新的對話。
    thread_id: str = ""


def _thread_key(username: str, thread_id: str) -> str:
    """LangGraph 對話紀錄的 key 綁定帳號：就算知道別人的 thread_id，也讀不到別人的對話
    （裡面可能有成績、獎學金這些個人資料），同一個 thread_id 換了帳號也不會接著上一個人的對話。
    沒帶 thread_id 的請求每次都是新的對話，不再共用同一個預設 thread。"""
    return f"{username or 'guest'}:{thread_id or uuid.uuid4().hex}"


def _resolve_credentials(req: ChatRequest) -> tuple[str, str, bool]:
    """用 token 換回 username，回傳 (username, password, session_expired)。

    `session_expired` 只有在前端「確實帶了 token、但這個 token 換不回任何
    人」時才是 True——區分「從來沒登入過／訪客模式」（token 本來就是空的，
    正常情況，不需要特別提示）跟「本來登入好好的，token 卻失效了」（伺服器
    重啟過、在別的分頁登出過），後者要讓前端知道「你需要重新登入」，不能
    就這樣默默把使用者當成訪客繼續跑，卻完全不解釋為什麼查詢個人資料的
    功能突然都不能用了。
    """
    if req.token:
        resolved_username = resolve_session_token(req.token)
        if resolved_username:
            return resolved_username, "", False
        return "", "", True
    return "", "", False

@app.post("/api/chat")
async def chat_with_agent(req: ChatRequest):
    print(f"\n[main API] 收到前端訊息：「{req.user_message}」（thread_id={req.thread_id}）")
    username, password, session_expired = _resolve_credentials(req)

    if session_expired:
        return {
            "status": "session_expired",
            "response": ["你的登入狀態已經失效（可能是伺服器重啟過，或在其他地方登出了），請重新登入一次。"],
            "sources": [],
            "debug_info": {"current_step": "session_expired"},
        }
    if len(req.user_message) > MAX_MESSAGE_CHARS:
        return {"status": "error", "response": [TOO_LONG_MESSAGE], "sources": [], "debug_info": {"current_step": "rejected"}}

    try:
        usage_log.start_request()
        final_state = await run_ncuxplore_agent(
            req.user_message, username, password, thread_id=_thread_key(username, req.thread_id)
        )
    except Exception as e:
        # agent 內部任何未預期的例外（Playwright 掛掉、OpenAI timeout...）都
        # 在這裡接住，回傳跟正常情況一樣的 JSON 形狀，讓前端不用另外處理
        # 500 錯誤頁——ui.py 原本就是直接把 response["response"][0] 當成
        # 回覆內容顯示，這裡維持同樣的形狀就能自然顯示出友善的錯誤訊息。
        print(f"[main API] Agent 執行時發生未預期錯誤：{e}")
        return {
            "status": "error",
            "response": [f"系統處理這則訊息時發生未預期的錯誤，請稍後再試一次。（{e}）"],
            "sources": [],
            "debug_info": {
                "current_step": "failed",
                "error": str(e),
            },
        }

    if isinstance(final_state, dict):
        all_results = final_state.get("agent_results", [])
        if all_results:
            results = [all_results[-1]]
        else:
            results = ["系統沒有回傳任何結果。"]
        sources = final_state.get("sources", [])
        called_tools = final_state.get("called_tools", [])
    else:
        results = [str(final_state)]
        sources = []
        called_tools = []

    return {
        "status": "success",
        "response": results,
        "sources": sources,
        "debug_info": {
            "current_step": "completed",
            # 實際這輪呼叫了哪些工具（或走了哪個攔截分支），取代原本寫死的
            # "Academic Agent"——tool use 化之後這個資訊已經可以準確拿到了。
            "executed_agent": ", ".join(called_tools) if called_tools else "（沒有呼叫任何工具，直接回覆文字）",
        }
    }


class SuggestionRequest(BaseModel):
    token: str = ""
    # 「換一批」時畫面上正在顯示的題目，盡量不要再出現
    exclude: list[str] = []


@app.post("/api/suggestions")
async def starter_suggestions(req: SuggestionRequest):
    """開場推薦問題，每次隨機挑；沒登入只推薦不需要登入的功能。

    用 POST 帶 token 而不是放在網址上，避免 token 出現在存取紀錄裡。
    """
    logged_in = bool(req.token and resolve_session_token(req.token))
    return {"questions": pick_starter_questions(logged_in, exclude=frozenset(req.exclude))}


class RemindersRequest(BaseModel):
    token: str = ""


@app.post("/api/reminders")
async def reminders(req: RemindersRequest):
    """開場畫面的「最近要注意」卡片（reminders.build_reminders）：校曆上接下來 7 天的截止日跟考試，有登入再加上
    已報名的活動、快截止的獎學金、等很久還沒核發的時數。

    iNCU 的資料是登入後在背景準備的（reminder_prep），這裡不等：還沒好的部分列在 loading，status 是
    "loading" 時前端過幾秒再問一次。跟 /api/suggestions 一樣用 POST 帶 token，不放在網址上。
    """
    events = await load_calendar_safely()
    username = resolve_session_token(req.token) if req.token else None
    state = reminder_prep.snapshot(username) if username else {}
    return build_reminders(datetime.now(), events, logged_in=bool(username), **state)


@app.post("/api/overview")
async def overview(req: RemindersRequest):
    """登入後首頁的「畢業進度」跟「其他狀態」（overview.build_overview）。「這週要處理」用 /api/reminders。
    資料是登入後在背景準備的（reminder_prep），還沒好的部分列在 loading，status 是 "loading" 時前端過幾秒再問一次。"""
    events = await load_calendar_safely()
    username = resolve_session_token(req.token) if req.token else None
    state = reminder_prep.overview_snapshot(username) if username else {}
    now = datetime.now()
    reminders_payload = build_reminders(now, events, logged_in=bool(username), **{
        k: v for k, v in state.items() if k in ("registrations", "hour_activities", "scholarships", "repairs", "eeclass_homework")
    }, loading=[p for p in state.get("loading", []) if p in PARTS], failed=[p for p in state.get("failed", []) if p in PARTS])
    return build_overview(now, reminders_payload, logged_in=bool(username), **state)


class FeedbackRequest(BaseModel):
    rating: str
    question: str = ""
    answer: str = ""
    reason: str = ""
    kind: str = "regulation"
    sources: list[str] = []


@app.post("/api/feedback")
async def answer_feedback(req: FeedbackRequest):
    """文字回答下面的「有幫助」「沒幫助」（feedback_log.record）。不帶 token，紀錄不跟帳號連在一起。
    答案跟問題只留前面一段，評價不是 up / down 就回 422。"""
    if req.rating not in feedback_log.RATINGS:
        return JSONResponse({"detail": "評價只能是 up 或 down。"}, status_code=422)
    if not req.answer.strip():
        return JSONResponse({"detail": "沒有回答的內容。"}, status_code=422)
    feedback_log.record(req.rating, req.question, req.answer, reason=req.reason, kind=req.kind, sources=req.sources)
    return {"ok": True}


class CalendarExportRequest(BaseModel):
    token: str = ""


class EEClassDownloadRequest(BaseModel):
    token: str = ""
    url: str = ""


@app.post("/api/eeclass/download")
async def eeclass_download(req: EEClassDownloadRequest):
    """下載 ee-class 的附件（作業附件、教材）。用登入狀態代為下載再交給瀏覽器，token 用 POST 帶，不放在網址上。
    只允許 ee-class 自己的 /filedownload/編號（eeclass.download_path），不會替人抓別的網址。"""
    username = resolve_session_token(req.token) if req.token else None
    if not username:
        return JSONResponse({"detail": "請先登入才能下載 ee-class 的檔案。"}, status_code=401)
    try:
        eeclass.download_path(req.url)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)
    session = await get_or_create_session(username, "")
    if session is None:
        return JSONResponse({"detail": "登入狀態已經失效，請重新登入後再下載。"}, status_code=401)
    try:
        name, content_type, body = await eeclass.download_file(session, req.url)
    except RuntimeError as e:
        return JSONResponse({"detail": str(e)}, status_code=502)
    except Exception as e:
        print(f"[main API] ee-class 下載失敗：{e}")
        return JSONResponse({"detail": "下載失敗，請稍後再試。"}, status_code=502)
    return Response(content=body, media_type=content_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "X-File-Name": quote(name),
        "Access-Control-Expose-Headers": "X-File-Name",
    })


@app.post("/api/eeclass/upload")
async def eeclass_upload(request: Request):
    """繳交作業前先把使用者選的檔案暫存在本機（還沒送去 ee-class）。檔案放在請求內容裡，
    token 跟檔名放標頭（X-Session-Token、X-File-Name，檔名要先 encodeURIComponent）。"""
    username = resolve_session_token(request.headers.get("X-Session-Token", ""))
    if not username:
        return JSONResponse({"detail": "請先登入才能繳交作業。"}, status_code=401)
    declared = int(request.headers.get("content-length") or 0)
    if declared > eeclass_uploads.MAX_UPLOAD_BYTES:
        return JSONResponse({"detail": "檔案超過 100 MB，請直接到 ee-class 繳交。"}, status_code=413)
    data = await request.body()
    try:
        return eeclass_uploads.stage(username, unquote(request.headers.get("X-File-Name", "")), data)
    except ValueError as e:
        return JSONResponse({"detail": str(e)}, status_code=400)


class EEClassSubmitRequest(BaseModel):
    token: str = ""
    homework_id: str = ""
    upload_id: str = ""  # 單一檔案（舊的寫法）
    upload_ids: list[str] = []  # 一次交多個檔案


@app.post("/api/eeclass/submit")
async def eeclass_submit(req: EEClassSubmitRequest):
    """把暫存的檔案交到一份作業。只有使用者在畫面上看過檔名跟作業、按下「確定繳交」才會打到這裡，
    不經過對話模型。交完（成功或失敗）暫存檔都刪掉。"""
    username = resolve_session_token(req.token) if req.token else None
    if not username:
        return JSONResponse({"detail": "請先登入才能繳交作業。"}, status_code=401)
    upload_ids = list(dict.fromkeys(req.upload_ids or ([req.upload_id] if req.upload_id else [])))
    staged = [eeclass_uploads.get(upload_id, username) for upload_id in upload_ids]
    if not staged or any(item is None for item in staged):
        for upload_id in upload_ids:
            eeclass_uploads.discard(upload_id)
        return JSONResponse({"detail": "找不到剛剛選的檔案（可能放太久了），請重新選一次。"}, status_code=404)
    session = await get_or_create_session(username, "")
    if session is None:
        for upload_id in upload_ids:
            eeclass_uploads.discard(upload_id)
        return JSONResponse({"detail": "登入狀態已經失效，請重新登入後再繳交。"}, status_code=401)
    try:
        message = await eeclass.submit_homework(session, req.homework_id, [str(item["path"]) for item in staged])
    except eeclass.SubmissionError as e:
        return JSONResponse({"detail": str(e)}, status_code=409)
    except Exception as e:
        print(f"[main API] ee-class 繳交失敗：{e}")
        return JSONResponse({"detail": "繳交時發生錯誤，請到 ee-class 確認有沒有交出去。"}, status_code=502)
    finally:
        for upload_id in upload_ids:
            eeclass_uploads.discard(upload_id)
    return {"message": f"{message}：{'、'.join(item['name'] for item in staged)}"}


@app.post("/api/calendar/export")
async def export_calendar(req: CalendarExportRequest):
    """下載行事曆檔（.ics）：整年的校曆，有登入再加上這學期的課跟已報名的活動（calendar_export.build_ics）。

    跟 /api/suggestions 一樣用 POST 帶 token，不放在網址上。回應標頭 X-Calendar-Contents 列出實際
    包含了哪些內容（calendar、classes、activities），課表或報名紀錄一時抓不到時前端才說得清楚。
    """
    schedule = registrations = None
    if req.token:
        username = resolve_session_token(req.token)
        session = await get_or_create_session(username, "") if username else None
        if session is None:
            return JSONResponse({"detail": "登入狀態已經失效，請重新登入後再匯出。"}, status_code=401)
        schedule, registrations = await fetch_schedule_and_registrations(session)
        if schedule is None and registrations is None:
            await reset_session(username)
            return JSONResponse({"detail": "課表跟活動報名紀錄都抓不到，可能是登入狀態失效了，請重新登入再試一次。"}, status_code=502)

    events = await load_calendar_safely()
    if not events and not schedule and not registrations:
        return JSONResponse({"detail": "找不到校曆，目前沒有可以匯出的內容。"}, status_code=404)

    summary = export_summary(events, schedule, registrations)
    included = {
        "calendar": summary["calendar_events"],
        "classes": summary["term"] and summary["courses"],  # 寒假時校曆上還沒有下學期，就沒有課可以排
        "activities": summary["activities"],
    }
    contents = [name for name, count in included.items() if count]
    filename = "我的中央大學行事曆.ics" if {"classes", "activities"} & set(contents) else "中央大學校曆.ics"
    return Response(
        build_ics(events, schedule, registrations),
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename=ncu-calendar.ics; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
            "X-Calendar-Contents": ",".join(contents),
        },
    )


@app.post("/api/chat/stream")
async def chat_with_agent_stream(req: ChatRequest):
    """`/api/chat` 的 SSE 串流版本：邊算邊把事件吐給前端（狀態文字、逐字
    答案、結構化卡片），不用等整段答案算完才有畫面反應。事件格式見
    `supervisor_agent.run_ncuxplore_agent_stream()` 的說明。
    """
    print(f"\n[main API] 收到前端串流請求：「{req.user_message}」（thread_id={req.thread_id}）")
    username, password, session_expired = _resolve_credentials(req)

    async def event_source():
        if session_expired:
            expired_event = {
                "type": "session_expired",
                "message": "你的登入狀態已經失效（可能是伺服器重啟過，或在其他地方登出了），請重新登入一次。",
            }
            yield f"data: {json.dumps(expired_event, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
            return
        if len(req.user_message) > MAX_MESSAGE_CHARS:
            yield f"data: {json.dumps({'type': 'error', 'message': TOO_LONG_MESSAGE}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
            return
        try:
            usage_log.start_request()  # 這次提問的模型呼叫記成同一題（用量統計算每題花多少）
            async for event in run_ncuxplore_agent_stream(
                req.user_message, username, password, thread_id=_thread_key(username, req.thread_id)
            ):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except Exception as e:
            print(f"[main API] 串流時發生未預期錯誤：{e}")
            error_event = {"type": "error", "message": f"系統處理這則訊息時發生未預期的錯誤：{e}"}
            yield f"data: {json.dumps(error_event, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            # 避免中間有反向代理（例如 nginx）把 SSE 串流整段緩衝住，
            # 讓「邊算邊吐」在瀏覽器那端變成又是等全部算完才一次收到。
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


class RefreshAnswerRequest(BaseModel):
    key: str


@app.post("/api/regulations/refresh")
async def refresh_regulation_answer(req: RefreshAnswerRequest):
    """法規問答的「重新查詢」：畫面上那則回答是之前整理好的（回答快取，見 rag/answer_cache.py），使用者覺得
    不對或想要最新的，就不用快取，重新挑文件、回答，新的回答存回快取。key 是那則回答的 cached 事件帶的快取鍵，
    用它找回原本的問題跟對話紀錄（不用帶 token：法規問答不會用到個人資料）。

    事件格式跟 /api/chat/stream 一樣，只有 status、token、sources、error，最後一定有 done。
    """
    entry = answer_cache.load(req.key)
    if entry is None:
        return JSONResponse({"detail": "找不到這則回答原本的問題，請直接再問一次。"}, status_code=404)

    async def event_source():
        usage_log.start_request()
        try:
            answer = academic_agent.query_academic_knowledge_stream(entry["query"], entry["history"], refresh=True)
            async for event in _iterate_sync_generator_in_thread(answer):
                if event["type"] in ("status", "token", "sources", "error"):
                    yield _sse(event)
        except Exception as e:
            print(f"[main API] 重新查詢時發生未預期錯誤：{e}")
            yield _sse({"type": "error", "message": f"重新查詢時發生錯誤：{e}"})
        yield _sse({"type": "done"})

    return StreamingResponse(
        event_source(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# 掛載 React 前端打包結果（專案根目錄的 frontend/dist）。
# 一定要放在 /api、/files 這些路由都註冊完之後才 mount，不然這個
# catch-all 靜態掛載會先攔截掉所有路徑、蓋掉上面的 API 路由。
# frontend/dist 還沒 build 出來之前這裡會被跳過，不影響 API 本身
# （開發時前端另外用 `npm run dev` 起 Vite dev server，用不到這個掛載）。
_frontend_dist = paths.PROJECT_DIR / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=_frontend_dist, html=True), name="frontend")
else:
    print(f"[main API] 找不到前端打包結果（{_frontend_dist}），略過掛載；開發時請用 `npm run dev` 另外起前端。")


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    # ⚠️ 這裡的 host 一定要維持 "127.0.0.1"（僅本機可連線）——/files 掛的
    # data/ 資料夾、/api/chat 收的帳號密碼目前都沒有任何驗證機制，
    # 改成 "0.0.0.0" 之前請先看上面 StaticFiles 掛載處的說明。
    # ⚠️ 特意直接傳 app 物件（不是 "backend.main:app" 字串）。字串形式是給
    # reload=True 用的：uvicorn 需要能夠在檔案變動時重新 import 一次拿到
    # 新版的 app。但這裡 reload=False，而且本來就已經在 `python -m backend.main`
    # 這個 process 裡把整支檔案當 __main__ 執行過一次了——如果還傳字串，
    # uvicorn 會再用模組名稱 "backend.main"（不是 "__main__"，Python 對這是
    # 兩個不同的 sys.modules cache key）重新 import 一次整支檔案，等於
    # 這支檔案的最上層程式碼（包含建立 FastAPI() app、上面那些
    # print/掛載判斷）會跑兩遍，只是第一遍建出來的 app 沒被用到、白跑。
    # 直接傳物件就不會有這個問題。
    uvicorn.run(app, host="127.0.0.1", port=8000, reload=False)
