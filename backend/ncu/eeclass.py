"""新 ee-class 系統（ncueeclass.ncu.edu.tw）：課程、作業、公告、教材（2026-12-19 加的）。只讀不寫。

登入：ee-class 的登入頁只收帳號密碼，但 Portal 首頁有一條「新 ee-class 系統」的單一登入連結
（`/system/ncueeclass?token=...`），Portal 已經登入就能直接進去，所以不用密碼，也不用另外開 Chrome。
進去之後的 cookies 留在 session 的 BrowserContext 裡，之後的頁面直接用 `context.request` 抓 HTML，
不用開分頁、不用等渲染（一頁約 0.3 秒）。

頁面都是規則的 HTML 表格，用 BeautifulSoup 解析，不呼叫模型。頁面改版讀不出來時丟 RuntimeError，
不當成「沒有資料」。解析函式都是純函式，測試用自己寫的假頁面（tests/test_eeclass.py）。
"""

import asyncio
import re
from pathlib import Path
from datetime import datetime
from typing import Any, Optional
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from backend.analysis.eeclass_records import DRAFT_MESSAGE
from backend.logging_config import make_print_logger

print = make_print_logger(__name__)

BASE = "https://ncueeclass.ncu.edu.tw"
PORTAL_HOME = "https://portal.ncu.edu.tw/"

# 事件網址的種類 -> 中文名稱，沒列到的照「事件」
EVENT_KINDS = {"homework": "作業", "exam": "考試", "questionnaire": "問卷", "discuss": "討論", "assessment": "問卷"}


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "lxml")


def _text(node) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ", strip=True)) if node else ""


def _course_id(href: str) -> str:
    match = re.search(r"/course/(?:\w+/)?(\d+)", href or "") or re.search(r"courseId=(\d+)", href or "")
    return match.group(1) if match else ""


def _hint_after(link) -> str:
    """課名連結後面、下一門課之前的小字（老師、班級、代碼）。"""
    for node in link.next_elements:
        if getattr(node, "name", None) == "a" and re.fullmatch(r"/course/\d+", node.get("href", "")) and _text(node):
            break
        if getattr(node, "name", None) and "fs-hint" in (node.get("class") or []):
            return _text(node)
    return ""


def parse_courses(html: str) -> list[dict[str, str]]:
    """儀表板上這學期的課：[{id, name, code}]。連結 /course/數字 有文字的那個是課名，
    旁邊的小字有「代碼: CE3007A」（課號加班別），找得到才有 code。"""
    courses: dict[str, dict[str, str]] = {}
    for link in _soup(html).select("a[href]"):
        match = re.fullmatch(r"/course/(\d+)", link["href"])
        name = _text(link)
        if match and name and match.group(1) not in courses:
            course = {"id": match.group(1), "name": name}
            code = re.search(r"代碼[:：]\s*(\S+)", _hint_after(link))
            if code:
                course["code"] = code.group(1)
            courses[match.group(1)] = course
    return list(courses.values())


def parse_events(html: str) -> list[dict[str, Any]]:
    """「最近事件」（/dashboard/latestEvent）：全部課程接下來要截止的作業、考試、問卷。

    注意：已經繳交的作業也會列在這裡，要知道交了沒要看各課的作業清單（parse_homework_list）。"""
    table = _soup(html).select_one("#recentEventTable")
    if table is None:
        raise RuntimeError("ee-class 最近事件頁讀不到表格，網站可能改版了")
    events = []
    for row in table.select("tbody tr"):
        cells = row.select("td")
        link = cells[0].select_one("a[href]") if cells else None
        if link is None or len(cells) < 3:
            continue
        href = link["href"]
        kind_key = (re.search(r"^/(?:course/)?(\w+)", href) or [None, ""])[1]
        due_node = cells[2].select_one("[title]")
        due = _parse_datetime(due_node["title"]) if due_node else None
        course_link = cells[1].select_one("a[href]")
        events.append({
            "title": _text(link), "kind": EVENT_KINDS.get(kind_key, "事件"), "url": urljoin(BASE, href),
            "course": _text(course_link) or _text(cells[1]),
            "course_id": _course_id(course_link["href"]) if course_link else _course_id(href),
            "due": due,
        })
    return events


def _parse_datetime(text: str) -> Optional[datetime]:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
    return None


def _with_year(text: str, now: datetime) -> Optional[datetime]:
    """作業清單只寫「12-20 23:59」沒有年份：取離今天最近的那一年（跨年的學期才不會錯）。"""
    match = re.fullmatch(r"\s*(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?\s*", text or "")
    if not match:
        return None
    month, day = int(match.group(1)), int(match.group(2))
    hour, minute = int(match.group(3) or 0), int(match.group(4) or 0)
    best = None
    for year in (now.year - 1, now.year, now.year + 1):
        try:
            candidate = datetime(year, month, day, hour, minute)
        except ValueError:
            continue
        if best is None or abs(candidate - now) < abs(best - now):
            best = candidate
    return best


def parse_homework_list(html: str, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """一門課的作業清單（/course/homeworkList/課程編號）：名稱、開放跟截止時間、交了沒、分數。"""
    now = now or datetime.now()
    table = _soup(html).select_one("#homeworkListTable")
    if table is None:
        raise RuntimeError("ee-class 作業清單讀不到表格，網站可能改版了")
    headers = [_text(th) for th in table.select("thead th")]

    def column(name: str) -> int:
        return next((i for i, h in enumerate(headers) if h == name), -1)

    open_i, due_i, sub_i, score_i = column("開放繳交"), column("期限"), column("繳交"), column("分數")
    homework = []
    for row in table.select("tbody tr"):
        cells = row.select("td")
        link = row.select_one('a[href*="/course/homework/"]')
        if link is None or len(cells) <= max(open_i, due_i, sub_i, score_i):
            continue
        score = _text(cells[score_i]) if score_i >= 0 else ""
        homework.append({
            "title": link.get("title") or _text(link), "url": urljoin(BASE, link["href"]),
            "opens": _with_year(_text(cells[open_i]), now) if open_i >= 0 else None,
            "due": _with_year(_text(cells[due_i]), now) if due_i >= 0 else None,
            "submitted": bool(cells[sub_i].select_one(".fa-check")) if sub_i >= 0 else False,
            "score": "" if score in ("", "-") else score,
        })
    return homework


def parse_bulletins(html: str) -> list[dict[str, Any]]:
    """公告列表。全部課程的（/dashboard/latestBulletin）有「課程」欄，單一課程的（/course/bulletin/編號）沒有。"""
    table = _soup(html).select_one("#bulletinMgrTable")
    if table is None:
        raise RuntimeError("ee-class 公告頁讀不到表格，網站可能改版了")
    headers = [_text(th) for th in table.select("thead th")]
    course_i = headers.index("課程") if "課程" in headers else -1
    date_i = headers.index("公告日期") if "公告日期" in headers else -1
    bulletins = []
    for row in table.select("tbody tr"):
        cells = row.select("td")
        link = row.select_one("a.fs-bulletin-item")
        if link is None or date_i < 0 or len(cells) <= date_i:
            continue
        hint = _text(row.select_one(".fs-hint"))
        author = re.search(r"by\s+(.+)$", hint)
        course_link = cells[course_i].select_one("a[href]") if course_i >= 0 else None
        bulletins.append({
            "title": link.get("data-modal-title") or _text(link), "date": _text(cells[date_i]),
            "author": author.group(1).strip() if author else "",
            "course": _text(course_link) if course_link else "",
            "course_id": _course_id(course_link["href"]) if course_link else "",
            "content_url": urljoin(BASE, link.get("data-url", "").replace("&amp;", "&")),
        })
    return bulletins


def parse_bulletin_content(html: str) -> str:
    """公告內文（彈出視窗載入的片段）轉成純文字。"""
    soup = _soup(html)
    body = soup.select_one(".bulletin-content") or soup
    for node in body(["script", "style"]):
        node.decompose()
    for br in body.select("br"):
        br.replace_with("\n")
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in body.get_text("\n").splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line)).strip()


def parse_materials(html: str) -> list[dict[str, Any]]:
    """教材列表。單一課程的（/course/material/編號）跟全部課程最近更新的（/dashboard/latestMaterial）都能讀。"""
    table = _soup(html).select_one("#materialListTable, #recentEventTable")
    if table is None:
        raise RuntimeError("ee-class 教材頁讀不到表格，網站可能改版了")
    headers = [_text(th) for th in table.select("thead th")]
    course_i = next((i for i, h in enumerate(headers) if h == "課程"), -1)
    updated_i = next((i for i, h in enumerate(headers) if h == "更新時間"), -1)
    materials = []
    for row in table.select("tbody tr"):
        cells = row.select("td")
        link = row.select_one('a[href*="/media/"], a[href*="/course/material"]')
        if link is None:
            continue
        course_link = cells[course_i].select_one("a[href]") if 0 <= course_i < len(cells) else None
        materials.append({
            "title": _text(link), "url": urljoin(BASE, link["href"]),
            "updated": _text(cells[updated_i]) if 0 <= updated_i < len(cells) else "",
            "course": _text(course_link) if course_link else "",
            "course_id": _course_id(course_link["href"]) if course_link else "",
        })
    return materials


def parse_history_courses(html: str) -> list[dict[str, str]]:
    """歷年課程（/dashboard/historyCourse）：學期、課程代碼、課名、老師。"""
    table = _soup(html).select_one("#myCourseHistoryTable")
    if table is None:
        raise RuntimeError("ee-class 歷年課程頁讀不到表格，網站可能改版了")
    headers = [_text(th) for th in table.select("thead th")]

    def column(name: str) -> int:
        return next((i for i, h in enumerate(headers) if h == name), -1)

    sem_i, code_i, name_i, teacher_i = column("學期"), column("課程代碼"), column("課程名稱"), column("教師")
    courses = []
    for row in table.select("tbody tr"):
        cells = row.select("td")
        link = row.select_one('a[href^="/course/"]')
        if link is None or len(cells) <= max(sem_i, name_i):
            continue
        courses.append({
            "id": _course_id(link["href"]), "name": _text(link) or _text(cells[name_i]),
            "semester": _text(cells[sem_i]), "code": _text(cells[code_i]) if code_i >= 0 else "",
            "teacher": _text(cells[teacher_i]) if teacher_i >= 0 else "",
        })
    return courses


def parse_files(html: str) -> list[dict[str, str]]:
    """頁面上的附件連結（/filedownload/編號）：[{name, size, url}]。"""
    files, seen = [], set()
    for link in _soup(html).select('a[href^="/filedownload/"]'):
        if link["href"] in seen:
            continue
        seen.add(link["href"])
        size = link.select_one(".fs-hint")
        size_text = _text(size).strip("()")
        if size:
            size.extract()
        files.append({"name": _text(link), "size": size_text, "url": urljoin(BASE, link["href"])})
    return files


def parse_assignment_detail(html: str) -> dict[str, Any]:
    """作業頁（要用真的分頁渲染過才有內容）：類型、開放跟截止、遲交、比重、說明、附件，還有能不能繳交。"""
    soup = _soup(html)
    box = soup.select_one(".fs-description")
    if box is None:
        raise RuntimeError("ee-class 作業頁讀不到內容，網站可能改版了")
    info = {_text(dt): dd for dt, dd in zip(box.select("dt"), box.select("dd"))}
    title_node = soup.select_one(".fs-page-header-mobile .title")
    button = next((a for a in soup.select("a.btn") if _text(a) == "交作業"), None)
    my_report = next((a for a in soup.select("a.btn") if "檢視" in _text(a) and "我的作業" in _text(a)), None)
    page_text = _text(soup)
    description = info.get("說明")
    return {
        "title": _text(title_node), "kind": _text(info.get("類型")), "group_batch": _text(info.get("分組梯次")),
        "opens": _text(info.get("開放繳交")), "due_day": _text(info.get("繳交期限")),
        "late_allowed": _text(info.get("允許遲交")) == "是", "weight": _text(info.get("成績比重")),
        "grading": _text(info.get("評分方式")), "description": _text(description) if description else "",
        "files": parse_files(str(info["附件"])) if "附件" in info else [],
        "can_submit": bool(button) and "disabled" not in (button.get("class") or []),
        "leader_only": "只有組長能夠繳交" in page_text,
        # 作業收回或存了草稿之後，頁面寫「(作業編輯中，尚未繳交)」，按鈕變成「檢視 / 修改我的作業」，
        # 但其實還沒交，不能當成已經繳交過
        "draft": "作業編輯中" in page_text,
        "my_report_url": urljoin(BASE, my_report["href"]) if my_report else "",
    }


# ---------- 讀頁面（要登入的 session） ----------

async def _get_html(session, path: str) -> tuple[str, str]:
    response = await session.context.request.get(urljoin(BASE, path), timeout=30_000)
    return response.url, await response.text()


def _is_login_page(url: str) -> bool:
    return "/index/login" in url


async def _sso_login(session) -> None:
    """從 Portal 首頁的「新 ee-class 系統」連結單一登入。

    Portal 首頁要用真的分頁開（用 context.request 直接抓會拿到沒登入的版本），連結帶的 token 每次不同。"""
    page = await session.context.new_page()
    try:
        await page.goto(PORTAL_HOME, wait_until="networkidle", timeout=45_000)
        sso_url = await page.evaluate(
            "() => { const a = document.querySelector('a[href*=\"/system/ncueeclass\"]'); return a ? a.href : ''; }"
        )
        if not sso_url:
            raise RuntimeError("Portal 登入狀態失效或找不到 ee-class 的連結，請重新登入 NCUXplore 後再試")
        # 單一登入要經過幾次導向，交給真的分頁走完，cookies 就會留在 context 裡
        await page.goto(sso_url, wait_until="networkidle", timeout=45_000)
        if _is_login_page(page.url) or "eeclass" not in page.url:
            raise RuntimeError("ee-class 單一登入失敗，請重新登入 NCUXplore 後再試")
    finally:
        await page.close()


def parse_report_files(html: str) -> list[str]:
    """「我的作業」頁（/homework/report/編號）上已經放進去的附件檔名。草稿裡有哪些檔案，要先讓使用者知道。"""
    names: list[str] = []
    for link in _soup(html).select('a[href*="/filedownload/"]'):
        name = re.sub(r"\s*\([^)]*\)\s*$", "", _text(link)).strip()
        if name and name not in names:
            names.append(name)
    return names


async def fetch_page(session, path: str) -> str:
    """抓 ee-class 的一頁 HTML。被導到 ee-class 登入頁就先用 Portal 單一登入一次再抓。"""
    if session.context is None:
        raise RuntimeError("BrowserContext 尚未建立，請先登入。")
    url, html = await _get_html(session, path)
    if _is_login_page(url):
        await _sso_login(session)
        url, html = await _get_html(session, path)
        if _is_login_page(url):
            raise RuntimeError("ee-class 登入失敗，請重新登入 NCUXplore 後再試")
    return html


async def fetch_courses(session) -> list[dict[str, str]]:
    courses = parse_courses(await fetch_page(session, "/dashboard"))
    if not courses:
        raise RuntimeError("ee-class 儀表板讀不到任何課程")
    return courses


async def fetch_events(session) -> list[dict[str, Any]]:
    return parse_events(await fetch_page(session, "/dashboard/latestEvent"))


async def fetch_homework(session, courses: list[dict[str, str]], now: Optional[datetime] = None) -> tuple[list[dict[str, Any]], list[str]]:
    """每門課的作業（同時抓），每筆多一個 course、course_id。回傳（作業, 讀失敗的課名）：某一門失敗不影響其他門。"""
    now = now or datetime.now()
    failed: list[str] = []

    async def one(course: dict[str, str]) -> list[dict[str, Any]]:
        try:
            rows = parse_homework_list(await fetch_page(session, f"/course/homeworkList/{course['id']}"), now)
        except Exception as e:
            print(f"[ee-class] 讀「{course['name']}」的作業失敗：{e}")
            failed.append(course["name"])
            return []
        return [{**row, "course": course["name"], "course_id": course["id"]} for row in rows]

    # 先抓第一門，確認登入好了再一起抓，不然九門同時各自跑一次單一登入
    first = await one(courses[0]) if courses else []
    rest = await asyncio.gather(*(one(course) for course in courses[1:]))
    homework = first + [row for rows in rest for row in rows]
    if courses and len(failed) == len(courses):
        raise RuntimeError("每一門課的作業清單都讀不到，ee-class 可能改版或暫時連不上")
    return homework, failed


async def fetch_bulletins(session, course_id: str = "") -> list[dict[str, Any]]:
    path = f"/course/bulletin/{course_id}" if course_id else "/dashboard/latestBulletin"
    return parse_bulletins(await fetch_page(session, path))


async def fetch_bulletin_content(session, bulletin: dict[str, Any]) -> str:
    url = bulletin.get("content_url") or ""
    if not url:
        return ""
    return parse_bulletin_content(await fetch_page(session, url.replace(BASE, "")))


async def fetch_materials(session, course_id: str = "") -> list[dict[str, Any]]:
    path = f"/course/material/{course_id}" if course_id else "/dashboard/latestMaterial"
    return parse_materials(await fetch_page(session, path))


async def fetch_history_courses(session) -> list[dict[str, str]]:
    return parse_history_courses(await fetch_page(session, "/dashboard/historyCourse"))


async def fetch_assignment_detail(session, homework_id: str) -> dict[str, Any]:
    """作業頁的內容是網頁載入後才出現的，直接抓 HTML 只會拿到「loading」，所以用真的分頁開。"""
    await fetch_page(session, "/dashboard")  # 確定 ee-class 已經登入（必要時做單一登入）
    page = await session.context.new_page()
    try:
        await page.goto(f"{BASE}/course/homework/{homework_id}", wait_until="networkidle", timeout=45_000)
        if _is_login_page(page.url):
            raise RuntimeError("ee-class 登入狀態失效，請重新登入 NCUXplore 後再試")
        detail = parse_assignment_detail(await page.content())
    finally:
        await page.close()
    detail["id"] = str(homework_id)
    detail["url"] = f"{BASE}/course/homework/{homework_id}"
    return detail


async def fetch_material_files(session, material_url: str) -> dict[str, Any]:
    """一份教材的頁面：可以下載的附件，或是外部連結（影片、HackMD、Google 文件）。"""
    html = await fetch_page(session, material_url.replace(BASE, ""))
    soup = _soup(html)
    box = soup.select_one("#xbox-inline") or soup
    links = [{"label": _text(a), "url": a["href"]} for a in box.select('a[href^="http"]')
             if "ncueeclass.ncu.edu.tw" not in a["href"] and _text(a)]
    return {"files": parse_files(html), "links": links[:3]}


MAX_DOWNLOAD_BYTES = 150 * 1024 * 1024


def download_path(url: str) -> str:
    """只允許下載 ee-class 自己的附件（/filedownload/編號）。其他網址一律拒絕，避免變成讓人用我們的登入狀態亂抓網頁。"""
    parsed = urlparse(url if "://" in url else urljoin(BASE, url))
    if parsed.scheme != "https" or parsed.hostname != "ncueeclass.ncu.edu.tw":
        raise ValueError("只能下載 ee-class 的附件")
    if not re.fullmatch(r"/filedownload/\d+", parsed.path):
        raise ValueError("只能下載 ee-class 的附件")
    return parsed.path


def _filename(disposition: str, fallback: str) -> str:
    match = re.search(r"filename\*=UTF-8\'\'([^;]+)", disposition or "", re.IGNORECASE)
    if match:
        return unquote(match.group(1)).strip()
    match = re.search(r'filename="?([^";]+)"?', disposition or "", re.IGNORECASE)
    return (match.group(1).strip() if match else "") or fallback


async def download_file(session, url: str) -> tuple[str, str, bytes]:
    """下載一個附件，回傳（檔名, 內容類型, 位元組）。"""
    path = download_path(url)
    await fetch_page(session, "/dashboard")  # 確定已經登入
    response = await session.context.request.get(BASE + path, timeout=120_000)
    if response.status != 200 or _is_login_page(response.url):
        raise RuntimeError("下載失敗，可能是登入狀態失效或這個檔案已經不存在")
    body = await response.body()
    if len(body) > MAX_DOWNLOAD_BYTES:
        raise RuntimeError("檔案超過 150 MB，請直接到 ee-class 下載")
    name = _filename(response.headers.get("content-disposition", ""), path.rsplit("/", 1)[-1])
    return name, response.headers.get("content-type", "application/octet-stream"), body


class SubmissionError(RuntimeError):
    """繳交失敗，訊息可以直接給使用者看。失敗時學校系統上沒有任何繳交紀錄（除非訊息說明不同）。"""


async def _wait_for_frame(page, needle: str, seconds: int = 20):
    for _ in range(seconds * 4):
        for frame in page.frames:
            if needle in frame.url:
                return frame
        await page.wait_for_timeout(250)
    return None


async def submit_homework(session, homework_id: str, file_paths, *, dry_run: bool = False) -> str:
    """把檔案（一個或多個）交到一份個人作業。用真的分頁操作 ee-class 的「交作業」表單（跟使用者自己按一樣）。

    作業收回或存過草稿時（頁面寫「作業編輯中，尚未繳交」），改開草稿的編輯表單，檔案加進草稿裡一起繳交。

    dry_run=True 會做到「檔案已經上傳到表單」為止，不按「繳交」就取消。
    交出去之後重新讀作業頁，確認按鈕變成「檢視 / 修改我的作業」才算成功。
    """
    if not str(homework_id).isdigit():
        raise SubmissionError("作業編號不正確")
    paths = [file_paths] if isinstance(file_paths, (str, Path)) else list(file_paths)
    if not paths:
        raise SubmissionError("沒有要繳交的檔案")
    await fetch_page(session, "/dashboard")
    page = await session.context.new_page()
    try:
        url = f"{BASE}/course/homework/{homework_id}"
        await page.goto(url, wait_until="networkidle", timeout=45_000)
        detail = parse_assignment_detail(await page.content())
        if detail["leader_only"]:
            raise SubmissionError("這是小組作業，只有組長能繳交，請組長到 ee-class 交。")
        draft = bool(detail.get("draft")) and bool(detail["my_report_url"])
        if not detail["can_submit"] and not draft:
            if detail.get("draft"):
                reason = DRAFT_MESSAGE
            elif detail["my_report_url"]:
                reason = "你已經繳交過了，要修改請到 ee-class 的「檢視 / 修改我的作業」。"
            else:
                reason = "這份作業現在不能繳交（還沒開放或已經截止）。"
            raise SubmissionError(reason)

        if draft:
            # 草稿：到「我的作業」頁按「編輯」，開出來的表單跟新的繳交表單一樣，只是多了已經放進去的附件
            await page.goto(detail["my_report_url"], wait_until="networkidle", timeout=45_000)
            await page.evaluate("() => [...document.querySelectorAll('a')].find(a => a.innerText.trim() === '編輯').click()")
        else:
            await page.evaluate("() => [...document.querySelectorAll('a')].find(a => a.innerText.trim() === '交作業').click()")
        frame = await _wait_for_frame(page, "editReport")
        if frame is None:
            raise SubmissionError("打不開繳交表單，沒有送出任何東西，請稍後再試或直接到 ee-class 繳交。")
        await frame.wait_for_selector("#collapse button", timeout=20_000)
        await frame.evaluate("() => [...document.querySelectorAll('#collapse button')].find(b => b.innerText.includes('上傳檔案')).click()")
        await frame.wait_for_selector("input[type=file]", state="attached", timeout=20_000)
        await frame.set_input_files("input[type=file]", [str(p) for p in paths])

        wanted = [Path(p).name for p in paths]
        uploaded = False
        for _ in range(240):  # 最多等 2 分鐘上傳
            names = await frame.evaluate("() => [...document.querySelectorAll('#media-edit-form_collapse_filelist li')].map(li => li.innerText)")
            if all(any(name in n for n in names) for name in wanted):
                uploaded = True
                break
            await page.wait_for_timeout(500)
        if not uploaded:
            raise SubmissionError("檔案沒有上傳到 ee-class 的表單，沒有送出任何東西，請直接到 ee-class 繳交。")
        if dry_run:
            return "檔案可以放進繳交表單（沒有按繳交）"

        await frame.evaluate("() => document.querySelector('button[data-role=form-submit]').click()")
        await page.wait_for_timeout(1500)
        await page.wait_for_load_state("networkidle", timeout=45_000)
        await page.goto(url, wait_until="networkidle", timeout=45_000)
        after = parse_assignment_detail(await page.content())
        if after["can_submit"] or after.get("draft") or not after["my_report_url"]:
            raise SubmissionError("按了繳交但 ee-class 上還沒有繳交紀錄，請到 ee-class 確認是否交出去了。")
        return "已繳交"
    finally:
        await page.close()
