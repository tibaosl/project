"""選課系統公開課程查詢（course_catalog、course_records、agent 的兩個課程工具）。

全部用假的 HTML，不打網路。HTML 的結構是 2026-12-19 看過 cis.ncu.edu.tw 的查詢結果頁寫的。
"""

import asyncio
import os
from datetime import date

import pytest

os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

from backend.analysis import course_records  # noqa: E402
from backend.ncu import course_catalog as cc  # noqa: E402


def _row(serial, course_no, title, english, teacher, credits, time_cell, required="選修", capacity="50", semester="1152"):
    return f"""
<tr class="odd">
<td>{serial}<br/>{course_no}</td>
<td>{title}
    <br/>
<span class="engclass">{english}</span>
<span class="notice"><br/>大學部課程。</span>
<span class="descript"><br/> [密碼卡:部份使用] </span>
</td>
<td>
        {teacher}<br/> <br/>
</td>
<td>{credits}</td>
<td><span class="classtime">{time_cell}<br/> </span></td>
<td>{required}</td>
<td>半</td>
<td>{capacity}</td>
<td><a href="javascript:void(0);" onclick="javascript:open_limit('/Course/main/query/byKeywords?limit=1&amp;semester={semester}');">分發條件</a></td>
<td><a href="javascript:void(0);" onclick="javascript:open_outline('/Course/main/query/byKeywords?serialNo={serial}&amp;outline={int(serial)}&amp;semester={semester}');">課程綱要</a></td>
</tr>"""


def _page(rows, last_page=1, param="d-49489-p"):
    pager = ""
    if last_page > 1:
        links = ", ".join(
            f'<a href="/Course/main/query/byKeywords;jsessionid=ABC?keyword=x&amp;{param}={n}&amp;query=Search" title="Go to page {n}">{n}</a>'
            for n in range(2, last_page + 1)
        )
        pager = f'<div class="pagelinks"><strong>1</strong>, {links}</div>'
    header = "<tr><th>流水號 課號-班別</th><th>課程名稱/備註</th><th>授課教師</th><th>學分</th><th>時間</th><th>必選修</th><th>全半</th><th>人數</th><th>條件</th><th>綱要</th></tr>"
    return f'<html><body><form id="myform"></form><table class="t6">{header}{"".join(rows)}</table>{pager}</body></html>'


class _Response:
    status_code = 200

    def __init__(self, text):
        self.text = text


# ---------- 學期 ----------

def test_current_term_follows_the_academic_year():
    assert cc.current_term(date(2026, 12, 19)) == "1151"
    assert cc.current_term(date(2027, 1, 10)) == "1151"  # 1 月還是上學期
    assert cc.current_term(date(2027, 3, 1)) == "1152"
    assert cc.current_term(date(2026, 9, 1)) == "1151"


def test_parse_semester_accepts_common_spellings():
    today = date(2026, 12, 19)
    assert cc.parse_semester("115-1", today) == "1151"
    assert cc.parse_semester("1152", today) == "1152"
    assert cc.parse_semester("115學年度第2學期", today) == "1152"
    assert cc.parse_semester("本學期", today) == "1151"
    assert cc.parse_semester("", today) is None
    assert cc.parse_semester("下個月", today) is None


def test_semester_label():
    assert cc.semester_label("1152") == "115 學年度第 2 學期"


# ---------- 時間欄 ----------

@pytest.mark.parametrize(
    "cell, slots, rooms",
    [
        ("一234/TR-A001 (教研大樓-A001 )", "一234", ["TR-A001"]),  # 目前開放選課的學期的寫法
        ("Mon234/TR-A001", "一234", ["TR-A001"]),  # 過去學期的寫法
        ("Wed56/S5-617 Wed7/S5-606", "三56 三7", ["S5-617", "S5-606"]),
        ("ThuBC/O-122", "四BC", ["O-122"]),
        ("Tue89A/*-***", "二89A", []),
        ("Mon6/*-台5 * Mon7/台-5 * Mon8/台5-", "一6 一7 一8", []),
        ("", "", []),
    ],
)
def test_normalize_time_gives_chinese_weekdays(cell, slots, rooms):
    assert cc.normalize_time(cell) == (slots, rooms)


def test_normalized_time_works_with_the_conflict_filter():
    from backend.ncu.action_tools import parse_course_time_slots

    time_text, _ = cc.normalize_time("Wed56/S5-617 Wed7/S5-606")
    assert parse_course_time_slots(time_text) == {"三5", "三6", "三7"}


# ---------- 解析 ----------

def test_parse_results_reads_every_column_and_the_semester():
    html = _page([_row("00001", "LN0025-A", "日文(一)A", "Japanese(I) A", "王中成", "3", "一234/TR-A001 (教研大樓-A001 )")])
    courses, semester, pager = cc.parse_results(html)
    assert semester == "1152"
    assert pager == {"param": "", "last": 1}
    assert courses == [{
        "serial": "00001",
        "course_no": "LN0025-A",
        "title": "日文(一)A",
        "english_title": "Japanese(I) A",
        "teacher": "王中成",
        "credits": "3",
        "time": "一234",
        "rooms": ["TR-A001"],
        "required": "選修",
        "duration": "半",
        "capacity": "50",
        "note": "大學部課程。 [密碼卡:部份使用]",
        "outline_href": "/Course/main/query/byKeywords?serialNo=00001&outline=1&semester=1152",
    }]


def test_parse_results_reads_the_pager():
    html = _page([_row("00001", "A", "課", "c", "老師", "3", "一1/X")], last_page=4)
    _, _, pager = cc.parse_results(html)
    assert pager == {"param": "d-49489-p", "last": 4}


def test_parse_results_with_no_match_is_empty_not_an_error():
    courses, semester, _ = cc.parse_results(_page([]))
    assert courses == []


def test_parse_results_raises_when_the_page_layout_changes():
    with pytest.raises(cc.CatalogError):
        cc.parse_results("<html><body>維護中</body></html>")


def test_merge_duplicates_combines_times_and_rooms_of_the_same_serial():
    base = {"serial": "07014", "course_no": "CC0325-*", "title": "人工智慧與Python"}
    rows = [
        dict(base, time="一34", rooms=["E6-A209"]),
        dict(base, time="一34 三2", rooms=["E6-A209", "E6-A210"]),
        dict(base, serial="07015", time="二1", rooms=[]),
    ]
    merged = cc.merge_duplicates(rows)
    assert [c["serial"] for c in merged] == ["07014", "07015"]
    assert merged[0]["time"] == "一34 三2"
    assert merged[0]["rooms"] == ["E6-A209", "E6-A210"]


# ---------- 查詢（分頁、快取） ----------

@pytest.fixture(autouse=True)
def _clear_cache():
    cc._cache.clear()
    yield
    cc._cache.clear()


def test_search_reads_every_page_and_sends_the_semester_each_time(monkeypatch):
    sent = []
    pages = {
        1: _page([_row("00001", "A", "課一", "c1", "甲", "3", "一234/X", semester="1151")], last_page=3),
        2: _page([_row("00002", "B", "課二", "c2", "乙", "3", "Mon567/X", semester="1151")], last_page=3),
        3: _page([_row("00003", "C", "課三", "c3", "丙", "2", "二12/X", semester="1151")], last_page=3),
    }

    def fake_get(params):
        sent.append(dict(params))
        return _Response(pages[int(params.get("d-49489-p", 1))])

    monkeypatch.setattr(cc, "_get", fake_get)
    monkeypatch.setattr(cc.time, "sleep", lambda s: None)
    result = cc.search("課", "1151")
    assert [c["serial"] for c in result.courses] == ["00001", "00002", "00003"]
    assert result.semester == "1151"
    assert result.truncated is False
    # 分頁連結不帶學期，每一頁都要自己帶
    assert all(p["year"] == "115" and p["fall_spring"] == "1" and p["keyword"] == "課" for p in sent)
    assert [p.get("d-49489-p") for p in sent] == [None, "2", "3"]


def test_search_stops_at_the_page_limit(monkeypatch):
    def fake_get(params):
        n = int(params.get("d-49489-p", 1))
        return _Response(_page([_row(f"{n:05d}", "A", "課", "c", "老師", "3", "一1/X")], last_page=50))

    monkeypatch.setattr(cc, "_get", fake_get)
    monkeypatch.setattr(cc.time, "sleep", lambda s: None)
    result = cc.search("")
    assert len(result.courses) == cc.MAX_PAGES
    assert result.truncated is True


def test_search_caches_for_a_few_minutes(monkeypatch):
    calls = []

    def fake_get(params):
        calls.append(params)
        return _Response(_page([_row("00001", "A", "課", "c", "老師", "3", "一1/X")]))

    monkeypatch.setattr(cc, "_get", fake_get)
    cc.search("課")
    cc.search("課")
    assert len(calls) == 1
    cc.search("課", "1151")  # 不同學期不能共用
    assert len(calls) == 2


# ---------- 課程綱要 ----------

def test_fetch_syllabus_uses_the_link_from_the_result_row(monkeypatch):
    # 網站的 outline= 是流水號去掉前導 0，自己組錯會拿到流水號 1 的日文課綱要
    sent = []
    monkeypatch.setattr(cc, "_get", lambda params: sent.append(dict(params)) or _Response("<div>課程目標</div><div>學會</div>"))
    assert cc.fetch_syllabus("/Course/main/query/byKeywords?serialNo=09055&outline=9055&semester=1152") == {"課程目標": "學會"}
    assert sent == [{"serialNo": "09055", "outline": "9055", "semester": "1152"}]
    assert cc.fetch_syllabus("") == {}


def test_parse_syllabus_keeps_only_the_useful_fields():
    html = """<html><body><script>var x=1;</script>
    <h1>課程綱要</h1>
    <div>學期</div><div>1151</div>
    <div>課程目標</div><div>學會五十音。</div>
    <div>授課內容</div><div>第1課到第5課。</div>
    <div>自編教材比例</div><div>50</div>
    <div>評量配分比重</div><div>期中考30％</div><div>期末考30％</div>
    <div>辦公時間</div><div>無</div>
    <div>系所核心能力</div><div>語言溝通</div>
    </body></html>"""
    syllabus = cc.parse_syllabus(html)
    assert syllabus["課程目標"] == "學會五十音。"
    assert syllabus["評量配分比重"] == "期中考30％\n期末考30％"
    assert "自編教材比例" not in syllabus and "語言溝通" not in " ".join(syllabus.values())


# ---------- 回答整理 ----------

def _course(serial, title, time, teacher="老師"):
    return {
        "serial": serial, "course_no": f"X{serial}", "title": title, "english_title": "", "teacher": teacher,
        "credits": "3", "time": time, "rooms": ["A-1"], "required": "選修", "duration": "半", "capacity": "50", "note": "",
        "outline_href": f"/Course/main/query/byKeywords?serialNo={serial}&outline={int(serial)}&semester=1151",
    }


def test_answer_search_lists_courses_and_names_the_semester():
    text = course_records.answer_search("日文", "1152", [_course("00001", "日文(一)A", "一234")])
    assert "115 學年度第 2 學期" in text
    assert "**日文(一)A**" in text and "一234 A-1" in text
    assert "；" not in text and ";" not in text


def test_answer_search_splits_conflicts_with_the_schedule():
    courses = [_course("00001", "不衝堂的課", "二34"), _course("00002", "衝堂的課", "一23 四5")]
    text = course_records.answer_search("課", "1151", courses, occupied_slots={"一2", "一3", "五1"})
    assert "不衝堂 1 門，衝堂 1 門" in text
    assert text.index("**不衝堂：**") < text.index("不衝堂的課") < text.index("**衝堂（") < text.index("**衝堂的課**")
    assert "衝堂的時段：一2、一3" in text


def test_answer_search_with_no_result_explains_how_to_search():
    text = course_records.answer_search("日文 王中成", "1152", [])
    assert "找不到" in text and "一次只能放一個詞" in text


def test_answer_search_caps_the_list_and_asks_for_a_narrower_keyword():
    courses = [_course(f"{n:05d}", f"課{n}", "一1") for n in range(course_records.LIST_LIMIT + 5)]
    text = course_records.answer_search("課", "1152", courses, truncated=True)
    assert text.count("\n- ") == course_records.LIST_LIMIT + 1  # 40 門課加一行「還有 5 門」
    assert "還有 5 門沒列出" in text and "只讀了前面幾頁" in text


def test_pick_courses_by_teacher():
    courses = [_course("1", "課", "一1", "王中成"), _course("2", "課", "一2", "張恆如")]
    assert [c["serial"] for c in course_records.pick_courses(courses, "王中成")] == ["1"]
    assert len(course_records.pick_courses(courses, "")) == 2


def test_answer_syllabus_truncates_long_fields_and_handles_empty():
    course = _course("00001", "日文(一)A", "一234", "王中成")
    long_text = "字" * (course_records.SYLLABUS_FIELD_LIMIT + 50)
    text = course_records.answer_syllabus(course, "1151", {"課程目標": long_text, "評量配分比重": "期中考30％"})
    assert "**評量配分比重**\n期中考30％" in text and text.count("字") == course_records.SYLLABUS_FIELD_LIMIT
    assert "還沒有填課程綱要" in course_records.answer_syllabus(course, "1151", {})


# ---------- agent 工具 ----------

def _tool(name):
    from backend.agent.agent_tools import build_tools

    return next(t for t in build_tools(username="", password="", history_str="無") if t.name == name)


def _fake_result(semester="1152", courses=None):
    return cc.CatalogResult(semester, courses if courses is not None else [_course("00001", "日文(一)A", "一234")])


def test_search_tool_works_without_login(monkeypatch):
    monkeypatch.setattr(cc, "search", lambda keyword, semester=None: _fake_result())
    out = asyncio.run(_tool("search_course_catalog").ainvoke({"keyword": "日文"}))
    assert "日文(一)A" in out["content"] and "115 學年度第 2 學期" in out["content"]


def test_search_tool_reports_a_site_failure_with_a_link(monkeypatch):
    def boom(keyword, semester=None):
        raise cc.CatalogError("連不上選課系統的公開查詢頁，請稍後再試。")

    monkeypatch.setattr(cc, "search", boom)
    out = asyncio.run(_tool("search_course_catalog").ainvoke({"keyword": "日文"}))
    assert "連不上選課系統" in out["content"] and cc.QUERY_URL in out["content"]


def test_search_tool_cannot_check_conflicts_for_another_semester(monkeypatch):
    monkeypatch.setattr(cc, "search", lambda keyword, semester=None: _fake_result("1152"))
    monkeypatch.setattr(cc, "current_term", lambda today=None: "1151")
    out = asyncio.run(_tool("search_course_catalog").ainvoke({"keyword": "日文", "avoid_my_schedule": True}))
    assert "沒辦法比對衝堂" in out["content"]
    assert "日文(一)A" in out["content"]


def test_search_tool_asks_for_login_to_check_conflicts(monkeypatch):
    monkeypatch.setattr(cc, "search", lambda keyword, semester=None: _fake_result("1151"))
    monkeypatch.setattr(cc, "current_term", lambda today=None: "1151")
    out = asyncio.run(_tool("search_course_catalog").ainvoke({"keyword": "日文", "avoid_my_schedule": True}))
    assert "需要先登入" in out["content"]


def test_syllabus_tool_asks_which_class_when_there_are_many(monkeypatch):
    courses = [_course(f"0000{n}", "日文(一)A", "一1", f"老師{n}") for n in range(5)]
    monkeypatch.setattr(cc, "search", lambda keyword, semester=None: _fake_result("1151", courses))
    out = asyncio.run(_tool("get_course_syllabus").ainvoke({"course": "日文"}))
    assert "有 5 個班" in out["content"] and "老師3" in out["content"]


def test_syllabus_tool_fetches_the_picked_class(monkeypatch):
    courses = [_course("00001", "日文(一)A", "一1", "王中成"), _course("00002", "日文(一)A", "一2", "張恆如")]
    monkeypatch.setattr(cc, "search", lambda keyword, semester=None: _fake_result("1151", courses))
    fetched = []

    def fake_fetch(outline_href):
        fetched.append(outline_href)
        return {"評量配分比重": "期中考30％"}

    monkeypatch.setattr(cc, "fetch_syllabus", fake_fetch)
    out = asyncio.run(_tool("get_course_syllabus").ainvoke({"course": "日文", "teacher": "張恆如"}))
    assert fetched == ["/Course/main/query/byKeywords?serialNo=00002&outline=2&semester=1151"]
    assert "期中考30％" in out["content"] and "張恆如" in out["content"]
