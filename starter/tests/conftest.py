"""测试夹具。

test_api.py 是接口冒烟测试：只断言 200 与字段存在，不关心检索结果对不对。
它的检索用 `stub_retrieval` 换成固定返回，这样测试不用跟着知识库一起改，
跑起来也快。真实检索效果由 tests/test_regression.py 覆盖。

`stub_retrieval` 是函数级夹具，用完立刻还原 `Retriever.search`。不能把它
放进 session 级的 `client` 夹具：那样同一个 pytest 会话里排在后面的测试
（按文件名排序，test_regression.py 在 test_api.py 之后）拿到的全是固定返回，
检索再坏也测不出来。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FAKE_TEXT = "退款政策 v2 > 三、时限：外卖订单在订单送达后 24 小时内可以申请退款。"


@pytest.fixture(scope="session")
def app_settings(tmp_path_factory):
    os.environ["VAR_DIR"] = str(tmp_path_factory.mktemp("var"))
    for key in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        os.environ.pop(key, None)


@pytest.fixture(scope="session")
def client(app_settings):
    from fastapi.testclient import TestClient

    from kbqa import server

    return TestClient(server.app)


@pytest.fixture
def stub_retrieval():
    """把检索换成固定返回，只在需要它的测试里生效，用完立刻还原。"""
    from kbqa import retriever as retriever_module

    original_search = retriever_module.Retriever.search

    def fake_search(self, query, top_k=5, **kwargs):
        hit = retriever_module.Hit(
            doc_id="KB-013",
            chunk_id="KB-013#1",
            score=42.0,
            text=FAKE_TEXT,
            source_text=FAKE_TEXT,
            meta={"title": "退款政策 v2", "status": "现行"},
        )
        return retriever_module.SearchResult(
            hits=[hit][:top_k],
            query=query,
            terms=[],
            expansions=[],
            filtered=[],
            coverage=1.0,
        )

    retriever_module.Retriever.search = fake_search
    try:
        yield
    finally:
        retriever_module.Retriever.search = original_search
