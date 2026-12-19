"""總覽頁（登入後的首頁）：畢業進度跟其他狀態的一行摘要（2026-12-19 加的）。純函式，不呼叫模型。

「這週要處理」用的是 reminders.build_reminders 的結果（前端另外問 /api/reminders），這裡只整理它沒有的：
- 畢業進度：畢業總學分 + 沒完成的條件，來自 graduation_check.build_graduation_check（跟「我能畢業嗎」同一份）。
- 其他狀態：成績（GPA、平均）、獎學金（符合幾項）、宿舍報修、活動，一項一行，附一個可以點的問題。
資料是登入後在背景準備的（agent/reminder_prep.py），還沒準備好的部分記在 loading，前端過幾秒再問一次。
"""

from datetime import datetime
from typing import Any, Iterable, Optional

from backend.analysis import eeclass_records
from backend.analysis.reminders import ASK_AGENDA, ASK_REPAIRS, ASK_SCHOLARSHIPS

MAX_GAPS = 4
ASK_GRADUATION = "我能畢業嗎？"
ASK_GRADES = "我的成績怎麼樣？"

PART_LABELS = {"activities": "活動報名紀錄", "hours": "時數紀錄", "scholarships": "獎學金", "repairs": "宿舍報修", "eeclass": "ee-class 作業",
               "grades": "成績", "graduation": "畢業進度"}


def _gap_label(item: dict) -> str:
    """「差 10 學分」「差 1 門」這種一眼看得懂的缺口。審查表的條件寫成「還差 10 學分」就直接用。"""
    first = (item.get("lines") or [""])[0]
    return first.replace("還差", "差", 1) if first.startswith("還差") else (item.get("progress") or "還沒完成")


def graduation_summary(check: Optional[dict]) -> Optional[dict]:
    """畢業總檢的結果 → 總覽頁的畢業進度。沒資料是 None。"""
    if not check:
        return None
    items = check.get("items", [])
    total = next((i for i in items if i["title"] == "畢業總學分"), None)
    unfinished = [i for i in items if i["status"] != "done" and i is not total]
    gaps = []
    for item in unfinished[:MAX_GAPS]:
        asks = item.get("asks") or []
        gaps.append({
            "label": _gap_label(item), "title": item["title"],
            "detail": item.get("how") or "，".join(item.get("lines", [])[1:2]),
            "ask": asks[0]["question"] if asks else ASK_GRADUATION,
            "status": item["status"],
        })
    return {
        "can_graduate": bool(check.get("can_graduate")),
        "headline": check.get("headline", ""),
        "summary": check.get("summary", ""),
        "department": check.get("department", ""),
        "cohort": check.get("cohort", ""),
        "progress": total.get("progress") if total else "",
        "ratio": total.get("ratio") if total else None,
        "segments": [{"name": seg["name"], "credits": seg["credits"]} for seg in check.get("segments", [])],
        "gaps": gaps,
        "more": max(0, len(unfinished) - MAX_GAPS),
        "ask": ASK_GRADUATION,
    }


def _grades_row(grades: Optional[dict]) -> Optional[dict]:
    if not grades or grades.get("gpa") is None:
        return None
    parts = []
    if grades.get("average") is not None:
        parts.append(f"累計平均 {grades['average']}")
    if grades.get("credits"):
        parts.append(f"{grades['credits']} 學分")
    trend = grades.get("trend") or []
    if len(trend) >= 2 and trend[-1] != trend[-2]:
        parts.append("上學期" + ("進步" if trend[-1] > trend[-2] else "退步") + f" {abs(round(trend[-1] - trend[-2], 2))}")
    return {"key": "grades", "label": "成績", "value": f"GPA {grades['gpa']}", "detail": "，".join(parts),
            "tone": "", "ask": ASK_GRADES}


def _scholarship_row(eligible: Optional[list], near: Optional[list]) -> Optional[dict]:
    if eligible is None:
        return None
    names = [e.get("name", "") for e in eligible[:2] if e.get("name")]
    detail = "、".join(names)
    if near:
        detail += ("，" if detail else "") + f"另外 {len(near)} 項只差成績或排名"
    return {"key": "scholarships", "label": "獎學金", "value": f"{len(eligible)} 項符合", "detail": detail,
            "tone": "", "ask": ASK_SCHOLARSHIPS}


def _repair_row(items: list[dict], loaded: bool) -> Optional[dict]:
    if not loaded:
        return None
    if not items:
        return {"key": "repairs", "label": "宿舍報修", "value": "沒有未完成的", "detail": "", "tone": "", "ask": ASK_REPAIRS}
    first = items[0]
    return {"key": "repairs", "label": "宿舍報修", "value": f"{len(items)} 件還沒完成",
            "detail": first.get("title", ""), "tone": "warn", "ask": ASK_REPAIRS}


def _eeclass_row(homework: Optional[list], now: datetime) -> Optional[dict]:
    if homework is None:
        return None
    open_work = eeclass_records.split_homework(homework, now)["open"]
    if not open_work:
        return {"key": "eeclass", "label": "ee-class", "value": "作業都交了", "detail": "", "tone": "",
                "ask": eeclass_records.ASK_TODO}
    first = open_work[0]
    soon = (first["due"].date() - now.date()).days <= 2
    return {"key": "eeclass", "label": "ee-class", "value": f"{len(open_work)} 份作業還沒交",
            "detail": f"最近的是「{first['title']}」，{first['due']:%m/%d} 截止", "tone": "warn" if soon else "",
            "ask": eeclass_records.ASK_TODO}


def _activity_row(items: list[dict], loaded: bool) -> Optional[dict]:
    if not loaded:
        return None
    if not items:
        return {"key": "activities", "label": "活動", "value": "這週沒有", "detail": "", "tone": "", "ask": ASK_AGENDA}
    first = items[0]
    return {"key": "activities", "label": "活動", "value": f"這週 {len(items)} 場",
            "detail": f"{first.get('when', '')} {first.get('title', '')}".strip(), "tone": "", "ask": ASK_AGENDA}


def build_overview(
    now: datetime,
    reminders: dict,
    logged_in: bool,
    graduation: Optional[dict] = None,
    grades: Optional[dict] = None,
    scholarships: Optional[list] = None,
    near_scholarships: Optional[list] = None,
    registrations: Optional[list] = None,
    repairs: Optional[list] = None,
    eeclass_homework: Optional[list] = None,
    loading: Iterable[str] = (),
    failed: Iterable[str] = (),
    **_: Any,
) -> dict:
    """reminders：reminders.build_reminders 的結果（活動、報修的摘要從它的 items 取，格式一致）。"""
    loading, failed = list(loading), list(failed)
    items = reminders.get("items", [])
    rows = [
        _grades_row(grades),
        _eeclass_row(eeclass_homework, now),
        _scholarship_row(scholarships, near_scholarships),
        _repair_row([i for i in items if i["kind"] == "repair"], repairs is not None),
        _activity_row([i for i in items if i["kind"] == "activity"], registrations is not None),
    ]
    return {
        "logged_in": logged_in,
        "status": "loading" if logged_in and loading else "ready",
        "loading": [PART_LABELS[p] for p in loading if logged_in],
        "failed": [PART_LABELS[p] for p in failed if logged_in],
        "updated": now.strftime("%H:%M"),
        "graduation": graduation_summary(graduation) if logged_in else None,
        "statuses": [row for row in rows if row] if logged_in else [],
    }
