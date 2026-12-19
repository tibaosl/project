"""這學期的課表，從 ee-class 的課程代碼加選課系統的公開查詢頁拼出來（2026-12-20 加的）。

為什麼需要：課務系統（CourseMgr）的「本學期」是課務組設定的，12 月開始選下學期的課之後會跳到下學期
（本學期(1152)查無任何修課紀錄），現在在上的 115-1 就查不到了，個人課表原本會直接逾時失敗。
這裡改成：ee-class 儀表板列了這學期正在上的課（課程代碼連班別，例如 CE3007A，還有老師），
用課號去選課系統公開查詢頁（不用登入）找到那一班的上課時間跟教室，拼成跟課務系統一樣格式的課表。
整個流程只讀公開資料跟已經登入的 ee-class，不碰密碼、不呼叫模型。
"""

import asyncio
import re
from typing import Any, Optional

from backend.ncu import course_catalog, eeclass

# 節次代碼 -> (課表上的節次名稱, 時間)，名稱跟課務系統課表、前端課表的寫法一樣
PERIODS = {
    "1": ("第一節", "08:00-08:50"), "2": ("第二節", "09:00-09:50"), "3": ("第三節", "10:00-10:50"),
    "4": ("第四節", "11:00-11:50"), "Z": ("第Ｚ節", "12:00-12:50"), "5": ("第五節", "13:00-13:50"),
    "6": ("第六節", "14:00-14:50"), "7": ("第七節", "15:00-15:50"), "8": ("第八節", "16:00-16:50"),
    "9": ("第九節", "17:00-17:50"), "A": ("第Ａ節", "18:00-18:50"), "B": ("第Ｂ節", "19:00-19:50"),
    "C": ("第Ｃ節", "20:00-20:50"), "D": ("第Ｄ節", "21:00-21:50"),
}
DAY_NAMES = {"一": "星期一", "二": "星期二", "三": "星期三", "四": "星期四", "五": "星期五", "六": "星期六", "日": "星期日"}

# ee-class 的課程代碼：課號加班別，「CE3007A」是 CE3007 的 A 班，「CE3006*」是不分班（選課系統寫 CE3006-*）
_CODE_RE = re.compile(r"^([A-Z]{2,3}\d{3,4})([A-Z*]?)$")
_SLOT_RE = re.compile(r"([一二三四五六日])([0-9A-Za-z]+)")


def split_code(code: str) -> Optional[tuple[str, str]]:
    """"CE3007A" -> ("CE3007", "A")。看不出是課號加班別（導師班、社團）就是 None。"""
    match = _CODE_RE.match((code or "").strip().upper())
    return (match.group(1), match.group(2)) if match else None


def pick_class(results: list[dict[str, Any]], course_no: str, section: str) -> Optional[dict[str, Any]]:
    """從查詢結果挑出那一班。只認課號完全相同的，找不到就不猜（猜錯班會讓課表整個錯）。"""
    wanted = f"{course_no}-{section or '*'}"
    for course in results:
        if (course.get("course_no") or "").upper() == wanted:
            return course
    return None


def schedule_items(course: dict[str, Any]) -> list[dict[str, Any]]:
    """一門課的上課時間（「一789 三56」）展開成課表上每一節一筆，格式跟課務系統課表的解析結果一樣。"""
    lines = [course.get("course_no", ""), course.get("title", ""), "、".join(course.get("rooms") or [])]
    lines = [line for line in lines if line]
    items = []
    for day, periods in _SLOT_RE.findall(course.get("time") or ""):
        for code in periods.upper():
            if code not in PERIODS:
                continue
            name, span = PERIODS[code]
            items.append({"day": DAY_NAMES[day], "period": name, "time": span, "raw_content": "\n".join(lines),
                          "details": list(lines)})
    return items


def build_schedule(courses: list[dict[str, str]], catalog: dict[str, list[dict[str, Any]]]) -> tuple[list[dict], list[str]]:
    """courses：ee-class 的課（要有 code、name）。catalog：課號 -> 選課系統查到的班級。
    回傳（課表, 對不上班級的課名）。"""
    items: list[dict] = []
    missing: list[str] = []
    for course in courses:
        parts = split_code(course.get("code", ""))
        if parts is None:
            continue  # 導師班之類不是修的課
        found = pick_class(catalog.get(parts[0], []), *parts)
        if found is None:
            missing.append(course.get("name", ""))
            continue
        items.extend(schedule_items(found))
    order = {name: i for i, (name, _) in enumerate(PERIODS.values())}
    days = list(DAY_NAMES.values())
    items.sort(key=lambda item: (days.index(item["day"]), order[item["period"]]))
    return items, missing


async def fetch_term_schedule(session, semester: Optional[str] = None) -> list[dict[str, Any]]:
    """這學期的課表。ee-class 登入不了或讀不到課會丟錯，一門課都對不上是空的。"""
    semester = semester or course_catalog.current_term()
    courses = await eeclass.fetch_courses(session)
    numbers = sorted({parts[0] for c in courses if (parts := split_code(c.get("code", "")))})
    results = await asyncio.gather(
        *(asyncio.to_thread(course_catalog.search, number, semester) for number in numbers), return_exceptions=True)
    catalog = {}
    for number, result in zip(numbers, results):
        if isinstance(result, Exception):
            print(f"[課表] 查不到 {number} 的開課資料：{result}")
            continue
        catalog[number] = result.courses
    items, missing = build_schedule(courses, catalog)
    if missing:
        print(f"[課表] 這幾門課在選課系統 {semester} 找不到對應的班：{'、'.join(missing)}")
    return items
