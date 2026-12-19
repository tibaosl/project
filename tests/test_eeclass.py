"""ee-class 的解析跟回答整理。頁面是照真實頁面的結構自己寫的假資料，不含任何真實的課程或人。"""

from datetime import datetime

import pytest

from backend.analysis import eeclass_records, reminders
from backend.ncu import eeclass

NOW = datetime(2026, 12, 19, 18, 0)

DASHBOARD = """
<a href="/course/101"></a><a href="/course/101">資料結構 Data Structures</a>
<a href="/course/102"></a><a href="/course/102">日文(二) Japanese II</a>
<a href="/course/homework/9">不是課程</a><a href="/dashboard">儀表板</a>
"""

EVENTS = """
<table id="recentEventTable"><thead><tr><th>標題</th><th>來源</th><th>期限</th></tr></thead><tbody>
<tr><td><a href="/course/homework/1"><span class="text">期末作業</span></a></td>
    <td><a href="/course/101"><span class="text">資料結構 Data Structures</span></a></td>
    <td><div title="2026-12-21 23:59:59">2026-12-21</div></td></tr>
<tr><td><a href="/course/exam/5"><span class="text">期末考</span></a></td>
    <td><a href="/course/101"><span class="text">資料結構 Data Structures</span></a></td>
    <td><div title="2026-12-25 10:00:00">2026-12-25</div></td></tr>
<tr><td><a href="/assessment/3515/?courseId=102&amp;_lock=courseId">自我評估問卷</a></td>
    <td><a href="/course/102">日文(二) Japanese II</a></td>
    <td><div title="2027-01-30 23:30:59">2027-01-30</div></td></tr>
</tbody></table>
"""


def homework_row(n, title, opens, due, submitted, score):
    check = '<span class="fa-check"></span>' if submitted else ""
    return (f'<tr><td>{n}</td><td><a href="/course/homework/{n}" title="{title}"><span class="text">{title}</span></a></td>'
            f'<td></td><td></td><td>{opens}</td><td>{due}</td><td>{check}</td><td>{score}</td><td></td></tr>')


HOMEWORK = ('<table id="homeworkListTable"><thead><tr><th>項次</th><th>名稱</th><th></th><th>分組作業</th><th>開放繳交</th>'
            '<th>期限</th><th>繳交</th><th>分數</th><th>評語</th></tr></thead><tbody>'
            + homework_row(1, "作業 1", "10-01 00:00", "10-08 23:59", True, "95")
            + homework_row(2, "期末作業", "12-10 00:00", "12-21 23:59", False, "-")
            + homework_row(3, "補交作業", "12-01 00:00", "12-15 23:59", False, "-")
            + homework_row(4, "報告", "12-10 00:00", "12-30 23:59", True, "尚未批改")
            + homework_row(5, "還沒開放", "12-28 00:00", "01-05 23:59", False, "-")
            + "</tbody></table>")

BULLETINS = """
<table id="bulletinMgrTable"><thead><tr><th>項次</th><th>標題</th><th>課程</th><th>公告日期</th></tr></thead><tbody>
<tr><td>1</td><td><a class="fs-bulletin-item" href="####" data-modal-title="期末考提醒"
   data-url="/bulletin/content/?id=7&amp;pageId=course.101&amp;ajaxAuth=abc"><span class="text">期末考提醒</span></a>
   <div class="fs-hint">人氣 (5), 公告日期: 2026-12-18 by 王老師</div></td>
   <td><a href="/course/101">資料結構 Data Structures</a></td><td>2026-12-18</td></tr>
</tbody></table>
"""

BULLETIN_CONTENT = ('<body><div class="modal-iframe-ext2">人氣: 6, 公告日期 12-18</div>'
                    '<div class="bulletin-content"><div>各位同學好：</div><div><br /></div>'
                    '<div>期末考 12/25 10:00 在 A101，請帶學生證。</div></div></body>')

MATERIALS = """
<table id="materialListTable"><thead><tr><th>項次</th><th>標題</th><th>發表人</th><th>人氣</th><th>討論</th><th>更新時間</th></tr></thead><tbody>
<tr><td>1</td><td><a href="/media/doc/9"><span class="text">第十週投影片</span></a></td><td>王老師</td><td>10</td><td>0</td><td>12-10</td></tr>
</tbody></table>
"""


def test_parse_courses_takes_named_course_links_only():
    assert eeclass.parse_courses(DASHBOARD) == [
        {"id": "101", "name": "資料結構 Data Structures"}, {"id": "102", "name": "日文(二) Japanese II"}]


def test_parse_events_reads_kind_course_and_full_deadline():
    events = eeclass.parse_events(EVENTS)
    assert [(e["title"], e["kind"], e["course_id"]) for e in events] == [
        ("期末作業", "作業", "101"), ("期末考", "考試", "101"), ("自我評估問卷", "問卷", "102")]
    assert events[0]["due"] == datetime(2026, 12, 21, 23, 59, 59)


def test_parse_events_without_table_is_an_error_not_empty():
    with pytest.raises(RuntimeError):
        eeclass.parse_events("<html><body>網站改版了</body></html>")


def test_parse_homework_list_reads_status_and_infers_year():
    rows = eeclass.parse_homework_list(HOMEWORK, NOW)
    assert [(r["title"], r["submitted"], r["score"]) for r in rows] == [
        ("作業 1", True, "95"), ("期末作業", False, ""), ("補交作業", False, ""), ("報告", True, "尚未批改"), ("還沒開放", False, "")]
    assert rows[1]["due"] == datetime(2026, 12, 21, 23, 59)
    assert rows[4]["due"] == datetime(2027, 1, 5, 23, 59)  # 跨年：1 月是明年


def test_parse_bulletins_and_content():
    rows = eeclass.parse_bulletins(BULLETINS)
    assert rows[0]["title"] == "期末考提醒" and rows[0]["course_id"] == "101"
    assert rows[0]["author"] == "王老師" and rows[0]["date"] == "2026-12-18"
    assert rows[0]["content_url"].endswith("/bulletin/content/?id=7&pageId=course.101&ajaxAuth=abc")
    assert eeclass.parse_bulletin_content(BULLETIN_CONTENT) == "各位同學好：\n期末考 12/25 10:00 在 A101，請帶學生證。"


def test_parse_materials():
    rows = eeclass.parse_materials(MATERIALS)
    assert rows[0]["title"] == "第十週投影片" and rows[0]["updated"] == "12-10"


def _homework():
    rows = eeclass.parse_homework_list(HOMEWORK, NOW)
    return [{**row, "course": "資料結構 Data Structures", "course_id": "101"} for row in rows]


def test_split_homework_separates_open_overdue_and_not_yet_open():
    parts = eeclass_records.split_homework(_homework(), NOW)
    assert [w["title"] for w in parts["open"]] == ["期末作業"]
    assert [w["title"] for w in parts["overdue"]] == ["補交作業"]
    assert [w["title"] for w in parts["graded"]] == ["作業 1"]
    assert [w["title"] for w in parts["submitted"]] == ["報告"]


def test_answer_todo_lists_unsubmitted_with_days_left_and_other_events():
    text = eeclass_records.answer_todo(_homework(), eeclass.parse_events(EVENTS), NOW)
    assert "**期末作業**（資料結構）：12/21（一） 23:59，還剩 2 天" in text
    assert "期末考" in text and "考試" in text and "自我評估問卷" in text
    assert "補交作業" in text and "老師決定" in text
    assert "\n\n過了截止能不能補交" in text  # 空一行，不然會接在清單最後一項後面
    assert "作業 1" not in text and "還沒開放" not in text
    assert "；" not in text and ";" not in text


def test_answer_todo_filters_by_course_and_reports_empty():
    assert "沒有還沒交的作業" in eeclass_records.answer_todo(_homework(), [], NOW, "日文")
    assert "期末作業" in eeclass_records.answer_todo(_homework(), [], NOW, "資料")


def test_answer_todo_mentions_courses_that_failed_to_load():
    text = eeclass_records.answer_todo(_homework(), [], NOW, failed=["日文(二) Japanese II"])
    assert "沒有讀到這幾門課的作業：日文(二)" in text


def test_answer_grades_shows_scores_and_ungraded_count():
    text = eeclass_records.answer_grades(_homework())
    assert "資料結構：作業 1 95" in text and "還沒批改的有 1 份" in text


def test_answer_announcements_with_body_excerpt():
    bulletins = eeclass.parse_bulletins(BULLETINS)
    bodies = {bulletins[0]["content_url"]: "各位同學好：\n期末考 12/25 10:00 在 A101，請帶學生證。 https://example.com/x"}
    text = eeclass_records.answer_announcements(bulletins, bodies)
    assert "**期末考提醒**（資料結構，2026-12-18，王老師）" in text
    assert "期末考 12/25 10:00 在 A101" in text and "https://" not in text
    assert "沒有公告" in eeclass_records.answer_announcements(bulletins, {}, "日文")


def test_answer_materials_links_to_files():
    text = eeclass_records.answer_materials(eeclass.parse_materials(MATERIALS))
    assert "[第十週投影片](https://ncueeclass.ncu.edu.tw/media/doc/9)" in text


def test_course_matching_ignores_case_and_spacing():
    assert eeclass_records.course_matches("data structures", "資料結構 Data Structures")
    assert eeclass_records.course_matches("", "任何課")
    assert not eeclass_records.course_matches("編譯器", "資料結構 Data Structures")


def test_homework_reminders_only_unsubmitted_within_a_week():
    items = eeclass_records.homework_reminders(_homework(), NOW, reminders._item)
    assert [(i["title"], i["when"], i["badge"]) for i in items] == [("期末作業", "還剩 2 天", "作業")]
    assert items[0]["ask"] == eeclass_records.ASK_TODO
    assert eeclass_records.homework_reminders(None, NOW, reminders._item) == []
