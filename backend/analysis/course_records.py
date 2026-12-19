"""課程搜尋、課程綱要的回答整理（純函式，不呼叫模型）。

資料來自 backend/ncu/course_catalog.py（選課系統的公開查詢頁）。衝堂比對沿用 action_tools 的
filter_available_courses：學生的課表轉成已佔用時段，課程的時間轉成時段，有交集就是衝堂。
"""

from typing import Any, Optional

from backend.ncu.action_tools import filter_available_courses, parse_course_time_slots
from backend.ncu.course_catalog import SYLLABUS_FIELDS, semester_label

# 一次最多列幾門課，再多模型讀起來也很雜，請使用者加關鍵字
LIST_LIMIT = 40
# 課程綱要每個欄位最多留幾個字
SYLLABUS_FIELD_LIMIT = 700
# 一次最多展開幾門課的綱要
SYLLABUS_COURSE_LIMIT = 3


def course_line(course: dict[str, Any]) -> str:
    """一門課一行：流水號 | 課號 | 課名 | 老師 | 學分 | 時間教室 | 必選修 | 名額。"""
    title = f"**{course['title']}**"
    english = course.get("english_title", "")
    if english and english.lower() != course["title"].lower():
        title += f"（{english}）"
    place = course["time"] or "時間未定"
    if course.get("rooms"):
        place += " " + "、".join(course["rooms"])
    parts = [
        course["serial"],
        course["course_no"],
        title,
        course["teacher"] or "老師未定",
        f"{course['credits']} 學分" if course["credits"] else "學分未定",
        place,
        course["required"] or "必選修未定",
    ]
    if course.get("capacity"):
        parts.append(f"名額 {course['capacity']}")
    line = "- " + " | ".join(parts)
    note = course.get("note", "")
    if note:
        line += f"（{note[:40]}）"
    return line


def _list_lines(courses: list[dict[str, Any]]) -> list[str]:
    lines = [course_line(c) for c in courses[:LIST_LIMIT]]
    if len(courses) > LIST_LIMIT:
        lines.append(f"- 還有 {len(courses) - LIST_LIMIT} 門沒列出，請換更精確的關鍵字（課名、老師、課號）。")
    return lines


def answer_search(
    keyword: str,
    semester: str,
    courses: list[dict[str, Any]],
    truncated: bool = False,
    occupied_slots: Optional[set[str]] = None,
    notes: Optional[list[str]] = None,
) -> str:
    """搜尋結果。occupied_slots 不是 None 時分成「不衝堂」「衝堂」兩段。"""
    label = semester_label(semester) or "選課系統預設的學期"
    if not courses:
        return (
            f"{label}找不到跟「{keyword}」有關的課程。關鍵字可以是課名、課號或老師的名字，"
            "一次只能放一個詞（例如「日文」，不要寫「日文 王中成」），也可以換個學期再找。"
        )

    head = f"**「{keyword}」的搜尋結果（{label}）**" if keyword else f"**{label}的開課**"
    out = [head, ""]
    if occupied_slots is not None:
        available, conflicted = filter_available_courses(courses, occupied_slots)
        out.append(f"跟你現在的課表比對：不衝堂 {len(available)} 門，衝堂 {len(conflicted)} 門。")
        out.append("")
        if available:
            out.append("**不衝堂：**")
            out.extend(_list_lines(available))
            out.append("")
        if conflicted:
            out.append("**衝堂（跟你已經有的課時間重疊）：**")
            for course in conflicted[: LIST_LIMIT // 2]:
                clash = sorted(parse_course_time_slots(course["time"]) & occupied_slots)
                out.append(course_line(course) + f"（衝堂的時段：{'、'.join(clash)}）")
            if len(conflicted) > LIST_LIMIT // 2:
                out.append(f"- 還有 {len(conflicted) - LIST_LIMIT // 2} 門衝堂的沒列出。")
            out.append("")
    else:
        out.append(f"共 {len(courses)} 門{'以上' if truncated else ''}。")
        out.append("")
        out.extend(_list_lines(courses))
        out.append("")

    if truncated:
        out.append("結果太多只讀了前面幾頁，請換更精確的關鍵字（課名、老師、課號）。")
        out.append("")
    for note in notes or []:
        out.append(note)
    return "\n".join(out).strip()


def pick_courses(courses: list[dict[str, Any]], teacher: str = "") -> list[dict[str, Any]]:
    """有指定老師就只留那位老師的班。"""
    teacher = (teacher or "").strip()
    if not teacher:
        return courses
    return [c for c in courses if teacher in c["teacher"]]


def candidate_lines(courses: list[dict[str, Any]], limit: int = 8) -> str:
    """符合的課太多、要使用者指定哪一門時列出來。"""
    lines = [f"- {c['serial']} {c['title']}（{c['teacher'] or '老師未定'}，{c['time'] or '時間未定'}）" for c in courses[:limit]]
    if len(courses) > limit:
        lines.append(f"- 還有 {len(courses) - limit} 門…")
    return "\n".join(lines)


def answer_syllabus(course: dict[str, Any], semester: str, syllabus: dict[str, str]) -> str:
    """一門課的綱要。"""
    head = f"### {course['title']}（{course['serial']}，{course['course_no']}，{course['teacher'] or '老師未定'}，{semester_label(semester)}）"
    if not syllabus:
        return f"{head}\n\n這門課還沒有填課程綱要。"
    parts = [head, ""]
    for name in SYLLABUS_FIELDS:
        body = syllabus.get(name)
        if not body:
            continue
        if len(body) > SYLLABUS_FIELD_LIMIT:
            body = body[:SYLLABUS_FIELD_LIMIT].rstrip() + "…"
        parts.append(f"**{name}**\n{body}\n")
    return "\n".join(parts).strip()
