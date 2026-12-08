# 调试记录

服务：前同事留下的 `starter/`。公开评测（`eval/public_questions.jsonl`，22 题）
从 **7.00 / 22.00（31.8%）** 修到 **22.00 / 22.00（100%）**。

- 初始报告：[`docs/evidence/00_eval_baseline_7of22.md`](docs/evidence/00_eval_baseline_7of22.md)
- 最终报告：[`docs/evidence/02_eval_final_22of22.md`](docs/evidence/02_eval_final_22of22.md)
- 修复前跑回归测试的输出：[`docs/evidence/01_regression_before_fix.txt`](docs/evidence/01_regression_before_fix.txt)

## 怎么开始的

先按 `docs/TASK.md` 把服务和评测跑起来，然后**没有先读代码**，而是先把两件事
量出来：

1. 跑一遍公开评测：7/22。指标 2/6、检索 5/15、健康检查 0/1。
2. 看 `make rebuild` 的输出。它打印 `25 篇文档，25 个片段`——可是知识库里有
   35 个 `KB-xxx` 文件，而且“25 篇文档 25 个片段”意味着平均每篇只有 1 块。
   切块器明明有 `MAX_CHARS = 420` 的分段逻辑。

第 2 条后来被证明是最关键的一条线索，下面问题 5 就是它。

接着写 `starter/tests/test_regression.py`：每个怀疑点一条测试，先在**未修改**的
代码上跑一遍留证据（16 红 4 绿），再逐个修。这样“修好了”有据可查，不是靠
评测分数从 7 涨到 22 反推出来的。

## 问题 1 · 去重按 `order_id`，合法多行订单被整单删掉

| 项 | 内容 |
|---|---|
| **现象** | `/api/health` 的 `valid_sales_rows` 是 17839，评测期望 18168，差 329。清洗台账里 `6_duplicate_row` 报了 429 条，而原始数据里的真重复行只有 100 条。 |
| **假设** | ① 清洗规则本身（KB-001 §3）理解错了；② 日期解析把 `DD-MM-YYYY` 的方向搞反导致误删；③ `¥` 前缀的金额被当成脏数据；④ 去重的键选错了。 |
| **验证** | 排除 ①②③：先按 KB-001 的字面规则手写了一份参考实现（不碰 `starter/` 的任何代码），跑出来 `kept=18168`、`6_dup=100`、M01–M06 六个期望值**逐个吻合**。所以规则理解没错，错的是 `starter/` 的实现。排除 ②：`parse_date` 里 `_DAY_FIRST` 配的是 `dmy`，`16-07-2026` 这种“日 > 12”的样本能正确解析成 7 月 16 日。排除 ③：`parse_amount` 的 `_CURRENCY` 翻译表里就有 `¥￥`。于是只剩 ④。直接查 `sales` 表：存在同一个 `order_id` 对应多个不同 `product_id` 的行（一张订单点了两个菜），它们被 `order_id` 去重整单删掉了。 |
| **根因** | `starter/kbqa/cleaning.py:143` 与 `:146`。`key` 变量已经按七个字段拼好了（`order_id, date, store_id, product_id, qty, cents, payment`），但判断和写入用的都是 `order_id`：`if order_id in seen: ... seen.add(order_id)`。 |
| **修复** | `71cacec` |
| **回归测试** | `test_cleaning_keeps_multi_line_orders`、`test_cleaning_keeps_refund_rows`。修复前红灯：`assert 429 == 100` / `assert 17839 == 18168`。 |

## 问题 2 · 指标接口按 v2 老口径算

| 项 | 内容 |
|---|---|
| **现象** | M01（6 月全量）期望 `net_revenue=157717.00, refund_amount=711.00, orders=4286, aov=36.80, qty=6572`，服务返回的 `refund_amount` 恒为 0、`orders` 明显偏大。同一份数据 `daily_metrics` 却是对的——两个接口出来的数对不上。 |
| **假设** | ① 清洗少算了行（问题 1）；② SQL 写错了。 |
| **验证** | 先修问题 1 再重测，M01 仍然不过，说明是独立的第二处。对着 KB-001 §4 逐条核对 SQL：`净营业额 = 销售行金额之和 + 退款行金额之和`，而 SQL 里有 `WHERE ... AND is_refund = 0`，把退款行整行排掉了；`退款金额` 那一列直接写了常量 `0`；`有效订单数 = 销售行中不同 order_id 的个数`，SQL 用的是 `COUNT(*)`（数明细行）；`销量 = 销售行 qty 之和 - 退款行 qty 之和`，SQL 只有 `SUM(qty)`。四条全错。 |
| **根因** | `starter/kbqa/tools.py:90`（注释“退款行不是营业，直接排掉”）、`:95`（`COUNT(*)`）、`:96`（`SUM(qty)`）、`:97`（`AND is_refund = 0`）。这四条恰好就是 KB-001 §6 列的 v3 相对 v2 的三处变更加一条。 |
| **修复** | `96bc7a3` |
| **回归测试** | `test_summary_counts_refunds_into_net_revenue`、`test_summary_orders_are_distinct_order_ids`、`test_summary_qty_subtracts_refund_qty`、`test_summary_with_store_and_product_filter`、`test_summary_empty_range_is_zero_not_error`、`test_daily_fills_every_day_in_range`。修复前六个全红。 |

`daily_metrics` 本来就是对的（按全部行求和、按 `COUNT(DISTINCT ... order_id)` 计数），
所以同一个数从两个接口出来不一样——交接文档里“月底那几天的数字跟财务对不太上，
应该是四舍五入的事”其实是这个。

## 问题 3 · 知识库只认 `.md`

| 项 | 内容 |
|---|---|
| **现象** | R03、R04、R05 三题要求命中 KB-062（`.txt`）、KB-022（`.txt`）、KB-061（`.html`），全部失败。`make rebuild` 打印“跳过没有 KB 编号的文件：README.md”，却没提这三个文件——它们连读都没被读到。 |
| **假设** | ① 这三份文件的编码有问题（KB-062 是 GBK 导出）；② HTML 解析把正文整篇吃掉了；③ 后缀白名单漏了。 |
| **验证** | 排除 ①②：`loader.py` 里 `decode_bytes` 有 `gb18030` 兜底、`_VisibleText` 有完整的 HTML 抽正文实现，两段代码都是现成的，只是从没被执行到。`grep SUPPORTED_SUFFIXES` 只有一个赋值。 |
| **根因** | `starter/kbqa/loader.py:13`：`SUPPORTED_SUFFIXES = {".md", ".markdown"}`，而 `:288` 的过滤用的是这个集合。交接文档说“md、txt、html 三种格式都支持，当时专门试过”——白名单被改窄了。 |
| **修复** | `49c3269` |
| **回归测试** | `test_loader_reads_txt_and_html`、`test_loader_html_keeps_visible_text`、`test_loader_gbk_txt_decodes`。修复前 `assert 'KB-062' in ids` 失败，实际集合里只有 32 个 md 文档。 |

## 问题 4 · 索引把每篇文档压成最后一块

| 项 | 内容 |
|---|---|
| **现象** | 索引里 25 篇文档只有 25 个片段，每篇恰好一块，而且留下的都是结尾那一段：`.cache/index.json` 里 KB-001 的唯一片段是 `KB-001#10`（“7. 几个最容易搞错的地方”）。 |
| **假设** | ① 切块器 `chunk_document` 有 bug，一篇只产出一块；② `build_index` 里把结果压掉了。 |
| **验证** | 排除 ①：单独调 `chunk_documents(load_knowledge_base(kb_dir))`，KB-001 切出 10 块。`build_index` 里的写法是 `list({chunk.doc_id: chunk for chunk in chunk_documents(documents)}.values())`——字典按 `doc_id` 做键，同一篇的后面的块覆盖前面的，只剩最后一块。 |
| **根因** | `starter/kbqa/index.py:161`。 |
| **修复** | `2b55560`（与问题 5 同一个 commit，因为两条互相遮挡） |
| **回归测试** | `test_index_keeps_every_chunk_of_a_document`。修复前 `per_doc["KB-001"] > 1` 失败（实际为 1）。 |

## 问题 5 · 缓存键不看知识库内容，换了知识库也不会重建

| 项 | 内容 |
|---|---|
| **现象** | 仓库里提交了 `.cache/index.json`（交接文档：“这个文件我提交进仓库了，新同学 clone 下来不用等建索引”）。它的键是 `8651fac3…`，内容只有 25 篇文档。`make rebuild` 之后打印的仍是“25 篇文档，25 个片段”——**它根本没重建**，直接读了旧缓存。 |
| **假设** | ① `rebuild.py` 没传 `rebuild=True`；② 缓存键的算法漏了知识库内容。 |
| **验证** | 排除 ①：`rebuild.py:22` 调 `load_index(settings.kb_dir, settings.index_path)`，`load_index` 的签名是 `rebuild: bool = False`，确实没传。但这只是表象——真正的毛病是即使传了也没用：`content_key(kb_dir)` 收了 `kb_dir` 参数却**从头到尾没用它**，只把三个版本号拼起来哈希。实测：改知识库里的文件内容、再加一篇文档，`content_key` 都不变。 |
| **根因** | `starter/kbqa/index.py:23-27`。`kb_dir` 是形参但没被使用。契约第 5 节“索引必须能感知知识库的变化”直接踩中这一条：评审替换 `knowledge_base/` 之后执行重建命令，服务会拿旧索引接着跑。 |
| **修复** | `2b55560`。缓存键改成“版本号 + 每个文件的相对路径 + 内容 sha256”，并把那份陈旧的 `.cache/index.json` 移出版本控制。 |
| **回归测试** | `test_cache_key_changes_when_kb_changes`、`test_cache_key_changes_when_doc_added`、`test_load_index_rebuilds_on_changed_kb`。修复前三条全红：改了文件内容缓存键不变；加了新文档后 `load_index` 返回的 `docs_meta` 里没有 `KB-002`。 |

问题 4 和 5 是一对“互相遮挡”的典型：只修 4 不修 5，`make rebuild` 依然读旧缓存，
索引看起来还是 25 块，分数纹丝不动。

## 问题 6 · `kb_docs` 数的是文件数

| 项 | 内容 |
|---|---|
| **现象** | N01 期望 `kb_docs=35`，服务返回 36。 |
| **假设** | ① 加载器把 `knowledge_base/README.md` 也当成文档收进了索引；② 健康检查的计数方式不对。 |
| **验证** | 排除 ①：`load_knowledge_base` 对没有 `KB-xxx` 前缀的文件会 `continue` 并记一条告警（rebuild 的输出里就有“跳过没有 KB 编号的文件：README.md”）。`service.py:70` 用的是 `sum(1 for path in kb_dir.rglob("*") if path.is_file())`——数的是目录里的文件数，跟索引无关。 |
| **根因** | `starter/kbqa/service.py:70`。契约 §1 明确写的是“实际进入索引的文档数，不是目录里的文件数”。 |
| **修复** | `186bbfb` |
| **回归测试** | `test_health_kb_docs_counts_indexed_documents`（构造一个 2 篇文档 + 1 个 README 的临时知识库，断言 `kb_docs == 2`）。修复前 `assert 3 == 2`。 |

## 问题 7 · 分词器按空白切词，中文整句变成一个 token

| 项 | 内容 |
|---|---|
| **现象** | 修完问题 3、4、5、6 之后，`make test` 里 `test_index_scores_partial_chinese_overlap` 仍然红：R01 的问句「外卖订单多久内可以申请退款」检索不到 KB-013。查打分过程发现查询的 token 集合是 `{'外卖订单多久内可以申请退款'}`——**一整个字符串**。 |
| **假设** | ① BM25 的 IDF 算错了；② 检索的元数据过滤把 KB-013 排掉了（`superseded_by` 链）；③ 分词粒度不对。 |
| **验证** | 排除 ②：`_eligible` 对 KB-013（现行版，KB-012 被它取代）返回 `None`，没被过滤。排除 ①：`idf` / `score_terms` 的公式是标准 BM25。定位到 ③：`tokenize()` 的实现是 `normalise(text).split()`。中文没有空格，一整句话就是一个 token，BM25 只能做逐字全等匹配——文档写“外卖订单在订单送达后 24 小时内可以申请退款”，问句写“外卖订单多久内可以申请退款”，一个 token 都命中不了。 |
| **根因** | `starter/kbqa/tokenizer.py:20-22`。旁证：`retriever.py:16` 的注释写的是“单字（‘月’‘日’‘店’）在**二元组**的世界里基本是噪声，降权但不丢弃”，`SINGLE_CHAR_WEIGHT = 0.3` 这个常量只有在分词会产出单字时才有意义——分词器本来就不该按空白切。 |
| **修复** | `63e802c`。英文数字按词切（`kb-013`、`s02` 这类连字符编号保持整体），中文按“单字 + 相邻二元组”切。`TOKENIZER_VERSION` 顺手加一，缓存键随之失效。 |
| **回归测试** | `test_tokenize_chinese_into_ngrams`、`test_tokenize_keeps_ascii_words`、`test_index_scores_partial_chinese_overlap`。修复前 `assert '退款' in tokens` 失败，实际集合是 `{'外卖订单多久内可以申请退款'}`。 |

这一条修完，公开评测从 7/22 跳到 21/22。

## 问题 8 · 检索侧两处：文档互引 + 文档内代表片段

R04「三文鱼那次断供供应商赔了多少钱」是剩下唯一不过的题，要求 top-5 命中
KB-022——一封纯英文的供应商邮件。

| 项 | 内容 |
|---|---|
| **现象** | KB-022 稳定排第 6（22.86 分），第 5 名是 KB-040（23.22 分），差 0.36。而且即使把它捞进 top-5，代表片段也是 `KB-022#9`——结尾的免责声明，而不是写着 `We will issue a credit note of CNY 8,600` 的 `#5`。 |
| **假设** | ① 中文查询词在英文正文里命中不了，需要一个跨语言桥；② 别名权重 `ALIAS_WEIGHT` 太小；③ 文档级先验 `DOC_PRIOR` 不够；④ 问金额时应该偏好真带金额的片段。 |
| **验证** | 排除 ②③：把这两个常量单独调大，看 `tools/retrieval_bench.py` 打出来的全部 15 题金标排名（关掉互引传播、只调参数）：<br>`ALIAS_WEIGHT=0.9` → 15/15，但 R04 排第 5（**正好压在 top-5 的边上**）；<br>`ALIAS_WEIGHT=1.2` → 15/15，R04 第 5，而且 R09 的金标从第 1 掉到第 3、R14 从第 2 掉到第 3；<br>`DOC_PRIOR=0.8` → 14/15，R04 仍是第 6。<br>也就是靠调参确实能过，但边际很薄、还牺牲了别的题。① 成立但已经用尽了：别名归一（三文鱼 → Salmon）确实让 KB-022 拿到了分，但“供应商”“赔”这两个词在别名表里没有对应英文，桥搭不过去。<br>④ 试过把“值类型偏好”直接乘进排序权重：结果 KB-022 从第 6 掉到第 7（2025 年 618 方案里的 `¥25` 被抬上来了），**放弃**。 |
| **根因** | 两条：<br>（a）`starter/kbqa/index.py` 没有利用知识库里的显式互引。KB-021 正文写着“质检不合格的具体情况与供应商的处理结果，详见供应商邮件 KB-022”——这类指引在企业知识库里很常见，而且指向的往往正是细节所在的文档。<br>（b）`starter/kbqa/retriever.py` 选代表片段时只看 BM25 分。英文邮件每一段都带着同一句主题行（`[Tasman Cold Chain Seafood] Salmon delivery of 2026-07-04 - reefer failure, all 3 pallets rejected`），正文里的词又都是英文，所以各段分数几乎一样，分最高的是免责声明。 |
| **修复** | `b631945`。<br>（a）建索引时把正文里显式提到的其它 `doc_id` 记成引用图（`cross_references`），检索时把来源文档分数的 `CROSS_REF_BOOST = 0.3` 倍传给被指向的文档，只传一跳、只在来源文档自己有分时才算。<br>（b）问句的焦点是“多少钱 / 几点 / 多久”时，一篇文档里优先挑真带得上那个值的片段（`_VALUE_PATTERNS`，与语言无关：`CNY 8,600`、`¥25`、`14:00` 同一组正则）。这一步**只在文档内部换人，不改文档之间的先后**，所以不影响命中与否。 |
| **回归测试** | `test_cross_reference_graph_is_built`、`test_cross_reference_lifts_the_referenced_document`、`test_representative_chunk_carries_the_asked_value`、`test_public_retrieval_questions_all_hit`。 |

效果：KB-022 从第 6 升到第 3（关掉互引是第 6），其余 14 题的金标排名**没有一题下降**，
全部 15 题里最差的金标排名是第 3；相比之下靠调 `ALIAS_WEIGHT` 过关的方案最差是第 5。
`KB-022` 返回的片段变成 `KB-022#5`（含 `8,600`）。代表片段的选择在别的题上也有
可见效果：R03「Super Souper 周五晚上营业到几点」里 KB-030 返回的片段从 `KB-030#5`
（“常用简称：SS、汤面店，别名对照见 KB-003”）换成 `KB-030#3`（带“标准营业时间
10:30–21:30”的那张表）。

## 问题 9 · 测试夹具把检索全局替换且不还原

| 项 | 内容 |
|---|---|
| **现象** | `make test` 全绿，可检索是坏的。把 `tests/test_regression.py` 写完、单独跑 25 项全绿；和 `tests/test_api.py` 一起跑，5 项检索相关的测试全红，而且**每一道题返回的都是 KB-013**。 |
| **假设** | ① 我的新测试有 bug；② 会话里前面的测试污染了全局状态。 |
| **验证** | 排除 ①（单独跑是绿的）。`tests/conftest.py` 的 `client` 夹具里直接 `retriever_module.Retriever.search = fake_search`，而且是 **session 级**夹具——teardown 要到整个会话结束才跑，所以 `test_regression.py`（文件名排在 `test_api.py` 之后）拿到的全是那个固定返回。先试着在夹具里加 `finally` 还原，仍然红，才确认是 scope 的问题。 |
| **根因** | `starter/tests/conftest.py:50`。这正是“测试全部通过”却“该搜到的文档搜不到”的机制：接口冒烟测试只断言 200 和字段存在，检索整个被桩掉。 |
| **修复** | `b631945`。拆成函数级的 `stub_retrieval` 夹具，只有 `test_api.py` 里依赖固定返回的测试显式请求它，用完立刻还原。 |
| **回归测试** | 修完之后 `make test`（42 项）全绿，而 `test_public_retrieval_questions_all_hit` 在修之前是红的——同一条测试在同一个会话里从红变绿，说明污染确实被消掉了。 |

## 换数据演练

契约第 5 节说评审会替换 `data/` 与 `knowledge_base/` 再重建。修完之后专门演练了一遍：

1. 复制 `data/` 与 `knowledge_base/` 到临时目录。
2. 改数据：删掉 6 月 10–19 日的行；把 `store_id='S02'` 的金额乘 1.1；
   插一条脏行 `('ORD999999','2026-07-01','s02','p05','2','¥ 88.00','微信')`。
3. 改知识库：新增 `KB-070_新店开业通知.md`；把 KB-013 里的“24 小时”改成“36 小时”；
   删掉 `KB-024_2025年618活动方案.md`。
4. `DATA_DIR=... KB_DIR=... VAR_DIR=... make rebuild`，然后起服务。

结果：

| 检查 | 结果 |
|---|---|
| 缓存键 | `242d0bbe6b20` → `e1609728d1dd`，索引确实重建了 |
| 文档数 / 片段数 | 35 篇（+1 −1）/ 181 个 |
| 清洗 | `raw_rows` 18506 → 17065，`kept_rows` 18168 → 16773；脏行 `¥ 88.00` 被规范化后保留 |
| 新文档 | 问“S06 星河店几点试营业”，`KB-070#1` 排第一（45.58 分） |
| 改过的文档 | 问“外卖订单多久内可以申请退款”，返回片段里是“36 小时” |
| 删掉的文档 | 问“618 活动方案”，top-5 里没有 KB-024 |
| 指标 | S02 七月 `net_revenue` 41098.00 → 45283.00，跟着新数据走 |

演练完把服务停掉，用原目录重新 `make rebuild`，本仓库的产物恢复原样。

## 几个拍板的假设

- **`MAX_CHUNKS_PER_DOC = 1` 保持不动。** top-k 里一篇文档只占一格，覆盖面更广，
  契约 §4 要求“恰好 top_k 条”也更容易满足。代价是同一篇文档里的第二段答案要另外按
  `doc_id` 取。
- **文档互引只传一跳、只在来源文档自己有分时才算。** 传两跳以上 KB-001（被很多文档
  引用的口径手册）会在几乎所有查询里被抬进 top-5，那是噪声不是信号。
- **值类型偏好只用于文档内选代表片段，不进排序。** 试过进排序，实测变差（见问题 8）。
- **`numeric` 不从 `/api/retrieve` 推断。** `retriever.search(numeric=...)` 在问答链路里
  的语义是“用户明确要一个经营指标，而且我们正要查库算它”，`/api/retrieve` 没有规划器，
  照搬会把“周报里写了多少单”这类文档问题也降权。
- **指标口径（KB-001 v3）写进代码，不从文档里解析。** 手册是自然语言，解析出来的规则
  不可靠。评审换的知识库如果改了口径，需要改 `cleaning.py` / `tools.py`。

## AI 用法

用了 WorkBuddy（本次会话的 AI 编程助手）读代码、跑实验、写测试和文档。
没有任何结论是直接照抄的，下面分开说。

**AI 帮上忙的**

- 一次性把 `cleaning.py` / `tools.py` / `loader.py` / `chunker.py` / `index.py` /
  `retriever.py` / `tokenizer.py` / `service.py` 读完并交叉比对，比我逐个文件翻快得多。
  “`content_key` 收了 `kb_dir` 却不用”“`build_index` 用 dict 压掉每篇文档的块”
  这两处都是通读时一眼看出来的。
- 按 KB-001 的字面规则手写一份独立参考实现来对账（`kept=18168`、六个期望值全吻合），
  这个做法是 AI 提议的，效果很好：它把“是我理解错了规则”和“是代码写错了”彻底分开。
- 提交信息、`DEBUG_LOG.md` 的表格骨架、README 的目录说明由 AI 起草，我改了判断和取舍部分。

**AI 给过的错误诊断 / 错误修复，以及我怎么发现的**

1. **把“值类型偏好”直接乘进检索排序。** 当时认为问“多少钱”就该偏好带金额的片段，
     理由听起来很对。改完一测：KB-022 从第 6 掉到第 7——2025 年 618 活动方案里的
     `¥25` 反而被抬上来了，而 KB-022 的代表片段还是免责声明（后来发现是金额正则漏了
     `re.I`，`CNY` 是大写）。**发现方式**：`tools/retrieval_bench.py` 把 15 道题的金标
     排名全打出来，不只看通过与否。教训是“理由合理”不等于“实测变好”，改排序必须看
     全部题目的排名而不只是分数。
     最后保留的是这个想法的弱化版——只在文档内部挑代表片段，不动文档之间的先后。
2. **第一版 `conftest.py` 修复不彻底。** AI 先在 session 级夹具里加了
     `try/finally` 还原 `Retriever.search`，理由是“用完就还”。跑 `make test` 依然
     5 项红。**发现方式**：还是跑测试。session 级夹具的 teardown 要到会话结束才执行，
     `finally` 写得再对也没用。真正的修法是把它拆成函数级夹具。这个错挺典型的：
     修复方案本身是对的，只是放错了作用域。
3. **一开始判断“调大 `ALIAS_WEIGHT` 没用”。** 理由是“所有提到三文鱼的文档都会被
     一起抬高，相对次序不变”。这个推理听起来很稳，但实测是错的：关掉互引、只把
     `ALIAS_WEIGHT` 调到 0.9 或 1.2，R04 就能进 top-5（15/15）。**发现方式**：把这条
     写进 `DEBUG_LOG.md` 之前回去补测了一遍参数扫描。真正的问题不是“调参无效”，而是
     “调参的边际太薄”——R04 正好压在第 5 名，还把 R09、R14 的金标从第 1/2 挤到第 3。
     所以最后仍然选互引传播（最差金标排名第 3），但理由换成了实测的边际，而不是那条
     错误推理。
4. **一开始怀疑指标口径理解错了。** AI 读完 KB-001 后提示“会不会是 v2 的口径”，
     方向对但没落到具体行。**发现方式**：手写参考实现跑出 `157717.00 / 711.00 / 4286 / 36.80 / 6572`
     与评测期望逐项吻合，证明口径理解没错，问题在 `tools.py` 的 SQL。

**我自己做的判断**

- 先量数据再读代码：跑评测 + 看 `make rebuild` 的输出，“25 篇文档 25 个片段”
  这条线索直接指向问题 4 和 5。
- 先写测试、留红灯证据、再修；`docs/evidence/01_regression_before_fix.txt` 里
  16 红 4 绿的输出是修复前录的。
- 互引传播、`CROSS_REF_BOOST = 0.3`、只传一跳、值类型只用于文档内选片段——
  这几个取舍是我定的，依据是 `retrieval_bench.py` 的实测和“不能只对一道题有效”。
- 换数据演练是我自己加的：契约第 5 节明说评审会换目录，不验证一遍等于赌。
- 文档互引这条路的**风险我认**：它依赖知识库里存在显式的 `KB-xxx` 引用。
  评审换的知识库如果没有这种引用，这个信号自动失效（`cross_references` 返回空图，
  不影响任何东西）；如果引用很多，KB-001 这类被广泛引用的文档可能被抬进不该进的
  top-5。所以系数只给 0.3、只传一跳。
