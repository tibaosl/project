"""離線時的 Gemini 備援回答（backend/rag/gemini_answer.py）：不連網路，用假的 HTTP 回應。"""

import json
from types import SimpleNamespace

import httpx
import pytest

from backend import offline
from backend.rag import academic_agent, gemini_answer, offline_search, standard_answers


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("NCUXPLORE_GEMINI", raising=False)
    monkeypatch.setattr(gemini_answer, "_state", {"blocked_until": 0.0, "model": ""})
    monkeypatch.setattr(gemini_answer, "load_dotenv", lambda: None)  # 不要讀到本機 .env 的真金鑰


def _doc(title="學則", text="第一條 修業年限為四年。\n\n第二條 休學一次最多一年。"):
    return SimpleNamespace(card={"title": title, "version": "114學年度"}, file_name=f"{title}.pdf", text=text)


def _sse(*texts, thought=None):
    lines = []
    if thought:
        lines.append("data: " + json.dumps({"candidates": [{"content": {"parts": [{"text": thought, "thought": True}]}}]}))
    for text in texts:
        lines.append("data: " + json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}}]}))
        lines.append("")
    return "\n".join(lines)


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _stream(client, found=None):
    return list(gemini_answer.stream_answer("修業年限幾年", found or [(_doc(), ["第一條 修業年限為四年。"])], client))


def test_streams_text_and_skips_thoughts():
    seen = {}

    def handler(request):
        seen["url"], seen["key"], seen["body"] = str(request.url), request.headers["x-goog-api-key"], json.loads(request.content)
        return httpx.Response(200, text=_sse("修業年限", "是四年。", thought="想一下"))

    assert "".join(_stream(_client(handler))) == "修業年限是四年。"
    assert seen["key"] == "test-key" and "key=" not in seen["url"]  # 金鑰放標頭，不放在網址
    prompt = seen["body"]["contents"][0]["parts"][0]["text"]
    assert "修業年限為四年" in prompt and "修業年限幾年" in prompt  # 文件跟問題都送出去
    assert "帳號" not in prompt


def test_unknown_model_tries_the_next_one_and_remembers_it():
    models = []

    def handler(request):
        models.append(request.url.path.split("/")[-1].split(":")[0])
        return httpx.Response(404, text="not found") if len(models) == 1 else httpx.Response(200, text=_sse("好"))

    assert "".join(_stream(_client(handler))) == "好"
    assert models == list(gemini_answer.DEFAULT_MODELS[:2])
    assert gemini_answer._state["model"] == gemini_answer.DEFAULT_MODELS[1]


def test_quota_error_raises_and_cools_down():
    client = _client(lambda request: httpx.Response(429, text="quota"))
    with pytest.raises(gemini_answer.GeminiError):
        _stream(client)
    assert not gemini_answer.enabled()  # 剛限額，一陣子內不要每題都先等一次


def test_invalid_key_stops_without_trying_other_models():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(400, text="API key not valid")

    with pytest.raises(gemini_answer.GeminiError, match="無效"):
        _stream(_client(handler))
    assert len(calls) == 1 and not gemini_answer.enabled()


def test_network_error_and_empty_answer_raise():
    def boom(request):
        raise httpx.ConnectError("down")

    with pytest.raises(gemini_answer.GeminiError):
        _stream(_client(boom))
    gemini_answer._state["blocked_until"] = 0.0
    with pytest.raises(gemini_answer.GeminiError, match="沒有回任何內容"):
        _stream(_client(lambda request: httpx.Response(200, text="")))


def test_blocked_prompt_raises():
    body = "data: " + json.dumps({"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(gemini_answer.GeminiError, match="SAFETY"):
        _stream(_client(lambda request: httpx.Response(200, text=body)))


def test_enabled_needs_a_key_and_respects_the_off_switch(monkeypatch):
    assert gemini_answer.enabled() and gemini_answer.configured()
    monkeypatch.setenv("NCUXPLORE_GEMINI", "0")
    assert not gemini_answer.enabled() and not gemini_answer.configured()
    monkeypatch.delenv("NCUXPLORE_GEMINI")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert not gemini_answer.enabled()
    with pytest.raises(gemini_answer.GeminiError):
        list(gemini_answer.stream_answer("q", [(_doc(), [])]))


def test_long_documents_keep_the_relevant_part_within_the_limit():
    filler = "無關的內容。" * 6000
    text = "開頭說明。" + filler + "休學期限最長兩年（關鍵規定）。" + filler
    prompt = gemini_answer.build_prompt("休學最長幾年", [(_doc(text=text), ["休學期限最長兩年（關鍵規定）。"])])
    assert "關鍵規定" in prompt and len(prompt) < gemini_answer.DOCUMENT_CHARS + 2_000


def test_notice_mentions_gemini_only_when_configured(monkeypatch):
    assert "Gemini" in offline.notice()
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert offline.notice() == offline.NOTICE


# ---------------- 接進離線的法規問答 ----------------
def _offline_run(monkeypatch, stream):
    monkeypatch.setattr(standard_answers, "available", lambda catalog: False)
    monkeypatch.setattr(offline_search, "excerpts", lambda question, catalog, limit=3: [(_doc(), ["第一條 修業年限為四年。"])])
    monkeypatch.setattr(gemini_answer, "stream_answer", stream)
    return list(academic_agent._offline_events("修業年限幾年", "", None, None, False, []))


def test_unmatched_question_is_answered_by_gemini(monkeypatch):
    events = _offline_run(monkeypatch, lambda question, found: iter(["修業年限是**四年**；", "可延長。"]))
    text = "".join(e["text"] for e in events if e["type"] == "token")
    assert "四年" in text and "；" not in text and "Gemini" in text
    assert [e for e in events if e["type"] == "sources"][0]["sources"] == ["學則.pdf"]
    assert [e for e in events if e["type"] == "plan"][0]["decision"] == "offline_gemini"


def test_falls_back_to_excerpts_when_gemini_fails(monkeypatch):
    def broken(question, found):
        raise gemini_answer.GeminiError("限額")
        yield  # pragma: no cover

    events = _offline_run(monkeypatch, broken)
    text = "".join(e["text"] for e in events if e["type"] == "token")
    assert "文件原文" in text and "修業年限為四年" in text
    assert [e for e in events if e["type"] == "plan"][0]["decision"] == "offline_excerpts"


def test_half_written_answer_is_not_mixed_with_excerpts(monkeypatch):
    def cut_off(question, found):
        yield "修業年限是"
        raise gemini_answer.GeminiError("斷線")

    events = _offline_run(monkeypatch, cut_off)
    text = "".join(e["text"] for e in events if e["type"] == "token")
    assert text.startswith("修業年限是") and "中途斷線" in text and "文件原文" not in text


def test_without_a_key_nothing_changes(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    called = []
    events = _offline_run(monkeypatch, lambda q, f: called.append(1) or iter(()))
    assert not called
    assert [e for e in events if e["type"] == "plan"][0]["decision"] == "offline_excerpts"
