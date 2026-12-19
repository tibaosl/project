"""離線展示模式：完全不呼叫 OpenAI 也能用（2026-12-19 加的）。

為什麼：OpenAI 專案的花費上限不會解除，12/22 的展示不能靠 API。離線時：
- 選工具改用規則（agent/offline_router.py），個人功能（課表、學業分析、畢業總檢、課程查詢…）本來就不用 OpenAI。
- 法規問答只用標準答案（文字相似度加規則配對）跟文件原文節錄（rag/offline_search.py），不即時生成答案。
- 「你可能還想問」用範例問題，不呼叫模型。

怎麼進入離線模式：
- `NCUXPLORE_OFFLINE=1`（寫在 .env）：一直離線，不會先試一次 OpenAI 再失敗。展示時用這個。
- 自動：呼叫 OpenAI 遇到額度用完（429）、金鑰無效、連不上、逾時，就記下來，之後的訊息直接走離線，
  不要每則都先等一次逾時。過 RETRY_SECONDS 之後下一則訊息再試一次線上，成功就回到線上。
"""

import os
import time
from typing import Optional

import httpx
import openai

from backend.logging_config import make_print_logger

print = make_print_logger(__name__)

# 自動離線之後隔多久再試一次線上
RETRY_SECONDS = int(os.getenv("NCUXPLORE_OFFLINE_RETRY", "600"))

_state: dict = {"since": 0.0, "reason": "", "retry_at": 0.0}

# 畫面上顯示給使用者看的說明
BADGE_TEXT = "離線模式"
NOTICE = ("目前是離線模式：不連線到 AI 服務，個人功能（課表、學業分析、畢業總檢、課程查詢等）照常使用，"
          "法規問題只回答事先整理好的常見問題，或列出最相關的文件原文。")
BADGE_TEXT_WITH_GEMINI = "備援模式"
NOTICE_WITH_GEMINI = ("目前是備援模式：不連線到 OpenAI，個人功能（課表、學業分析、畢業總檢、課程查詢等）照常使用。"
                      "法規問題先配對事先整理好的常見問題，配不到時由 Gemini 根據相關文件整理回答，連不上時改列文件原文。")


def notice() -> str:
    """畫面上顯示的離線說明。有設 Gemini 備援時要講清楚法規問題會送到 Google。"""
    from backend.rag import gemini_answer  # 避免啟動時互相 import

    return NOTICE_WITH_GEMINI if gemini_answer.configured() else NOTICE


def forced() -> bool:
    return os.getenv("NCUXPLORE_OFFLINE", "").strip() == "1"


def is_offline() -> bool:
    """現在要不要走離線（強制離線，或之前遇到 API 失敗、還沒到重試的時間）。"""
    return forced() or bool(_state["since"])


def should_try_online() -> bool:
    """這一則訊息要不要先試一次線上。沒有離線過、或自動離線之後過了 RETRY_SECONDS 才試（只試一次，
    試完不管成功失敗都重新計時，失敗會再 mark_offline）。強制離線永遠不試。"""
    if forced():
        return False
    if not _state["since"]:
        return True
    if time.time() >= _state["retry_at"]:
        _state["retry_at"] = time.time() + RETRY_SECONDS
        return True
    return False


def mark_offline(reason: str) -> None:
    now = time.time()
    if not _state["since"]:
        print(f"[Offline] 呼叫 OpenAI 失敗，改走離線模式：{reason}")
    _state.update(since=_state["since"] or now, reason=reason, retry_at=now + RETRY_SECONDS)


def mark_online() -> None:
    if _state["since"]:
        print("[Offline] OpenAI 又能用了，回到線上模式")
    _state.update(since=0.0, reason="", retry_at=0.0)


def label() -> str:
    """畫面上方標籤的字。有 Gemini 備援時法規問題照樣答得出來，叫「備援模式」，不然是「離線模式」。"""
    from backend.rag import gemini_answer

    return BADGE_TEXT_WITH_GEMINI if gemini_answer.configured() else BADGE_TEXT


def status() -> dict:
    return {"offline": is_offline(), "forced": forced(), "reason": "強制離線" if forced() else _state["reason"],
            "label": label(), "notice": notice()}


def api_unavailable(exc: BaseException) -> bool:
    """這個例外是不是「OpenAI 用不了」（額度、金鑰、連線、逾時、伺服器錯誤），這種才切離線。
    程式本身的錯誤（參數不對、解析失敗）不算，照平常處理。"""
    if isinstance(exc, (openai.APIConnectionError, openai.APITimeoutError, openai.AuthenticationError,
                        openai.PermissionDeniedError, openai.RateLimitError, openai.InternalServerError)):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code in (401, 402, 403, 429) or exc.status_code >= 500
    if isinstance(exc, (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError)):
        return True
    # 沒有設 OPENAI_API_KEY 時 SDK 丟的是 OpenAIError("The api_key client option must be set...")
    if isinstance(exc, openai.OpenAIError) and "api_key" in str(exc):
        return True
    cause: Optional[BaseException] = exc.__cause__ or exc.__context__
    return api_unavailable(cause) if cause is not None and cause is not exc else False
