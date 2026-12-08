"""宿舍修繕系統（repair.ncu.edu.tw/RepairSystem，住宿服務組）的報修清單。

2026-12-08 看過網站：
- 「目前報修」（/report）不用登入，列出全部宿舍還沒結案的報修（約 1,700 筆，頁面 5 MB，抓一次約 2.5 秒）。
  每一筆有年度、報修序號、宿舍別、樓層、房號或位置、報修項目、細項、說明、報修日期，最後一格是內嵌的
  處理紀錄小表格（處理人、備註、處理日期，一筆報修可以有好幾列，處理人只留遮蔽過的代號）。
- 「我的報修」（/myreport）要登入（OAuth 導到 Portal），欄位跟「目前報修」一樣。
- 這個系統的報修沒有「結案」欄位：備註是承辦人自己打的字（「等待宿舍管理員審核」「廠商簽收報修」
  「派工廠商：順業營造」「Ok」…），所以只照最後一筆處理紀錄的字回報，不自己下「修好了」的結論。

這裡只讀不寫：報修的送出會改到學校系統，而且送錯一筆要人去處理，所以只回報怎麼報修、報修前先看哪些規則。
新的東西放在自己的檔案，不改 action_tools.py（選課組員也會改那個檔案）。
"""

import asyncio
import re
import time
from typing import Any, Optional

from bs4 import BeautifulSoup

from backend.logging_config import make_print_logger
from backend.ncu.secure_requests import get_with_fallback

print = make_print_logger(__name__)

REPAIR_BASE = "https://repair.ncu.edu.tw/RepairSystem"
PUBLIC_LIST_URL = f"{REPAIR_BASE}/report"
MY_REPORT_URL = f"{REPAIR_BASE}/myreport"
# 「我的報修」分三頁：尚未審核（/myreport）、處理中、已完成。2026-12-08 用真實帳號看過：沒有報修的頁面
# 只有「無尚未審核報修」一行字、沒有表格，有紀錄的頁面表格跟公開清單同樣是內嵌處理紀錄的做法，只是多了
# 床位、是否同意直接入寢修繕、選取時間三欄
MY_REPORT_PAGES = (
    (MY_REPORT_URL, "尚未審核"),
    (f"{REPAIR_BASE}/myreport/processing", "處理中"),
    (f"{REPAIR_BASE}/myreport/finish", "已完成"),
)
SUBMIT_URL = f"{REPAIR_BASE}/"

# 公開清單 5 MB，同一輪對話常常連問好幾題，快取幾分鐘就好（報修狀態一天內也不會變很多次）
PUBLIC_CACHE_SECONDS = 300
_public_cache: dict[str, Any] = {"at": 0.0, "repairs": None}


def _text(cell) -> str:
    return re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()


# 每一欄看表頭的字對到哪個欄位。公開清單跟「我的報修」的欄位不完全一樣（我的報修多了床位、
# 是否同意直接入寢修繕、選取時間），欄位順序也可能不同，所以不用位置
_HEADER_FIELDS = (
    ("serial", "報修序號"), ("year", "年度"), ("dorm", "宿舍"), ("floor", "樓層"), ("place", "房號"),
    ("place", "位置"), ("bed", "床位"), ("category", "報修項目"), ("item", "報修細項"), ("item", "細項"),
    ("description", "說明"), ("date", "報修日期"), ("handler", "處理人"), ("note", "備註"),
    ("situation", "處理情形"), ("step_date", "處理日期"),
)


def _repair_tables(soup):
    """頁面上報修清單的表格：[(表格, 欄位名稱, 欄位對應)]，不含處理情形內嵌的小表格。"""
    found = []
    for table in soup.find_all("table"):
        header = next((r for r in table.find_all("tr") if r.find("th", string=re.compile("報修序號"))), None)
        if header is None:
            continue
        names = [_text(c) for c in header.find_all("th")]
        columns: dict[str, int] = {}
        for index, name in enumerate(names):
            for field, needle in _HEADER_FIELDS:
                if needle in name and field not in columns:
                    columns[field] = index
                    break
        found.append((table, header, names, columns))
    return found


def has_repair_table(html: str) -> bool:
    """頁面上真的有報修的表格（script 或註解裡寫著 <table> 的不算）。"""
    return bool(_repair_tables(BeautifulSoup(html, "lxml")))


def parse_repairs(html: str) -> list[dict[str, Any]]:
    """「目前報修」「我的報修」頁的報修清單，照表頭的字找欄位。表格結構對不上就回傳空清單。

    每一筆：year、serial、dorm、floor、place、bed、category、item、description、date，
    steps 是處理紀錄（handler、note、date），照頁面上的順序。處理情形格子裡通常是內嵌的小表格
    （一列一筆處理紀錄），也可能只是一個文字格子。
    """
    soup = BeautifulSoup(html, "lxml")
    repairs = []
    for table, header, names, columns in _repair_tables(soup):
        body = table.find("tbody")
        rows = (body or table).find_all("tr", recursive=False) if body else [
            r for r in table.find_all("tr") if r.find_parent("table") is table]
        for row in rows:
            if row is header or row.find("th"):
                continue
            cells = row.find_all("td", recursive=False)
            # 資料列的格子數跟表頭一樣多（處理情形那一欄的表頭有三個子欄，但資料列只是一格）
            if len(cells) != len(names):
                continue
            pick = lambda field: _text(cells[columns[field]]) if field in columns else ""  # noqa: E731
            steps = []
            if "situation" in columns:
                situation = cells[columns["situation"]]
                nested = situation.find("table")
                if nested is not None:
                    for step_row in nested.find_all("tr"):
                        step_cells = [_text(c) for c in step_row.find_all("td")]
                        if len(step_cells) >= 3:
                            steps.append({"handler": step_cells[0], "note": step_cells[1], "date": step_cells[2]})
                elif _text(situation):
                    steps.append({"handler": pick("handler"), "note": _text(situation), "date": pick("step_date")})
            elif pick("note"):
                steps.append({"handler": pick("handler"), "note": pick("note"), "date": pick("step_date")})
            repairs.append({
                "year": pick("year"), "serial": pick("serial"), "dorm": pick("dorm"), "floor": pick("floor"),
                "place": pick("place"), "bed": pick("bed"), "category": pick("category"), "item": pick("item"),
                "description": pick("description"), "date": pick("date"), "steps": steps,
            })
    return repairs


def _fetch_public_html() -> str:
    response = get_with_fallback(PUBLIC_LIST_URL, timeout=30)
    response.raise_for_status()
    response.encoding = "utf-8"
    return response.text


async def fetch_public_repairs() -> list[dict[str, Any]]:
    """不用登入的「目前報修」清單（有快取）。抓不到時丟例外，由呼叫端說明。"""
    now = time.time()
    cached = _public_cache["repairs"]
    if cached is not None and now - _public_cache["at"] < PUBLIC_CACHE_SECONDS:
        return cached
    html = await asyncio.to_thread(_fetch_public_html)
    repairs = parse_repairs(html)
    if not repairs:
        raise RuntimeError("修繕系統的報修清單讀不到（網頁格式可能改了）")
    _public_cache.update(at=now, repairs=repairs)
    return repairs


ANNOUNCEMENT_CACHE_SECONDS = 3600
_announcement_cache: dict[str, Any] = {"at": 0.0, "html": None}


def _fetch_announcement_html() -> str:
    response = get_with_fallback(SUBMIT_URL, timeout=20)
    response.raise_for_status()
    response.encoding = "utf-8"
    return response.text


async def fetch_announcement_html() -> str:
    """修繕系統首頁（公告跟各區傳達室聯絡方式，不用登入，有快取）。抓不到就回空字串，不影響查報修。"""
    now = time.time()
    if _announcement_cache["html"] is not None and now - _announcement_cache["at"] < ANNOUNCEMENT_CACHE_SECONDS:
        return _announcement_cache["html"]
    try:
        html = await asyncio.to_thread(_fetch_announcement_html)
    except Exception as e:
        print(f"[Repair] 讀修繕系統公告失敗：{e}")
        return _announcement_cache["html"] or ""
    _announcement_cache.update(at=now, html=html)
    return html


async def fetch_my_repairs(session) -> list[dict[str, Any]]:
    """登入後的「我的報修」。用自己開的分頁（不跟工具共用的 iNCU 分頁搶），讀完就關。

    修繕系統是 OAuth2 導到 Portal 授權，Portal 已經登入的話授權畫面按同意就導回來，
    跟 iNCU 子系統（時數儀表板）一樣，所以沿用 session 的授權處理。
    """
    if session.context is None:
        raise RuntimeError("BrowserContext 尚未建立，請先登入。")
    page = await session.context.new_page()
    repairs: list[dict[str, Any]] = []
    try:
        for index, (url, stage) in enumerate(MY_REPORT_PAGES):
            await page.goto(url, wait_until="networkidle")
            await session._handle_oauth_consent_if_present(page)
            if "repair.ncu.edu.tw" not in page.url:
                # 還在 Portal 的登入頁：登入狀態失效，不在背景自己跳 Chrome，請使用者重新登入
                raise RuntimeError("修繕系統要求重新登入，請重新登入 NCUXplore 後再試")
            if not page.url.rstrip("/").endswith(url.rsplit("/RepairSystem", 1)[1].rstrip("/")):
                # 第一次授權完會導回 /myreport 以外的頁面時，再開一次要的那頁
                await page.goto(url, wait_until="networkidle")
            html = await page.content()
            found = parse_repairs(html)
            if not found and has_repair_table(html):
                # 有表格卻讀不出任何一列：頁面改版了，不能當成「沒有報修」
                raise RuntimeError(f"「{stage}」的報修頁表格格式看不懂")
            for repair in found:
                repair["stage"] = stage
            repairs.extend(found)
    finally:
        await page.close()
    return repairs
