"""ee-class：篩選作業、整理成回答跟提醒（純函式，不呼叫模型，也不連網，2026-12-19 加的）。

資料來自 backend/ncu/eeclass.py。回答的格式：
- 還沒交的作業：已經開放、還沒繳交、還沒過截止時間的，依截止時間排，寫還剩幾天。
  過了截止還沒交的另外列（ee-class 有些課過了還能補交，是老師決定的，所以只說「已過截止」不下結論）。
- 儀表板的「最近事件」連已經交了的作業也會列，只拿來補作業清單沒有的考試、問卷。
"""

import re
from datetime import datetime, timedelta
from typing import Any, Optional

from backend.analysis.academic_calendar import format_day

DRAFT_MESSAGE = ("你在 ee-class 上有一份編輯中、還沒繳交的作業（例如收回之後的草稿）。"
                 "請到 ee-class 開啟「檢視 / 修改我的作業」按「繳交」，或把那份草稿刪掉再回來這裡繳交。")

MAX_LISTED = 10
RECENT_OVERDUE_DAYS = 14  # 過了截止兩週以上沒交的不再提
REMINDER_DAYS = 7
MAX_REMINDERS = 4
DEFAULT_BULLETINS = 5
EEC_URL = "https://ncueeclass.ncu.edu.tw/"

ASK_TODO = "我在 ee-class 有哪些作業還沒交？"


def _clean(text: str) -> str:
    """名稱偶爾有分號，使用者不喜歡分號，換成逗號。"""
    return re.sub(r"\s+", " ", (text or "").replace("；", "，").replace(";", "，")).strip()


def _normalize(text: str) -> str:
    return re.sub(r"[\s\-_()（）:：.,，。]+", "", (text or "")).lower()


def course_matches(wanted: str, name: str) -> bool:
    """使用者講的課名（「網路」「compiler」「日文」）是不是這門課。沒指定就都算。"""
    wanted = _normalize(wanted)
    return not wanted or wanted in _normalize(name)


def pick_courses(courses: list[dict], wanted: str) -> list[dict]:
    return [course for course in courses if course_matches(wanted, course["name"])]


def _short(name: str) -> str:
    """課名去掉英文：「計算機網路 Computer Network」→「計算機網路」。"""
    return re.sub(r"\s+[A-Za-z].*$", "", name).strip() or name


def _due_text(due: datetime, now: datetime) -> str:
    days = (due.date() - now.date()).days
    when = f"{format_day(due.date())} {due:%H:%M}"
    if days < 0:
        return f"{when}，已過截止"
    if days == 0:
        return f"{when}，今天截止"
    if days == 1:
        return f"{when}，明天截止"
    return f"{when}，還剩 {days} 天"


def split_homework(homework: list[dict[str, Any]], now: datetime) -> dict[str, list[dict[str, Any]]]:
    """作業分成：open（已開放、還沒交、還沒截止）、overdue（還沒交、剛過截止）、graded、submitted（交了還沒批改）。"""
    parts: dict[str, list] = {"open": [], "overdue": [], "graded": [], "submitted": []}
    for work in homework:
        if work["submitted"]:
            parts["graded" if work["score"] and work["score"] != "尚未批改" else "submitted"].append(work)
            continue
        due = work.get("due")
        if due is None:
            continue
        if work.get("opens") and work["opens"] > now:
            continue  # 還沒開放，現在不用管
        if due >= now:
            parts["open"].append(work)
        elif now - due <= timedelta(days=RECENT_OVERDUE_DAYS):
            parts["overdue"].append(work)
    parts["open"].sort(key=lambda w: w["due"])
    parts["overdue"].sort(key=lambda w: w["due"], reverse=True)
    return parts


def _other_events(events: list[dict[str, Any]], now: datetime, course_filter: str) -> list[dict[str, Any]]:
    """最近事件裡不是作業的（考試、問卷）。作業要看作業清單才知道交了沒，這裡不重複列。"""
    return sorted(
        (e for e in events if e["kind"] != "作業" and e.get("due") and e["due"] >= now
         and course_matches(course_filter, e["course"])),
        key=lambda e: e["due"],
    )


def answer_todo(homework: list[dict], events: list[dict], now: datetime, course_filter: str = "",
                failed: Optional[list[str]] = None) -> str:
    parts = split_homework([w for w in homework if course_matches(course_filter, w["course"])], now)
    other = _other_events(events, now, course_filter)
    lines = []
    if parts["open"]:
        lines.append(f"**還沒交的作業**（共 {len(parts['open'])} 份，依截止時間排）：")
        for work in parts["open"][:MAX_LISTED]:
            lines.append(f"- **{_clean(work['title'])}**（{_short(work['course'])}）：{_due_text(work['due'], now)}")
        if len(parts["open"]) > MAX_LISTED:
            lines.append(f"- 還有 {len(parts['open']) - MAX_LISTED} 份，講課名我可以只列那一門")
    else:
        scope = f"「{course_filter}」" if course_filter else "所有課"
        lines.append(f"{scope}目前沒有還沒交的作業。")
    if other:
        lines.append("")
        lines.append("**接下來的考試跟問卷**：")
        for event in other[:MAX_LISTED]:
            lines.append(f"- **{_clean(event['title'])}**（{event['kind']}，{_short(event['course'])}）：{_due_text(event['due'], now)}")
    if parts["overdue"]:
        lines.append("")
        lines.append(f"**最近 {RECENT_OVERDUE_DAYS} 天內已過截止、系統上還沒看到繳交紀錄的**：")
        for work in parts["overdue"][:3]:
            lines.append(f"- {_clean(work['title'])}（{_short(work['course'])}），截止 {format_day(work['due'].date())} {work['due']:%H:%M}")
        lines.append("")
        lines.append("過了截止能不能補交是老師決定的，要的話請直接問授課老師或助教。")
    lines += _failed_note(failed)
    return "\n".join(lines)


def _failed_note(failed: Optional[list[str]]) -> list[str]:
    if not failed:
        return []
    return ["", f"這次沒有讀到這幾門課的作業：{'、'.join(_short(name) for name in failed)}，結果可能不完整。"]


def answer_grades(homework: list[dict], course_filter: str = "", failed: Optional[list[str]] = None) -> str:
    picked = [w for w in homework if course_matches(course_filter, w["course"]) and w["submitted"]]
    graded = [w for w in picked if w["score"] and w["score"] != "尚未批改"]
    waiting = [w for w in picked if w not in graded]
    if not picked:
        scope = f"「{course_filter}」" if course_filter else "你的課"
        return f"在 ee-class 上沒有找到{scope}已繳交的作業。"
    by_course: dict[str, list[dict]] = {}
    for work in graded:
        by_course.setdefault(work["course"], []).append(work)
    lines = []
    if by_course:
        lines.append("**作業分數**：")
        for course, rows in by_course.items():
            lines.append(f"- {_short(course)}：" + "，".join(f"{_clean(w['title'])} {w['score']}" for w in rows[:8]))
    if waiting:
        lines.append("")
        lines.append(f"已繳交、還沒批改的有 {len(waiting)} 份。")
    lines.append("")
    lines.append("分數是 ee-class 作業清單上顯示的，學期成績要看 iNCU 的成績查詢。")
    lines += _failed_note(failed)
    return "\n".join(lines)


def answer_announcements(bulletins: list[dict], bodies: dict[str, str], course_filter: str = "",
                         limit: int = DEFAULT_BULLETINS) -> str:
    picked = [b for b in bulletins if course_matches(course_filter, b.get("course") or course_filter)]
    if not picked:
        scope = f"「{course_filter}」" if course_filter else "你的課"
        return f"ee-class 上{scope}目前沒有公告。"
    lines = [f"**最近的公告**（{'「' + course_filter + '」' if course_filter else '全部課程'}，新的在前面）："]
    for bulletin in picked[:limit]:
        who = f"，{bulletin['author']}" if bulletin.get("author") else ""
        course = f"{_short(bulletin['course'])}，" if bulletin.get("course") else ""
        lines.append(f"- **{_clean(bulletin['title'])}**（{course}{bulletin['date']}{who}）")
        body = bodies.get(bulletin["content_url"], "")
        if body:
            lines.append("  " + _excerpt(body))
    return "\n".join(lines)


def _excerpt(body: str, limit: int = 160) -> str:
    text = _clean(re.sub(r"https?://\S+", "", body.replace("\n", " ")))
    return text if len(text) <= limit else text[:limit].rstrip("，、 ") + "…"


def answer_materials(materials: list[dict], course_filter: str = "", limit: int = 8) -> str:
    picked = [m for m in materials if course_matches(course_filter, m.get("course") or course_filter)]
    if not picked:
        scope = f"「{course_filter}」" if course_filter else "你的課"
        return f"ee-class 上{scope}目前沒有教材。"
    lines = ["**教材**（新的在前面）："]
    for material in picked[:limit]:
        course = f"{_short(material['course'])}，" if material.get("course") else ""
        lines.append(f"- [{_clean(material['title'])}]({material['url']})（{course}更新 {material['updated']}）")
    if len(picked) > limit:
        lines.append(f"- 還有 {len(picked) - limit} 份，指定課名我可以只列那一門")
    return "\n".join(lines)


def answer_courses(courses: list[dict]) -> str:
    lines = [f"你這學期在 ee-class 上有 {len(courses)} 門課："]
    lines += [f"- {course['name']}" for course in courses]
    return "\n".join(lines)


def homework_reminders(homework: Optional[list[dict]], now: datetime, make_item) -> list[dict]:
    """接下來 7 天截止、還沒交的作業（給最近要注意用）。make_item 是 reminders._item，避免互相 import。"""
    if not homework:
        return []
    parts = split_homework(homework, now)
    soon = [w for w in parts["open"] if w["due"] <= now + timedelta(days=REMINDER_DAYS)]
    items = []
    for work in soon[:MAX_REMINDERS]:
        days = (work["due"].date() - now.date()).days
        when = "今天截止" if days == 0 else "明天截止" if days == 1 else f"還剩 {days} 天"
        items.append(make_item(
            "eeclass", work["due"].strftime("%Y-%m-%d %H:%M"), when, work["title"], "作業", "warn" if days <= 1 else "info",
            detail=f"{_short(work['course'])}，截止 {format_day(work['due'].date())} {work['due']:%H:%M}",
            hint="ee-class 上還沒看到你的繳交紀錄", ask=ASK_TODO))
    if len(soon) > MAX_REMINDERS:
        items.append(make_item("eeclass", "9999", "", f"還有 {len(soon) - MAX_REMINDERS} 份作業這週截止", "作業", "", ask=ASK_TODO))
    return items


# ---------- 下載、作業詳細、歷年課程 ----------

def find_homework(homework: list[dict], name: str, course_filter: str, now: datetime) -> list[dict]:
    """使用者講的作業名稱對到哪份作業。名稱包含就算，還沒截止的排前面，再來依截止時間近的。"""
    wanted = _normalize(name)
    picked = [w for w in homework if course_matches(course_filter, w["course"])
              and (not wanted or wanted in _normalize(w["title"]) or _normalize(w["title"]) in wanted)]
    picked.sort(key=lambda w: (w["due"] is None or w["due"] < now, abs(((w["due"] or now) - now).total_seconds())))
    return picked


def assignment_card(detail: dict[str, Any], entry: dict[str, Any], now: datetime) -> dict[str, Any]:
    """一份作業的說明跟附件（畫面上每個附件有下載按鈕）。entry 是作業清單上的那一列（有截止時間、交了沒、分數）。"""
    due = entry.get("due")
    facts = [f"{detail['kind'] or '作業'}", f"{_short(entry['course'])}"]
    if due:
        facts.append(f"截止 {_due_text(due, now)}")
    facts.append("可以遲交" if detail["late_allowed"] else "不能遲交")
    if detail["weight"]:
        facts.append(f"佔成績 {detail['weight']}")
    if entry["submitted"]:
        status = f"你已經繳交，分數：{entry['score']}" if entry["score"] and entry["score"] != "尚未批改" else "你已經繳交，還沒批改"
    elif due and due < now and not detail["late_allowed"]:
        status = "已過截止，系統上沒有你的繳交紀錄"
    elif detail.get("draft"):
        status = "你在 ee-class 上有一份編輯中、還沒繳交的作業（草稿）"
    elif detail["leader_only"]:
        status = "這是小組作業，只有組長能繳交，你還沒看到繳交紀錄"
    elif detail["can_submit"]:
        status = "你還沒繳交，可以直接跟我說「幫我繳交」並附上檔案"
    else:
        status = "還沒開放繳交" if entry.get("opens") and entry["opens"] > now else "你還沒繳交"
    description = detail["description"]
    if len(description) > 400:
        description = description[:400].rstrip("，、 ") + "…"
    lines = ["，".join(facts), status]
    if description:
        lines.append(f"說明：{_clean(description)}")
    return {
        "kind": "eeclass_files", "title": _clean(entry["title"]), "url": detail.get("url", ""),
        "groups": [{"heading": "作業附件" if detail["files"] else "", "lines": lines, "files": detail["files"],
                    "links": [], "empty": "這份作業沒有附件。" if not detail["files"] else ""}],
    }


def materials_card(materials: list[dict], extras: dict[str, dict], course_filter: str = "", limit: int = 6) -> Optional[dict]:
    """教材列表 + 每份可以下載的附件。extras 是 {教材網址: {files, links}}。沒有教材回傳 None。"""
    picked = [m for m in materials if course_matches(course_filter, m.get("course") or course_filter)][:limit]
    if not picked:
        return None
    groups = []
    for material in picked:
        extra = extras.get(material["url"], {"files": [], "links": []})
        course = f"{_short(material['course'])}，" if material.get("course") else ""
        note = "這份教材沒有可以下載的檔案，在 ee-class 上線上看" if not extra["files"] and not extra["links"] else ""
        groups.append({"heading": _clean(material["title"]), "lines": [f"{course}更新 {material['updated']}"],
                       "files": extra["files"], "links": extra["links"], "empty": note,
                       "url": material["url"]})
    return {"kind": "eeclass_files", "title": "教材", "groups": groups}


def answer_history(courses: list[dict], wanted: str = "") -> str:
    """歷年課程。wanted 可以是學期（1141）或課名。"""
    wanted = wanted.strip()
    if re.fullmatch(r"\d{3,4}", wanted):
        picked = [c for c in courses if c["semester"] == wanted]
        scope = f"{wanted} 學期"
    else:
        picked = [c for c in courses if course_matches(wanted, c["name"])]
        scope = f"「{wanted}」" if wanted else "歷年"
    if not picked:
        return f"ee-class 上找不到{scope}的課程。"
    lines = [f"**{scope}在 ee-class 上的課程**（共 {len(picked)} 門）："]
    by_semester: dict[str, list[dict]] = {}
    for course in picked:
        by_semester.setdefault(course["semester"], []).append(course)
    for semester, rows in list(by_semester.items())[:8]:
        lines.append(f"- {semester}：" + "、".join(_short(c["name"]) for c in rows))
    if len(by_semester) > 8:
        lines.append(f"- 更早的還有 {len(by_semester) - 8} 個學期，講學期（例如 1141）我可以只列那個學期")
    return "\n".join(lines)


def submission_card(detail: dict[str, Any], entry: dict[str, Any], now: datetime,
                    existing_files: Optional[list[str]] = None) -> dict[str, Any]:
    """「我要交這份作業」的卡片。能交才有選檔案的按鈕（kind eeclass_submit），不能交就只說原因。

    這個卡片本身什麼都不會送出：畫面上要選檔案、看過摘要、按「確定繳交」才會交。"""
    due = entry.get("due")
    blocked = ""
    if entry["submitted"]:
        blocked = "你已經繳交過這份作業了，要修改請到 ee-class 的「檢視 / 修改我的作業」。"
    elif detail.get("draft") and not detail["my_report_url"]:
        blocked = DRAFT_MESSAGE
    elif detail["leader_only"]:
        blocked = "這是小組作業，只有組長能繳交，請組長到 ee-class 交。"
    elif not detail["can_submit"] and not detail.get("draft"):
        blocked = "這份作業現在不能繳交（還沒開放或已經截止）。"
    draft = bool(detail.get("draft")) and not blocked
    return {
        "kind": "eeclass_submit", "title": _clean(entry["title"]), "course": _short(entry["course"]),
        "homework_id": detail["id"], "due": _due_text(due, now) if due else detail["due_day"],
        "late_allowed": detail["late_allowed"], "blocked": blocked, "url": detail.get("url", ""),
        # 草稿：ee-class 上已經有一份編輯中、還沒繳交的作業，選的檔案會加進去一起交。existing_files 是裡面現有的附件，
        # None 是讀不到
        "draft": draft, "existing_files": existing_files if draft else [],
    }
