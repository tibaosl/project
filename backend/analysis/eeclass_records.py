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
