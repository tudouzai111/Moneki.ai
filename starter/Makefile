# 经营看板 + 问答服务
# 换数据或知识库：make rebuild DATA_DIR=/path/data KB_DIR=/path/kb

# 虚拟环境里的解释器：Linux/macOS 是 .venv/bin/python，Windows 是 .venv/Scripts/python.exe。
PY ?= $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo .venv/Scripts/python.exe; fi)
PORT ?= 8000
export DATA_DIR KB_DIR VAR_DIR LLM_BASE_URL LLM_API_KEY LLM_MODEL

.PHONY: setup rebuild run test bench clean

setup:          ## 建虚拟环境并装依赖（有 uv 用 uv，没有就退回 pip）
	@if command -v uv >/dev/null 2>&1; then \
		uv venv --python 3.12 && uv pip install --python $(PY) -r requirements.txt; \
	else \
		python3 -m venv .venv && $(PY) -m pip install -r requirements.txt; \
	fi

rebuild:        ## 从 DATA_DIR 与 KB_DIR 重建清洗表和检索索引
	$(PY) -m kbqa.rebuild

run:            ## 启动服务，默认 http://localhost:8000（同时监听 127.0.0.1 与 ::1）
	$(PY) -m kbqa.serve --port $(PORT)

test:           ## 跑测试
	$(PY) -m pytest tests -q

bench:          ## 不起服务，直接用公开题库给检索打分
	$(PY) tools/retrieval_bench.py --top

clean:          ## 删掉清洗表与索引缓存
	rm -rf var .cache
