"""選課系統的公開課程查詢（cis.ncu.edu.tw/Course/main/query/byKeywords）。

不用登入，所以課程搜尋、看課程綱要都不需要帳號。這個想法來自選課組員的 `選課` branch（公開查詢頁、
課綱、用已佔用時段過濾衝堂），2026-12-19 整合進來時實測過網站，跟他當時的寫法有幾處不同：

- 查詢表單是普通的 GET，不需要瀏覽器，用 requests 就能查（約 0.2 秒），不用 SQLite 存課程，
  記憶體快取幾分鐘就夠（開課資料一天內不太會變）。
- 結果每頁 50 筆，用 displaytag 分頁，分頁連結不帶學期（靠 session），所以每一頁都自己帶完整參數。
  他的版本只讀第一頁。
- 時間欄的寫法看學期而不同：目前開放選課的學期（預設）是「一234/TR-A001 (教研大樓-A001 )」，
  過去的學期是「Mon234/TR-A001」。他的版本只認中文星期，查過去學期時衝堂過濾會整個失效。這裡
  一律轉成中文星期（「一234」），這樣 action_tools 的 parse_course_time_slots 跟 filter_available_courses 能直接用。
- 預設學期是選課系統自己選的那個（12 月時是下學期 115-2），語言用 Accept-Language 要中文版。
- 關鍵字可以比對課名（中英文）、課號、老師名字，沒有系所。
"""

import re
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from backend.logging_config import make_print_logger
from backend.ncu.secure_requests import get_with_fallback

print = make_print_logger(__name__)

QUERY_URL = "https://cis.ncu.edu.tw/Course/main/query/byKeywords"
HEADERS = {"Accept-Language": "zh-TW,zh;q=0.9"}
REQUEST_TIMEOUT = 30

# 每頁 50 筆，最多讀 6 頁（300 筆）。關鍵字太籠統（空白、「的」）時沒有必要全讀
MAX_PAGES = 6
PAGE_DELAY_SECONDS = 0.3

CACHE_SECONDS = 600
_cache: dict[tuple[str, str], tuple[float, "CatalogResult"]] = {}

_DAY_NAMES = {
    "Mon": "一", "Tue": "二", "Wed": "三", "Thu": "四", "Fri": "五", "Sat": "六", "Sun": "日",
}
# 「Mon234/TR-A001」或「一234/TR-A001」。節次是 1~9、Z（中午）、A~F（晚上），後面的 / 是教室
_TIME_RE = re.compile(
    r"(?P<day>Mon|Tue|Wed|Thu|Fri|Sat|Sun|[一二三四五六日])(?P<periods>[0-9A-Z]+)(?:/(?P<room>[^\s(（*]+))?"
)


_ROOM_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")


class CatalogError(RuntimeError):
    """查詢選課系統失敗（連不上、頁面格式變了），訊息可以直接給使用者看。"""


@dataclass
class CatalogResult:
    semester: str  # 例如 "1152"
    courses: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False  # 還有更多頁沒讀


# ==================================================
# 學期
# ==================================================

def current_term(today: Optional[date] = None) -> str:
    """今天正在上的學期代碼，例如 2026-12-19 是 "1151"（115 學年度第 1 學期）。

    8~12 月是第 1 學期，1 月還是上一學年的第 1 學期，2~7 月是第 2 學期。
    """
    today = today or date.today()
    roc = today.year - 1911
    if today.month >= 8:
        return f"{roc}1"
    if today.month == 1:
        return f"{roc - 1}1"
    return f"{roc - 1}2"


def parse_semester(text: str, today: Optional[date] = None) -> Optional[str]:
    """把使用者或模型給的學期寫法轉成代碼："115-1"、"1151"、"115學年度第1學期"、"本學期"。

    空字串回傳 None（用選課系統預設的學期）。看不懂的也回傳 None。
    """
    text = (text or "").strip()
    if not text:
        return None
    if text in ("本學期", "這學期", "現在", "目前", "current"):
        return current_term(today)
    m = re.fullmatch(r"(\d{3})\s*[-/]?\s*([12])", text) or re.search(r"(\d{3})\s*學年(?:度)?\s*第?\s*([12])", text)
    if not m:
        return None
    return f"{m.group(1)}{m.group(2)}"


def semester_label(code: str) -> str:
    """"1152" -> "115 學年度第 2 學期"。"""
    if not re.fullmatch(r"\d{4}", code or ""):
        return code or ""
    return f"{code[:3]} 學年度第 {code[3]} 學期"


# ==================================================
# 解析
# ==================================================

def normalize_time(cell_text: str) -> tuple[str, list[str]]:
    """把時間欄轉成 ("一234 三56", ["TR-A001", "S5-617"])：中文星期加節次，教室另外列。

    括號裡的是教室的中文名稱（「(教研大樓-A001 )」），不是時間，先拿掉。
    """
    text = re.sub(r"[(（][^)）]*[)）]", " ", cell_text or "")
    slots: list[str] = []
    rooms: list[str] = []
    for m in _TIME_RE.finditer(text):
        day = _DAY_NAMES.get(m.group("day"), m.group("day"))
        slot = f"{day}{m.group('periods')}"
        if slot not in slots:
            slots.append(slot)
        room = (m.group("room") or "").strip()
        # 教室代碼是「TR-A001」「S5-607-1」這種英數字，網站有些課的教室欄是「*-***」「台-5」，不是教室
        if _ROOM_RE.fullmatch(room) and room not in rooms:
            rooms.append(room)
    return " ".join(slots), rooms


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def parse_results(html: str) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """解析一頁查詢結果：(課程, 學期代碼, 分頁資訊 {"param": 頁數參數名, "last": 最後一頁})。

    表格找不到（頁面改版）時丟 CatalogError，沒有符合的課則表格只有表頭、回傳空清單。
    """
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("table", class_="t6")
    if table is None:
        if soup.find("form", id="myform") is not None:
            return [], _selected_semester(soup), {}
        raise CatalogError("選課系統的查詢頁面格式跟以前不一樣，暫時讀不到課程。")

    courses: list[dict[str, Any]] = []
    semester = ""
    for tr in table.find_all("tr")[1:]:
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 8:
            continue
        id_lines = [_clean(x) for x in tds[0].stripped_strings]
        serial = id_lines[0] if id_lines else ""
        course_no = id_lines[1] if len(id_lines) > 1 else ""
        title_cell = tds[1]
        english = title_cell.find("span", class_="engclass")
        notice = title_cell.find("span", class_="notice")
        descript = title_cell.find("span", class_="descript")
        english_title = _clean(english.get_text()) if english else ""
        note = _clean((notice.get_text() if notice else "") + " " + (descript.get_text() if descript else ""))
        for span in title_cell.find_all("span"):
            span.extract()
        title = _clean(title_cell.get_text(" "))
        teacher = "、".join(_clean(x) for x in tds[2].stripped_strings if _clean(x))
        time_text, rooms = normalize_time(_clean(tds[4].get_text(" ")))
        outline = tds[-1].find("a", onclick=True)
        outline_href = ""
        if outline:
            m = re.search(r"open_outline\('([^']+)'\)", outline["onclick"])
            outline_href = m.group(1) if m else ""
        m = re.search(r"semester=(\d{4})", outline_href)
        if m and not semester:
            semester = m.group(1)
        courses.append({
            "serial": serial,
            "course_no": course_no,
            "title": title,
            "english_title": english_title,
            "teacher": teacher,
            "credits": _clean(tds[3].get_text()),
            "time": time_text,
            "rooms": rooms,
            "required": _clean(tds[5].get_text()),
            "duration": _clean(tds[6].get_text()),
            "capacity": _clean(tds[7].get_text()),
            "note": note,
            "outline_href": outline_href,
        })

    return courses, semester or _selected_semester(soup), _pager(soup)


def _selected_semester(soup) -> str:
    year = soup.select_one("#year option[selected]")
    term = soup.select_one("#fall_spring option[selected]")
    if year and term and year.get("value", "").isdigit() and term.get("value") in ("1", "2"):
        return f"{year['value']}{term['value']}"
    return ""


def _pager(soup) -> dict[str, Any]:
    """displaytag 的分頁連結：頁數參數的名稱（例如 d-49489-p）跟目前看得到的最後一頁。"""
    links = soup.select("div.pagelinks a[href]")
    param = ""
    last = 1
    for a in links:
        query = parse_qs(urlparse(a["href"]).query)
        for key, values in query.items():
            if re.fullmatch(r"d-\d+-p", key) and values and values[0].isdigit():
                param = key
                last = max(last, int(values[0]))
    return {"param": param, "last": last}


def merge_duplicates(courses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一個流水號有時會出現好幾列（一門課分幾個時段），合成一列，時間、教室合併。"""
    merged: dict[str, dict[str, Any]] = {}
    for course in courses:
        key = course["serial"] or f"{course['course_no']}|{course['title']}"
        if key not in merged:
            merged[key] = dict(course, rooms=list(course["rooms"]))
            continue
        base = merged[key]
        for slot in course["time"].split():
            if slot not in base["time"].split():
                base["time"] = f"{base['time']} {slot}".strip()
        for room in course["rooms"]:
            if room not in base["rooms"]:
                base["rooms"].append(room)
    return list(merged.values())


# ==================================================
# 查詢
# ==================================================

def _get(params: dict[str, str]):
    try:
        response = get_with_fallback(QUERY_URL, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    except Exception as e:
        raise CatalogError(f"連不上選課系統的公開查詢頁（{type(e).__name__}），請稍後再試。") from e
    if response.status_code != 200:
        raise CatalogError(f"選課系統的公開查詢頁回應 {response.status_code}，請稍後再試。")
    return response


def search(keyword: str, semester: Optional[str] = None) -> CatalogResult:
    """用關鍵字（課名、課號、老師）查課。semester 是代碼（"1152"），None 用選課系統預設的學期。"""
    keyword = (keyword or "").strip()
    cache_key = (keyword, semester or "")
    cached = _cache.get(cache_key)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return cached[1]

    params = {"keyword": keyword, "query": "Search"}
    if semester:
        params["year"] = semester[:3]
        params["fall_spring"] = semester[3]

    courses, semester_code, pager = parse_results(_get(params).text)
    truncated = False
    page = 1
    while pager.get("param") and page < pager["last"]:
        if page >= MAX_PAGES:
            truncated = True
            break
        page += 1
        time.sleep(PAGE_DELAY_SECONDS)
        more, _, pager_next = parse_results(_get({**params, pager["param"]: str(page)}).text)
        courses.extend(more)
        pager = {"param": pager["param"], "last": max(pager["last"], pager_next.get("last", 1))}

    result = CatalogResult(semester_code or (semester or ""), merge_duplicates(courses), truncated)
    _cache[cache_key] = (time.time(), result)
    return result


# ==================================================
# 課程綱要
# ==================================================

# 綱要頁是「欄位名稱、內容」一行一行排下去，只留學生想看的欄位
SYLLABUS_FIELDS = ("課程目標", "授課內容", "教科書/參考書", "授課方式", "評量配分比重", "辦公時間", "彈性教學說明")
_SYLLABUS_STOPS = SYLLABUS_FIELDS + (
    "自編教材比例", "授課週數", "課程領域", "系所核心能力", "強度指數", "評量方式", "學期", "開課單位", "流水號", "課號",
    "授課教師", "課程名稱(中文)", "課程名稱(英文)", "課程學制", "學分",
)


def parse_syllabus(html: str) -> dict[str, str]:
    """課程綱要頁 -> {欄位名稱: 內容}，只含 SYLLABUS_FIELDS 裡有寫的欄位。"""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    lines = [_clean(x) for x in soup.get_text("\n").splitlines()]
    lines = [x for x in lines if x]

    sections: dict[str, list[str]] = {}
    current = ""
    for line in lines:
        if line in _SYLLABUS_STOPS:
            current = line if line in SYLLABUS_FIELDS else ""
            if current:
                sections.setdefault(current, [])
            continue
        if current:
            sections[current].append(line)
    return {name: "\n".join(body) for name, body in sections.items() if body}


def fetch_syllabus(outline_href: str) -> dict[str, str]:
    """用結果列上的課程綱要連結（course["outline_href"]）讀綱要。

    連結要照網站給的用：`outline=` 後面是流水號去掉前導 0（00001 是 1、09055 是 9055），自己組錯了
    網站不報錯、會一律給流水號 1 的日文課綱要（2026-12-19 實測踩過）。
    """
    query = parse_qs(urlparse(outline_href).query)
    params = {key: values[0] for key, values in query.items() if values}
    if not params.get("serialNo") or not params.get("outline"):
        return {}
    return parse_syllabus(_get(params).text)
