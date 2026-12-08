"""回答的回饋紀錄（feedback_log）跟 /api/feedback。不連網路、不呼叫模型。
    python -m pytest tests/test_feedback_log.py
"""

import os
from datetime import datetime, timedelta

os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

from fastapi.testclient import TestClient  # noqa: E402

from backend import feedback_log, main  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, 0)


def test_record_keeps_only_known_values_and_trims_long_text():
    item = feedback_log.record("down", "問題" * 400, "回答" * 1000, reason="亂填", kind="亂填", sources=["a.pdf"] * 20, when=NOW)
    assert item["reason"] == "other" and item["kind"] == "regulation"
    assert len(item["question"]) == feedback_log.MAX_QUESTION and len(item["answer"]) == feedback_log.MAX_ANSWER
    assert len(item["sources"]) == feedback_log.MAX_SOURCES


def test_up_never_keeps_a_reason():
    assert feedback_log.record("up", "Q", "A", reason="wrong", when=NOW)["reason"] == ""


def test_unknown_rating_is_rejected():
    try:
        feedback_log.record("meh", "Q", "A")
    except ValueError:
        return
    raise AssertionError("評價不是 up / down 應該丟 ValueError")


def test_changing_your_mind_counts_only_the_last_rating_and_old_ones_are_left_out():
    feedback_log.record("up", "Q1", "A1", when=NOW)
    feedback_log.record("down", "Q1", "A1", reason="wrong", when=NOW + timedelta(minutes=1))
    feedback_log.record("up", "Q2", "A2", when=NOW - timedelta(days=60))
    records = feedback_log.load_records(NOW - timedelta(days=30))
    assert [(r["question"], r["rating"]) for r in records] == [("Q1", "down")]


def test_summary_lists_down_reasons_and_most_cited_files():
    feedback_log.record("up", "好的問題", "A", kind="standard", when=NOW)
    feedback_log.record("down", "停車費多少", "B", reason="outdated", kind="cached", sources=["總務處/停車收費標準.pdf"], when=NOW)
    feedback_log.record("down", "宿舍幾點關門", "C", reason="outdated", sources=["總務處/停車收費標準.pdf"], when=NOW)
    text = feedback_log.summarize(feedback_log.load_records(NOW - timedelta(days=1)), show_list=True)
    assert "有幫助 1、沒幫助 2" in text
    assert "資料過期了：2" in text
    assert "2 次  總務處/停車收費標準.pdf" in text
    assert "停車費多少" in text and "宿舍幾點關門" in text
    assert "標準答案：1 則" in text


def test_summary_without_records_says_so():
    assert "沒有收到回饋" in feedback_log.summarize([])


def test_feedback_endpoint_writes_a_record_without_any_token():
    client = TestClient(main.app, base_url="http://127.0.0.1:8000")
    res = client.post("/api/feedback", json={"rating": "down", "question": "停車費多少", "answer": "一小時 20 元",
                                             "reason": "wrong", "kind": "standard", "sources": ["總務處/停車收費標準.pdf"]})
    assert res.status_code == 200
    records = feedback_log.load_records(datetime.now() - timedelta(minutes=5))
    assert len(records) == 1 and records[0]["reason"] == "wrong" and records[0]["kind"] == "standard"


def test_feedback_endpoint_rejects_bad_rating_and_empty_answer():
    client = TestClient(main.app, base_url="http://127.0.0.1:8000")
    assert client.post("/api/feedback", json={"rating": "meh", "answer": "A"}).status_code == 422
    assert client.post("/api/feedback", json={"rating": "up", "answer": "  "}).status_code == 422
