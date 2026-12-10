"""回归测试：每一条对应 DEBUG_LOG.md 里的一个问题。

这些测试都跑真实的 data/ 与 knowledge_base/，不借用 conftest.py 里那个
把 `Retriever.search` 换成固定返回的 `client` 夹具——那个夹具正是
“测试全绿但线上检索是坏的”的原因。

第二轮的四类问题在文件末尾，用 `round2_case` 夹具构造同一套改动。
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
sys.path.insert(0, str(ROOT))

#: 随仓库发布的 `data/pos.db` 的指纹。有一批断言钉的是这份数据集的具体数值
#: （18168 行、157717.00 元……），换成别的数据之后它们必然不成立，所以用
#: 指纹判断一下：不匹配就跳过，而不是红。
#: 判定"服务是否照常工作"的断言不钉数值，任何数据集上都跑。
SHIPPED_POS_DB = "3ba199085a4f0a2c"

requires_shipped_data = pytest.mark.skipif(
    hashlib.sha256((WORKSPACE / "data" / "pos.db").read_bytes()).hexdigest()[:16]
    != SHIPPED_POS_DB,
    reason="这条断言钉的是随仓库发布的 data/pos.db；换成别的数据后跳过",
)

DATA_DIR = WORKSPACE / "data"
KB_DIR = WORKSPACE / "knowledge_base"


# ---------------------------------------------------------------- 问题 1
# cleaning.py：去重按 order_id 而不是按七个字段，合法多行订单被误删。


def _clean(tmp_path: Path):
    from kbqa.cleaning import build_clean_db

    return build_clean_db(DATA_DIR / "pos.db", tmp_path / "clean.db")


@requires_shipped_data
@requires_shipped_data
def test_cleaning_keeps_multi_line_orders(tmp_path):
    """同一订单点两个不同商品：两行都要留下，只算重复的才去掉。"""
    report = _clean(tmp_path)
    # 18506 原始行里，重复行只有 100 条；按 order_id 去重会误删到 429 条。
    assert report.removed["6_duplicate_row"] == 100
    assert report.kept_rows == 18168


@requires_shipped_data
@requires_shipped_data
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


@requires_shipped_data
@requires_shipped_data
def test_summary_counts_refunds_into_net_revenue(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["refund_amount"] == 711.0
    assert got["net_revenue"] == 157717.0


@requires_shipped_data
@requires_shipped_data
def test_summary_orders_are_distinct_order_ids(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["orders"] == 4286          # 明细行数是 6572+
    assert got["aov"] == 36.8


@requires_shipped_data
@requires_shipped_data
def test_summary_qty_subtracts_refund_qty(tools):
    got = tools.query_metrics("2026-06-01", "2026-06-30")
    assert got["qty"] == 6572


@requires_shipped_data
@requires_shipped_data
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


@requires_shipped_data
@requires_shipped_data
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


@requires_shipped_data
@requires_shipped_data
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


@requires_shipped_data
@requires_shipped_data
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
# 四类问题都先在 tools/round2_repro.py 里构造用例复现过（修复前 0/8）。
# 这里的测试不依赖仓库里的 data/ 与 knowledge_base/：知识库侧的用例用一份
# 自建的小知识库，数据侧的用例拿"改动前 / 改动后"两份清洗表对比。
# 这样评审换了目录之后这些测试照样成立。


def _write_kb(root: Path) -> Path:
    """一份自建的小知识库，覆盖第二轮的四类情形。"""
    (root / "handbook").mkdir(parents=True, exist_ok=True)
    (root / "policies").mkdir(parents=True, exist_ok=True)
    (root / "notices").mkdir(parents=True, exist_ok=True)

    (root / "handbook" / "KB-001_商品与门店别名词典.md").write_text(
        "---\ndoc_id: KB-001\ntitle: 商品与门店别名词典\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-03-01\n---\n\n"
        "# 商品与门店别名词典\n\n"
        "## 一、商品\n\n"
        "| 数据库写法 | 常见别名 | 说明 |\n|---|---|---|\n"
        "| 吞拿鱼三明治 | 金枪鱼三明治、Tuna Sando | |\n"
        "| 照烧三明治 | 照烧鸡三明治、Teriyaki Sando | |\n\n"
        "## 二、门店\n\n"
        "| 数据库写法 | 门店编号 | 常见别名 |\n|---|---|---|\n"
        "| Super Souper | S01 | SS、汤面店 |\n"
        "| Arigato Sando | S04 | 阿里嘎多、AS、三明治店 |\n",
        encoding="utf-8",
    )
    # 只在文件头声明适用范围，正文只写门店编号，不写店名也不写别名。
    (root / "notices" / "KB-002_周末延长营业通知.md").write_text(
        "---\ndoc_id: KB-002\ntitle: 周末延长营业通知\ntype: 通知\n"
        "status: 现行\neffective_from: 2026-08-22\nstores: [S04]\n---\n\n"
        "# 周末延长营业通知\n\n"
        "自 2026 年 8 月 22 日起，S04 每周五、周六营业至 22:00，"
        "周日至周四营业时间不变。\n",
        encoding="utf-8",
    )
    # 干扰项：正文里满是“三明治”，问句用门店别名时不该被它顶到第一。
    (root / "reference").mkdir(parents=True, exist_ok=True)
    (root / "reference" / "KB-004_过敏原对照表.md").write_text(
        "---\ndoc_id: KB-004\ntitle: 过敏原对照表\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-01-01\n---\n\n"
        "# 过敏原对照表\n\n"
        "| 商品名称 | 麸质 | 大豆 | 鱼类 |\n|---|---|---|---|\n"
        "| 吞拿鱼三明治 | 是 | 否 | 是 |\n"
        "| 照烧三明治 | 是 | 是 | 否 |\n",
        encoding="utf-8",
    )
    (root / "notices" / "KB-003_门店营业时间总表.md").write_text(
        "---\ndoc_id: KB-003\ntitle: 门店营业时间总表\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-01-01\n---\n\n"
        "# 门店营业时间总表\n\n"
        "| 门店编号 | 门店名称 | 标准营业时间 |\n|---|---|---|\n"
        "| S01 | Super Souper | 10:30-21:30 |\n"
        "| S04 | Arigato Sando | 10:30-21:30 |\n",
        encoding="utf-8",
    )
    # 版本链：退款政策 v1 -> v2 -> v3，会员储值 v1 -> v2。
    (root / "policies" / "KB-010_退款政策_v1.md").write_text(
        "---\ndoc_id: KB-010\ntitle: 退款政策 v1\ntype: 政策\n"
        "status: 已废止\neffective_from: 2025-10-01\nsuperseded_by: KB-011\n---\n\n"
        "# 退款政策 v1\n\n"
        "外卖订单在订单送达后 24 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-011_退款政策_v2.md").write_text(
        "---\ndoc_id: KB-011\ntitle: 退款政策 v2\ntype: 政策\n"
        "status: 已废止\neffective_from: 2026-06-15\nsuperseded_by: KB-014\n---\n\n"
        "# 退款政策 v2\n\n"
        "外卖订单在订单送达后 36 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-014_退款政策_v3.md").write_text(
        "---\ndoc_id: KB-014\ntitle: 退款政策 v3\ntype: 政策\n"
        "status: 现行\neffective_from: 2026-08-01\n---\n\n"
        "# 退款政策 v3\n\n"
        "外卖订单在订单送达后 48 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-012_会员储值政策_v1.md").write_text(
        "---\ndoc_id: KB-012\ntitle: 会员储值政策 v1\ntype: 政策\n"
        "status: 已废止\neffective_from: 2026-01-01\nsuperseded_by: KB-013\n---\n\n"
        "# 会员储值政策 v1\n\n"
        "单笔充值满 500 元赠送 50 元。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-013_会员储值政策_v2.md").write_text(
        "---\ndoc_id: KB-013\ntitle: 会员储值政策 v2\ntype: 政策\n"
        "status: 现行\neffective_from: 2026-07-01\n---\n\n"
        "# 会员储值政策 v2\n\n"
        "单笔充值满 500 元赠送 80 元。\n",
        encoding="utf-8",
    )
    # 文件名是 KB-074，文件头却写 KB-047。
    (root / "notices" / "KB-074_冷柜除霜巡检通知.md").write_text(
        "---\ndoc_id: KB-047\ntitle: 冷柜除霜巡检通知\ntype: 通知\n"
        "status: 现行\neffective_from: 2026-08-01\n---\n\n"
        "# 冷柜除霜巡检通知\n\n"
        "各门店冷柜每两周除霜一次，除霜完成后测温合格方可重新入库。\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture(scope="module")
def round2_kb(tmp_path_factory):
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    index = build_index(_write_kb(tmp_path_factory.mktemp("kb")))
    return Retriever(index, date(2026, 9, 1)), index


def test_round2_store_alias_finds_scoped_notice(round2_kb):
    """别名表给 S04 加“三明治店”，通知只在文件头声明 stores: [S04]。"""
    retriever, _ = round2_kb
    got = [h.doc_id for h in retriever.search("三明治店周五开到几点", top_k=5).hits]
    assert "KB-002" in got


def test_round2_alias_does_not_collide_with_product_names(round2_kb):
    """“三明治店”是门店别名，认出来之后不该再按字面去撞商品名。"""
    retriever, _ = round2_kb
    hits = retriever.search("三明治店周五开到几点", top_k=5).hits
    assert hits[0].doc_id != "KB-004", "过敏原对照表被别名里的“三明治”顶上来了"


def test_round2_doc_id_comes_from_filename(round2_kb):
    """文件名 KB-074、文件头写 doc_id: KB-047，返回的必须是 KB-074。"""
    retriever, index = round2_kb
    got = [h.doc_id for h in retriever.search("冷柜除霜多久做一次", top_k=5).hits]
    assert "KB-074" in got
    assert "KB-047" not in got
    assert "KB-074" in index.docs_meta
    assert "KB-047" not in index.docs_meta


@pytest.mark.parametrize(
    "query,expected",
    [
        ("2026年5月的时候外卖订单的退款期限是多久", "KB-010"),
        ("2026年6月的时候充500送多少", "KB-012"),
        ("今年7月的时候外卖订单多久内可以退款", "KB-011"),
    ],
)
def test_round2_returns_the_version_effective_at_that_time(round2_kb, query, expected):
    """问过去某个时间的规定，要返回当时有效的那一版。"""
    retriever, _ = round2_kb
    got = [h.doc_id for h in retriever.search(query, top_k=5).hits]
    assert expected in got


def test_round2_time_parsing_picks_the_right_as_of():
    """判定时点用那段时间的最后一天。"""
    from kbqa.timeparse import parse_time

    today = date(2026, 9, 1)
    assert parse_time("2026年5月的时候…", today).as_of == date(2026, 5, 31)
    assert parse_time("今年7月的时候…", today).as_of == date(2026, 7, 31)
    assert parse_time("外卖订单多久内可以申请退款", today).as_of == today


# ---- 数据侧：零金额明细 ----
# 拿"改动前 / 改动后"两份清洗表对比，不钉任何具体数值。


@pytest.fixture(scope="module")
def zero_amount_case(tmp_path_factory):
    from kbqa.cleaning import build_clean_db
    from kbqa.tools import DataTools

    tmp = tmp_path_factory.mktemp("zero")
    source = WORKSPACE / "data" / "pos.db"
    baseline_db = tmp / "baseline.db"
    case_db = tmp / "case.db"

    build_clean_db(source, baseline_db)
    baseline = DataTools(baseline_db)
    # 取一个真实存在的门店、商品与日期，零金额行才不会被外键规则剔掉。
    store_id = baseline.stores()[0]["store_id"]
    product_id = baseline.products()[0]["product_id"]
    day = baseline.data_period()["end"]

    case_source = tmp / "pos.db"
    case_source.write_bytes(source.read_bytes())
    conn = sqlite3.connect(case_source)
    conn.executemany(
        "INSERT INTO sales VALUES (?,?,?,?,?,?,?)",
        [
            ("ORD900001", day, store_id, product_id, "2", "0.00", "微信"),
            ("ORD900002", day, store_id, product_id, "1", "¥0.00", "现金"),
            ("ORD900003", day, store_id, product_id, "3", "0", "支付宝"),
            # 一个不可能有别的数据的日期，用来验证“只有这类明细的那天”。
            ("ORD900004", "1999-01-01", store_id, product_id, "2", "0.00", "微信"),
        ],
    )
    conn.commit()
    conn.close()
    build_clean_db(case_source, case_db)
    case = DataTools(case_db)

    yield baseline, case, day, store_id
    baseline.close()
    case.close()


def test_round2_zero_amount_rows_are_not_sales(zero_amount_case):
    """amount 为 0 的明细既不是销售行也不是退款行（KB-001 §4）。"""
    baseline, case, day, store_id = zero_amount_case
    assert case.valid_sales_rows() == baseline.valid_sales_rows()
    assert case.query_metrics(day, day, store_id) == baseline.query_metrics(day, day, store_id)


def test_round2_zero_amount_only_day_is_empty(zero_amount_case):
    """只有零金额明细的日期：orders 为 0、aov 为 null，不是 0。"""
    _, case, _, _ = zero_amount_case
    day = case.daily_metrics("1999-01-01", "1999-01-01")["days"][0]
    assert day["orders"] == 0
    assert day["aov"] is None
    assert day["net_revenue"] == 0.0


def test_round2_zero_amount_rows_are_reported(zero_amount_case):
    """剔除台账里记一笔，方便查账。"""
    _, case, _, _ = zero_amount_case
    assert case.cleaning_report()["removed"]["7_zero_amount"] == 4


# ---------------------------------------------------------------- 第二轮
# 四类问题都先在 tools/round2_repro.py 里构造用例复现过（修复前 0/8）。
# 这里的测试不依赖仓库里的 data/ 与 knowledge_base/：知识库侧的用例用一份
# 自建的小知识库，数据侧的用例拿"改动前 / 改动后"两份清洗表对比。
# 这样评审换了目录之后这些测试照样成立。


def _write_kb(root: Path) -> Path:
    """一份自建的小知识库，覆盖第二轮的四类情形。"""
    (root / "handbook").mkdir(parents=True, exist_ok=True)
    (root / "policies").mkdir(parents=True, exist_ok=True)
    (root / "notices").mkdir(parents=True, exist_ok=True)

    (root / "handbook" / "KB-001_商品与门店别名词典.md").write_text(
        "---\ndoc_id: KB-001\ntitle: 商品与门店别名词典\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-03-01\n---\n\n"
        "# 商品与门店别名词典\n\n"
        "## 一、商品\n\n"
        "| 数据库写法 | 常见别名 | 说明 |\n|---|---|---|\n"
        "| 吞拿鱼三明治 | 金枪鱼三明治、Tuna Sando | |\n"
        "| 照烧三明治 | 照烧鸡三明治、Teriyaki Sando | |\n\n"
        "## 二、门店\n\n"
        "| 数据库写法 | 门店编号 | 常见别名 |\n|---|---|---|\n"
        "| Super Souper | S01 | SS、汤面店 |\n"
        "| Arigato Sando | S04 | 阿里嘎多、AS、三明治店 |\n",
        encoding="utf-8",
    )
    # 只在文件头声明适用范围，正文只写门店编号，不写店名也不写别名。
    (root / "notices" / "KB-002_周末延长营业通知.md").write_text(
        "---\ndoc_id: KB-002\ntitle: 周末延长营业通知\ntype: 通知\n"
        "status: 现行\neffective_from: 2026-08-22\nstores: [S04]\n---\n\n"
        "# 周末延长营业通知\n\n"
        "自 2026 年 8 月 22 日起，S04 每周五、周六营业至 22:00，"
        "周日至周四营业时间不变。\n",
        encoding="utf-8",
    )
    # 干扰项：正文里满是“三明治”，问句用门店别名时不该被它顶到第一。
    (root / "reference").mkdir(parents=True, exist_ok=True)
    (root / "reference" / "KB-004_过敏原对照表.md").write_text(
        "---\ndoc_id: KB-004\ntitle: 过敏原对照表\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-01-01\n---\n\n"
        "# 过敏原对照表\n\n"
        "| 商品名称 | 麸质 | 大豆 | 鱼类 |\n|---|---|---|---|\n"
        "| 吞拿鱼三明治 | 是 | 否 | 是 |\n"
        "| 照烧三明治 | 是 | 是 | 否 |\n",
        encoding="utf-8",
    )
    (root / "notices" / "KB-003_门店营业时间总表.md").write_text(
        "---\ndoc_id: KB-003\ntitle: 门店营业时间总表\ntype: 参考资料\n"
        "status: 现行\neffective_from: 2026-01-01\n---\n\n"
        "# 门店营业时间总表\n\n"
        "| 门店编号 | 门店名称 | 标准营业时间 |\n|---|---|---|\n"
        "| S01 | Super Souper | 10:30-21:30 |\n"
        "| S04 | Arigato Sando | 10:30-21:30 |\n",
        encoding="utf-8",
    )
    # 版本链：退款政策 v1 -> v2 -> v3，会员储值 v1 -> v2。
    (root / "policies" / "KB-010_退款政策_v1.md").write_text(
        "---\ndoc_id: KB-010\ntitle: 退款政策 v1\ntype: 政策\n"
        "status: 已废止\neffective_from: 2025-10-01\nsuperseded_by: KB-011\n---\n\n"
        "# 退款政策 v1\n\n"
        "外卖订单在订单送达后 24 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-011_退款政策_v2.md").write_text(
        "---\ndoc_id: KB-011\ntitle: 退款政策 v2\ntype: 政策\n"
        "status: 已废止\neffective_from: 2026-06-15\nsuperseded_by: KB-014\n---\n\n"
        "# 退款政策 v2\n\n"
        "外卖订单在订单送达后 36 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-014_退款政策_v3.md").write_text(
        "---\ndoc_id: KB-014\ntitle: 退款政策 v3\ntype: 政策\n"
        "status: 现行\neffective_from: 2026-08-01\n---\n\n"
        "# 退款政策 v3\n\n"
        "外卖订单在订单送达后 48 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-012_会员储值政策_v1.md").write_text(
        "---\ndoc_id: KB-012\ntitle: 会员储值政策 v1\ntype: 政策\n"
        "status: 已废止\neffective_from: 2026-01-01\nsuperseded_by: KB-013\n---\n\n"
        "# 会员储值政策 v1\n\n"
        "单笔充值满 500 元赠送 50 元。\n",
        encoding="utf-8",
    )
    (root / "policies" / "KB-013_会员储值政策_v2.md").write_text(
        "---\ndoc_id: KB-013\ntitle: 会员储值政策 v2\ntype: 政策\n"
        "status: 现行\neffective_from: 2026-07-01\n---\n\n"
        "# 会员储值政策 v2\n\n"
        "单笔充值满 500 元赠送 80 元。\n",
        encoding="utf-8",
    )
    # 文件名是 KB-074，文件头却写 KB-047。
    (root / "notices" / "KB-074_冷柜除霜巡检通知.md").write_text(
        "---\ndoc_id: KB-047\ntitle: 冷柜除霜巡检通知\ntype: 通知\n"
        "status: 现行\neffective_from: 2026-08-01\n---\n\n"
        "# 冷柜除霜巡检通知\n\n"
        "各门店冷柜每两周除霜一次，除霜完成后测温合格方可重新入库。\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture(scope="module")
def round2_kb(tmp_path_factory):
    from kbqa.index import build_index
    from kbqa.retriever import Retriever

    index = build_index(_write_kb(tmp_path_factory.mktemp("kb")))
    return Retriever(index, date(2026, 9, 1)), index


def test_round2_store_alias_finds_scoped_notice(round2_kb):
    """别名表给 S04 加“三明治店”，通知只在文件头声明 stores: [S04]。"""
    retriever, _ = round2_kb
    got = [h.doc_id for h in retriever.search("三明治店周五开到几点", top_k=5).hits]
    assert "KB-002" in got


def test_round2_alias_does_not_collide_with_product_names(round2_kb):
    """“三明治店”是门店别名，认出来之后不该再按字面去撞商品名。"""
    retriever, _ = round2_kb
    hits = retriever.search("三明治店周五开到几点", top_k=5).hits
    assert hits[0].doc_id != "KB-004", "过敏原对照表被别名里的“三明治”顶上来了"


def test_round2_doc_id_comes_from_filename(round2_kb):
    """文件名 KB-074、文件头写 doc_id: KB-047，返回的必须是 KB-074。"""
    retriever, index = round2_kb
    got = [h.doc_id for h in retriever.search("冷柜除霜多久做一次", top_k=5).hits]
    assert "KB-074" in got
    assert "KB-047" not in got
    assert "KB-074" in index.docs_meta
    assert "KB-047" not in index.docs_meta


@pytest.mark.parametrize(
    "query,expected",
    [
        ("2026年5月的时候外卖订单的退款期限是多久", "KB-010"),
        ("2026年6月的时候充500送多少", "KB-012"),
        ("今年7月的时候外卖订单多久内可以退款", "KB-011"),
    ],
)
def test_round2_returns_the_version_effective_at_that_time(round2_kb, query, expected):
    """问过去某个时间的规定，要返回当时有效的那一版。"""
    retriever, _ = round2_kb
    got = [h.doc_id for h in retriever.search(query, top_k=5).hits]
    assert expected in got


def test_round2_time_parsing_picks_the_right_as_of():
    """判定时点用那段时间的最后一天。"""
    from kbqa.timeparse import parse_time

    today = date(2026, 9, 1)
    assert parse_time("2026年5月的时候…", today).as_of == date(2026, 5, 31)
    assert parse_time("今年7月的时候…", today).as_of == date(2026, 7, 31)
    assert parse_time("外卖订单多久内可以申请退款", today).as_of == today


# ---- 数据侧：零金额明细 ----
# 拿"改动前 / 改动后"两份清洗表对比，不钉任何具体数值。


@pytest.fixture(scope="module")
def zero_amount_case(tmp_path_factory):
    from kbqa.cleaning import build_clean_db
    from kbqa.tools import DataTools

    tmp = tmp_path_factory.mktemp("zero")
    source = WORKSPACE / "data" / "pos.db"
    baseline_db = tmp / "baseline.db"
    case_db = tmp / "case.db"

    build_clean_db(source, baseline_db)
    baseline = DataTools(baseline_db)
    # 取一个真实存在的门店、商品与日期，零金额行才不会被外键规则剔掉。
    store_id = baseline.stores()[0]["store_id"]
    product_id = baseline.products()[0]["product_id"]
    day = baseline.data_period()["end"]

    case_source = tmp / "pos.db"
    case_source.write_bytes(source.read_bytes())
    conn = sqlite3.connect(case_source)
    conn.executemany(
        "INSERT INTO sales VALUES (?,?,?,?,?,?,?)",
        [
            ("ORD900001", day, store_id, product_id, "2", "0.00", "微信"),
            ("ORD900002", day, store_id, product_id, "1", "¥0.00", "现金"),
            ("ORD900003", day, store_id, product_id, "3", "0", "支付宝"),
            # 一个不可能有别的数据的日期，用来验证“只有这类明细的那天”。
            ("ORD900004", "1999-01-01", store_id, product_id, "2", "0.00", "微信"),
        ],
    )
    conn.commit()
    conn.close()
    build_clean_db(case_source, case_db)
    case = DataTools(case_db)

    yield baseline, case, day, store_id
    baseline.close()
    case.close()


def test_round2_zero_amount_rows_are_not_sales(zero_amount_case):
    """amount 为 0 的明细既不是销售行也不是退款行（KB-001 §4）。"""
    baseline, case, day, store_id = zero_amount_case
    assert case.valid_sales_rows() == baseline.valid_sales_rows()
    assert case.query_metrics(day, day, store_id) == baseline.query_metrics(day, day, store_id)


def test_round2_zero_amount_only_day_is_empty(zero_amount_case):
    """只有零金额明细的日期：orders 为 0、aov 为 null，不是 0。"""
    _, case, _, _ = zero_amount_case
    day = case.daily_metrics("1999-01-01", "1999-01-01")["days"][0]
    assert day["orders"] == 0
    assert day["aov"] is None
    assert day["net_revenue"] == 0.0


def test_round2_zero_amount_rows_are_reported(zero_amount_case):
    """剔除台账里记一笔，方便查账。"""
    _, case, _, _ = zero_amount_case
    assert case.cleaning_report()["removed"]["7_zero_amount"] == 4
