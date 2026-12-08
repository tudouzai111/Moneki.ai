"""本地检索评测台：不起服务，直接拿 public_questions.jsonl 里的 retrieval 题打分。

用法：python tools/retrieval_bench.py [--top 10]
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kbqa.index import build_index  # noqa: E402
from kbqa.retriever import Retriever  # noqa: E402

KB_DIR = ROOT.parent / "knowledge_base"
QUESTIONS = ROOT.parent / "eval" / "public_questions.jsonl"


def main() -> int:
    show_rank = "--top" in sys.argv
    index = build_index(KB_DIR)
    retriever = Retriever(index, date(2026, 9, 1))
    questions = [
        json.loads(line)
        for line in QUESTIONS.open(encoding="utf-8")
        if json.loads(line)["category"] == "retrieval"
    ]
    passed = 0
    for q in questions:
        hits = retriever.search(q["query"], top_k=q["top_k"]).hits
        got = [h.doc_id for h in hits]
        gold = q.get("gold_all") or q.get("gold_any")
        if "gold_all" in q:
            ok = all(g in got for g in gold)
        else:
            ok = any(g in got for g in gold)
        passed += ok
        if not ok or show_rank:
            wide = retriever.search(q["query"], top_k=12).hits
            ranks = {g: next((i + 1 for i, h in enumerate(wide) if h.doc_id == g), None) for g in gold}
            print("%s %s gold=%s rank=%s top5=%s" % (
                "OK  " if ok else "FAIL", q["id"], gold, ranks, got[:5]))
    print("retrieval %d/%d" % (passed, len(questions)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
