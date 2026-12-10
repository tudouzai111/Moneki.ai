"""回归测试：每一条对应 DEBUG_LOG.md 里的一个问题。

这些测试都跑真实的 data/ 与 knowledge_base/，不借用 conftest.py 里那个
把 `Retriever.search` 换成固定返回的 `client` 夹具——那个夹具正是
“测试全绿但线上检索是坏的”的原因。

第二轮的四类问题在文件末尾，用 `round2_case` 夹具构造同一套改动。
"""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
sys.path.insert(0, str(ROOT))

DATA_DIR = WORKSPACE / "data"
KB_DIR = WORKSPACE / "knowledge_base"


# ---------------------------------------------------------------- 问题 1
# cleaning.py：去重按 order_id 而不是按七个字段，合法多行订单被误删。


def _clean(tmp_path: Path):
    from kbqa.cleaning import build_clean_db

    return build_clean_db(DATA_DIR / "pos.db", tmp_path / "clean.db")


def test_cleaning_keeps_multi_line_orders(tmp_path):
    """同一订单点两个不同商品：两行都要留下，只算重复的才去掉。"""
    report = _clean(tmp_path)
    # 18506 原始行里，重复行只有 100 条；按 order_id 去重会误删到 429 条。
    assert report.removed["6_duplicate_row"] == 100
    assert report.kept_rows == 18168


def test_cleaning_keeps_refund_rows(tmp_path):
    report = _clean(tmp_path)
    assert report.kept_refund_rows == 82
    assert report.kept_sales_rows == 18086


# ---------------------------------------------------------------- 问题 2
# tools.py：净营业额把退款行排掉、订单数按明细行数算、销量没减退款。


@pytest.fixture(scope="module")
def tools(tmp_path_factory):
    from kbqa.cleaning import build_clean_db
    from kbqa.tools import DataTools

    target = tmp_path_factory.mktemp("db") / "clean.db"
    build_clean_db(DATA_DIR / "pos.db", target)
    return DataTools(target)


def test_summary_counts_refunds_into_net_revenue(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["refund_amount"] == 711.0
    assert got["net_revenue"] == 157717.0


def test_summary_orders_are_distinct_order_ids(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["orders"] == 4286          # 明细行数是 6572+
    assert got["aov"] == 36.8


def test_summary_qty_subtracts_refund_qty(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["qty"] == 6572


def test_summary_with_store_and_product_filter(tools):
    assert tools.query_metrics("2026-07-01", "2026-07-31", "S02") == {
        "start": "2026-07-01", "end": "2026-07-31", "store_id": "S02", "product_id": None,
        "net_revenue": 41098.0, "refund_amount": 214.0, "orders": 883,
        "aov": 46.54, "qty": 1333,
    }
    assert tools.query_metrics("2026-08-01", "2026-08-31", None, "P21")["net_revenue"] == 11072.0


def test_summary_empty_range_is_zero_not_error(tools):
    got = tools.query_metrics("2026-09-01", "2026-09-30")
    assert got["net_revenue"] == 0.0 and got["orders"] == 0
    assert got["aov"] is None and got["qty"] == 0


def test_daily_fills_every_day_in_range(tools):
    days = tools.daily_metrics("2026-06-08", "2026-06-12", "S03")["days"]
    assert [d["date"] for d in days] == [
        "2026-06-08", "2026-06-09", "2026-06-10", "2026-06-11", "2026-06-12"
    ]
    assert [d["net_revenue"] for d in days] == [0.0, 0.0, 0.0, 0.0, 842.0]
    assert [d["orders"] for d in days] == [0, 0, 0, 0, 27]
    assert days[0]["aov"] is None and days[-1]["aov"] == 31.19


# ---------------------------------------------------------------- 问题 3
# loader.py：只认 .md，.txt 与 .html 的文档整篇进不了索引。


def test_loader_reads_txt_and_html():
    from kbqa.loader import load_knowledge_base

    documents, _ = load_knowledge_base(KB_DIR)
    ids = {doc.doc_id for doc in documents}
    assert "KB-062" in ids, "GBK 导出的 .txt 没进索引"
    assert "KB-022" in ids, "英文邮件 .txt 没进索引"
    assert "KB-061" in ids, "FAQ .html 没进索引"
    assert len(ids) == 35


def test_loader_html_keeps_visible_text():
    from kbqa.loader import load_document

    doc = load_document(KB_DIR / "reference" / "KB-061_常见问题FAQ.html")
    assert doc is not None
    assert "发票" in doc.text
    assert "<" not in doc.text


def test_loader_gbk_txt_decodes():
    from kbqa.loader import load_document

    doc = load_document(KB_DIR / "legacy" / "KB-062_旧OA导出_营业时间调整通知.txt")
    assert doc is not None
    assert "营业" in doc.text


# ---------------------------------------------------------------- 问题 4
# index.py：build_index 用 dict 把每篇文档压成最后一块。


def test_index_keeps_every_chunk_of_a_document():
    from kbqa.index import build_index

    index = build_index(KB_DIR)
    per_doc: dict[str, int] = {}
    for chunk in index.chunks:
        per_doc[chunk.doc_id] = per_doc.get(chunk.doc_id, 0) + 1
    assert len(index.docs_meta) == 35
    assert per_doc["KB-001"] > 1, "一篇文档只剩一块"
    assert len(index.chunks) > len(index.docs_meta) * 2


# ---------------------------------------------------------------- 问题 5
# index.py：缓存键只哈希版本号，换了知识库也不会重建。


def test_cache_key_changes_when_kb_changes(tmp_path):
    from kbqa.index import content_key

    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "KB-001_a.md").write_text("第一版内容", encoding="utf-8")
    before = content_key(kb)
    (kb / "KB-001_a.md").write_text("第二版内容", encoding="utf-8")
    assert content_key(kb) != before, "改了文档内容，缓存键却没变"


def test_cache_key_changes_when_doc_added(tmp_path):
    from kbqa.index import content_key

    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "KB-001_a.md").write_text("内容", encoding="utf-8")
    before = content_key(kb)
    (kb / "KB-002_b.md").write_text("新文档", encoding="utf-8")
    assert content_key(kb) != before


def test_load_index_rebuilds_on_changed_kb(tmp_path):
    from kbqa.index import load_index

    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "KB-001_a.md").write_text("净营业额怎么算", encoding="utf-8")
    cache = tmp_path / "index.json"
    first = load_index(kb, cache)
    assert "KB-002" not in first.docs_meta
    (kb / "KB-002_b.md").write_text("新的通知", encoding="utf-8")
    second = load_index(kb, cache)
    assert "KB-002" in second.docs_meta, "换了知识库却还在用旧缓存"


# ---------------------------------------------------------------- 问题 6
# service.py：health 的 kb_docs 数的是目录里的文件数。


def test_health_kb_docs_counts_indexed_documents(tmp_path):
    from kbqa.config import Settings
    from kbqa.service import Service

    kb = tmp_path / "kb"
    kb.mkdir()
    (kb / "KB-001_a.md").write_text("口径手册", encoding="utf-8")
    (kb / "KB-002_b.md").write_text("退款政策", encoding="utf-8")
    (kb / "README.md").write_text("目录说明，不是文档", encoding="utf-8")

    var_dir = tmp_path / "var"
    settings = Settings(
        data_dir=DATA_DIR, kb_dir=kb, var_dir=var_dir,
        today=__import__("datetime").date(2026, 9, 1),
        llm_base_url="", llm_api_key="", llm_model="", llm_timeout=1.0, chat_budget=1.0,
    )
    body = Service(settings).health()
    assert body["kb_docs"] == 2, "把 README.md 也数成文档了"


# ---------------------------------------------------------------- 问题 7
# tokenizer.py：按空白切词，中文整句变成一个 token，BM25 命中不了。


def test_tokenize_chinese_into_ngrams():
    from kbqa.tokenizer import tokenize

    tokens = set(tokenize("外卖订单多久内可以申请退款"))
    assert "退款" in tokens
    assert "外卖" in tokens
    assert "多久" in tokens
    assert "外卖订单多久内可以申请退款" not in tokens, "整句被当成一个词"


def test_tokenize_keeps_ascii_words():
    from kbqa.tokenizer import tokenize

    tokens = set(tokenize("Supplier Email Salmon Incident"))
    assert {"supplier", "email", "salmon", "incident"} <= tokens


def test_index_scores_partial_chinese_overlap():
    """问句与文档不逐字相同，但共享二元组时必须有分数。"""
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    result = retriever.search("外卖订单多久内可以申请退款", top_k=5)
    assert "KB-013" in [hit.doc_id for hit in result.hits]


# ---------------------------------------------------------------- 问题 8
# retriever.py：中文问句命中英文邮件，靠的是文档互引；代表片段没挑到带金额的那段。


def test_cross_reference_graph_is_built():
    from kbqa.index import build_index, cross_references
    from kbqa.loader import load_knowledge_base

    documents, _ = load_knowledge_base(KB_DIR)
    graph = cross_references(documents)
    # KB-021 正文：“详见供应商邮件 KB-022”
    assert graph["KB-021"] == ["KB-022"]
    # 引用自己不算
    assert all(doc_id not in refs for doc_id, refs in graph.items())
    index = build_index(KB_DIR)
    assert index.references == graph


def test_cross_reference_lifts_the_referenced_document():
    """问“供应商赔了多少钱”：中文词在英文邮件里一个都命中不了，
    但命中的 KB-021 在正文里指名道姓指向 KB-022。"""
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    hits = retriever.search("三文鱼那次断供供应商赔了多少钱", top_k=5).hits
    assert "KB-022" in [hit.doc_id for hit in hits]


def test_representative_chunk_carries_the_asked_value():
    """文档对了还不够：代表片段得是写着金额的那一段，不是结尾的免责声明。"""
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    hit = next(
        h for h in retriever.search("三文鱼那次断供供应商赔了多少钱", top_k=5).hits
        if h.doc_id == "KB-022"
    )
    assert "8,600" in hit.text


# ---------------------------------------------------------------- 端到端
# 契约 §4：必须恰好返回 top_k 条。


def test_retrieve_returns_exactly_top_k():
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    for top_k in (1, 5, 10, 50):
        hits = retriever.search("退款政策", top_k=top_k).hits
        assert len(hits) == top_k
        assert all(hit.doc_id and hit.chunk_id and hit.text for hit in hits)
        assert [hit.score for hit in hits] == sorted(
            (hit.score for hit in hits), reverse=True
        )


def test_retrieve_is_sorted_when_padded():
    """一个词都没命中时结果全是补齐的，排序仍然要从高到低。"""
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    hits = retriever.search("zzzqqq", top_k=8).hits
    assert len(hits) == 8
    assert [hit.score for hit in hits] == sorted((hit.score for hit in hits), reverse=True)


def test_public_retrieval_questions_all_hit():
    """公开题库里的 15 道检索题全部命中金标文档。"""
    import json

    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    retriever = Retriever(build_index(KB_DIR), __import__("datetime").date(2026, 9, 1))
    path = WORKSPACE / "eval" / "public_questions.jsonl"
    questions = [
        json.loads(line) for line in path.open(encoding="utf-8")
    ]
    failed = []
    for question in questions:
        if question["category"] != "retrieval":
            continue
        got = [h.doc_id for h in retriever.search(question["query"], top_k=question["top_k"]).hits]
        gold = question.get("gold_all") or question.get("gold_any")
        ok = (
            all(g in got for g in gold)
            if "gold_all" in question
            else any(g in got for g in gold)
        )
        if not ok:
            failed.append((question["id"], gold, got))
    assert not failed, failed



# ---------------------------------------------------------------- 第二轮
# 每一类都先在 tools/round2_repro.py 里构造用例复现过，这里把它固化成测试。
# 夹具建的是同一套改动：KB-003 加别名、KB-043 门店限定通知、零金额明细、
# KB-074 文件头写错 doc_id、KB-013 改废止并加 KB-015。


@pytest.fixture(scope="module")
def round2_case(tmp_path_factory):
    sys.path.insert(0, str(ROOT / "tools"))
    import round2_repro

    tmp = tmp_path_factory.mktemp("round2")
    data, kb = round2_repro.build_case(tmp)

    from kbqa.cleaning import build_clean_db
    from kbqa.index import build_index
    from kbqa.retriever import Retriever
    from kbqa.tools import DataTools

    clean_db = tmp / "var" / "clean.db"
    build_clean_db(data / "pos.db", clean_db)
    tools = DataTools(clean_db)
    index = build_index(kb)
    yield tools, Retriever(index, date(2026, 9, 1)), index
    tools.close()


def test_round2_store_alias_finds_scoped_notice(round2_case):
    """别名表给 S04 加“三明治店”，新通知只在文件头声明 stores: [S04]。"""
    _, retriever, _ = round2_case
    got = [h.doc_id for h in retriever.search("三明治店周五开到几点", top_k=5).hits]
    assert "KB-043" in got


def test_round2_zero_amount_rows_are_not_sales(round2_case):
    """amount 为 0 的明细既不是销售行也不是退款行（KB-001 §4）。"""
    tools, _, _ = round2_case
    assert tools.valid_sales_rows() == 18168
    june5 = tools.query_metrics("2026-06-05", "2026-06-05", "S01")
    assert (june5["orders"], june5["qty"], june5["net_revenue"]) == (26, 35, 704.0)


def test_round2_zero_amount_only_day_is_empty(round2_case):
    """只有零金额明细的日期：orders 为 0、aov 为 null，不是 0。"""
    tools, _, _ = round2_case
    day = tools.daily_metrics("2026-04-30", "2026-04-30")["days"][0]
    assert day["orders"] == 0
    assert day["aov"] is None
    assert day["net_revenue"] == 0.0


def test_round2_doc_id_comes_from_filename(round2_case):
    """文件名 KB-074、文件头写 doc_id: KB-047，返回的必须是 KB-074。"""
    _, retriever, index = round2_case
    got = [h.doc_id for h in retriever.search("冷柜除霜多久做一次", top_k=5).hits]
    assert "KB-074" in got
    assert "KB-047" not in got
    assert "KB-074" in index.docs_meta
    assert "KB-047" not in index.docs_meta


@pytest.mark.parametrize(
    "query,expected",
    [
        ("2026年5月的时候外卖订单的退款期限是多久", "KB-012"),
        ("2026年6月的时候充500送多少", "KB-010"),
        ("今年7月的时候外卖订单多久内可以退款", "KB-013"),
    ],
)
def test_round2_returns_the_version_effective_at_that_time(round2_case, query, expected):
    """问过去某个时间的规定，要返回当时有效的那一版。"""
    _, retriever, _ = round2_case
    got = [h.doc_id for h in retriever.search(query, top_k=5).hits]
    assert expected in got


def test_round2_time_parsing_picks_the_right_as_of():
    """判定时点用那段时间的最后一天。"""
    from kbqa.timeparse import parse_time

    today = date(2026, 9, 1)
    assert parse_time("2026年5月的时候…", today).as_of == date(2026, 5, 31)
    assert parse_time("今年7月的时候…", today).as_of == date(2026, 7, 31)
    # 没带时间就是今天
    assert parse_time("外卖订单多久内可以申请退款", today).as_of == today
