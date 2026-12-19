"""離線模式的備援回答：配不到標準答案時，用 Google Gemini 根據離線檢索挑出的文件寫回答（2026-12-19 加的）。

為什麼：OpenAI 專案的花費上限不會解除，12/22 的展示只能離線。離線時法規問題配不到標準答案就只能列文件原文，
Gemini 有免費額度，拿來補這一個缺口就好：
- 只負責「根據文件寫回答」。選文件（offline_search.excerpts）、選工具（offline_router）、標準答案配對都還是本機規則，
  不用重做向量，也不用重新評估選工具。
- 沒有 GEMINI_API_KEY（寫在 .env）、被限額、連不上、逾時，一律退回原本的「列文件原文」，不會比沒有這個功能更差。
- 送給 Google 的只有「這一題的問題文字」跟「挑出來的法規文件內容」（公開文件），不含帳號、成績、對話紀錄。
  免費額度的資料可能被 Google 用來改進模型，所以個人資料絕對不要加進這裡。
- 不寫進回答快取（快取只存 OpenAI 流程挑文件後的回答）。

設定（.env）：
  GEMINI_API_KEY=...        從 https://aistudio.google.com/apikey 拿，免費
  GEMINI_MODEL=...          選填，想指定模型時用（沒設就依序試 DEFAULT_MODELS）
  NCUXPLORE_GEMINI=0        選填，關掉這個備援
"""

import json
import os
import time
from datetime import date
from typing import Iterator, Optional

import httpx
from dotenv import load_dotenv

from backend.logging_config import make_print_logger

print = make_print_logger(__name__)

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
# 2026-12-19 實測（免費金鑰）：flash-lite 第一個字約 1～2 秒，3.5-flash 跟 3.6-flash 連很短的問題都要等約 39 秒（展示不能等），
# 所以 flash-lite 放第一個，回答的品質夠用（文件都附在問題裡）
DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.6-flash")
TIMEOUT = httpx.Timeout(45.0, connect=8.0)
# 限額、連不上之後先不要再試這麼久，不然每一題都要多等一次逾時
COOLDOWN_SECONDS = 120
DOCUMENTS = 4  # 最多送幾份文件
DOCUMENT_CHARS = 20_000  # 每份文件最多送多少字（太長的只留跟問題最相關的幾段前後）
WINDOW_CHARS = 2_500
MAX_ANSWER_TOKENS = 1_500
THINKING_LEVEL = "minimal"
FOOTER = "\n\n*以上由 Gemini 根據這幾份文件整理，數字跟日期請以下方參考資料的原文為準。*"

SYSTEM_PROMPT = """你是國立中央大學的校園法規問答助理。使用者的問題會附上幾份學校的文件內容，請只根據這些文件回答。

規則：
1. 只能用文件裡寫的內容。文件沒有寫到的，直接說「文件裡沒有寫到這一點」，建議洽詢承辦單位，不要自己推測或補充。
2. 數字、日期、金額、學分、條件要跟文件一字不差，不要四捨五入或換算。
3. 不同文件講法不一樣時，兩種都寫出來並說明各自適用的對象或年度。有「舊版」「已廢止」字樣的不要當成現行規定。
4. 用繁體中文，標點用全形。先直接回答，再補充必要的條件，簡潔，重點用粗體。
5. 回答裡可以提到依據的文件名稱，但不要用 [1] 這種編號。"""


class GeminiError(Exception):
    """Gemini 這次用不了（沒金鑰、限額、連不上、被擋、沒有內容）。呼叫端退回列文件原文。"""


_state = {"blocked_until": 0.0, "model": ""}


def api_key() -> str:
    load_dotenv()
    return os.getenv("GEMINI_API_KEY", "").strip()


def enabled() -> bool:
    """有金鑰、沒有被關掉、也不在剛失敗的冷卻期內。"""
    if os.getenv("NCUXPLORE_GEMINI", "").strip() == "0":
        return False
    return bool(api_key()) and time.monotonic() >= _state["blocked_until"]


def configured() -> bool:
    """有設金鑰而且沒被關掉（不看冷卻期）。畫面上的說明用這個。"""
    return os.getenv("NCUXPLORE_GEMINI", "").strip() != "0" and bool(api_key())


def _models() -> list[str]:
    chosen = os.getenv("GEMINI_MODEL", "").strip()
    if chosen:
        return [chosen]
    first = _state["model"]
    return ([first] if first else []) + [m for m in DEFAULT_MODELS if m != first]


def _document_text(doc, passages: list[str]) -> str:
    """文件內容。夠短就整份給，太長就留開頭跟最相關那幾段的前後。"""
    text = doc.text
    if len(text) <= DOCUMENT_CHARS:
        return text
    spans = [(0, min(len(text), 2_000))]
    for passage in passages:
        at = text.find(passage[:40])
        if at >= 0:
            spans.append((max(0, at - WINDOW_CHARS), min(len(text), at + len(passage) + WINDOW_CHARS)))
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    pieces, used = [], 0
    for start, end in merged:
        piece = text[start:end][: max(0, DOCUMENT_CHARS - used)]
        if not piece:
            break
        pieces.append(piece)
        used += len(piece)
    return "\n…（中間省略）…\n".join(pieces)


def build_prompt(question: str, found: list[tuple], today: Optional[date] = None) -> str:
    """found：offline_search.excerpts 的結果 [(文件, [相關段落])]。"""
    today = today or date.today()
    parts = [f"今天是 {today.year} 年 {today.month} 月 {today.day} 日。", "", "# 文件", ""]
    for number, (doc, passages) in enumerate(found, 1):
        title = doc.card.get("title") or doc.file_name
        version = doc.card.get("version") or ""
        parts.append(f"## 文件 {number}：{title}" + (f"（{version}）" if version else ""))
        parts.append(_document_text(doc, passages))
        parts.append("")
    parts += ["# 問題", question]
    return "\n".join(parts)


def _chunks(lines: Iterator[str]) -> Iterator[str]:
    """Server-Sent Events 的每一行 → 回答的文字片段（略過「思考」的部分）。"""
    for line in lines:
        if not line.startswith("data:"):
            continue
        try:
            payload = json.loads(line[5:].strip())
        except ValueError:
            continue
        blocked = (payload.get("promptFeedback") or {}).get("blockReason")
        if blocked:
            raise GeminiError(f"問題被 Gemini 擋下來：{blocked}")
        for candidate in payload.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                if part.get("text") and not part.get("thought"):
                    yield part["text"]


def _block(seconds: float = COOLDOWN_SECONDS) -> None:
    _state["blocked_until"] = time.monotonic() + seconds


def stream_answer(question: str, found: list[tuple], client: Optional[httpx.Client] = None) -> Iterator[str]:
    """逐段回傳 Gemini 根據文件寫的回答。還沒有任何內容就失敗（沒金鑰、限額、連不上…）丟 GeminiError，
    已經送出一部分之後才斷掉也丟 GeminiError（呼叫端自己決定怎麼收尾）。"""
    key = api_key()
    if not key:
        raise GeminiError("沒有設定 GEMINI_API_KEY")
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": build_prompt(question, found)}]}],
        # 不要想太久：展示要看到字很快出來
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": MAX_ANSWER_TOKENS,
                             "thinkingConfig": {"thinkingLevel": THINKING_LEVEL}},
    }
    own_client = client is None
    client = client or httpx.Client(timeout=TIMEOUT)
    last_error: Optional[GeminiError] = None
    try:
        for model in _models():
            sent = False
            try:
                with client.stream("POST", f"{API_BASE}/{model}:streamGenerateContent?alt=sse", json=body,
                                   headers={"x-goog-api-key": key, "Content-Type": "application/json"}) as response:
                    if response.status_code in (400, 404):
                        # 模型名稱不對或這把金鑰用不了這個模型：換下一個
                        response.read()
                        if "API key" in response.text or "API_KEY" in response.text:
                            _block(600)
                            raise GeminiError("GEMINI_API_KEY 無效")
                        last_error = GeminiError(f"{model} 用不了（{response.status_code}）：{response.text[:200]}")
                        continue
                    if response.status_code != 200:
                        response.read()
                        _block()
                        raise GeminiError(f"{model} 回 {response.status_code}：{response.text[:200]}")
                    for text in _chunks(response.iter_lines()):
                        sent = True
                        yield text
                if not sent:
                    raise GeminiError(f"{model} 沒有回任何內容")
                _state["model"] = model
                return
            except httpx.HTTPError as e:
                _block()
                raise GeminiError(f"連不上 Gemini：{type(e).__name__}") from e
            except GeminiError:
                if sent:
                    _block(30)
                raise
        raise last_error or GeminiError("沒有可用的 Gemini 模型")
    finally:
        if own_client:
            client.close()
