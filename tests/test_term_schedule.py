"""這學期的課表（ee-class 課程代碼加選課系統公開查詢頁）。假資料，不含真實的課程或人。"""

import asyncio

import pytest

from backend.ncu import eeclass, term_schedule
from backend.ncu.action_tools import NoCoursesRecordedError, build_schedule_occupied_slots, parse_ncu_schedule_table
from backend.analysis import agenda

DASHBOARD = """
<li><a href="/course/1"></a><a href="/course/1">資料結構 Data Structures</a>
  <div class='fs-hint'><div>老師: 王老師</div><div>代碼: CS2001B</div></div></li>
<li><a href="/course/2">日文(二) Japanese II</a>
  <div class='fs-hint'><div>代碼: LN0027C</div></div></li>
<li><a href="/course/3">沒有代碼的課</a></li>
<li><a href="/course/4">不分班的課</a>
  <div class='fs-hint'><div>代碼: CS3006*</div></div></li>
"""


def test_parse_courses_reads_code_without_borrowing_the_next_courses():
    assert eeclass.parse_courses(DASHBOARD) == [
        {"id": "1", "name": "資料結構 Data Structures", "code": "CS2001B"},
        {"id": "2", "name": "日文(二) Japanese II", "code": "LN0027C"},
        {"id": "3", "name": "沒有代碼的課"},
        {"id": "4", "name": "不分班的課", "code": "CS3006*"},
    ]


def test_split_code():
    assert term_schedule.split_code("CE3007A") == ("CE3007", "A")
    assert term_schedule.split_code("CE3006*") == ("CE3006", "*")
    assert term_schedule.split_code("LN0027C") == ("LN0027", "C")
    assert term_schedule.split_code("導師班") is None
    assert term_schedule.split_code("") is None


def _catalog_course(no, title, time, rooms=("A-101",)):
    return {"course_no": no, "title": title, "time": time, "rooms": list(rooms)}


def test_build_schedule_picks_the_right_class_and_expands_periods():
    courses = [{"id": "1", "name": "資料結構", "code": "CS2001B"}, {"id": "2", "name": "不分班", "code": "CS3006*"},
               {"id": "3", "name": "導師班", "code": "CS001J"}, {"id": "4", "name": "找不到", "code": "XX9999A"}]
    catalog = {
        "CS2001": [_catalog_course("CS2001-A", "資料結構", "一234"), _catalog_course("CS2001-B", "資料結構", "三789 五ABC")],
        "CS3006": [_catalog_course("CS3006-*", "編譯器", "四567", ("S5-618",))],
        "XX9999": [_catalog_course("XX9999-B", "別班", "一1")],  # 班別不同，不能猜
    }
    items, missing = term_schedule.build_schedule(courses, catalog)
    assert missing == ["導師班", "找不到"]  # 對不上班級的不猜，也不會讓整張課表失敗
    slots = [(i["day"], i["period"]) for i in items]
    assert slots == [("星期三", "第七節"), ("星期三", "第八節"), ("星期三", "第九節"),
                     ("星期四", "第五節"), ("星期四", "第六節"), ("星期四", "第七節"),
                     ("星期五", "第Ａ節"), ("星期五", "第Ｂ節"), ("星期五", "第Ｃ節")]
    first = items[0]
    assert first["time"] == "15:00-15:50" and first["details"] == ["CS2001-B", "資料結構", "A-101"]


def test_schedule_works_with_agenda_and_conflict_check():
    items, _ = term_schedule.build_schedule(
        [{"id": "1", "name": "x", "code": "CS2001B"}], {"CS2001": [_catalog_course("CS2001-B", "資料結構", "三789 五ABC")]})
    blocks = agenda.classes_on(items, 2)  # 星期三
    assert [(b["time"], b["title"]) for b in blocks] == [("15:00-17:50", "資料結構")]
    assert build_schedule_occupied_slots(items) == {"三7", "三8", "三9", "五A", "五B", "五C"}


class FakePage:
    def __init__(self, count, body):
        self._count, self._body = count, body

    def locator(self, selector):
        page = self

        class Loc:
            async def count(self):
                return page._count
        return Loc()

    async def evaluate(self, script):
        return self._body

    async def wait_for_selector(self, selector, timeout=0):
        raise AssertionError("沒有表格時不該空等 10 秒")


def test_empty_course_page_is_reported_at_once_not_after_a_timeout():
    page = FakePage(0, "功能選單\n\t本學期(1152)查無任何修課紀錄!\n版權所有")
    with pytest.raises(NoCoursesRecordedError) as error:
        asyncio.run(parse_ncu_schedule_table(page))
    assert error.value.semester == "1152"
