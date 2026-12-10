"""第二轮复现用例：把四类问题各造一个出来，跑断言。

用法（在 starter/ 目录）：

    .venv\\Scripts\\python.exe tools\\round2_repro.py

脚本把 data/ 与 knowledge_base/ 复制到临时目录，按四类问题改动，然后直接用
库函数重建清洗表与索引并断言——不起服务、不碰仓库里的原始文件。

每一类都先断言"当前实现应该是错的"，修好之后同一个脚本应当全部通过。
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
sys.path.insert(0, str(ROOT))

from kbqa.cleaning import build_clean_db  # noqa: E402
from kbqa.index import build_index  # noqa: E402
from kbqa.retriever import Retriever  # noqa: E402
from kbqa.tools import DataTools  # noqa: E402

TODAY = date(2026, 9, 1)


# ---------------------------------------------------------------- 构造用例


def build_case(tmp: Path) -> tuple[Path, Path]:
    data = tmp / "data"
    kb = tmp / "knowledge_base"
    shutil.copytree(WORKSPACE / "data", data)
    shutil.copytree(WORKSPACE / "knowledge_base", kb)

    # --- 问题 1：给 S04 加别名“三明治店”，再新增一份只适用于 S04 的通知 ---
    alias_doc = kb / "handbook" / "KB-003_商品与门店别名词典.md"
    alias_doc.write_text(
        alias_doc.read_text(encoding="utf-8").replace(
            "| Arigato Sando | S04 | 阿里嘎多、AS |",
            "| Arigato Sando | S04 | 阿里嘎多、AS、三明治店 |",
        ),
        encoding="utf-8",
    )
    # 正文只写门店编号，不写店名也不写别名：这是最难的情况。
    (kb / "notices" / "KB-043_周末延长营业通知.md").write_text(
        "---\n"
        "doc_id: KB-043\n"
        "title: 周末延长营业通知\n"
        "type: 通知\n"
        "status: 现行\n"
        "effective_from: 2026-08-22\n"
        "stores: [S04]\n"
        "---\n"
        "\n"
        "# 周末延长营业通知\n"
        "\n"
        "自 2026 年 8 月 22 日起，S04 每周五、周六营业至 22:00，"
        "周日至周四营业时间不变。\n"
        "请门店提前安排排班，并在门口与外卖平台同步营业时间。\n",
        encoding="utf-8",
    )

    # --- 问题 2：插入金额为 0 的明细，三种写法 ---
    conn = sqlite3.connect(data / "pos.db")
    conn.executemany(
        "INSERT INTO sales VALUES (?,?,?,?,?,?,?)",
        [
            ("ORD900001", "2026-06-05", "S01", "P01", "2", "0.00", "微信"),
            ("ORD900002", "2026-06-05", "S01", "P02", "1", "¥0.00", "现金"),
            ("ORD900003", "2026-06-06", "S02", "P03", "3", "0", "支付宝"),
            # 2026-04-30 在数据区间之外，只有这一条零金额明细
            ("ORD900004", "2026-04-30", "S01", "P01", "2", "0.00", "微信"),
        ],
    )
    conn.commit()
    conn.close()

    # --- 问题 3：文件名是 KB-074，文件头却写 doc_id: KB-047 ---
    (kb / "notices" / "KB-074_冷柜除霜巡检通知.md").write_text(
        "---\n"
        "doc_id: KB-047\n"
        "title: 冷柜除霜巡检通知\n"
        "type: 通知\n"
        "status: 现行\n"
        "effective_from: 2026-08-01\n"
        "---\n"
        "\n"
        "# 冷柜除霜巡检通知\n"
        "\n"
        "各门店冷柜每两周除霜一次，除霜前须把柜内原料转移至备用冷柜，"
        "除霜完成后测温合格方可重新入库。\n",
        encoding="utf-8",
    )

    # --- 问题 4：退款政策再出一个新版，KB-013 改为已废止 ---
    v2 = kb / "policies" / "KB-013_退款政策_v2.md"
    v2.write_text(
        v2.read_text(encoding="utf-8")
        .replace("status: 现行", "status: 已废止")
        .replace("effective_from: 2026-06-15",
                 "effective_from: 2026-06-15\nsuperseded_by: KB-015"),
        encoding="utf-8",
    )
    (kb / "policies" / "KB-015_退款政策_v3.md").write_text(
        "---\n"
        "doc_id: KB-015\n"
        "title: 退款政策 v3\n"
        "type: 政策\n"
        "status: 现行\n"
        "effective_from: 2026-08-01\n"
        "---\n"
        "\n"
        "# 退款政策 v3\n"
        "\n"
        "一、范围\n"
        "外卖订单在订单送达后 48 小时内可以申请退款。\n",
        encoding="utf-8",
    )
    return data, kb


# ---------------------------------------------------------------- 断言

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    print("%s  %s\n      %s" % ("PASS" if ok else "FAIL", name, detail))


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as raw:
        tmp = Path(raw)
        data, kb = build_case(tmp)

        clean_db = tmp / "var" / "clean.db"
        report = build_clean_db(data / "pos.db", clean_db)
        tools = DataTools(clean_db)
        index = build_index(kb)
        retriever = Retriever(index, TODAY)

        # ---- 问题 1 ----
        hits = retriever.search("三明治店周五开到几点", top_k=5).hits
        got = [h.doc_id for h in hits]
        check(
            "问题1 别名+门店限定通知",
            "KB-043" in got,
            "期望 KB-043 在前 5，实际 %s" % got,
        )

        # ---- 问题 2 ----
        valid = tools.valid_sales_rows()
        check(
            "问题2 valid_sales_rows 不含零金额行",
            valid == 18168,
            "期望 18168（不含 4 条零金额行），实际 %d" % valid,
        )
        june5 = tools.query_metrics("2026-06-05", "2026-06-05", "S01")
        # 插入零金额行之前，2026-06-05 S01 是 26 单 / 35 份 / 704.00 元。
        # 插入的两条零金额明细（qty 2 与 1）不该进订单数与销量。
        check(
            "问题2 汇总订单数/销量不含零金额行",
            june5["orders"] == 26 and june5["qty"] == 35
            and june5["net_revenue"] == 704.0,
            "期望 orders=26 qty=35 net_revenue=704.0，实际 orders=%s qty=%s net=%s"
            % (june5["orders"], june5["qty"], june5["net_revenue"]),
        )
        days = {d["date"]: d for d in tools.daily_metrics("2026-04-30", "2026-04-30")["days"]}
        only_zero = days["2026-04-30"]
        check(
            "问题2 只有零金额明细的日期",
            only_zero["orders"] == 0 and only_zero["aov"] is None
            and only_zero["net_revenue"] == 0.0,
            "期望 orders=0 aov=null net_revenue=0.0，实际 %s" % only_zero,
        )

        # ---- 问题 3 ----
        hits = retriever.search("冷柜除霜多久做一次", top_k=5).hits
        got = [h.doc_id for h in hits]
        check(
            "问题3 doc_id 取文件名编号",
            "KB-074" in got and "KB-047" not in got,
            "期望返回 KB-074，实际 %s" % got,
        )

        # ---- 问题 4 ----
        for query, want in (
            ("2026年5月的时候外卖订单的退款期限是多久", "KB-012"),
            ("2026年6月的时候充500送多少", "KB-010"),
            ("今年7月的时候外卖订单多久内可以退款", "KB-013"),
        ):
            got = [h.doc_id for h in retriever.search(query, top_k=5).hits]
            check(
                "问题4 当时有效的版本 %s" % want,
                want in got,
                "问句 %r 期望 %s 在前 5，实际 %s" % (query, want, got),
            )

        print("\n清洗台账：%s" % report.as_dict())
        print("索引：%d 篇文档，%d 个片段" % (len(index.docs_meta), len(index.chunks)))
        tools.close()

    failed = [name for name, ok, _ in results if not ok]
    print("\n%d/%d 通过" % (len(results) - len(failed), len(results)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
