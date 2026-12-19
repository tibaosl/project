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
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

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


def parse_courses(html: str) -> list[dict[str, str]]:
    """儀表板上這學期的課：[{id, name}]。連結 /course/數字 有文字的那個是課名。"""
    courses: dict[str, str] = {}
    for link in _soup(html).select("a[href]"):
        match = re.fullmatch(r"/course/(\d+)", link["href"])
        name = _text(link)
        if match and name and match.group(1) not in courses:
            courses[match.group(1)] = name
    return [{"id": cid, "name": name} for cid, name in courses.items()]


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
