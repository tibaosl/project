"""展示前檢查離線模式：每一題展示用的問題會走到哪裡（python -m backend.demo_check）。

不呼叫 OpenAI，也不登入（要登入的問題只確認規則選得到哪個工具，真的查資料要登入後在網頁上試一次）。
`--live` 另外實際查不用登入的功能（課程搜尋、校曆），要連到學校網站。
標準答案、離線配對規則或選工具規則改了之後再跑一次，每一題都要是「OK」。
"""

import argparse
import asyncio
import os
import sys

from backend.agent import offline_router

# (問題, 需要登入, 預期)：預期是工具名稱，或 "標準答案"（離線配得到標準答案）
DEMO_QUESTIONS: list[tuple[str, bool, str]] = [
    # 不用登入，法規與校園生活（標準答案）
    ("補辦學生證要多少錢？", False, "標準答案"),
    ("宿舍可以放除濕機嗎？", False, "標準答案"),
    ("學校有哪些餐廳？", False, "標準答案"),
    ("週末在學校可以去哪裡吃東西？", False, "標準答案"),
    ("學生生病要怎麼請假？", False, "標準答案"),
    ("導師密碼是什麼？", False, "標準答案"),
    ("學士服在哪借？", False, "標準答案"),
    ("機車通行證要怎麼申請？", False, "標準答案"),
    # 不用登入，學校網站的公開資料
    ("幫我找日文課", False, "search_course_catalog"),
    ("機器學習概論的評分方式是什麼？", False, "get_course_syllabus"),
    ("期中考是什麼時候？", False, "get_campus_calendar"),
    # 要登入的個人功能
    ("我能畢業嗎？", True, "check_my_graduation"),
    ("我的成績怎麼樣？", True, "get_my_academic_analysis"),
    ("我想拿 GPA 3.5，剩下的課要考幾分？", True, "estimate_my_gpa"),
    ("有哪些獎學金適合我？", True, "recommend_scholarships_for_me"),
    ("我這學期的課表", True, "get_my_schedule"),
    ("我這週有什麼事？", True, "get_my_agenda"),
    ("我的學習護照時數還差多少？", True, "get_my_hours_dashboard"),
    ("我報名了哪些活動？", True, "get_my_registered_activities"),
    ("我的宿舍報修處理得怎麼樣？", True, "check_dorm_repairs"),
    ("我有哪些作業還沒交？", True, "check_eeclass"),
    ("ee-class 最近有什麼新公告？", True, "check_eeclass"),
    ("我要交作業 1", True, "prepare_homework_submission"),
    ("作業 1 的檔案可以下載嗎？", True, "check_eeclass"),
    ("幫我匯出行事曆", True, "export_calendar_file"),
]


def check(question: str, expected: str, catalog: list) -> tuple[bool, str]:
    picked = offline_router.route(question)
    if expected == "標準答案":
        if picked is not None:
            return False, f"被規則選成 {picked[0]}，不是法規問答"
        from backend.rag import academic_agent, offline_search

        found = offline_search.match_standard(question, catalog, academic_agent.mentioned_units(question))
        return (True, f"標準答案 {found.id}") if found else (False, "配不到標準答案（會改列文件原文）")
    if picked is None:
        return False, "規則選不到工具（會走法規問答）"
    return (picked[0] == expected), f"{picked[0]} {picked[1]}"


async def live_check() -> None:
    """實際查不用登入的功能，確認學校網站連得上。"""
    from backend.agent.agent_tools import build_tools

    tools = {t.name: t for t in build_tools("", "", "無")}
    for question, logged_in, expected in DEMO_QUESTIONS:
        if logged_in or expected == "標準答案":
            continue
        name, args = offline_router.route(question)
        result = await tools[name].ainvoke(args)
        text = str(result.get("content", ""))
        print(f"  [{name}] {question} -> {len(text)} 字：{text[:60].replace(chr(10), ' ')}")


def main() -> int:
    os.environ.setdefault("OPENAI_API_KEY", "offline-not-used")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true", help="另外實際查不用登入的功能（要連到學校網站）")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    from backend.rag import academic_agent

    catalog = academic_agent.get_catalog()
    failed = 0
    for question, logged_in, expected in DEMO_QUESTIONS:
        ok, detail = check(question, expected, catalog)
        failed += not ok
        print(f"{'OK  ' if ok else '失敗'} {'（登入）' if logged_in else '        '}{question}  ->  {detail}")
    print(f"\n{len(DEMO_QUESTIONS) - failed}/{len(DEMO_QUESTIONS)} 題 OK")
    if args.live:
        print("\n實際查詢（不用登入的功能）：")
        asyncio.run(live_check())
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
