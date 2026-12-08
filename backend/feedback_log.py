"""回答的回饋紀錄：使用者在文字回答下面按「有幫助」「沒幫助」，存在 storage/feedback/（一個月一個 .jsonl）。

存的東西：時間、評價、沒幫助的原因（選項）、回答的種類、使用者的問題、回答的前半段、參考資料的檔名。
只存在這台電腦，不跟帳號連在一起（沒有學號、token）。問題跟回答是為了事後看哪一類的回答不好，
沒有這些只剩一個數字，看不出要補哪份文件或標準答案。

看統計，在專案根目錄執行：

    python -m backend.feedback_log                  # 最近 30 天
    python -m backend.feedback_log --days 7
    python -m backend.feedback_log --list           # 另外列出每一則沒幫助的問題

同一則回答按了又改（先有幫助、後來改成沒幫助）只算最後一次。
"""

import argparse
import hashlib
import json
import sys
import threading
from collections import Counter
from datetime import datetime, timedelta
from typing import Optional

from backend import paths
from backend.logging_config import make_print_logger

log = make_print_logger(__name__)

FEEDBACK_DIR = paths.STORAGE_DIR / "feedback"
RATINGS = ("up", "down")
# 沒幫助的原因：前端給選項，一鍵就好，不用打字
REASONS = {
    "wrong": "答案不對",
    "outdated": "資料過期了",
    "off_topic": "沒回答到我問的",
    "incomplete": "不夠完整",
    "other": "其他",
}
# 回答的種類：standard 標準答案、cached 之前整理好的回答、regulation 一般的法規問答（沒有前兩種標記的文字回答）
KINDS = ("standard", "cached", "regulation")
KIND_LABELS = {"standard": "標準答案", "cached": "快取的回答", "regulation": "一般回答"}
MAX_QUESTION = 500
MAX_ANSWER = 1500
MAX_SOURCES = 8

_lock = threading.Lock()


def answer_id(question: str, answer: str) -> str:
    """同一則回答（同一個問題、同一段回答）的編號，重複按的時候只算最後一次。"""
    return hashlib.sha256(f"{question}\n{answer}".encode("utf-8")).hexdigest()[:16]


def _month_file(when: datetime):
    return FEEDBACK_DIR / f"{when:%Y-%m}.jsonl"


def record(rating: str, question: str, answer: str, *, reason: str = "", kind: str = "regulation",
           sources: Optional[list] = None, when: Optional[datetime] = None) -> dict:
    """記一筆回饋，回傳存下來的內容。評價或種類不是已知的值就丟 ValueError（呼叫的人要擋掉亂填的）。"""
    if rating not in RATINGS:
        raise ValueError(f"評價只能是 {RATINGS}")
    if kind not in KINDS:
        kind = "regulation"
    if rating == "up" or reason not in REASONS:
        reason = "" if rating == "up" else "other"
    when = when or datetime.now()
    item = {
        "time": when.isoformat(timespec="seconds"),
        "id": answer_id(question, answer),
        "rating": rating,
        "reason": reason,
        "kind": kind,
        "question": question.strip()[:MAX_QUESTION],
        "answer": answer.strip()[:MAX_ANSWER],
        "sources": [str(s)[:200] for s in (sources or [])[:MAX_SOURCES]],
    }
    try:
        with _lock:
            FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
            with _month_file(when).open("a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
    except OSError as e:
        log(f"[回饋紀錄] 寫入失敗：{e}")
    return item


def load_records(since: datetime) -> list[dict]:
    """since 之後的回饋，同一則回答只留最後一次。"""
    latest: dict[str, dict] = {}
    for path in sorted(FEEDBACK_DIR.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                if datetime.fromisoformat(item["time"]) >= since:
                    latest[item["id"]] = item  # 檔案裡是照時間排的，後面的蓋掉前面的
            except (ValueError, KeyError):
                continue
    return sorted(latest.values(), key=lambda r: r["time"])


def summarize(records: list[dict], show_list: bool = False) -> str:
    if not records:
        return "這段時間沒有收到回饋。"
    up = sum(1 for r in records if r["rating"] == "up")
    down = len(records) - up
    lines = [f"共 {len(records)} 則回饋：有幫助 {up}、沒幫助 {down}（{up / len(records):.0%} 有幫助）", ""]
    lines.append("依回答種類")
    for kind in KINDS:
        rows = [r for r in records if r["kind"] == kind]
        if rows:
            good = sum(1 for r in rows if r["rating"] == "up")
            lines.append(f"    {KIND_LABELS[kind]}：{len(rows)} 則，有幫助 {good}、沒幫助 {len(rows) - good}")
    reasons = Counter(r["reason"] for r in records if r["rating"] == "down")
    if reasons:
        lines += ["", "沒幫助的原因"]
        lines += [f"    {REASONS.get(reason, reason)}：{count}" for reason, count in reasons.most_common()]
    files = Counter(src for r in records if r["rating"] == "down" for src in r["sources"])
    if files:
        lines += ["", "沒幫助的回答最常引用的文件（要優先檢查這幾份）"]
        lines += [f"    {count} 次  {name}" for name, count in files.most_common(8)]
    if show_list:
        lines += ["", "沒幫助的問題"]
        for r in (r for r in records if r["rating"] == "down"):
            lines.append(f"    [{r['time'][:10]}｜{KIND_LABELS.get(r['kind'], r['kind'])}｜{REASONS.get(r['reason'], '')}] {r['question']}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="回答的回饋統計")
    parser.add_argument("--days", type=int, default=30, help="看最近幾天（預設 30）")
    parser.add_argument("--list", action="store_true", help="另外列出每一則沒幫助的問題")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    records = load_records(datetime.now() - timedelta(days=args.days))
    print(summarize(records, show_list=args.list))


if __name__ == "__main__":
    main()
