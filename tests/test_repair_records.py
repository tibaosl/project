"""宿舍修繕：讀報修清單（repair_system.parse_repairs）、篩選跟回答（repair_records）。
不連學校系統，表格的樣子照 2026-12-08 真實頁面的結構（rowspan 裡留著沒渲染的 ${iterStat.size}）。
    python -m pytest tests/test_repair_records.py
"""

from datetime import date

from backend.analysis import repair_records as rr
from backend.ncu.repair_system import parse_repairs

TODAY = date(2026, 12, 8)


def _row(year, serial, dorm, floor, place, item, description, day, steps):
    inner = "".join(
        f"<tr><td >{h}</td><td >{n}</td><td >{d}</td></tr>" for h, n, d in steps)
    return f"""<tr>
      <td rowspan="${{iterStat.size}}">{year}</td><td rowspan="${{iterStat.size}}">{serial}</td>
      <td rowspan="${{iterStat.size}}">{dorm}</td><td rowspan="${{iterStat.size}}">{floor}</td>
      <td rowspan="${{iterStat.size}}">{place}</td><td rowspan="${{iterStat.size}}">寢室外公共設備Shared Facilities</td>
      <td rowspan="${{iterStat.size}}">{item}</td><td rowspan="${{iterStat.size}}">{description}</td>
      <td rowspan="${{iterStat.size}}">{day}</td>
      <td colspan="3"><table frame="void"><tr><td>x</td></tr>{inner}</table></td></tr>"""


def _page(rows):
    return f"""<html><body><form><table class="search_table"><tr><th>宿舍別</th></tr></table></form>
    <table class="table"><thead><tr><th rowspan="2">年度</th><th rowspan="2">報修序號</th><th rowspan="2">宿舍別</th>
    <th rowspan="2">樓層</th><th rowspan="2">房號<br/>位置</th><th rowspan="2">報修項目</th><th rowspan="2">報修細項</th>
    <th rowspan="2">說明</th><th rowspan="2">報修日期</th><th colspan="3">處理情形</th></tr>
    <tr><th>處理人</th><th>備註</th><th>處理日期</th></tr></thead>
    <tbody>{''.join(rows)}</tbody></table></body></html>"""


ROWS = [
    _row(115, 5569, "曦望居B (Hsi-Wang Dorm B)", 1, "走廊Corridor／樓梯間Stairwell", "微波爐Microwave Oven",
         "一樓微波爐無法加熱", "2026-12-08", [("1OO", "等待宿舍管理員審核", "2026-12-09")]),
    _row(115, 5568, "曦望居A (Hsi-Wang Dorm A)", 5, "走廊Corridor／樓梯間Stairwell", "磁磚Tile",
         "曬衣間內磁磚凸出爆裂", "2026-12-08",
         [("POO", "等待宿舍管理員審核", "2026-12-08"), ("POO", "確認", "2026-12-08")]),
    _row(115, 5566, "G2", 3, "310", "掛勾Hook", "掛鉤脫落", "2026-12-08", []),
    _row(115, 5530, "B13", 3, "305", "馬桶Toilet", "馬桶堵塞", "2026-12-01",
         [("A", "等待宿舍管理員審核", "2026-12-02"), ("A", "派工廠商：順業營造", "2026-12-03")]),
    _row(115, 5500, "B13", 2, "212", "燈Light", "日光燈不亮", "2026-11-25", [("A", "Ok", "2026-11-26")]),
    _row(115, 5400, "B13", 2, "212", "水龍頭Faucet", "水龍頭漏水", "2026-09-01", [("A", "派工廠商：祥連工程行", "2026-09-02")]),
    _row(115, 5300, "國際學舍International Dormitory", 4, "401", "門鎖Lock", "門鎖卡住", "2026-12-05",
         [("B", "廠商簽收報修", "2026-12-06")]),
]
REPAIRS = parse_repairs(_page(ROWS))

ANNOUNCEMENT = rr.parse_announcement("""<html><body>
    <h4 class="text-dark"><span>* 系統需先點選右上登入 (用Portal帳號密碼)，才能進入系統報修</span></h4>
    <h4 class="text-dark">二、宿網問題請至 <a href="x">電算中心網站</a> 報修或撥打57555中心窗口洽詢。</h4>
    <h4 class="text-dark">七、報修逾3日未處理催修等問題，請找住宿服務組分區宿舍管理員協助；謝謝。</h4>
    <table class='t4'><tr><th>行政區域</th><th>宿舍範圍</th><th>公務手機</th><th>分機</th></tr>
    <tr><td>東區傳達室</td><td>男5、男11、女14、國際學舍</td><td>0919-019-864</td><td>57291</td></tr>
    <tr><td>西區傳達室</td><td>女1~4舍、男3舍</td><td>0919-019-964</td><td>57292</td></tr>
    <tr><td>南區傳達室</td><td>男6、男7、男13舍</td><td>0919-019-564</td><td>57293</td></tr>
    <tr><td>北區傳達室</td><td>男9A、男9B、男12、曦望居、中大會館</td><td>0919-019-714</td><td>57294</td></tr>
    </table></body></html>""")


def test_parse_repairs_reads_every_row_and_its_progress_log():
    assert len(REPAIRS) == len(ROWS)
    first = REPAIRS[1]
    assert (first["serial"], first["floor"], first["date"]) == ("5568", "5", "2026-12-08")
    assert first["dorm"].startswith("曦望居A")
    # 內嵌小表格的第一列是表頭用的占位列，不當成處理紀錄
    assert [s["note"] for s in first["steps"]] == ["等待宿舍管理員審核", "確認"]
    assert REPAIRS[2]["steps"] == []


def test_parse_repairs_returns_empty_when_the_page_changes():
    assert parse_repairs("<html><body><p>維修中</p></body></html>") == []


def test_dorm_names_are_normalized():
    assert rr.dorm_key("B13") == "B13" and rr.dorm_key("b13") == "B13" and rr.dorm_key("男13舍") == "B13"
    assert rr.dorm_key("G02") == "G2" and rr.dorm_key("女2舍") == "G2"
    assert rr.dorm_key("B9A") == "B9A" and rr.dorm_key("男9B") == "B9B"
    assert rr.dorm_key("曦望居A (Hsi-Wang Dorm A)") == "HsiWDA" and rr.dorm_key("曦望居") == "HsiWD"
    assert rr.dorm_key("國際學舍International Dormitory") == "FM"
    assert rr.dorm_key("中大會館(NCU Guest House)") == "GH"
    assert rr.dorm_key("松果餐廳") == ""


def test_find_repairs_by_dorm_room_keyword_and_days():
    in_b13 = rr.find_repairs(REPAIRS, dorm="B13", today=TODAY)
    assert [r["serial"] for r in in_b13] == ["5530", "5500"]  # 9/1 那筆超過 30 天，新的在前面
    assert [r["serial"] for r in rr.find_repairs(REPAIRS, dorm="B13", days=0, today=TODAY)] == ["5530", "5500", "5400"]
    # B1 不能比到 B13，曦望居不分 A B 兩棟都算
    assert rr.find_repairs(REPAIRS, dorm="B1", today=TODAY) == []
    assert {r["serial"] for r in rr.find_repairs(REPAIRS, dorm="曦望居", today=TODAY)} == {"5569", "5568"}
    assert [r["serial"] for r in rr.find_repairs(REPAIRS, dorm="B13", place="212", days=0, today=TODAY)] == ["5500", "5400"]
    assert [r["serial"] for r in rr.find_repairs(REPAIRS, keyword="馬桶 微波爐", today=TODAY)] == ["5569", "5530"]


def test_classify_uses_the_last_progress_note():
    by_serial = {r["serial"]: r for r in REPAIRS}
    assert rr.classify(by_serial["5569"]) == "review"
    assert rr.classify(by_serial["5568"]) == "in_process"  # 最後一筆是「確認」，不是還在等審核
    assert rr.classify(by_serial["5566"]) == "no_record"
    assert rr.classify(by_serial["5530"]) == "in_process"
    assert rr.classify(by_serial["5500"]) == "looks_done"
    assert rr.classify(by_serial["5300"]) == "in_process"


def test_looks_done_wording_variants():
    for note in ("Ok", "ok", "修ok", "修妥!", "已刷漆好", "現場看沒問題", "馬桶堵塞Ok", "Ok,但衣櫃木頭的孔都有點爛掉了"):
        assert rr.classify({"steps": [{"note": note, "handler": "", "date": ""}]}) == "looks_done", note
    for note in ("等待工讀生修繕", "派工廠商：順業營造", "宿舍管理員自行修繕中", "廠商簽收報修", "已轉廠商", "請派廠商處理"):
        assert rr.classify({"steps": [{"note": note, "handler": "", "date": ""}]}) == "in_process", note


def test_dorm_answer_summarizes_and_lists_newest_first():
    text = rr.answer_dorm(REPAIRS, "B13", announcement=ANNOUNCEMENT, today=TODAY)
    assert "B13 有 2 筆報修" in text
    assert text.index("馬桶") < text.index("日光燈")
    assert "派工廠商：順業營造" in text and "「Ok」" in text
    assert "；" not in text and ";" not in text
    # 12/1 那筆等了不到 3 天以上的審核？它已經派工，不算沒人處理，所以不催
    assert "催修" not in text


def test_stale_waiting_repair_points_to_the_dorm_office():
    text = rr.answer_dorm(REPAIRS, "G2", announcement=ANNOUNCEMENT, today=date(2026, 12, 20))
    assert "超過 3 天" in text and "西區傳達室" in text and "57292" in text  # G2 屬於「女1~4舍」，西區
    # 報修才一天，還不用催
    text = rr.answer_dorm(REPAIRS, "G2", announcement=ANNOUNCEMENT, today=date(2026, 12, 9))
    assert "G2" in text and "催修" not in text


def test_dorm_answer_without_matches_says_the_list_only_has_unfinished_ones():
    text = rr.answer_dorm(REPAIRS, "B7", announcement=ANNOUNCEMENT, today=TODAY)
    assert "沒有 B7 的報修紀錄" in text and "還沒結案" in text


def test_english_part_of_labels_is_dropped_for_display():
    line = rr.describe(REPAIRS[0])
    assert "12/8 曦望居B 1 樓 走廊／樓梯間：微波爐（一樓微波爐無法加熱）" in line  # 不是今年的日期會多一個年份在前面
    assert "Microwave" not in line and "Corridor" not in line


def test_announcement_contacts_map_dorms_to_offices():
    contacts = ANNOUNCEMENT["contacts"]
    assert len(contacts) == 4
    assert rr.contact_for("B13", contacts)["area"] == "南區傳達室"
    assert rr.contact_for("男13舍", contacts)["ext"] == "57293"
    assert rr.contact_for("G2", contacts)["area"] == "西區傳達室"  # 女1~4舍
    assert rr.contact_for("G14", contacts)["area"] == "東區傳達室"
    assert rr.contact_for("國際學舍", contacts)["area"] == "東區傳達室"
    assert rr.contact_for("曦望居B", contacts)["area"] == "北區傳達室"
    assert rr.contact_for("B9B", contacts)["area"] == "北區傳達室"
    assert rr.contact_for("B4", contacts) is None


def test_how_to_report_quotes_the_announcement_without_semicolons():
    text = rr.how_to_report(ANNOUNCEMENT, "B13")
    assert "repair.ncu.edu.tw/RepairSystem" in text
    assert "電算中心網站" in text and "南區傳達室" in text and "57293" in text
    assert "；" not in text and "系統需先點選" not in text  # 第一條「* 系統需先…」已經寫在開頭，不重複
    assert "沒辦法替你送出報修" in text
    # 沒指定宿舍就列出四區傳達室
    assert "東區傳達室" in rr.how_to_report(ANNOUNCEMENT)


def test_my_repairs_lists_everything_without_a_date_limit():
    text = rr.answer_mine(REPAIRS[3:6], announcement=ANNOUNCEMENT)
    assert "有 3 筆報修" in text and "水龍頭" in text
    assert "沒有報修紀錄" in rr.answer_mine([])
    assert "找不到跟「冷氣」" in rr.answer_mine(REPAIRS, keyword="冷氣")


MY_PAGE = """<html><body><table class="table"><thead><tr><th rowspan="2">年度</th><th rowspan="2">報修序號</th>
<th rowspan="2">宿舍別</th><th rowspan="2">樓層</th><th rowspan="2">房號/ 位置</th><th rowspan="2">床位</th>
<th rowspan="2">報修項目</th><th rowspan="2">報修細項</th><th rowspan="2">是否同意直 接入寢修繕</th>
<th rowspan="2">選取時間</th><th rowspan="2">說明</th><th rowspan="2">報修日期</th><th colspan="3">處理情形</th></tr>
<tr><th>處理人</th><th>備註</th><th>處理日期</th></tr></thead><tbody>
<tr><td>115</td><td>1434</td><td>B7</td><td>4</td><td>405</td><td>1</td><td>寢室內公共設備Shared Equipment in Room</td>
<td>冷氣Air Conditioner</td><td>Y</td><td></td><td>冷氣完全不冷</td><td>2026-05-23</td>
<td colspan="3"><table frame="void"><tr><td>1OO</td><td>等待宿舍管理員審核</td><td>2026-05-23</td></tr>
<tr><td>HOO</td><td>派工廠商：宏興電器行</td><td>2026-05-25</td></tr><tr><td>POO</td><td>Ok</td><td>2026-05-27</td></tr></table></td></tr>
<tr><td>114</td><td>1200</td><td>B7</td><td>4</td><td>405</td><td>1</td><td>衛浴設備</td><td>水龍頭</td><td>N</td><td></td>
<td>漏水</td><td>2025-09-01</td><td colspan="3"><table frame="void"><tr><td>POO</td><td>宿舍管理員驗收結案</td><td>2025-09-13</td></tr></table></td></tr>
</tbody></table></body></html>"""


def test_my_repair_pages_use_other_columns_but_are_read_by_header_names():
    repairs = parse_repairs(MY_PAGE)
    assert [r["serial"] for r in repairs] == ["1434", "1200"]
    first = repairs[0]
    assert (first["dorm"], first["floor"], first["place"], first["bed"]) == ("B7", "4", "405", "1")
    assert first["item"].startswith("冷氣") and first["description"] == "冷氣完全不冷" and first["date"] == "2026-05-23"
    assert [s["note"] for s in first["steps"]] == ["等待宿舍管理員審核", "派工廠商：宏興電器行", "Ok"]
    assert rr.classify(repairs[1]) == "closed"  # 「宿舍管理員驗收結案」才是真的結案
    assert rr.classify(first) == "looks_done"
    from backend.ncu.repair_system import has_repair_table
    assert has_repair_table(MY_PAGE) and not has_repair_table("<html><h3>無尚未審核報修</h3><script>'<table>'</script></html>")
    assert parse_repairs("<html><body><h3>無尚未審核報修</h3></body></html>") == []


def test_my_repairs_list_unfinished_ones_first_and_say_which_page_each_is_on():
    mine = [dict(r, stage="已完成") for r in parse_repairs(MY_PAGE)] + [dict(r, stage="處理中") for r in REPAIRS[3:4]]
    text = rr.answer_mine(mine, announcement=ANNOUNCEMENT)
    assert "處理中 1 筆、已完成 2 筆" in text
    assert text.index("在「處理中報修」") < text.index("在「已完成報修」")
