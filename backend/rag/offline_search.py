"""離線的法規問答：不呼叫 OpenAI，只用本機的資料（2026-12-19 加的，見 backend/offline.py）。

1. 標準答案的文字配對（match_standard）：問題跟每一則標準答案的各種問法比字元二元組的相似度（依詞的稀有程度加權），
   再過 standard_answers.passes_rules 的規則（系所、學制、數字）。線上的配對靠向量找候選、再讓模型確認，
   這裡沒有模型確認那一關，所以門檻訂得比較嚴：寧可配不到（改列文件原文），也不要配錯。
   門檻用 rag_eval/standard_match.json 調（python rag_eval/run_standard_offline.py --sweep），配錯要是 0（2026-12-19：應該配到的 191 題配到 111 題，故意找的 137 題相近題配錯 0）。
2. 文件原文節錄（excerpts）：配不到標準答案時，用關鍵字（academic_agent.keyword_scores）找最相關的文件，
   再從全文挑出最像問題的幾段，連同文件連結列給使用者。不生成答案，所以不會編造，但要使用者自己讀。
"""

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from typing import Optional

from backend.rag import rag_documents, standard_answers

# 配對的門檻（rag_eval/run_standard_offline.py 調出來的，見該檔案的說明）
MIN_SCORE = 0.45     # 最像的那則的相似度（0~1）
MIN_COVERAGE = 0.80  # 問題裡的詞有多少比例在那則標準問法裡出現（用 idf 加權）
MIN_MARGIN = 0.06    # 跟第二名（通過規則的別則）的差距，太接近代表分不出是哪一則

# 這些字太常出現、不代表問題的主題，算相似度時不計
_FILLER = set("請問我想知道有沒嗎呢啊吧的了是要可以能不會怎麼樣如何什麼哪個一下需那這就都也還和跟與及或在")

_lock = threading.Lock()
_index: dict = {"key": None, "idf": {}, "rows": []}


def grams(text: str) -> set[str]:
    """字元二元組（中文）加上英數字的詞（GPA、114、TOEIC）。先照 rag_documents.normalize_text 整理寫法。"""
    text = rag_documents.normalize_text(text).lower()
    found: set[str] = set(re.findall(r"[a-z]+|\d+(?:\.\d+)?", text))
    for chunk in re.findall(r"[\u3400-\u9fff]+", text):
        chars = [c for c in chunk if c not in _FILLER]
        # 去掉虛字之後再相接，「補辦學生證要多少錢」→「補辦學生證多少錢」，詞才連得起來
        found.update(a + b for a, b in zip(chars, chars[1:]))
        if len(chars) == 1:
            found.add(chars[0])
    return found


@dataclass
class _Row:
    owner: int
    grams: set


def _build(answers: list) -> tuple[dict, list[_Row]]:
    rows = [_Row(i, grams(q)) for i, entry in enumerate(answers) if not entry.stale for q in entry.questions]
    document_frequency: Counter = Counter()
    for row in rows:
        document_frequency.update(row.grams)
    size = max(len(rows), 1)
    idf = {g: math.log((size + 1) / (n + 0.5)) + 0.1 for g, n in document_frequency.items()}
    return idf, rows


def _index_for(answers: list) -> tuple[dict, list[_Row]]:
    key = id(answers)
    with _lock:
        if _index["key"] != key:
            idf, rows = _build(answers)
            _index.update(key=key, idf=idf, rows=rows)
        return _index["idf"], _index["rows"]


def _weight(items: set, idf: dict, default: float) -> float:
    return sum(idf.get(g, default) for g in items)


def scores(question: str, answers: list) -> list[tuple[int, float, float]]:
    """每一則標準答案的 (編號, 相似度, 涵蓋率)，取它最像的那種問法，由高到低。"""
    idf, rows = _index_for(answers)
    asked = grams(question)
    if not asked:
        return []
    unseen = max(idf.values(), default=1.0)  # 標準問法從沒出現過的詞，視為很稀有
    asked_weight = _weight(asked, idf, unseen)
    best: dict[int, tuple[float, float]] = {}
    for row in rows:
        shared = asked & row.grams
        if not shared:
            continue
        shared_weight = _weight(shared, idf, unseen)
        cosine = shared_weight / math.sqrt(asked_weight * _weight(row.grams, idf, unseen))
        coverage = shared_weight / asked_weight
        if row.owner not in best or cosine > best[row.owner][0]:
            best[row.owner] = (cosine, coverage)
    return sorted(((owner, c, v) for owner, (c, v) in best.items()), key=lambda item: -item[1])


def match_standard(question: str, catalog: list, user_units: set[str], trace=None) -> Optional[standard_answers.StandardAnswer]:
    """離線配標準答案，沒有夠有把握的就回傳 None。"""
    note = trace or (lambda _: None)
    answers = standard_answers.load(catalog)
    ranked = [(answers[i], c, v) for i, c, v in scores(question, answers)]
    passed = [(entry, c, v) for entry, c, v in ranked if standard_answers.passes_rules(question, entry, user_units)]
    note(f"最像：{[(e.id, round(c, 3), round(v, 2)) for e, c, v in ranked[:3]]}")
    note(f"通過規則：{[(e.id, round(c, 3), round(v, 2)) for e, c, v in passed[:3]]}")
    if not passed:
        return None
    best, score, coverage = passed[0]
    if score < MIN_SCORE or coverage < MIN_COVERAGE:
        return None
    if len(passed) > 1 and score - passed[1][1] < MIN_MARGIN:
        return None
    return best


# ============================================================
# 文件原文節錄
# ============================================================
EXCERPT_DOCUMENTS = 3
EXCERPT_PASSAGES = 2
PASSAGE_CHARS = 420


MIN_PASSAGE_COVERAGE = 0.5  # 一段原文要涵蓋問題裡一半以上的詞，才列出來（不然列的常常只是碰巧有同一個詞）


def _passages(text: str, asked: set[str], limit: int) -> list[tuple[float, int, str]]:
    """全文切成一段一段（空行、換行分段，太長的再切），挑涵蓋問題的詞夠多的 limit 段：[(涵蓋率, 位置, 段落)]。"""
    pieces: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        while len(block) > PASSAGE_CHARS:
            cut = max(block.rfind("。", 0, PASSAGE_CHARS), block.rfind("\n", 0, PASSAGE_CHARS))
            cut = cut + 1 if cut > PASSAGE_CHARS // 3 else PASSAGE_CHARS
            pieces.append(block[:cut].strip())
            block = block[cut:].strip()
        if len(block) >= 12:
            pieces.append(block)
    scored = []
    for position, piece in enumerate(pieces):
        coverage = len(asked & grams(piece)) / max(len(asked), 1)
        if coverage >= MIN_PASSAGE_COVERAGE:
            scored.append((coverage, position, piece))
    return sorted(scored, key=lambda item: -item[0])[:limit]


def excerpts(question: str, catalog: list, limit: int = EXCERPT_DOCUMENTS) -> list[tuple]:
    """跟問題最相關的幾份文件，每份附幾段原文：[(文件, [段落])]。沒有哪段原文夠像問題就是空的。"""
    from backend.rag import academic_agent  # academic_agent 也會用到這個檔案，所以在這裡才 import

    index = academic_agent.search_index(catalog)
    keyword = academic_agent.keyword_scores(question, index)
    order = [i for i in keyword.argsort()[::-1] if keyword[i] >= academic_agent.MIN_KEYWORD_SCORE][:30]
    asked = grams(question)
    found = []
    for i in order:
        doc = catalog[i]
        if doc.superseded_by and not doc.cohort_edition:
            continue  # 舊版不列，新版會自己排進來
        passages = _passages(doc.text, asked, EXCERPT_PASSAGES)
        if passages:
            found.append((passages[0][0], doc, [p for _, _, p in sorted(passages, key=lambda item: item[1])]))
    found.sort(key=lambda item: -item[0])
    return [(doc, passages) for _, doc, passages in found[:limit]]


def excerpts_answer(question: str, found: list[tuple]) -> str:
    """文件原文節錄寫成給使用者看的回答（Markdown）。不帶分號。"""
    if not found:
        return (
            "目前是離線模式，我沒辦法即時查文件整理答案，而且事先整理好的常見問題裡也沒有這一題。\n\n"
            "可以換個說法再問一次，或是直接到學校網站查詢。"
        )
    lines = ["目前是離線模式，沒辦法即時整理答案。下面是跟你的問題最相關的文件原文，請直接參考：", ""]
    for doc, passages in found:
        title = doc.card.get("title") or doc.file_name
        lines.append(f"**{title}**")
        for passage in passages:
            lines.append("> " + passage.replace("\n", "\n> "))
        lines.append("")
    return "\n".join(lines).replace("；", "，").strip()
