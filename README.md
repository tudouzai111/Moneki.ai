# 经营看板 + 问答服务

连锁餐饮品牌的内部运营服务：一条线查 POS 销售数据库，一条线查公司知识库。
本次范围是 `docs/API_CONTRACT.md` 里的四个接口，不接大模型、不做前端。

| | |
|---|---|
| 公开评测（`eval/public_questions.jsonl`） | 7.00 / 22.00 → **22.00 / 22.00** |
| 测试 | 42 项通过（`starter/tests/`） |
| 调试记录 | [`DEBUG_LOG.md`](DEBUG_LOG.md) |
| 接口契约 | [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md) |
| 原始任务说明 | [`docs/TASK.md`](docs/TASK.md) |

## 快速开始

需要 Python 3.12（3.11 – 3.15 均已验证）。

```bash
cd starter
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Windows（cmd.exe）：

```bat
cd /d <仓库路径>\starter
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 重建

从 `data/` 与 `knowledge_base/` 重新生成清洗表 `var/clean.db` 和检索索引
`.cache/index.json`。换数据或换知识库之后必须执行：

```bash
cd starter && make rebuild
```

```bat
cd /d <仓库路径>\starter
.venv\Scripts\python.exe -m kbqa.rebuild
```

换一套数据或知识库：

```bash
cd starter && make rebuild DATA_DIR=/path/to/data KB_DIR=/path/to/knowledge_base
```

`DATA_DIR`、`KB_DIR`、`VAR_DIR` 也可以直接作为环境变量传给 `make run`。

索引缓存键包含知识库每个文件的相对路径与内容摘要，换了知识库一定会重建。

## 启动

```bash
cd starter && make run                    # http://localhost:8000
```

```bat
cd /d <仓库路径>\starter
.venv\Scripts\python.exe -m kbqa.server --port 8000
```

也可以直接运行 `starter/kbqa/server.py`，或 `python -m kbqa.serve --port 8000`。
服务同时监听 `127.0.0.1` 与 `::1`，只绑回环地址。

## 评测与测试

另开一个终端，在仓库根目录：

```bash
python3 eval/run_eval.py --base-url http://localhost:8000 --questions eval/public_questions.jsonl
```

```bat
run_eval.bat
```

```bash
cd starter && make test        # 42 项
cd starter && make bench       # 不起服务，直接用公开题库给检索打分
```

Windows 上有个 `run_eval.bat`，把 `--questions` 与 `--out` 固定好，报告写到
仓库外面：

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 索引文档数、片段数、清洗后有效行数 |
| GET | `/api/metrics/summary` | 净营业额、退款金额、有效订单数、客单价、销量 |
| GET | `/api/metrics/daily` | 区间内逐日指标，无营业额的日期也返回 |
| POST | `/api/retrieve` | 只做检索，返回恰好 `top_k` 条 |

`/api/chat`、`/api/trace/{trace_id}`、`/api/data_quality` 不在本次范围内，原样保留。

指标口径以知识库 `KB-001`（指标口径手册 v3）为准；系统的“今天”固定为 2026-09-01。

## 目录

```
data/               POS 导出：pos.db（SQLite）与同内容的三份 CSV
knowledge_base/     公司内部文档：手册、制度、通知、门店档案、周报、参考表
eval/               公开题库与评测脚本
docs/               接口契约、原始任务说明、评测报告留档
starter/            服务本体
  kbqa/config.py      环境变量与路径
  kbqa/cleaning.py    按 KB-001 把原始 sales 清洗进 var/clean.db
  kbqa/tools.py       指标查询：汇总、按天、支付方式、商品排行、门店、品类、对比、单价
  kbqa/loader.py      读知识库文件，认出 doc_id、标题、生效日期
  kbqa/chunker.py     切块
  kbqa/tokenizer.py   分词（英文数字按词，中文按单字 + 二元组）
  kbqa/index.py       BM25 索引、磁盘缓存、文档互引图
  kbqa/retriever.py   打分、元数据过滤、top-k
  kbqa/service.py     编排            kbqa/server.py  HTTP 层与启动入口
  kbqa/serve.py       双栈回环监听
  kbqa/rebuild.py     重建命令
  tools/retrieval_bench.py   不起服务的检索评测台
```

## 这次改了什么

七个根因，每个一个 commit：

1. 清洗去重按 `order_id` 而不是七个字段，合法多行订单被整单删除
2. 指标接口按 KB-001 v2 的老口径计算（退款行被排除、订单数按明细行数）
3. 知识库加载只认 `.md`，`.txt` 与 `.html` 文档进不了索引
4. 索引把每篇文档压成最后一块
5. 索引缓存键只看版本号，换了知识库也不会重建
6. `kb_docs` 数的是目录文件数，不是入索引的文档数
7. 分词器按空白切词，中文整句变成一个 token

另外新增了文档互引传播与文档内代表片段选择，修了测试夹具的全局污染。
现象、假设、验证、根因、修复、回归测试逐条记录在 [`DEBUG_LOG.md`](DEBUG_LOG.md)。

## 题目之外做的事

- **`starter/tools/retrieval_bench.py`**：不起服务直接给检索打分并打印每题金标排名，
  改检索参数时用（0.2 秒，完整评测要 22 次 HTTP）。
- **换数据演练**：改动 `data/` 与 `knowledge_base/`（删行、改金额、插入脏行、
  增删改文档）后用 `DATA_DIR` / `KB_DIR` 重建，确认新文档能搜到、改过的内容生效、
  删掉的文档不再出现、指标跟着变。
- **`kbqa/serve.py`**：同时监听 IPv4 与 IPv6 回环。`localhost` 在部分系统上会先解析到
  `::1`，只绑 IPv4 时每个请求要白等约 2 秒。
- **`make bench` / `make clean`**：`clean` 连索引缓存一起删。

## 已知局限

- 检索是 BM25 加一套手写规则（别名归一、文档互引、值类型偏好），没有语义向量。
  跨语言只能靠别名表搭桥：问句里出现的是商品名或门店名时能命中英文文档，
  出现的若是不在别名表里的普通词，只能靠被引用的中文文档带过去。
- 文档互引传播依赖知识库里存在显式的 `KB-xxx` 引用。没有这种引用时信号自动失效
  （引用图为空，不影响任何东西）；引用很多时，被广泛引用的文档可能被抬进不该进的
  top-5，所以系数只给 0.3、只传一跳。
- `MAX_CHUNKS_PER_DOC = 1`：top-k 里一篇文档只占一格，检索结果覆盖面更广，
  但同一篇文档里的第二段答案要另外按 `doc_id` 取。
- 指标口径（KB-001 v3）是写进代码的规则，不是从文档里解析出来的。
  换的知识库如果改了口径，需要改 `kbqa/cleaning.py` 与 `kbqa/tools.py`。
