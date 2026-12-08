"""宿舍修繕：篩選報修清單、整理成回答（純函式，不呼叫模型，也不連網）。

資料來自 backend/ncu/repair_system.py。報修系統沒有「結案」欄位，處理情形是承辦人打的字，
所以回答只照最後一筆處理紀錄的原文回報，不自己下「修好了」的結論，
備註看起來像在說已修好（「Ok」「修妥」）時只講「備註寫著…」。
"""

import re
from datetime import date, datetime, timedelta
from typing import Any, Optional

from bs4 import BeautifulSoup

REPAIR_SYSTEM_URL = "https://repair.ncu.edu.tw/RepairSystem/"

DEFAULT_DAYS = 30
MAX_LISTED = 8
_STAGE_ORDER = {"尚未審核": 0, "處理中": 1, "已完成": 2}

# 備註看起來在說修好了（承辦人的寫法很多：Ok、修ok、修妥!、已刷漆好、現場看沒問題）。
# 含「待、等、派、轉」的是還在流程中，不算
_LOOKS_DONE = re.compile(r"ok|修妥|修好|已.{0,3}好|沒問題|無問題", re.IGNORECASE)
_STILL_IN_PROCESS = re.compile(r"待|等|派|轉|請")
_WAITING_REVIEW = "等待宿舍管理員審核"
# 承辦人真的結案時寫的字（「我的報修」已完成那頁常見：宿舍管理員驗收結案、確認修理完成）
_CLOSED = re.compile(r"結案|修理完成|驗收")


# ---------------------------------------------------------------------------
# 宿舍名稱
# ---------------------------------------------------------------------------

def dorm_key(text: str) -> str:
    """宿舍的寫法統一成報修系統的代碼：B13、G2、B9A、HsiWDA、FM（國際學舍）、GH（中大會館）。
    只講「曦望居」不分 A、B 時回傳 HsiWD（比對時當前綴）。認不得回傳空字串。"""
    if not text:
        return ""
    value = re.sub(r"\s+", "", text)
    if "曦望" in value or re.match(r"hsi-?w", value, re.IGNORECASE):
        after = re.search(r"曦望居?\(?([AaBb])|Dorm\s*([AB])", value)
        letter = (after.group(1) or after.group(2)).upper() if after else ""
        return "HsiWD" + letter
    if "國際學舍" in value or value.lower().startswith("international"):
        return "FM"
    if "會館" in value or value.lower().startswith("ncuguest"):
        return "GH"
    match = re.match(r"([BbGg])0?(\d{1,2})([ABab])?(?![0-9])", value)
    if match:
        return f"{match.group(1).upper()}{int(match.group(2))}{(match.group(3) or '').upper()}"
    match = re.match(r"(男|女)(?:生)?(?:宿舍?)?0?(\d{1,2})([ABab])?", value)
    if match:
        prefix = "B" if match.group(1) == "男" else "G"
        return f"{prefix}{int(match.group(2))}{(match.group(3) or '').upper()}"
    return ""


def dorm_label(repair: dict[str, Any]) -> str:
    """顯示用的宿舍名稱：去掉括號裡的英文。"""
    return re.sub(r"\s*[（(].*?[)）]", "", repair.get("dorm", "")).strip() or repair.get("dorm", "")


def _dorm_matches(wanted: str, repair: dict[str, Any]) -> bool:
    key = dorm_key(repair.get("dorm", ""))
    return bool(key) and key.startswith(wanted) if wanted == "HsiWD" else key == wanted


# ---------------------------------------------------------------------------
# 篩選
# ---------------------------------------------------------------------------

def parse_date(text: str) -> Optional[date]:
    try:
        return datetime.strptime(text.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def latest_step(repair: dict[str, Any]) -> Optional[dict[str, str]]:
    steps = repair.get("steps") or []
    return steps[-1] if steps else None


def _flat(repair: dict[str, Any]) -> str:
    return " ".join(str(repair.get(key, "")) for key in ("category", "item", "description", "place")).lower()


def find_repairs(
    repairs: list[dict[str, Any]],
    dorm: str = "",
    place: str = "",
    keyword: str = "",
    days: int = DEFAULT_DAYS,
    today: Optional[date] = None,
) -> list[dict[str, Any]]:
    """依宿舍、房號或位置、關鍵字、最近幾天篩選，新的在前面。days 是 0 代表不限日期。"""
    today = today or date.today()
    wanted = dorm_key(dorm) if dorm else ""
    place = (place or "").strip()
    words = [word.lower() for word in re.split(r"[\s、，,]+", keyword or "") if word]
    since = today - timedelta(days=days) if days > 0 else None

    found = []
    for repair in repairs:
        if wanted and not _dorm_matches(wanted, repair):
            continue
        reported = parse_date(repair.get("date", ""))
        if since and (reported is None or reported < since):
            continue
        if place:
            if re.fullmatch(r"\d{2,4}", place):
                if not repair.get("place", "").startswith(place):
                    continue
            elif place.lower() not in _flat(repair):
                continue
        if words and not any(word in _flat(repair) for word in words):
            continue
        found.append(repair)
    found.sort(key=lambda r: (r.get("date", ""), int(r["serial"]) if str(r.get("serial", "")).isdigit() else 0),
               reverse=True)
    return found


# ---------------------------------------------------------------------------
# 回答
# ---------------------------------------------------------------------------

def _no_semicolon(text: str) -> str:
    return text.replace("；", "，").replace(";", ",")


def _short_date(text: str) -> str:
    """今年的日期寫月/日，其他年份加上年（我的報修會有好幾年前的紀錄）。"""
    parsed = parse_date(text)
    if parsed is None:
        return text
    return f"{parsed.month}/{parsed.day}" if parsed.year == date.today().year else f"{parsed.year}/{parsed.month}/{parsed.day}"


def _clip(text: str, limit: int = 40) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def _english_free(text: str) -> str:
    """報修系統的分類是「中文English」連在一起（走廊Corridor／樓梯間Stairwell），只留中文。"""
    cleaned = re.sub(r"[A-Za-z][A-Za-z &/,\-\.]*", "", text or "")
    return re.sub(r"\s+", " ", cleaned).strip(" ／/") or text


def classify(repair: dict[str, Any]) -> str:
    """"closed"（寫了驗收結案）、"review"（等管理員審核）、"looks_done"（備註像是修好了）、
    "in_process"（其他處理中）、"no_record"。"""
    step = latest_step(repair)
    if step is None:
        return "no_record"
    note = step.get("note", "")
    if _CLOSED.search(note):
        return "closed"
    if _WAITING_REVIEW in note:
        return "review"
    if _LOOKS_DONE.search(note) and not _STILL_IN_PROCESS.search(note):
        return "looks_done"
    return "in_process"


def where(repair: dict[str, Any], show_dorm: bool = True) -> str:
    """報修的位置：宿舍、樓層、房號或位置。"""
    return " ".join(part for part in (
        dorm_label(repair) if show_dorm else "",
        f"{repair['floor']} 樓" if repair.get("floor", "").isdigit() else "",
        _english_free(repair.get("place", "")),
    ) if part)


def what(repair: dict[str, Any]) -> str:
    """報修的東西：項目，說明有寫就接在後面。"""
    item = _english_free(repair.get("item", "")) or _english_free(repair.get("category", ""))
    description = _clip(repair.get("description", ""))
    if description and description.replace(" ", "") not in item.replace(" ", ""):
        return f"{item}（{description}）"
    return item


def describe(repair: dict[str, Any], show_dorm: bool = True) -> str:
    """一筆報修的一行文字。"""
    head = f"{_short_date(repair.get('date', ''))} {where(repair, show_dorm)}：{what(repair)}"
    step = latest_step(repair)
    if step is None:
        tail = "還沒有處理紀錄"
    else:
        when = f"（{_short_date(step['date'])}）" if step.get("date") else ""
        tail = f"最新處理紀錄「{_clip(step['note'], 30)}」{when}"
    if repair.get("stage"):
        tail = f"在「{repair['stage']}報修」，{tail}"
    return _no_semicolon(f"{head}，{tail}")


def parse_announcement(html: str) -> dict[str, Any]:
    """修繕系統首頁的公告（報修前要知道的規則）跟各區傳達室的聯絡方式。讀不到就回傳空的。"""
    soup = BeautifulSoup(html, "lxml")
    notes = []
    for heading in soup.find_all("h4"):
        text = re.sub(r"\s+", " ", heading.get_text(" ", strip=True)).strip()
        if text and not text.startswith("*"):
            notes.append(text)
    contacts = []
    table = soup.find("table", class_="t4")
    if table is not None:
        for row in table.find_all("tr")[1:]:
            cells = [c.get_text(" ", strip=True) for c in row.find_all("td")]
            if len(cells) >= 4:
                contacts.append({"area": cells[0], "dorms": cells[1], "phone": cells[2], "ext": cells[3]})
    return {"notes": notes, "contacts": contacts}


def contact_for(dorm: str, contacts: list[dict[str, str]]) -> Optional[dict[str, str]]:
    """這棟宿舍歸哪一區傳達室。公告寫「男5、男11、女14、國際學舍」「女1~4舍」這種寫法。"""
    wanted = dorm_key(dorm)
    if not wanted:
        return None
    for contact in contacts:
        text = contact.get("dorms", "")
        for part in re.split(r"[、，,]", text):
            part = part.strip()
            span = re.fullmatch(r"(男|女)(\d+)\s*[~～-]\s*(\d+)舍?", part)
            if span:
                prefix = "B" if span.group(1) == "男" else "G"
                if wanted in {f"{prefix}{n}" for n in range(int(span.group(2)), int(span.group(3)) + 1)}:
                    return contact
                continue
            key = dorm_key(part)
            if key and (key == wanted or (key == "HsiWD" and wanted.startswith("HsiWD"))):
                return contact
    return None


def _contact_line(contact: Optional[dict[str, str]]) -> str:
    if not contact:
        return ""
    return f"{contact['area']}（公務手機 {contact['phone']}、分機 {contact['ext']}）"


def how_to_report(announcement: dict[str, Any], dorm: str = "") -> str:
    """怎麼報修：報修系統首頁的公告原文，加上這棟宿舍的傳達室。"""
    lines = [
        "宿舍報修要到[宿舍修繕系統](" + REPAIR_SYSTEM_URL + ")，先按右上角「登入」，用 Portal 帳號密碼登入才能報修。",
        "",
    ]
    notes = announcement.get("notes") or []
    if notes:
        lines.append("報修系統首頁的公告寫：")
        lines.extend(f"- {_no_semicolon(note)}" for note in notes)
    else:
        lines.append("報修前請先看系統首頁的公告，宿網、洗衣機烘衣機這類問題不走這個系統。")
    contact = contact_for(dorm, announcement.get("contacts") or []) if dorm else None
    if contact:
        lines += ["", f"{dorm} 的緊急狀況或報修超過 3 天沒人處理，請找{_contact_line(contact)}。"]
    elif announcement.get("contacts"):
        lines += ["", "各區傳達室："]
        lines.extend(f"- {c['area']}（{c['dorms']}）：公務手機 {c['phone']}、分機 {c['ext']}"
                     for c in announcement["contacts"])
    lines += ["", "我只能幫你查報修的處理進度，沒辦法替你送出報修，送出要自己在報修系統填寫。"]
    return "\n".join(lines)


def answer_dorm(
    repairs: list[dict[str, Any]],
    dorm: str,
    place: str = "",
    keyword: str = "",
    days: int = DEFAULT_DAYS,
    announcement: Optional[dict[str, Any]] = None,
    today: Optional[date] = None,
) -> str:
    """某棟宿舍（可再指定房號、位置或項目）最近的報修，來自不用登入的公開清單。"""
    found = find_repairs(repairs, dorm=dorm, place=place, keyword=keyword, days=days, today=today)
    subject = " ".join(part for part in (dorm, place, keyword) if part)
    period = f"最近 {days} 天" if days > 0 else "所有"
    contact = contact_for(dorm, (announcement or {}).get("contacts") or []) if dorm else None

    if not found:
        lines = [f"報修系統的「目前報修」清單裡，{period}沒有 {subject} 的報修紀錄。"]
        if days > 0:
            lines.append("這份清單只列還沒結案的報修，已經結案的看不到。")
        lines.append(f"如果你想報修，到[宿舍修繕系統]({REPAIR_SYSTEM_URL})登入後填寫。")
        return _no_semicolon("\n".join(lines))

    counts = {kind: sum(1 for r in found if classify(r) == kind)
              for kind in ("review", "in_process", "looks_done", "no_record", "closed")}
    summary = [f"報修系統「目前報修」清單裡，{period} {subject} 有 {len(found)} 筆報修"]
    parts = []
    if counts["review"] + counts["no_record"]:
        parts.append(f"{counts['review'] + counts['no_record']} 筆等管理員審核")
    if counts["in_process"]:
        parts.append(f"{counts['in_process']} 筆處理中（等工讀生、廠商或管理員修繕）")
    if counts["closed"]:
        parts.append(f"{counts['closed']} 筆已驗收結案")
    if counts["looks_done"]:
        parts.append(f"{counts['looks_done']} 筆最新備註像是修好了（寫「Ok」之類，系統還沒結案）")
    lines = [summary[0] + ("：" + "、".join(parts) if parts else "") + "。", ""]

    show_dorm = not dorm
    for repair in found[:MAX_LISTED]:
        lines.append(f"- {describe(repair, show_dorm=show_dorm)}")
    if len(found) > MAX_LISTED:
        lines.append(f"- 還有 {len(found) - MAX_LISTED} 筆比較早的沒列出來，縮小範圍（房號、項目）可以查得更準。")

    lines += ["", "處理情形是承辦人在系統上填的備註，我照原文轉述，實際有沒有修好要以現場為準。"]
    stale = [r for r in found if classify(r) in ("review", "no_record")
             and (parse_date(r.get("date", "")) or date.max) <= (today or date.today()) - timedelta(days=3)]
    if stale:
        lines.append(
            "報修超過 3 天還沒人處理，可以請宿舍管理員催修"
            + (f"：{_contact_line(contact)}。" if contact else "（住宿服務組的分區傳達室）。"))
    return _no_semicolon("\n".join(lines))


def answer_mine(
    repairs: list[dict[str, Any]],
    keyword: str = "",
    announcement: Optional[dict[str, Any]] = None,
) -> str:
    """使用者自己的報修（登入後的「我的報修」）。"""
    found = find_repairs(repairs, keyword=keyword, days=0)
    # 還沒完成的排前面（我報修的東西處理到哪了，通常是在問還沒修好的），再依日期新到舊
    found.sort(key=lambda r: _STAGE_ORDER.get(r.get("stage", ""), 1))
    if not found:
        if keyword:
            return f"「我的報修」裡找不到跟「{keyword}」有關的報修紀錄。"
        return f"你在修繕系統的「我的報修」沒有報修紀錄。要報修的話到[宿舍修繕系統]({REPAIR_SYSTEM_URL})登入後填寫。"

    by_stage = [f"{stage} {sum(1 for r in found if r.get('stage') == stage)} 筆"
                for stage in _STAGE_ORDER if any(r.get("stage") == stage for r in found)]
    lines = [f"你在修繕系統的「我的報修」有 {len(found)} 筆報修" + (f"（{'、'.join(by_stage)}）" if by_stage else "")
             + "，還沒完成的排在前面："]
    lines.append("")
    for repair in found[:MAX_LISTED]:
        lines.append(f"- {describe(repair)}")
    if len(found) > MAX_LISTED:
        lines.append(f"- 還有 {len(found) - MAX_LISTED} 筆比較早的沒列出來。")
    lines += ["", "處理情形是承辦人在系統上填的備註，我照原文轉述。"]
    waiting = [r for r in found if classify(r) in ("review", "no_record")
               and (parse_date(r.get("date", "")) or date.max) <= date.today() - timedelta(days=3)]
    if waiting:
        dorms = {r.get("dorm", "") for r in waiting}
        contacts = [_contact_line(contact_for(d, (announcement or {}).get("contacts") or [])) for d in dorms]
        contacts = [c for c in contacts if c]
        lines.append("有報修超過 3 天還沒人處理，可以請宿舍管理員催修"
                     + (f"：{'、'.join(contacts)}。" if contacts else "。"))
    return _no_semicolon("\n".join(lines))
