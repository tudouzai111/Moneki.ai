# Moneki.ai 实操小任务 · 经营看板 + 问答服务

前同事留下的 Python 服务：一条线查 POS 销售数据库，一条线查公司知识库。
本次只做 `docs/API_CONTRACT.md` 里的四个接口，不接大模型、不做前端。

| | |
|---|---|
| 公开评测（`eval/public_questions.jsonl`） | **7.00 / 22.00（31.8%） → 22.00 / 22.00（100%）** |
| 调试记录 | [`DEBUG_LOG.md`](DEBUG_LOG.md) |
| 原始任务说明 | [`docs/TASK.md`](docs/TASK.md) |
| 接口契约 | [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md) |
| 评测报告留档 | [`docs/evidence/`](docs/evidence) |

## 跑起来

需要 Python 3.12（作业指定的开发版本）。**3.11 – 3.15 都能跑**，
3.11 / 3.13 / 3.15.2 都实测过重建 + 42 项测试全绿。在**仓库根目录**执行。

**Linux / macOS**

```bash
cd starter
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt      # 装了 uv 的话：make setup
```

或者一条命令（需要 `make`）：`cd starter && make setup`

**Windows（cmd.exe，没有 `make`）**

```bat
cd /d <仓库路径>\starter
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

环境建好之后**不要再跑 `python -m venv .venv`**：它会原地覆盖解释器版本，
但 `site-packages` 里留着旧版本编译的包，结果是 `pydantic_core` 之类的
`ImportError`。要重建先把 `.venv` 整个删掉。

### 重建（换数据 / 换知识库后必须执行）

```bash
cd starter && make rebuild                      # Linux / macOS
```

```bat
cd /d <仓库路径>\starter
.venv\Scripts\python.exe -m kbqa.rebuild        REM Windows
```

它做两件事：从 `../data/pos.db` 按 KB-001 口径生成清洗表 `var/clean.db`，
从 `../knowledge_base/` 生成 BM25 索引 `.cache/index.json`。

换一套数据或知识库：

```bash
cd starter && make rebuild DATA_DIR=/path/to/data KB_DIR=/path/to/knowledge_base
```

Windows 上用环境变量：

```bat
set DATA_DIR=C:\path\to\data
set KB_DIR=C:\path\to\knowledge_base
.venv\Scripts\python.exe -m kbqa.rebuild
```

`DATA_DIR`、`KB_DIR`、`VAR_DIR` 也可以直接当环境变量传给 `make run`。

索引缓存键里包含知识库每个文件的相对路径与内容摘要，**换了知识库一定会重建**，
不会拿旧索引接着用。

### 起服务

```bash
cd starter && make run        # http://localhost:8000
```

```bat
cd /d <仓库路径>\starter
.venv\Scripts\python.exe -m kbqa.serve --port 8000      REM Windows
```

服务同时监听 `127.0.0.1` 与 `::1`（只绑回环地址，不对外暴露）；
`localhost` 在部分系统上会先解析到 `::1`，只绑 IPv4 会让每个请求白等 2 秒。

### 跑评测

另开一个终端，在**仓库根目录**：

```bash
python3 eval/run_eval.py --base-url http://localhost:8000 --questions eval/public_questions.jsonl
```

### 跑测试

```bash
cd starter && make test        # 42 项，含 tests/test_regression.py
cd starter && make bench       # 不起服务，直接用公开题库给检索打分
```

`tests/test_regression.py` 里每一条测试对应 `DEBUG_LOG.md` 里的一个问题，
都跑真实的 `data/` 与 `knowledge_base/`，不借用 `tests/conftest.py` 里那个
把检索换成固定返回的夹具。

## 目录

```
data/               POS 导出：pos.db（SQLite）与同内容的三份 CSV
knowledge_base/     公司内部文档：手册、制度、通知、门店档案、周报、参考表
eval/               公开题库与评测脚本
docs/               接口契约、原始任务说明、评测报告留档
starter/            服务本体
  kbqa/config.py      环境变量与路径；“今天”固定 2026-09-01
  kbqa/cleaning.py    按 KB-001 把原始 sales 清洗进 var/clean.db
  kbqa/tools.py       指标查询：汇总、按天、支付方式、商品排行、门店、品类、对比、单价
  kbqa/loader.py      读知识库文件，认出 doc_id、标题、生效日期
  kbqa/chunker.py     切块
  kbqa/tokenizer.py   分词（英文数字按词，中文按单字 + 二元组）
  kbqa/index.py       BM25 索引、磁盘缓存、文档互引图
  kbqa/retriever.py   打分、元数据过滤、top-k
  kbqa/serve.py       启动器：同时监听 IPv4 与 IPv6 回环
  kbqa/rebuild.py     重建命令
  kbqa/service.py     编排        kbqa/server.py  HTTP 层
  tools/retrieval_bench.py   不起服务的检索评测台
```

`/api/chat`、`/api/trace`、`/api/data_quality` 不在本次范围内，原样保留。

## 这次改了什么

一句话：数据清洗把合法多行订单整单删了，指标接口按 v2 的老口径算，
知识库只认 `.md`，索引把每篇文档压成一块且缓存键不看知识库内容，
分词器按空白切中文，最后健康检查数的是文件数。

七处根因、每一条的现象 / 假设 / 验证 / 修复 / 回归测试，见
[`DEBUG_LOG.md`](DEBUG_LOG.md)。按过程分次提交，`git log` 里一条问题一个 commit。

## 题目之外做的事

- **`tools/retrieval_bench.py`**：不起服务直接给检索打分，改检索参数时不用
  每回都起服务跑完整评测（完整评测要 22 次 HTTP，bench 只要 0.2 秒）。
- **换数据演练**：把 `data/` 与 `knowledge_base/` 各改一遍（删行、改金额、
  插一条 `¥ 88.00` 的脏行、新增一篇文档、改一篇文档、删一篇文档），用
  `DATA_DIR` / `KB_DIR` 重建并起服务，确认新文档能搜到、改过的内容生效、
  删掉的文档不再出现、指标跟着变。过程见 `DEBUG_LOG.md` 的“换数据演练”一节。
- **`kbqa/serve.py`**：双栈回环监听，评测脚本按 `localhost` 访问时不再每题等 2 秒。
- **`make bench` / `make clean`**：`clean` 现在连索引缓存一起删。

## 已知局限

- 检索是纯 BM25 加一套手写规则（别名归一、文档互引、值类型偏好），
  没有语义向量。跨语言只能靠别名表搭桥：问句里出现的是商品名或门店名时
  能命中英文文档，出现的若是不在别名表里的普通词（“供应商”“赔付”），
  只能靠被引用的中文文档带过去。
- `MAX_CHUNKS_PER_DOC = 1`：top-k 里一篇文档只占一格。检索结果覆盖面更广，
  但同一篇文档里的第二段答案要另外按 `doc_id` 取。
- 指标口径（KB-001 v3）是写进代码的规则，不是从文档里读出来的。评审换的
  知识库如果改了口径，需要改 `kbqa/cleaning.py` 与 `kbqa/tools.py`。
