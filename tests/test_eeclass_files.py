"""ee-class 的附件下載、作業詳細、歷年課程、繳交作業。頁面是照真實結構自己寫的假資料，不含真實課程或人。
繳交的部分只測安全規則（誰能繳交、檔案暫存、端點的擋法），不會打到學校系統。"""

import os
from datetime import datetime
from urllib.parse import quote

os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend import main  # noqa: E402
from backend.analysis import eeclass_records  # noqa: E402
from backend.ncu import eeclass, eeclass_uploads  # noqa: E402

NOW = datetime(2026, 12, 19, 18, 0)

DETAIL_OPEN = """
<div class="fs-page-header-mobile"><h2><div class="title">作業 1</div></h2></div>
<div class="fs-description"><dl>
<dt>類型</dt><dd>個人作業</dd><dt>開放繳交</dt><dd>2026-12-01 00:00</dd>
<dt>繳交期限</dt><dd><span>2026-12-25</span></dd><dt>允許遲交</dt><dd>否</dd><dt>成績比重</dt><dd>4%</dd>
<dt>說明</dt><dd><div>請上傳 <b>學號_hw1.pdf</b></div></dd>
<dt>附件</dt><dd><ul><li><a href="/filedownload/11"><span class="text">題目.pdf <span class="fs-hint">(590.5 KB)</span></span></a></li>
<li><a href="/filedownload/12"><span class="text">範例.zip <span class="fs-hint">(5.8 MB)</span></span></a></li></ul></dd></dl></div>
<div class="text-center"><a href="####" class="btn btn-primary"><span class="text">交作業</span></a></div>
"""
DETAIL_SUBMITTED = DETAIL_OPEN.replace('<a href="####" class="btn btn-primary"><span class="text">交作業</span></a>',
                                       '<a href="/homework/report/5/?ajaxAuth=x" class="btn btn-primary"><span class="text">檢視 / 修改我的作業</span></a>')
DETAIL_DRAFT = DETAIL_SUBMITTED + '<div class="text-center" style="color:red">(作業編輯中，尚未繳交)</div>'
DETAIL_GROUP = (DETAIL_OPEN.replace("個人作業", "分組作業").replace('class="btn btn-primary"', 'class="btn btn-primary disabled"')
                + '<div class="fs-hint">( 此作業為小組作業，只有組長能夠繳交 )</div>')

HISTORY = """
<table id="myCourseHistoryTable"><thead><tr><th>學期</th><th>課程代碼</th><th>課程名稱</th><th>教師</th></tr></thead><tbody>
<tr><td>1151</td><td>CS101</td><td><a href="/course/201">資料結構 Data Structures</a></td><td>王老師</td></tr>
<tr><td>1141</td><td>CS100</td><td><a href="/course/202">程式設計 Programming</a></td><td>李老師</td></tr>
<tr><td>1141</td><td>JP101</td><td><a href="/course/203">日文(一) Japanese I</a></td><td>陳老師</td></tr>
</tbody></table>
"""


def entry(**kw):
    base = {"title": "作業 1", "course": "資料結構 Data Structures", "url": "https://ncueeclass.ncu.edu.tw/course/homework/100",
            "due": datetime(2026, 12, 25, 23, 59), "opens": datetime(2026, 12, 1), "submitted": False, "score": ""}
    return {**base, **kw}


def test_parse_assignment_detail_reads_facts_files_and_submit_state():
    detail = eeclass.parse_assignment_detail(DETAIL_OPEN)
    assert detail["title"] == "作業 1" and detail["kind"] == "個人作業" and detail["weight"] == "4%"
    assert detail["due_day"] == "2026-12-25" and detail["late_allowed"] is False
    assert detail["can_submit"] is True and detail["leader_only"] is False and detail["my_report_url"] == ""
    assert [(f["name"], f["size"]) for f in detail["files"]] == [("題目.pdf", "590.5 KB"), ("範例.zip", "5.8 MB")]
    assert detail["files"][0]["url"] == "https://ncueeclass.ncu.edu.tw/filedownload/11"
    assert "學號_hw1.pdf" in detail["description"]


def test_submitted_and_group_assignments_cannot_be_submitted():
    submitted = eeclass.parse_assignment_detail(DETAIL_SUBMITTED)
    assert submitted["can_submit"] is False and submitted["my_report_url"].endswith("ajaxAuth=x")
    group = eeclass.parse_assignment_detail(DETAIL_GROUP)
    assert group["can_submit"] is False and group["leader_only"] is True


def test_assignment_page_without_content_is_an_error_not_an_empty_result():
    with pytest.raises(RuntimeError):
        eeclass.parse_assignment_detail("<p>loading ...</p>")


def test_parse_history_courses():
    courses = eeclass.parse_history_courses(HISTORY)
    assert [(c["semester"], c["id"], c["name"]) for c in courses][0] == ("1151", "201", "資料結構 Data Structures")
    assert len(courses) == 3
    with pytest.raises(RuntimeError):
        eeclass.parse_history_courses("<p>空</p>")


def test_answer_history_by_semester_and_name():
    courses = eeclass.parse_history_courses(HISTORY)
    by_semester = eeclass_records.answer_history(courses, "1141")
    assert "程式設計" in by_semester and "日文" in by_semester and "資料結構" not in by_semester
    assert "資料結構" in eeclass_records.answer_history(courses, "資料")
    assert "找不到" in eeclass_records.answer_history(courses, "1001")
    assert "；" not in by_semester


@pytest.mark.parametrize("url", [
    "https://evil.example/filedownload/1", "/course/1", "http://ncueeclass.ncu.edu.tw/filedownload/1",
    "//evil.example/filedownload/1", "https://ncueeclass.ncu.edu.tw/filedownload/abc",
    "https://ncueeclass.ncu.edu.tw.evil.example/filedownload/1", "",
])
def test_download_path_only_allows_eeclass_attachments(url):
    with pytest.raises(ValueError):
        eeclass.download_path(url)


def test_download_path_accepts_attachment_links():
    assert eeclass.download_path("/filedownload/12") == "/filedownload/12"
    assert eeclass.download_path("https://ncueeclass.ncu.edu.tw/filedownload/12?x=1") == "/filedownload/12"


def test_filename_from_content_disposition():
    assert eeclass._filename("attachment; filename=Computer Network A_hw1.pdf", "x") == "Computer Network A_hw1.pdf"
    assert eeclass._filename(f"attachment; filename*=UTF-8''{quote('講義.pdf')}", "x") == "講義.pdf"
    assert eeclass._filename("", "12") == "12"


def test_find_homework_prefers_open_ones_and_matches_names():
    homework = [entry(title="作業 1", due=datetime(2026, 10, 1)), entry(title="作業 1 補充", due=datetime(2026, 12, 25)),
                entry(title="期末報告", course="日文(二)")]
    found = eeclass_records.find_homework(homework, "作業 1", "", NOW)
    assert [h["title"] for h in found] == ["作業 1 補充", "作業 1"]
    assert [h["title"] for h in eeclass_records.find_homework(homework, "報告", "日文", NOW)] == ["期末報告"]
    assert eeclass_records.find_homework(homework, "不存在", "", NOW) == []


def test_assignment_card_has_download_files_and_status():
    detail = {**eeclass.parse_assignment_detail(DETAIL_OPEN), "id": "100", "url": "https://x"}
    card = eeclass_records.assignment_card(detail, entry(), NOW)
    assert card["kind"] == "eeclass_files" and len(card["groups"][0]["files"]) == 2
    text = "\n".join(card["groups"][0]["lines"])
    assert "不能遲交" in text and "還沒繳交" in text and "；" not in text
    done = eeclass_records.assignment_card(detail, entry(submitted=True, score="95"), NOW)
    assert "分數：95" in "\n".join(done["groups"][0]["lines"])


def test_submission_card_blocks_group_submitted_and_closed():
    ok = {**eeclass.parse_assignment_detail(DETAIL_OPEN), "id": "100"}
    assert eeclass_records.submission_card(ok, entry(), NOW)["blocked"] == ""
    assert "已經繳交" in eeclass_records.submission_card({**eeclass.parse_assignment_detail(DETAIL_SUBMITTED), "id": "100"},
                                                       entry(submitted=True), NOW)["blocked"]
    assert "組長" in eeclass_records.submission_card({**eeclass.parse_assignment_detail(DETAIL_GROUP), "id": "100"}, entry(), NOW)["blocked"]
    closed = {**ok, "can_submit": False}
    assert "不能繳交" in eeclass_records.submission_card(closed, entry(), NOW)["blocked"]


def test_materials_card_lists_downloadable_files():
    materials = [{"title": "第十週投影片", "url": "https://ncueeclass.ncu.edu.tw/media/doc/9", "course": "資料結構", "updated": "12-10"}]
    extras = {materials[0]["url"]: {"files": [{"name": "week10.pdf", "size": "1 MB", "url": "https://ncueeclass.ncu.edu.tw/filedownload/9"}], "links": []}}
    card = eeclass_records.materials_card(materials, extras)
    assert card["groups"][0]["files"][0]["name"] == "week10.pdf"
    assert eeclass_records.materials_card([], {}) is None


# ---------- 暫存與端點 ----------

@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(eeclass_uploads, "UPLOAD_DIR", tmp_path)
    eeclass_uploads._staged.clear()
    yield
    eeclass_uploads._staged.clear()


def test_staged_files_are_bound_to_the_account_and_sanitized(uploads):
    staged = eeclass_uploads.stage("u1", "..\\..\\evil:name?.pdf", b"data")
    assert staged["name"] == "evil_name_.pdf"
    assert eeclass_uploads.get(staged["upload_id"], "u1")["path"].read_bytes() == b"data"
    assert eeclass_uploads.get(staged["upload_id"], "someone-else") is None
    eeclass_uploads.discard(staged["upload_id"])
    assert eeclass_uploads.get(staged["upload_id"], "u1") is None
    with pytest.raises(ValueError):
        eeclass_uploads.stage("u1", "empty.pdf", b"")


def test_stale_staged_files_are_swept(uploads, monkeypatch):
    staged = eeclass_uploads.stage("u1", "a.pdf", b"x")
    monkeypatch.setattr(eeclass_uploads.time, "time", lambda: 10**12)
    eeclass_uploads.stage("u1", "b.pdf", b"y")
    assert eeclass_uploads.get(staged["upload_id"], "u1") is None


@pytest.fixture
def client(monkeypatch, uploads):
    monkeypatch.setattr(main, "resolve_session_token", lambda token: "u1" if token == "good" else None)

    async def session(username, password):
        return object()

    monkeypatch.setattr(main, "get_or_create_session", session)
    return TestClient(main.app, base_url="http://127.0.0.1:8000")


def test_download_endpoint_requires_login_and_eeclass_urls(client):
    assert client.post("/api/eeclass/download", json={"url": "/filedownload/1"}).status_code == 401
    res = client.post("/api/eeclass/download", json={"token": "good", "url": "https://evil.example/filedownload/1"})
    assert res.status_code == 400


def test_download_endpoint_returns_the_file(client, monkeypatch):
    async def fake(_session, url):
        return "講義.pdf", "application/pdf", b"%PDF"

    monkeypatch.setattr(main.eeclass, "download_file", fake)
    res = client.post("/api/eeclass/download", json={"token": "good", "url": "/filedownload/1"})
    assert res.status_code == 200 and res.content == b"%PDF"
    assert res.headers["x-file-name"] == quote("講義.pdf")


def test_upload_requires_login(client):
    assert client.post("/api/eeclass/upload", content=b"x", headers={"X-File-Name": "a.pdf"}).status_code == 401


def test_submit_only_sends_the_staged_file_and_always_discards_it(client, monkeypatch):
    sent = []

    async def fake_submit(_session, homework_id, paths, dry_run=False):
        sent.append((homework_id, [os.path.basename(p) for p in paths]))
        return "已繳交"

    monkeypatch.setattr(main.eeclass, "submit_homework", fake_submit)
    up = client.post("/api/eeclass/upload", content=b"hello", headers={"X-Session-Token": "good", "X-File-Name": quote("作業.pdf")})
    assert up.status_code == 200 and up.json()["name"] == "作業.pdf"
    upload_id = up.json()["upload_id"]

    assert client.post("/api/eeclass/submit", json={"token": "bad", "homework_id": "1", "upload_id": upload_id}).status_code == 401
    assert client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_id": "nope"}).status_code == 404
    assert sent == []

    res = client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_id": upload_id})
    assert res.status_code == 200 and "已繳交" in res.json()["message"]
    assert sent == [("1", ["作業.pdf"])]
    # 交完暫存就刪了，同一個檔案不能再交第二次
    again = client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_id": upload_id})
    assert again.status_code == 404


def test_submit_failure_shows_reason_and_still_discards(client, monkeypatch):
    async def refuse(_session, homework_id, paths, dry_run=False):
        raise eeclass.SubmissionError("這是小組作業，只有組長能繳交，請組長到 ee-class 交。")

    monkeypatch.setattr(main.eeclass, "submit_homework", refuse)
    up = client.post("/api/eeclass/upload", content=b"x", headers={"X-Session-Token": "good", "X-File-Name": "a.pdf"}).json()
    res = client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_id": up["upload_id"]})
    assert res.status_code == 409 and "組長" in res.json()["detail"]
    assert eeclass_uploads.get(up["upload_id"], "u1") is None


def test_draft_assignment_is_not_treated_as_submitted():
    """作業收回後頁面寫「作業編輯中，尚未繳交」，按鈕是「檢視 / 修改我的作業」：不能說成已繳交，也不能說成已截止。"""
    draft = eeclass.parse_assignment_detail(DETAIL_DRAFT)
    assert draft["draft"] is True and draft["can_submit"] is False and draft["my_report_url"]
    assert eeclass.parse_assignment_detail(DETAIL_SUBMITTED)["draft"] is False
    card = eeclass_records.submission_card({**draft, "id": "100"}, entry(), NOW, ["報告.pdf"])
    # 草稿可以繼續交：不擋下來，卡片帶著草稿裡現有的附件
    assert card["blocked"] == "" and card["draft"] is True and card["existing_files"] == ["報告.pdf"]
    # 草稿但看不到「我的作業」連結，沒辦法開編輯表單才擋下來，而且不說成已繳交或已截止
    blocked = eeclass_records.submission_card({**draft, "my_report_url": "", "id": "100"}, entry(), NOW)["blocked"]
    assert "還沒繳交" in blocked and "已經繳交" not in blocked and "截止" not in blocked
    assert eeclass_records.submission_card({**eeclass.parse_assignment_detail(DETAIL_OPEN), "id": "100"}, entry(), NOW)["draft"] is False
    assert "草稿" in eeclass_records.assignment_card({**draft, "id": "100"}, entry(), NOW)["groups"][0]["lines"][1]


def test_parse_report_files_lists_attachment_names():
    html = '<a href="/filedownload/9"><span>報告.pdf <span class="fs-hint">(1.2 MB)</span></span></a><a href="/filedownload/9">報告.pdf</a><a href="/x">別的</a>'
    assert eeclass.parse_report_files(html) == ["報告.pdf"]
    assert eeclass.parse_report_files("<p>沒有附件</p>") == []


def test_submit_accepts_several_files_and_discards_them_all(client, monkeypatch):
    sent = []

    async def fake_submit(_session, homework_id, paths, dry_run=False):
        sent.append([os.path.basename(p) for p in paths])
        return "已繳交"

    monkeypatch.setattr(main.eeclass, "submit_homework", fake_submit)
    ids = [client.post("/api/eeclass/upload", content=b"x", headers={"X-Session-Token": "good", "X-File-Name": name}).json()["upload_id"]
           for name in ("a.pdf", "b.zip")]
    res = client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_ids": ids})
    assert res.status_code == 200 and "a.pdf、b.zip" in res.json()["message"] and sent == [["a.pdf", "b.zip"]]
    assert all(eeclass_uploads.get(i, "u1") is None for i in ids)
    # 其中一個找不到就整批不送，剩下的也清掉
    one = client.post("/api/eeclass/upload", content=b"x", headers={"X-Session-Token": "good", "X-File-Name": "c.pdf"}).json()["upload_id"]
    bad = client.post("/api/eeclass/submit", json={"token": "good", "homework_id": "1", "upload_ids": [one, "nope"]})
    assert bad.status_code == 404 and len(sent) == 1 and eeclass_uploads.get(one, "u1") is None
