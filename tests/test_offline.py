"""離線展示模式（backend/offline.py、agent/offline_router.py、rag/offline_search.py）：完全不呼叫 OpenAI。"""

import asyncio

import httpx
import openai
import pytest

from backend import offline
from backend.agent import offline_router, supervisor_agent, suggestions
from backend.rag import offline_search, standard_answers


@pytest.fixture(autouse=True)
def _reset_offline(monkeypatch):
    monkeypatch.delenv("NCUXPLORE_OFFLINE", raising=False)
    monkeypatch.setattr(offline, "_state", {"since": 0.0, "reason": "", "retry_at": 0.0})
    suggestions.offline_answerable.cache_clear()


# ---------------- 什麼錯誤算 OpenAI 用不了 ----------------
def _status_error(cls, status):
    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    return cls("msg", response=httpx.Response(status, request=request), body=None)


def test_quota_and_connection_errors_switch_offline():
    assert offline.api_unavailable(_status_error(openai.RateLimitError, 429))
    assert offline.api_unavailable(_status_error(openai.AuthenticationError, 401))
    assert offline.api_unavailable(openai.APIConnectionError(request=httpx.Request("POST", "https://x")))
    assert offline.api_unavailable(httpx.ConnectError("boom"))
    assert offline.api_unavailable(openai.OpenAIError("The api_key client option must be set"))


def test_program_errors_do_not_switch_offline():
    assert not offline.api_unavailable(ValueError("壞資料"))
    assert not offline.api_unavailable(KeyError("x"))
    assert not offline.api_unavailable(_status_error(openai.BadRequestError, 400))


def test_wrapped_error_is_found_through_cause():
    try:
        try:
            raise httpx.ConnectError("boom")
        except Exception as inner:
            raise RuntimeError("包起來") from inner
    except RuntimeError as outer:
        assert offline.api_unavailable(outer)


def test_forced_offline_never_tries_online(monkeypatch):
    monkeypatch.setenv("NCUXPLORE_OFFLINE", "1")
    assert offline.is_offline() and not offline.should_try_online()
    assert offline.status()["forced"] is True


def test_auto_offline_retries_after_the_window(monkeypatch):
    assert not offline.is_offline() and offline.should_try_online()
    offline.mark_offline("429")
    assert offline.is_offline() and not offline.should_try_online()
    monkeypatch.setitem(offline._state, "retry_at", 0.0)
    assert offline.should_try_online()  # 時間到了試一次
    assert not offline.should_try_online()  # 只試一次，之後重新計時
    offline.mark_online()
    assert not offline.is_offline()


# ---------------- 規則選工具 ----------------
@pytest.mark.parametrize("question,tool", [
    ("我能畢業嗎", "check_my_graduation"),
    ("我離畢業還差什麼", "check_my_graduation"),
    ("我的成績怎麼樣", "get_my_academic_analysis"),
    ("我的 GPA 是多少", "get_my_academic_analysis"),
    ("我想拿 GPA 3.5 要考幾分", "estimate_my_gpa"),
    ("我還差幾學分", "get_my_academic_analysis"),
    ("有哪些獎學金適合我", "recommend_scholarships_for_me"),
    ("我這學期的課表", "get_my_schedule"),
    ("我這週有什麼事", "get_my_agenda"),
    ("我的學習護照時數還差多少", "get_my_hours_dashboard"),
    ("新生電影節的時數核發了嗎", "find_my_hour_records"),
    ("我報名了哪些活動", "get_my_registered_activities"),
    ("我的宿舍報修處理得怎麼樣", "check_dorm_repairs"),
    ("宿舍報修電話是多少", "check_dorm_repairs"),
    ("我有哪些作業還沒交", "check_eeclass"),
    ("ee-class 最近有什麼新公告", "check_eeclass"),
    ("計算機網路的作業分數是多少", "check_eeclass"),
    ("編譯器的教材在哪", "check_eeclass"),
    ("我要交作業 1", "prepare_homework_submission"),
    ("幫我繳交 hw2", "prepare_homework_submission"),
    ("作業 1 的檔案可以下載嗎", "check_eeclass"),
    ("我以前修過哪些課", "check_eeclass"),
    ("匯出行事曆", "export_calendar_file"),
    ("期中考是什麼時候", "get_campus_calendar"),
    ("幫我找日文課", "search_course_catalog"),
    ("機器學習概論的評分方式是什麼", "get_course_syllabus"),
])
def test_router_picks_personal_tools(question, tool):
    picked = offline_router.route(question)
    assert picked is not None and picked[0] == tool, picked


@pytest.mark.parametrize("question", [
    "資工系畢業要修幾學分",       # 沒有「我」：是畢業規定，不是我的畢業總檢
    "補辦學生證要多少錢",
    "宿舍可以放除濕機嗎",
    "獎學金申請的規定是什麼",
    "停修一學期最多幾科",
    "選課最多可以選幾學分",
])
def test_router_leaves_regulation_questions_alone(question):
    assert offline_router.route(question) is None


def test_router_arguments():
    assert offline_router.route("我下週有什麼事") == ("get_my_agenda", {"period": "next_week"})
    assert offline_router.route("我的宿舍報修處理得怎麼樣") == ("check_dorm_repairs", {"scope": "mine"})
    assert offline_router.route("幫我找日文課") == ("search_course_catalog", {"keyword": "日文", "avoid_my_schedule": False})
    assert offline_router.route("期中考是什麼時候") == ("get_campus_calendar", {"keyword": "期中考"})


# ---------------- 標準答案的文字配對 ----------------
def _answer(entry_id, questions, **kwargs):
    return standard_answers.StandardAnswer(id=entry_id, questions=questions, answer="答案", sources=[], **kwargs)


ANSWERS = [
    _answer("fee", ["補辦學生證要多少錢", "學生證遺失補發的費用", "學生證補發工本費"]),
    _answer("dryer", ["宿舍可以放除濕機嗎", "宿舍可以帶除濕機嗎"]),
    _answer("bus", ["校車時刻表在哪裡看", "學校有校車嗎"]),
]


def test_scores_rank_the_matching_entry_first():
    ranked = offline_search.scores("補辦學生證要多少錢", ANSWERS)
    assert ranked[0][0] == 0 and ranked[0][1] > 0.9
    assert offline_search.scores("宿舍能放除濕機嗎", ANSWERS)[0][0] == 1


def test_scores_ignore_stale_entries():
    stale = [_answer("old", ["補辦學生證要多少錢"], stale="文件改了")] + ANSWERS[1:]
    assert all(owner != 0 for owner, _, _ in offline_search.scores("補辦學生證要多少錢", stale))


def test_unrelated_question_has_low_score():
    ranked = offline_search.scores("圖書館幾點關門", ANSWERS)
    assert not ranked or ranked[0][1] < offline_search.MIN_SCORE


def test_match_standard_requires_confidence(monkeypatch):
    monkeypatch.setattr(standard_answers, "load", lambda catalog: ANSWERS)
    monkeypatch.setattr(standard_answers, "passes_rules", lambda question, entry, units: True)
    assert offline_search.match_standard("補辦學生證要多少錢", [], set()).id == "fee"
    assert offline_search.match_standard("圖書館幾點關門", [], set()) is None
    # 只沾到一部分的詞不算配到
    assert offline_search.match_standard("補辦學生證的悠遊卡退費要扣手續費嗎", [], set()) is None


def test_match_standard_respects_rules(monkeypatch):
    monkeypatch.setattr(standard_answers, "load", lambda catalog: ANSWERS)
    monkeypatch.setattr(standard_answers, "passes_rules", lambda question, entry, units: entry.id != "fee")
    assert offline_search.match_standard("補辦學生證要多少錢", [], set()) is None


def test_excerpts_answer_without_documents_says_so_and_has_no_semicolon():
    text = offline_search.excerpts_answer("隨便問問", [])
    assert "離線模式" in text and "；" not in text


# ---------------- 一輪對話：離線時不問模型 ----------------
class _FakeTool:
    def __init__(self, name):
        self.name = name
        self.description = name
        self.args = {}
        self.calls = []

    async def ainvoke(self, args):
        self.calls.append(args)
        return {"content": f"{self.name} 的結果"}


def _collect(generator):
    async def run():
        return [event async for event in generator]
    return asyncio.run(run())


def test_offline_turn_uses_the_rule_router():
    schedule = _FakeTool("get_my_schedule")
    events = _collect(supervisor_agent._offline_turn_events("我這學期的課表", "s1", "無", [schedule], {}))
    kinds = [e["type"] for e in events]
    assert kinds[0] == "offline" and "result" in kinds and kinds[-1] == "final"
    assert events[-1]["called_tools"] == ["get_my_schedule"]
    assert schedule.calls == [{}]


def test_offline_turn_falls_back_to_regulation_answer(monkeypatch):
    async def fake_regulation(query, history_str, result):
        result.update(content="離線的法規回答", sources=["a.pdf"], answer_cache=None)
        yield {"type": "token", "text": "離線的法規回答"}

    monkeypatch.setattr(supervisor_agent, "_regulation_answer_events", fake_regulation)
    events = _collect(supervisor_agent._offline_turn_events("補辦學生證要多少錢", "", "無", [_FakeTool("get_my_schedule")], {}))
    assert events[-1]["called_tools"] == ["search_campus_regulations"]
    assert events[-1]["agent_results"] == ["離線的法規回答"]


def test_api_failure_switches_to_offline_and_answers(monkeypatch):
    """線上時模型呼叫遇到額度用完：這一則改用規則回答，之後的訊息直接離線（不再問模型）。"""
    schedule = _FakeTool("get_my_schedule")
    calls = []

    class FailingModel:
        def bind_tools(self, tools, **kwargs):
            return self

        async def ainvoke(self, messages):
            calls.append(1)
            raise _status_error(openai.RateLimitError, 429)

    monkeypatch.setattr(supervisor_agent, "llm_smart", FailingModel())
    monkeypatch.setattr(supervisor_agent, "build_tools", lambda *a, **k: [schedule])

    async def no_cache(*a, **k):
        return False

    monkeypatch.setattr(supervisor_agent, "_cached_regulation_ready", no_cache)

    def run_turn():
        return _collect(supervisor_agent._agent_turn_events("我這學期的課表", "s1", "", {}, "無"))

    first = run_turn()
    assert first[-1]["called_tools"] == ["get_my_schedule"] and offline.is_offline()
    assert len(calls) == 1
    run_turn()
    assert len(calls) == 1  # 第二則直接離線，不再呼叫模型


# ---------------- 建議問題 ----------------
def test_offline_suggestions_do_not_call_the_model(monkeypatch):
    monkeypatch.setenv("NCUXPLORE_OFFLINE", "1")

    def boom():
        raise AssertionError("離線時不該呼叫模型")

    monkeypatch.setattr(suggestions, "_get_suggestion_llm", boom)
    monkeypatch.setattr(suggestions, "offline_answerable", lambda q: True)
    kind, questions = asyncio.run(suggestions.generate_suggestions("我這學期的課表", "結果", ["get_my_schedule"], logged_in=True))
    assert kind == "follow_ups" and questions


def test_offline_starter_questions_only_include_answerable_ones(monkeypatch):
    monkeypatch.setenv("NCUXPLORE_OFFLINE", "1")
    monkeypatch.setattr(suggestions, "offline_answerable", lambda q: "課表" in q)
    picks = suggestions.pick_starter_questions(logged_in=True)
    assert picks and all("課表" in p["question"] for p in picks)


def test_followup_questions_are_not_matched_alone():
    """離線時有前文也會拿這一句單獨去配標準答案，但接續詞開頭或太短的追問要看前文，不能單獨配。"""
    from backend.rag import academic_agent

    for question in ["那物理系呢？", "還有嗎？", "所以呢", "為什麼？", "再說清楚一點"]:
        assert academic_agent._looks_like_followup(question), question
    for question in ["週末在學校可以去哪裡吃東西？", "補辦學生證要多少錢？", "學士服在哪借？"]:
        assert not academic_agent._looks_like_followup(question), question
