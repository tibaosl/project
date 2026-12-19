import asyncio
import hashlib
import json
from typing import TypedDict, Annotated, List
from langgraph.graph import StateGraph, END
import operator
from backend.agent.agent_tools import build_tools, get_or_create_session, reset_session
from backend.ncu.activity_tools import (
    recommend_activities_for_categories,
    find_activities_by_hour_tag,
    is_confirmation,
)
from backend import offline, usage_log
from backend.rag import academic_agent, answer_cache
from backend.agent import offline_router
from backend.agent.suggestions import extract_question_to_user, generate_suggestions
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from backend.logging_config import make_print_logger

print = make_print_logger(__name__)

load_dotenv()
# 選工具用 gpt-5.4-mini 開低推理強度：工具選擇測試從 44/48（gpt-4o-mini）進步到全對，
# 換了說法的保留題也是 18/21 → 21/21（例如「我會不會被二一」「那韓文呢」），選工具這一步
# 中位數大約多 0.3 秒。不開推理的話換成更大的模型也只有 45、46 題。
# Chat Completions 在帶工具時不能開推理，所以走 Responses API；這樣回覆的 content 會是
# 內容區塊的 list，取文字要用 .text。
llm_smart = ChatOpenAI(model="gpt-5.4-mini", use_responses_api=True, reasoning={"effort": "low"})
memory = MemorySaver()

# 對話歷史要往回看幾輪，餵給 agent 當上下文。
# 原本只取 3 輪，多輪任務（例如活動報名的確認流程、選課的來回釐清）
# 很容易就把最相關的那句話擠出視窗，所以放大一點。
HISTORY_WINDOW = 12

# 單輪對話最多讓 LLM 呼叫幾輪工具（目前每個工具都會直接產生最終回覆，
# 正常情況下第一輪就會結束；保留這個上限只是給未來可能需要串接多個
# 工具的情境一個安全網，避免無限迴圈）。
MAX_TOOL_ROUNDS = 4

# 執行工具時畫面上顯示的進度文字。以前顯示「正在執行 get_my_agenda...」，使用者看到的是程式裡的工具名稱。
# search_campus_regulations 不在這裡：法規問答會自己送出「正在挑選相關文件」這類進度。
TOOL_STATUS = {
    "get_my_schedule": "正在讀取你的課表...",
    "get_my_agenda": "正在整理你的行程（課表、活動報名、校曆）...",
    "get_campus_calendar": "正在查詢校曆...",
    "export_calendar_file": "正在準備行事曆檔...",
    "search_course_catalog": "正在搜尋課程...",
    "get_course_syllabus": "正在查課程綱要...",
    "get_my_hours_dashboard": "正在讀取你的學習護照時數...",
    "find_my_hour_records": "正在查你的活動時數紀錄...",
    "check_dorm_repairs": "正在查宿舍修繕系統的報修...",
    "check_eeclass": "正在讀取你在 ee-class 的資料...",
    "prepare_homework_submission": "正在準備繳交作業...",
    "get_my_academic_analysis": "正在分析你的成績跟畢業學分...",
    "estimate_my_gpa": "正在試算你的 GPA...",
    "check_my_graduation": "正在檢查你的畢業條件（畢業資格審查表、學習護照時數）...",
    "recommend_scholarships_for_me": "正在比對你可以申請的獎學金...",
    "get_my_registered_activities": "正在讀取你的活動報名紀錄...",
    "search_campus_activities": "正在搜尋校園活動...",
    "get_activity_details": "正在查詢活動的詳細資訊...",
    "recommend_activities_for_my_deficiencies": "正在依你的時數缺口找活動...",
    "find_activities_by_hour_category": "正在找有這類時數的活動...",
    "preview_activity_registration": "正在準備報名的資料...",
    "preview_activity_cancellation": "正在準備取消報名的資料...",
}

# 「確認/繼續」這類回覆用簡單規則判斷，不靠 LLM（見 agent_node 開頭的
# 說明）。要在呼叫 LLM 之前就攔截，才能確保「會真的改動學校系統資料」的
# 動作只在使用者明確表態時才會發生，行為要可預期，不交給模型自己判斷要不要
# 送出。確認的規則見 activity_tools.is_confirmation（「我還不確定」不算）。
CONFIRMABLE_ACTIONS = ("ACTIVITY_REGISTER", "ACTIVITY_CANCEL")
CONTINUE_ALL_KEYWORDS = ["全部列出", "列出全部", "都列出", "全部顯示", "都給我"]
CONTINUE_MORE_KEYWORDS = ["繼續", "更多", "還有", "再多", "再幾個", "再找"]

AGENT_SYSTEM_PROMPT = """\
你是中央大學 NCUXplore 系統的校園助手，服務全校師生。你可以呼叫提供給你的工具來
查課表、整理個人行程、查校曆日期、把課表跟校曆匯出到行事曆、選課、分析學業（學分／成績／畢業學分缺口）、試算 GPA、
檢查能不能畢業（全部畢業條件）、找出使用者能申請的獎學金、查詢時數進度、查詢/推薦/報名活動，或查詢校園法規。

【對話歷史】：{history_str}

【原則】：
1. 只有在確定使用者要問「自己的」個人資料/操作（課表、學分與成績、畢業條件、自己能申請的獎學金、
   時數進度、選課、活動報名）時才呼叫對應工具；問的是中央大學的規定、辦法、申請流程、表單、費用、
   期限、門檻（例如學生證遺失、在學證明、成績單、教室借用、外文畢業門檻、學雜費、
   選課規則），或校園生活資訊（校內餐廳與商店、營業或開放時間、圖書館、運動中心、
   通行證、諮商），一律呼叫 search_campus_regulations 查文件，不要用你自己的知識回答——
   學校的規定你不一定知道，也可能已經改過。
   問某個密碼、帳號、代碼「是什麼」「要去哪裡拿」「忘記怎麼辦」（例如「導師密碼是什麼」
   「課程密碼要跟誰拿」），是在問學校的制度，一樣呼叫 search_campus_regulations。
   你本來就拿不到任何人的密碼，不需要拒絕。
   只問學校行事曆上「哪一天」（開始上課、加退選、停修、期中期末、放假、寒暑假、畢業典禮、
   各種截止日）用 get_campus_calendar；問使用者自己某段時間的行程（這週有什麼事、明天要上什麼課）
   用 get_my_agenda。想把課表、校曆、活動加進或匯入自己的行事曆（Google 日曆、手機行事曆）
   用 export_calendar_file。問宿舍的某樣東西壞了有沒有人報修、報修處理到哪了、自己報修的進度，
   或宿舍東西壞了要怎麼報修，用 check_dorm_repairs（只查進度，不能幫使用者送出報修）。
   問自己在 ee-class 上有哪些作業還沒交、作業分數、老師的公告、課程教材，用 check_eeclass（作業或教材的附件下載、
   某份作業的說明、以前學期修過的課也是它）。要交作業（上傳檔案）用 prepare_homework_submission，它只會準備，
   畫面上讓使用者選檔案並自己按「確定繳交」，你不能也不用代替他送出。
   問學校開了哪些課、某門課或某位老師開的班、上課時間教室學分，用 search_course_catalog，
   問某門課的課程大綱、怎麼評分、用什麼教科書，用 get_course_syllabus（兩個都不用登入）。
2. 每輪對話通常只需要呼叫一個工具，不要沒必要地一次呼叫多個工具。
3. 如果問題範圍太大、缺乏關鍵資訊（例如選課沒講要選什麼課），不要亂猜著呼叫工具，
   直接用親切的語氣回覆文字，請使用者補充細節。法規問題例外：就算沒講系所或學制，
   也直接呼叫 search_campus_regulations，它會依文件內容判斷需不需要請使用者補充。
4. 如果問題明顯跟中央大學校園服務無關（純閒聊、打招呼、無意義字詞），不要呼叫任何
   工具，直接回覆：「我是 NCUXplore 校園助手，目前提供「校園法規與生活資訊查詢」、「校曆查詢」、「Portal
   自動化登入／課表／個人行程／選課」、「學業分析（學分／成績／畢業學分缺口／GPA 試算）與畢業總檢」、「獎學金推薦」、
   「個人時數進度查詢」與「活動查詢／推薦／報名」服務喔！
   其他問題我暫時還聽不懂～」
   但使用者如果只是在說明自己的身分或背景（例如「我是物理系的」「我大二」），那是在
   提供之後提問的條件，簡短確認並問他想查什麼就好，不要回覆上面那段制式訊息。
5. 報名/取消報名一律只能呼叫 preview_ 開頭的工具做預覽，你沒有辦法、也不應該嘗試
   真的送出；使用者確認後系統會自動處理送出，不需要你再呼叫任何工具完成送出。
"""


class AgentState(TypedDict):
    user_input: str
    username: str
    password: str
    agent_results: Annotated[List[str], operator.add]
    past_queries: Annotated[List[str], operator.add]
    sources: List[str]
    # 用來記住「上一輪請使用者確認是否要報名/取消報名某活動」這件事，
    # 讓確認動作可以跨輪對話（不用一次講完）。沒有 Annotated reducer，
    # 所以每個節點回傳時要嘛明確清空（{}），要嘛明確設成新的待確認動作，
    # 否則舊的待確認動作會一直留著（checkpointer 只覆蓋有回傳的欄位）。
    pending_action: dict
    # 這一輪實際呼叫了哪些工具（或走了哪個非 LLM 的攔截分支），只給
    # debug_info 用；每輪都要明確回傳（覆蓋掉上一輪的值，不是累加）。
    called_tools: List[str]


def _summarize_tool_result(result: dict) -> str:
    """把工具回傳的 content 轉成適合塞進 ToolMessage 的字串。

    目前每個工具都會直接產生最終回覆（agent_node 執行完就結束該輪，
    不會把這個字串再餵回 LLM），這裡單純是為了讓訊息序列合法、並給
    未來可能需要串接多個工具的情境一個看得懂的摘要。
    """
    content = result.get("content")
    if isinstance(content, str):
        return content[:2000]
    return "工具已回傳結構化資料，會直接顯示給使用者，不需要再摘要。"


async def _iterate_sync_generator_in_thread(gen):
    """把一個同步 generator 的每一次 next() 都丟到背景 thread 執行，逐個
    yield 出來——跟 oauth_portal.py 用 asyncio.to_thread 包同步的 requests
    呼叫是同一個道理。

    academic_agent.query_academic_knowledge_stream() 是一般的同步 generator
    （檢索、rerank、逐段讀 OpenAI 串流回應都是同步阻塞呼叫），如果直接用
    `for event in gen:` 在 async function 裡迭代，這整段（生成第一個 token
    之前的檢索+rerank，加上之後每個 token 之間等 OpenAI 吐下一個字的時間，
    合計可能十幾秒）都會卡住 FastAPI 唯一的 event loop，讓其他使用者當下
    的任何請求（甚至只是 /api/health）都要等這個問題問完才會有回應。
    """
    sentinel = object()
    while True:
        item = await asyncio.to_thread(next, gen, sentinel)
        if item is sentinel:
            break
        yield item


async def _regulation_answer_events(query: str, history_str: str, result: dict):
    """法規問答走 academic_agent 的串流版本，逐字把答案吐出去——這是整條流程裡最慢、也最適合逐字呈現的一步。
    狀態、快取註記（cached：前端顯示「重新查詢」）、答案片段照樣往外送，收完之後把整段答案（content）、
    參考資料（sources）、這次回答在快取裡的鍵（answer_cache）寫進 result。"""
    answer_parts: list[str] = []
    result.update(sources=[], answer_cache=None)
    try:
        sync_gen = academic_agent.query_academic_knowledge_stream(query, history_str)
        async for event in _iterate_sync_generator_in_thread(sync_gen):
            if event["type"] in ("status", "cached", "offline"):
                yield event
            elif event["type"] == "token":
                answer_parts.append(event["text"])
                yield event
            elif event["type"] == "sources":
                result["sources"] = event["sources"]
            elif event["type"] == "cache_key":
                result["answer_cache"] = {"key": event["key"], "hit": event["hit"]}
            elif event["type"] == "error":
                answer_parts.append(f"\n（{event['message']}）")
    except Exception as e:
        print(f"[Agent] search_campus_regulations 串流失敗：{e}")
        answer_parts.append(f"查詢法規時發生錯誤：{e}")
    result["content"] = "".join(answer_parts)


_route_fingerprint: dict = {}


def regulation_route(logged_in: bool) -> str:
    """回答快取裡「這段對話被導到法規問答」的標記（answer_cache.remember_route）：登入或訪客，加上選工具的
    prompt、工具說明、模型的指紋。登入後「畢業要修幾學分」可能會被導到學業分析，所以分開算。
    prompt 或工具改了指紋就不同，之前記的次數不算，要重新看模型怎麼選。"""
    if "value" not in _route_fingerprint:
        tools = [(t.name, t.description, t.args) for t in build_tools("", "", "無")]
        payload = [AGENT_SYSTEM_PROMPT, getattr(llm_smart, "model_name", ""), getattr(llm_smart, "reasoning", ""), tools]
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        _route_fingerprint["value"] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"{'login' if logged_in else 'guest'}:{_route_fingerprint['value']}"


async def _cached_regulation_ready(user_input: str, history_str: str, route: str) -> bool:
    try:
        return await asyncio.to_thread(academic_agent.cached_answer_ready, user_input, history_str, route)
    except Exception as e:  # 快取讀不到就照平常問選工具的模型
        print(f"[Agent] 檢查回答快取失敗，照平常選工具：{e}")
        return False


async def _remember_route(key: str, route: str) -> None:
    try:
        await asyncio.to_thread(answer_cache.remember_route, key, route)
    except Exception as e:
        print(f"[Agent] 回答快取記不了選工具的結果：{e}")


async def _agent_turn_events(user_input: str, username: str, password: str, pending_action: dict, history_str: str):
    """一輪對話的核心邏輯，用事件流表達，兩個呼叫端共用：

    - `agent_node`（LangGraph 用，`/api/chat` 非串流路徑）：把這裡吐出來的
      事件收集成最終的 state dict，中間的 status/token 事件直接丟棄。
    - `run_ncuxplore_agent_stream`（SSE 串流路徑）：原封不動把事件往外
      轉發給前端。

    這樣「該呼叫哪個工具、安全機制怎麼攔截」只有一份邏輯，不會因為要
    支援串流又長出一份幾乎一樣、但容易跟原本那份長歪的複本。

    依序可能 yield 的事件（都是 dict，呼叫端自己決定怎麼用）：
    - {"type": "status", "text": "..."}
    - {"type": "token", "text": "..."}                         # 僅法規查詢這條路會有
    - {"type": "cached", "key": ..., "created": ...}           # 法規查詢用了快取的回答（前端給「重新查詢」）
    - {"type": "result", "content": ...}                       # 某個工具/攔截分支的最終內容
    - {"type": "final", "agent_results": [...], "sources": [...],
       "pending_action": {...}, "called_tools": [...],
       "answer_cache": {"key": ..., "hit": ...} 或 None}       # 一定是最後一個事件。answer_cache 是法規問答
                                                              # 這次的回答在快取裡的鍵（見 _turn_suggestions）
    """
    print(f"\n[Agent] 收到使用者需求：「{user_input}」")
    print(f"[Agent] 參考對話歷史：「{history_str}」")

    # ------------------------------------------------------------------
    # 確認送出：如果上一輪有等待確認的報名/取消報名動作，而這一輪使用者
    # 明確說了「確定」（「我還不確定」「確定嗎？」不算），就直接執行，不經過 LLM。
    #
    # 這是刻意寫死、不讓 LLM 判斷的安全機制：會改變學校系統資料的動作，
    # 只在使用者明確表態時才會發生，行為要可預期。改成 tool use 之後這點
    # 完全不變——LLM 唯一能呼叫到的報名/取消工具永遠只會 dry-run 預覽，
    # 真正送出只會經過這段程式碼。
    # ------------------------------------------------------------------
    if pending_action.get("type") in CONFIRMABLE_ACTIONS and is_confirmation(user_input):
        print("[Agent] 偵測到針對 pending_action 的確認回覆，直接送出。")

        if not username:
            content = "尚未登入，無法執行。請先用 Portal 登入！"
            yield {"type": "result", "content": content}
            yield {"type": "final", "agent_results": [content], "sources": [], "pending_action": {}, "called_tools": []}
            return

        yield {"type": "status", "text": "正在送出..."}
        action_type = pending_action.get("type")
        activity_id = pending_action.get("activity_id")
        session_id = pending_action.get("session_id")

        try:
            # ⚠️ token 登入流程下 password 一律是空字串（真正的密碼只在登入
            # 當下驗證過一次，見 main.py 的 /api/login、agent_tools.py 的
            # get_or_create_session 說明），所以這裡不能像以前一樣直接把
            # 「password 是空字串」當成「沒登入」——要看 get_or_create_session
            # 有沒有真的拿到現成 session（沒有現成 session 又沒帶密碼，才是
            # 真的沒登入）。
            session = await get_or_create_session(username, password)

            if session is None:
                content = "尚未登入或登入已失效，無法執行。請登出後重新用 Portal 登入！"
                yield {"type": "result", "content": content}
                yield {
                    "type": "final", "agent_results": [content], "sources": [], "pending_action": {},
                    "called_tools": [],
                }
                return

            if action_type == "ACTIVITY_REGISTER":
                result = await session.register_for_activity_session(
                    activity_id, session_id=session_id, confirm=True
                )
            elif action_type == "ACTIVITY_CANCEL":
                result = await session.cancel_activity_registration(
                    activity_id, session_id=session_id, confirm=True
                )
            else:
                result = {"message": "沒有找到待確認的動作，請重新告訴我想做什麼。"}

            content = f"{result.get('message', '')}"
            yield {"type": "result", "content": content}
            yield {
                "type": "final", "agent_results": [content], "sources": [], "pending_action": {},
                "called_tools": [f"__confirm__:{action_type}"],
            }
        except Exception as e:
            print(f"[Agent] 確認動作執行時發生錯誤: {e}")
            await reset_session(username)
            content = f"系統執行時發生錯誤：{str(e)}"
            yield {"type": "result", "content": content}
            yield {
                "type": "final", "agent_results": [content], "sources": [], "pending_action": {},
                "called_tools": [f"__confirm__:{action_type}"],
            }
        return

    # ------------------------------------------------------------------
    # 「繼續 / 還要更多 / 全部列出」：活動推薦、依標籤查詢預設只找滿 5 筆
    # 就停止，使用者想看更多時從上次停下的位置接續掃描。不需要登入，
    # 同樣用簡單關鍵字判斷、不經過 LLM，行為才可預期。
    # ------------------------------------------------------------------
    continuation_pending_types = ("ACTIVITY_RECOMMEND", "ACTIVITY_SEARCH_BY_TAG")
    wants_all = any(kw in user_input for kw in CONTINUE_ALL_KEYWORDS)
    wants_more = wants_all or any(kw in user_input for kw in CONTINUE_MORE_KEYWORDS)

    if pending_action.get("type") in continuation_pending_types and wants_more:
        yield {"type": "status", "text": "正在接續查詢..."}
        tag_names = pending_action.get("tag_names", [])
        deficiencies = pending_action.get("deficiencies")
        resume_indices = pending_action.get("next_indices", {})
        next_limit = None if wants_all else 5

        try:
            # 同步的 requests 逐一查活動，丟到背景 thread，不然查詢期間整個後端都會卡住
            if pending_action["type"] == "ACTIVITY_RECOMMEND":
                more_matches, next_indices, exhausted_by_tag = await asyncio.to_thread(
                    recommend_activities_for_categories,
                    deficiencies, limit_per_tag=next_limit, start_indices=resume_indices,
                )
                envelope_kind = "activity_recommendations"
            else:
                more_matches, next_indices, exhausted_by_tag = await asyncio.to_thread(
                    find_activities_by_hour_tag,
                    tag_names, limit_per_tag=next_limit, start_indices=resume_indices,
                )
                envelope_kind = "activity_tag_search"

            has_more = (not wants_all) and not all(exhausted_by_tag.values())

            envelope = {
                "kind": envelope_kind,
                "recommendations": more_matches,
                "exhausted_by_tag": exhausted_by_tag,
                "has_more": has_more,
            }

            new_pending_action = (
                {}
                if not has_more
                else {**pending_action, "next_indices": next_indices}
            )

            yield {"type": "result", "content": envelope}
            yield {
                "type": "final", "agent_results": [envelope], "sources": [], "pending_action": new_pending_action,
                "called_tools": [f"__continue__:{pending_action['type']}"],
            }
        except Exception as e:
            content = f"查詢活動時發生錯誤：{str(e)}"
            yield {"type": "result", "content": content}
            yield {
                "type": "final", "agent_results": [content], "sources": [], "pending_action": {},
                "called_tools": [f"__continue__:{pending_action['type']}"],
            }
        return

    # ------------------------------------------------------------------
    # 其餘情況：交給 tool-calling agent 自己從完整工具清單裡挑要呼叫哪個
    # （取代原本 supervisor_node 的意圖分類決策樹 + action_agent_node 的
    # JSON 動作抽取 prompt）。日後新增功能只要在 agent_tools.py 加一個
    # @tool 函式，不需要再動這裡的 prompt。
    # ------------------------------------------------------------------
    # 這段對話（含對話紀錄，寫法差一點沒關係）之前已經被選工具的模型導到法規問答兩次以上，回答也確認過、
    # 還在快取裡：直接用快取的回答，不用再等選工具的模型（約 3 秒、US$0.004）。有待確認的動作時照平常走
    route = regulation_route(bool(username))
    if not pending_action and await _cached_regulation_ready(user_input, history_str, route):
        print("[Agent] 這段對話之前都導到法規問答，回答也在快取裡，直接用快取（不問選工具的模型）")
        result: dict = {}
        async for event in _regulation_answer_events(user_input, history_str, result):
            yield event
        yield {
            "type": "final", "agent_results": [result["content"]], "sources": result["sources"],
            "pending_action": {}, "called_tools": ["search_campus_regulations"], "answer_cache": result["answer_cache"],
        }
        return

    tools = build_tools(username, password, history_str)
    # 離線（強制離線，或之前遇到 API 失敗還沒到重試的時間）：不問選工具的模型，用規則選工具
    if offline.is_offline() and not offline.should_try_online():
        async for event in _offline_turn_events(user_input, username, history_str, tools, pending_action):
            yield event
        return

    yield {"type": "status", "text": "正在理解你的問題..."}
    # parallel_tool_calls=False：沒有這個，模型偶爾會對同一個問題（尤其是
    # 短、承接上一輪對話的追問，例如「客家系呢」）一次發出好幾個
    # search_campus_regulations 呼叫、每個問法都不太一樣，每個都要跑一次
    # 完整的 RAG 流程（intent 判斷 + 多組 embedding + LLM rerank + 答案
    # 生成），一輪對話從十幾秒變成快兩分鐘，卻只有最後一個結果會顯示
    # 出來——等於使用者白等了前面幾次。強制一輪只能呼叫一個工具，不夠
    # 精準的話讓 academic_agent 自己的 query 擴寫/多變體檢索去處理，不需要
    # 靠 LLM 重複呼叫同一個工具來「多試幾次」。
    llm_with_tools = llm_smart.bind_tools(tools, parallel_tool_calls=False)
    tools_by_name = {t.name: t for t in tools}

    messages = [
        SystemMessage(content=AGENT_SYSTEM_PROMPT.format(history_str=history_str)),
        HumanMessage(content=user_input),
    ]

    agent_results: list = []
    sources: list = []
    new_pending_action: dict = {}
    called_tools: list = []
    cached_answer = None  # 法規問答的回答在快取裡的鍵（cache_key 事件）

    for _ in range(MAX_TOOL_ROUNDS):
        try:
            ai_msg = await llm_with_tools.ainvoke(messages)
        except Exception as e:
            if not offline.api_unavailable(e) or agent_results:
                raise
            # OpenAI 額度用完、連不上等：記下來（之後的訊息直接離線），這一則改用規則選工具
            offline.mark_offline(f"{type(e).__name__}: {e}")
            print(f"[Agent] OpenAI 用不了，改用離線模式：{type(e).__name__}")
            async for event in _offline_turn_events(user_input, username, history_str, tools, pending_action):
                yield event
            return
        offline.mark_online()  # 離線一陣子之後試了一次線上，成功了就回到線上
        usage_log.record_message("選工具", ai_msg, getattr(llm_smart, "model_name", ""))

        if not ai_msg.tool_calls:
            # 使用者不喜歡分號。不在 prompt 裡要求：法規回答的 prompt 加了「不要用分號」之後，
            # 模型整個文風變了、漏掉細節，評估分數掉了 7 分，所以一律在送出前替換
            reply = academic_agent.replace_semicolons(ai_msg.text)
            if reply:
                agent_results.append(reply)
                yield {"type": "token", "text": reply}
            break

        messages.append(ai_msg)
        stop = False

        for tool_call in ai_msg.tool_calls:
            name = tool_call["name"]
            tool_fn = tools_by_name.get(name)
            if tool_fn is None:
                messages.append(
                    ToolMessage(content="找不到這個工具。", tool_call_id=tool_call["id"])
                )
                continue

            print(f"[Agent] 呼叫工具：{name}({tool_call['args']})")
            called_tools.append(name)

            # search_campus_regulations 改走 academic_agent 的串流版本（_regulation_answer_events）。
            # 其他工具回傳的是結構化資料（課表/活動卡片/時數進度），
            # 本來就不是「用打字機效果呈現」的東西，維持一次性回傳即可。
            if name == "search_campus_regulations":
                query = tool_call["args"].get("query", user_input)
                result: dict = {}
                async for event in _regulation_answer_events(query, history_str, result):
                    yield event
                content = result["content"]
                cached_answer = result["answer_cache"]
                if cached_answer:  # 記下這段對話被導到法規問答，下次可以不問選工具的模型（見上面）
                    await _remember_route(cached_answer["key"], route)
                agent_results.append(content)
                sources = result["sources"]
                stop = True
                messages.append(ToolMessage(content=content[:2000], tool_call_id=tool_call["id"]))
                continue

            yield {"type": "status", "text": TOOL_STATUS.get(name, "正在處理你的問題...")}
            try:
                result = await tool_fn.ainvoke(tool_call["args"])
            except Exception as e:
                print(f"[Agent] 工具 {name} 執行失敗：{e}")
                result = {"content": f"執行 {name} 時發生錯誤：{e}"}

            if result.get("pending_action") is not None:
                new_pending_action = result["pending_action"]
            if result.get("sources"):
                sources = result["sources"]
            if "content" in result:
                agent_results.append(result["content"])
                yield {"type": "result", "content": result["content"]}
                stop = True

            messages.append(
                ToolMessage(content=_summarize_tool_result(result), tool_call_id=tool_call["id"])
            )

        if stop:
            break
    else:
        content = "這個問題牽涉的步驟比較多，麻煩換個方式，或是分開問我，謝謝！"
        agent_results.append(content)
        yield {"type": "result", "content": content}

    if not agent_results:
        agent_results = ["抱歉，我沒有得到明確的回覆，請換個方式再問一次。"]

    yield {
        "type": "final",
        "agent_results": agent_results,
        "sources": sources,
        "pending_action": new_pending_action,
        "called_tools": called_tools,
        "answer_cache": cached_answer,
    }


async def _offline_turn_events(user_input: str, username: str, history_str: str, tools: list, pending_action: dict):
    """離線的一輪（規則見 offline_router.py）：用規則選工具，認不出來就走離線的法規問答。事件跟線上一樣。
    報名、取消報名的「確定」是在這一步之前處理的（pending_action），離線也一樣照常運作。"""
    yield {"type": "offline", "text": offline.notice(), "badge": offline.show_badge()}
    tools_by_name = {t.name: t for t in tools}
    picked = offline_router.route(user_input, logged_in=bool(username))
    if picked is not None and picked[0] in tools_by_name:
        name, args = picked
        print(f"[Agent] 離線模式，用規則選工具：{name}({args})")
        yield {"type": "status", "text": TOOL_STATUS.get(name, "正在處理你的問題...")}
        try:
            result = await tools_by_name[name].ainvoke(args)
        except Exception as e:
            print(f"[Agent] 工具 {name} 執行失敗：{e}")
            result = {"content": f"執行 {name} 時發生錯誤：{e}"}
        content = result.get("content", "")
        yield {"type": "result", "content": content}
        yield {
            "type": "final", "agent_results": [content], "sources": result.get("sources") or [],
            "pending_action": result.get("pending_action") or {}, "called_tools": [name],
        }
        return
    regulation_result: dict = {}
    async for event in _regulation_answer_events(user_input, history_str, regulation_result):
        yield event
    yield {
        "type": "final", "agent_results": [regulation_result["content"]], "sources": regulation_result["sources"],
        "pending_action": {}, "called_tools": ["search_campus_regulations"], "answer_cache": regulation_result["answer_cache"],
    }


def _system_history_entry(agent_results: list, called_tools: list) -> list[str]:
    """把系統這一輪「在等使用者回答」的話記進對話歷史。

    歷史原本只記使用者說的話，但系統反問或請使用者補充之後，使用者常常只回「要」
    「理學院」「微積分」（前端還會把回答做成選項讓使用者直接點），沒有前一句就看不懂。
    - 回覆結尾有問句：記那句反問。
    - 沒呼叫任何工具、直接回文字：多半是在請使用者補充（例如「請告訴我你想找哪一門課」，
      不一定有問號），記回覆的開頭。
    """
    reply = agent_results[-1] if agent_results else None
    if not isinstance(reply, str):
        return []
    question = extract_question_to_user(reply)
    if question:
        return [f"[系統反問]: {question}"]
    if not called_tools:
        return [f"[系統]: {' '.join(reply.split())[:150]}"]
    return []


async def agent_node(state: AgentState):
    user_input = state["user_input"]
    username = state.get("username", "")
    password = state.get("password", "")
    pending_action = state.get("pending_action") or {}
    history = state.get("past_queries", [])
    history_str = " -> ".join(history[-HISTORY_WINDOW:]) if history else "無"

    async for event in _agent_turn_events(user_input, username, password, pending_action, history_str):
        if event["type"] == "final":
            return {
                "agent_results": event["agent_results"],
                "sources": event["sources"],
                "pending_action": event["pending_action"],
                "called_tools": event["called_tools"],
                # 使用者這句話已經由 run_ncuxplore_agent 的 initial_state 併進去了，這裡只補系統的話
                "past_queries": _system_history_entry(event["agent_results"], event["called_tools"]),
            }

    # _agent_turn_events 保證一定會 yield 一個 "final" 事件才結束；
    # 理論上不會走到這裡，留著純粹是型別/防呆考量。
    return {"agent_results": ["抱歉，我沒有得到明確的回覆，請換個方式再問一次。"], "sources": [], "pending_action": {}, "called_tools": []}


workflow = StateGraph(AgentState)
workflow.add_node("agent_node", agent_node)
workflow.set_entry_point("agent_node")
workflow.add_edge("agent_node", END)

app = workflow.compile(checkpointer=memory)


async def run_ncuxplore_agent(user_message: str, username: str = "", password: str = "", thread_id: str = "default_session"):
    initial_state = {
        "user_input": user_message,
        "username": username,
        "password": password,
        "agent_results": [],
        "past_queries": [f"[使用者]: {user_message}"],
        "sources": [],
        "called_tools": [],
    }
    config = {"configurable": {"thread_id": thread_id}}
    final_state = await app.ainvoke(initial_state, config=config)
    return final_state


async def run_ncuxplore_agent_stream(user_message: str, username: str = "", password: str = "", thread_id: str = "default_session"):
    """`run_ncuxplore_agent()` 的串流版本，給 SSE 端點用。

    不透過 `app.ainvoke()`（那個是「整段跑完才回傳」，沒辦法邊跑邊把中間
    事件吐出去）；改成自己讀/寫同一個 checkpointer 的狀態
    （`app.aget_state`/`app.aupdate_state`），拿到跟非串流版本一致的
    `pending_action`/對話歷史，實際的判斷/工具呼叫邏輯則是跟 `agent_node`
    共用同一個 `_agent_turn_events()`，不會有兩份容易長歪的複本。

    收尾時用 `app.aupdate_state()` 把這輪結果寫回同一個 checkpointer——
    只要 thread_id 一樣，這輪不管是走串流還是非串流呼叫的，下一輪都能
    接續看到正確的對話歷史/pending_action。

    依序 yield 跟 `_agent_turn_events()` 一樣的事件，額外保證一定會有一個
    `{"type": "done"}` 代表回答結束。`done` 之後可能還會有一個
    `{"type": "suggestions", "questions": [...], "kind": ...}`——kind 是 "answers"
    時代表這輪在等使用者回答、questions 是回答選項，"follow_ups" 是「你可能還想問」。
    刻意放在 `done` 後面，前端收到 `done` 就能先解鎖輸入框，不用等選項產生完。
    """
    config = {"configurable": {"thread_id": thread_id}}
    final_event = None

    try:
        snapshot = await app.aget_state(config)
        prior = snapshot.values if snapshot else {}
    except Exception as e:
        print(f"[Agent-Stream] 讀取既有對話狀態失敗（視為全新對話）：{e}")
        prior = {}

    pending_action = prior.get("pending_action") or {}
    # ⚠️ 這裡刻意把「這一輪自己的訊息」也併進歷史字串（不是只給上一輪
    # 為止的舊歷史）：因為非串流那條路（agent_node 由 app.ainvoke() 呼叫）
    # 剛好會有這個行為——LangGraph 的 checkpointer 在節點真正執行「之前」
    # 就先用 reducer 把 run_ncuxplore_agent() 傳進去的 initial_state 併回
    # 既有狀態，所以 agent_node 讀到的 past_queries 其實已經包含這一輪自己
    # 的訊息。這行為本身沒被特別設計過，但已經是現行、使用者一直在用、
    # 也驗證過好用的行為——拿掉「客家系呢」這種很短的追問句就會查不清楚
    # 上下文、變成反問使用者（已經用真實案例反覆測試驗證過這個落差）。
    # 這裡讓串流路徑刻意複製同樣的歷史語意，兩條路徑对同一句話的判斷才會一致。
    history = prior.get("past_queries", []) + [f"[使用者]: {user_message}"]
    history_str = " -> ".join(history[-HISTORY_WINDOW:]) if history else "無"

    try:
        async for event in _agent_turn_events(user_message, username, password, pending_action, history_str):
            if event["type"] == "final":
                final_event = event
                # as_node="agent_node"：LangGraph 的 aupdate_state 需要知道
                # 這次更新要套用哪個節點的 channel 規則，不然即使圖上只有
                # 一個節點也會直接丟 "Ambiguous update, specify as_node"，
                # 整個更新完全沒寫入、下一輪對話歷史會是空的（已實測踩過）。
                await app.aupdate_state(
                    config,
                    {
                        "user_input": user_message,
                        "username": username,
                        "password": password,
                        "agent_results": event["agent_results"],
                        "past_queries": [f"[使用者]: {user_message}"]
                        + _system_history_entry(event["agent_results"], event["called_tools"]),
                        "sources": event["sources"],
                        "pending_action": event["pending_action"],
                        "called_tools": event["called_tools"],
                    },
                    as_node="agent_node",
                )
                if event["sources"]:
                    yield {"type": "sources", "sources": event["sources"]}
            else:
                yield event
    except Exception as e:
        print(f"[Agent-Stream] 執行時發生未預期錯誤：{e}")
        yield {"type": "error", "message": str(e)}
        final_event = None

    yield {"type": "done"}

    # 等使用者回覆「確定」送出報名/取消時不給追問，避免把確認流程岔開
    if final_event and final_event["agent_results"] and not final_event["pending_action"]:
        kind, questions = await _turn_suggestions(final_event, user_message, logged_in=bool(username))
        if questions:
            yield {"type": "suggestions", "questions": questions, "kind": kind}


async def _turn_suggestions(final_event: dict, user_message: str, logged_in: bool) -> tuple[str, list[str]]:
    """回答下面的選項（suggestions.generate_suggestions）。法規問答用到回答快取時，沿用跟著那個回答存的選項，
    不用再呼叫模型。剛整理好、存進快取的回答，產生選項之後也存回去，下一個用到快取的人就有。
    快取讀寫失敗只是照平常產生選項。"""
    cached = final_event.get("answer_cache")
    if cached and cached["hit"]:
        try:
            stored = await asyncio.to_thread(answer_cache.cached_suggestions, cached["key"], logged_in)
        except Exception as e:
            print(f"[Agent-Stream] 讀不到快取的建議問題，重新產生：{e}")
            stored = None
        if stored:
            return stored
    kind, questions = await generate_suggestions(
        user_message,
        final_event["agent_results"][-1],
        final_event["called_tools"],
        logged_in=logged_in,
    )
    if cached:
        try:
            await asyncio.to_thread(answer_cache.remember_suggestions, cached["key"], logged_in, kind, questions)
        except Exception as e:
            print(f"[Agent-Stream] 建議問題存不進快取：{e}")
    return kind, questions
