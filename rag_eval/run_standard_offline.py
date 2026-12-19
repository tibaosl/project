"""離線的標準答案配對（backend/rag/offline_search.py）評估：跟 run_standard.py 用同一份 standard_match.json，
但完全不呼叫 OpenAI（文字相似度加規則，沒有模型確認那一關）。最重要的數字還是「配錯」，要是 0。

    python rag_eval/run_standard_offline.py            # 用 offline_search 現在的門檻
    python rag_eval/run_standard_offline.py --sweep    # 掃一組門檻，列出配錯 0 之中配到最多的
    python rag_eval/run_standard_offline.py --show     # 列出每一題沒配到或配錯的細節
"""

import argparse
import itertools
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("OPENAI_API_KEY", "offline-not-used")

from backend.rag import academic_agent as agent  # noqa: E402
from backend.rag import offline_search, standard_answers  # noqa: E402


def evaluate(cases: list, catalog: list, show: bool = False) -> dict:
    counts = {"ok": 0, "漏配": 0, "配錯": 0}
    lines = []
    for case in cases:
        question, expect = case["question"], case.get("expect")
        if standard_answers.asks_about_today(question):
            got = None
        else:
            steps: list[str] = []
            chosen = offline_search.match_standard(question, catalog, agent.mentioned_units(question), trace=steps.append)
            got = chosen.id if chosen else None
        if got == expect or (isinstance(expect, list) and got in expect):
            verdict = "ok"
        elif got is None:
            verdict = "漏配"
        else:
            verdict = "配錯"
        counts[verdict] += 1
        if show and verdict != "ok":
            lines.append(f"[{verdict}] {question}\n    期望 {expect}，配到 {got}\n    " + "\n    ".join(steps if not standard_answers.asks_about_today(question) else []))
    if show:
        print("\n".join(lines))
    return counts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    cases = json.loads((Path(__file__).resolve().parent / "standard_match.json").read_text(encoding="utf-8"))
    catalog = agent.get_catalog()
    answers = standard_answers.load(catalog)
    print(f"標準答案 {len(answers)} 則（能用 {sum(1 for e in answers if not e.stale)}），測試 {len(cases)} 題")
    if not args.sweep:
        counts = evaluate(cases, catalog, args.show)
        print(f"配對 {counts['ok']}｜漏配 {counts['漏配']}｜配錯 {counts['配錯']}（門檻 {offline_search.MIN_SCORE}／{offline_search.MIN_COVERAGE}／{offline_search.MIN_MARGIN}）")
        return
    results = []
    for score, coverage, margin in itertools.product((0.35, 0.40, 0.45, 0.50, 0.55, 0.60), (0.5, 0.6, 0.7, 0.8), (0.0, 0.03, 0.06, 0.10)):
        offline_search.MIN_SCORE, offline_search.MIN_COVERAGE, offline_search.MIN_MARGIN = score, coverage, margin
        counts = evaluate(cases, catalog)
        results.append((counts["配錯"], -counts["ok"], score, coverage, margin, counts))
    for wrong, neg_ok, score, coverage, margin, counts in sorted(results)[:12]:
        print(f"配錯 {wrong}｜配對 {-neg_ok}｜漏配 {counts['漏配']}｜門檻 {score}／{coverage}／{margin}")


if __name__ == "__main__":
    main()
