"""检索：打分、按元数据过滤、取 top-k。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

from .entities import expected_value_kind, wants_historical
from .index import BM25Index, load_index
from .sanitize import sanitize
from .timeparse import parse_time
from .tokenizer import content_tokens, normalise, tokenize

ALIAS_WEIGHT = 0.6
#: 单字（“月”“日”“店”）在二元组的世界里基本是噪声，降权但不丢弃。
SINGLE_CHAR_WEIGHT = 0.3
YEAR_PENALTY = 0.25
FUTURE_PENALTY = 0.6
STORE_HINT_BOOST = 1.15
#: 文档在文件头声明“只适用于这家店”时，比正文里顺带提了一句强得多。
#: 一份写着 stores: [S04] 的通知，适用范围就是问句里那家店；一份只是正文里
#: 出现过 S04 的会议纪要不是。问句点了门店时，这两者不该同权。
STORE_SCOPE_BOOST = 1.5
#: 问某个时间窗里“出了什么事”时，正好在这个窗里生效的文档最可能是答案。
WINDOW_BOOST = 1.8
#: 文档级先验：一篇文档整体命中得好，它的其它片段也更可能是答案所在。
#: 英文邮件里“赔了多少钱”的那一段本身不含任何中文查询词，靠的就是这一项。
DOC_PRIOR = 0.35
#: 文档互引：命中的文档在正文里指名道姓指向另一篇（“详见供应商邮件 KB-022”），
#: 把来源文档分数的一部分传给被指向的那篇。
CROSS_REF_BOOST = 0.3
#: 别名词典本身不是答案，得压一压，不然它永远排第一。
ALIAS_DOC_PENALTY = 0.5
#: 周报、纪要里的数字是人工估的，问数字的时候给它们降点权。
ESTIMATE_DOC_PENALTY = 0.7
#: top-k 里一篇文档最多占一格：多留几篇不同的文档，比同一篇留两段有用；
#: 回答需要更多段落时另外按 doc_id 取。
MAX_CHUNKS_PER_DOC = 1
#: 问句要的是“多少钱 / 几点 / 多久”时，一篇文档里优先挑真带得上那个值的片段。
#: 英文邮件的每个片段都带着同一句主题行，光靠 BM25 挑出来的可能是结尾的
#: 免责声明，而不是写着 `credit note of CNY 8,600` 的那一段。
#: 这只影响“哪一段代表这篇文档”，不影响文档之间的排序。
_VALUE_PATTERNS = {
    "money": re.compile(
        r"(?:cny|rmb|usd|eur|hkd)\s?\d[\d,.]*|[¥￥$]\s?\d[\d,.]*|\d[\d,.]*\s*(?:元|块|块钱)",
        re.I,
    ),
    "clock": re.compile(
        r"\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*点(?:\s*\d{1,2}\s*分?)?|\d{1,2}\s*(?:am|pm)"
    ),
    "duration": re.compile(
        r"\d+\s*(?:个?小时|分钟|天|周|个月|工作日|日内)"
        r"|\d+\s*(?:hours?|hrs?|minutes?|mins?|days?|weeks?|months?)",
        re.I,
    ),
}


@dataclass
class Hit:
    doc_id: str
    chunk_id: str
    score: float
    text: str
    source_text: str
    meta: dict
    kind: str = "text"
    table_header: list[str] = field(default_factory=list)
    dropped_instructions: list[str] = field(default_factory=list)
    padded: bool = False
    """凑数补上的：契约 §4 要求恰好返回 top_k 条，但问答链路不会用它作答。"""

    def as_result(self) -> dict:
        return {
            "doc_id": self.doc_id,
            "chunk_id": self.chunk_id,
            "score": round(self.score, 4),
            "text": self.text,
        }


@dataclass
class SearchResult:
    hits: list[Hit]
    query: str
    terms: list[str]
    expansions: list[str]
    filtered: list[dict]
    coverage: float = 0.0

    @property
    def ranked(self) -> list[Hit]:
        """真正命中的片段（不含为了凑满 top_k 补上的那些）。"""
        return [hit for hit in self.hits if not hit.padded]

    def as_trace(self) -> dict:
        return {
            "query": self.query,
            "expansions": self.expansions,
            "coverage": round(self.coverage, 3),
            "hits": [
                {
                    "doc_id": hit.doc_id,
                    "chunk_id": hit.chunk_id,
                    "score": round(hit.score, 4),
                    "padded": hit.padded,
                    "dropped_instructions": hit.dropped_instructions,
                }
                for hit in self.hits
            ],
            "filtered": self.filtered,
        }


class Retriever:
    def __init__(self, index: BM25Index, today: date) -> None:
        self.index = index
        self.today = today
        self._effective_to: dict[str, Optional[str]] = {}
        self._in_chain: set[str] = set()
        for doc_id, meta in index.docs_meta.items():
            successor = meta.get("superseded_by")
            if successor and successor in index.docs_meta:
                self._effective_to[doc_id] = index.docs_meta[successor].get("effective_from")
                self._in_chain.add(doc_id)
                self._in_chain.add(successor)

    # -- 元数据过滤 -------------------------------------------------------------

    def _eligible(
        self, doc_id: str, as_of: date, store_id: Optional[str], historical: bool = False
    ) -> Optional[str]:
        """返回排除原因；返回 None 表示这篇文档可以进入打分。

        问的就是“以前那一版”时（`historical`），不再按生效时间过滤：
        否则已废止的文档永远取不回来，而它恰恰是答案。
        """
        meta = self.index.docs_meta.get(doc_id, {})
        if store_id and meta.get("stores_explicit") and store_id not in (meta.get("stores") or []):
            return "文档声明只适用于 %s，与问题里的 %s 不符" % (",".join(meta.get("stores") or []), store_id)
        if historical:
            return None
        ends = self._effective_to.get(doc_id)
        if ends and as_of.isoformat() >= ends:
            return "该版本自 %s 起已被 %s 取代" % (ends, meta.get("superseded_by"))
        starts = meta.get("effective_from")
        if starts and starts > as_of.isoformat() and doc_id in self._in_chain:
            return "该版本自 %s 起才生效，晚于问题所指的 %s" % (starts, as_of.isoformat())
        return None

    def _multiplier(
        self,
        doc_id: str,
        as_of: date,
        store_id: Optional[str],
        year: Optional[int],
        window: Optional[tuple[str, str]],
        numeric: bool = False,
    ) -> float:
        meta = self.index.docs_meta.get(doc_id, {})
        factor = 1.0
        title_year = meta.get("title_year")
        if year and title_year and int(title_year) != int(year):
            factor *= YEAR_PENALTY
        starts = meta.get("effective_from")
        if starts and starts > as_of.isoformat():
            factor *= FUTURE_PENALTY
        if store_id and store_id in (meta.get("stores") or []):
            factor *= STORE_SCOPE_BOOST if meta.get("stores_explicit") else STORE_HINT_BOOST
        if window and starts and window[0] <= starts <= window[1]:
            factor *= WINDOW_BOOST
        if doc_id == self.index.aliases.source_doc:
            factor *= ALIAS_DOC_PENALTY
        if numeric and meta.get("estimates_only"):
            factor *= ESTIMATE_DOC_PENALTY
        return factor

    # -- 检索 -------------------------------------------------------------------

    def _free_text(self, query: str) -> str:
        """把已经认出是实体的片段从自由文本里去掉。

        别名一旦归一到实体，就不该再按字面去撞词表。“三明治店”认出来是门店
        Arigato Sando 之后，剩下的“三明治”如果还按字面打分，会把列着吞拿鱼
        三明治、照烧三明治的过敏原对照表顶到第一——那是别名撞了商品名，不是
        问句真在问商品。实体的贡献由 `_concept_scores` 按别名归一给足。
        """
        lowered = normalise(query)
        for canonical in self.index.aliases.mentions(query):
            for variant in self.index.aliases.variants(canonical):
                form = normalise(variant)
                if form and form in lowered:
                    lowered = lowered.replace(form, " ")
        return lowered

    def _weights(self, query: str) -> dict[str, float]:
        weights: dict[str, float] = {}
        for token in tokenize(self._free_text(query)):
            weight = SINGLE_CHAR_WEIGHT if len(token) == 1 else 1.0
            weights[token] = weights.get(token, 0.0) + weight
        return weights

    def _concept_scores(
        self, query: str, allowed: set[int]
    ) -> tuple[dict[int, float], list[str]]:
        """问句提到的实体，按“数据库写法”这一个概念打分。

        这里**只打数据库写法，不打它的各个别名**。因为入库时 `_tokens_of` 已经
        把“真正提到这个实体”的片段补上了数据库写法的词——英文邮件里的 Salmon、
        文件头里的 stores: [S04] 都归一过了。文档里没有这个词，就说明它没提到
        这个实体。

        早先这里是逐个别名打分再取最大，问题是别名会被拆成词碎片命中无关文档：
        问“三明治店”（门店 Arigato Sando 的别名）时，“三明治店”拆出来的
        “三明治”照样命中列着吞拿鱼三明治的过敏原对照表。和 `_free_text` 要解决的
        是同一个假朋友问题，只是换了个通道。
        """
        merged: dict[int, float] = {}
        expansions: list[str] = []
        for canonical in self.index.aliases.mentions(query) + self._store_concepts(query):
            expansions.extend(self.index.aliases.variants(canonical))
            weights = {token: ALIAS_WEIGHT for token in tokenize(canonical)}
            if not weights:
                continue
            for position, score in self.index.score_terms(weights, allowed).items():
                if score > merged.get(position, 0.0):
                    merged[position] = score
        return merged, expansions

    def _history_factor(self, doc_id: str, historical: Optional[bool]) -> float:
        """问旧口径时，已废止的那一版才是答案，给它加权。"""
        if not historical:
            return 1.0
        meta = self.index.docs_meta.get(doc_id, {})
        return 1.6 if meta.get("superseded_by") else 0.8

    def _store_concepts(self, query: str) -> list[str]:
        import re

        found = []
        for code in re.findall(r"\bs\d{2}\b", query.lower()):
            canonical = self.index.aliases.by_store_code(code)
            if canonical:
                found.append(canonical)
        return found

    def _query_store(self, query: str) -> Optional[str]:
        """问句里点了哪家店。点了两家以上就不当条件用。

        `/api/retrieve` 没有规划器，不会传 store_id；问句里的门店无论是写编号
        （S04）还是写别名（三明治店），都该落成同一个门店条件。
        """
        codes = set()
        for canonical in self.index.aliases.mentions(query) + self._store_concepts(query):
            code = self.index.aliases.store_code_of.get(canonical)
            if code:
                codes.add(code)
        return codes.pop() if len(codes) == 1 else None

    def _hit(self, position: int, score: float, filtered: list[dict], padded: bool = False) -> Hit:
        chunk = self.index.chunks[position]
        text, dropped = sanitize(chunk.text)
        if dropped:
            filtered.append(
                {
                    "doc_id": chunk.doc_id,
                    "chunk_id": chunk.chunk_id,
                    "reason": "剔除了 %d 句指令式内容，只保留资料" % len(dropped),
                    "dropped": dropped,
                }
            )
        return Hit(
            doc_id=chunk.doc_id,
            chunk_id=chunk.chunk_id,
            score=score,
            text=text,
            source_text=chunk.source_text,
            meta=self.index.docs_meta.get(chunk.doc_id, {}),
            kind=chunk.kind,
            table_header=chunk.table_header,
            dropped_instructions=dropped,
            padded=padded,
        )

    def search(
        self,
        query: str,
        top_k: int = 5,
        as_of: Optional[date] = None,
        store_id: Optional[str] = None,
        year: Optional[int] = None,
        window: Optional[tuple[str, str]] = None,
        numeric: bool = False,
        historical: Optional[bool] = None,
    ) -> SearchResult:
        # 问句里带时间时，“当时有效的那一版”才是答案：问“2026 年 5 月的时候
        # 外卖订单的退款期限”，要的是 5 月底还在生效的 KB-012，不是今天的 KB-013。
        # `_eligible` 本来就按 as_of 判断版本链，缺的只是把问句里的时间解析出来。
        if as_of is None:
            as_of = parse_time(query, self.today).as_of
        if year is None:
            spec = parse_time(query, self.today)
            # 只在问句真的带了时间说法时才按年份降权，否则每道题都会去压
            # 标题里写着往年年份的文档。
            year = spec.year if spec.explicit else None
        if historical is None:
            # `/api/retrieve` 没有规划器，问句里的“旧口径/以前”只能在这里认。
            historical = wants_historical(query)
        if store_id is None:
            store_id = self._query_store(query)
        allowed: set[int] = set()
        filtered: list[dict] = []
        excluded: set[str] = set()
        for doc_id in self.index.docs_meta:
            reason = self._eligible(doc_id, as_of, store_id, historical)
            if reason:
                excluded.add(doc_id)
                filtered.append({"doc_id": doc_id, "reason": reason})
        for position, chunk in enumerate(self.index.chunks):
            if chunk.doc_id not in excluded:
                allowed.add(position)

        scores = self.index.score_terms(self._weights(query), allowed)
        concepts, expansions = self._concept_scores(query, allowed)
        for position, score in concepts.items():
            scores[position] = scores.get(position, 0.0) + score
        best_of_doc: dict[str, float] = {}
        for position, score in scores.items():
            doc_id = self.index.chunks[position].doc_id
            best_of_doc[doc_id] = max(best_of_doc.get(doc_id, 0.0), score)
        # 文档互引：命中的文档在正文里指名道姓地让你去看另一篇（“详见供应商
        # 邮件 KB-022”），那另一篇通常才是细节所在。只传播一跳，且只在来源文档
        # 自己有分数时才算数——引用一堆没命中的文档没有意义。
        ref_bonus: dict[str, float] = {}
        for source, base in best_of_doc.items():
            for target in self.index.references.get(source, ()):
                if target in self.index.docs_meta:
                    ref_bonus[target] = max(ref_bonus.get(target, 0.0), CROSS_REF_BOOST * base)
        adjusted: list[tuple[float, int]] = []
        for position, score in scores.items():
            doc_id = self.index.chunks[position].doc_id
            total = score + DOC_PRIOR * best_of_doc.get(doc_id, 0.0) + ref_bonus.get(doc_id, 0.0)
            adjusted.append(
                (
                    total
                    * self._multiplier(doc_id, as_of, store_id, year, window, numeric)
                    * self._history_factor(doc_id, historical),
                    position,
                ),
            )
        adjusted.sort(key=lambda item: (-item[0], item[1]))

        # 代表片段：只在文档内部换人，不改文档之间的先后。
        preferred: dict[str, tuple[float, int]] = {}
        value_pattern = _VALUE_PATTERNS.get(expected_value_kind(query) or "")
        if value_pattern is not None:
            for score, position in adjusted:
                chunk = self.index.chunks[position]
                if not value_pattern.search(chunk.source_text):
                    continue
                current = preferred.get(chunk.doc_id)
                if current is None or score > current[0]:
                    preferred[chunk.doc_id] = (score, position)

        hits: list[Hit] = []
        taken: set[int] = set()
        per_doc: dict[str, int] = {}
        for score, position in adjusted:
            chunk = self.index.chunks[position]
            if per_doc.get(chunk.doc_id, 0) >= MAX_CHUNKS_PER_DOC:
                continue
            choice = preferred.get(chunk.doc_id)
            if choice is not None and choice[1] not in taken:
                score, position = choice
                chunk = self.index.chunks[position]
            per_doc[chunk.doc_id] = per_doc.get(chunk.doc_id, 0) + 1
            taken.add(position)
            hits.append(self._hit(position, score, filtered))
            if len(hits) >= top_k:
                break

        # 契约 §4：索引里的片段够的时候必须恰好给 top_k 条。
        # 每篇文档只占一格的规则、以及“一个词都没命中”的片段，都可能让结果不足，
        # 这里按分数从高到低补齐；补上的标成 padded，问答链路不会拿它们作答。
        if len(hits) < top_k:
            scored = {position for _, position in adjusted}
            remaining = [(score, position) for score, position in adjusted if position not in taken]
            # 一个词都没命中的片段用来垫最后几格：每篇文档先出一段，
            # 同一篇连着占满几格没什么意义。
            unscored: dict[str, list[int]] = {}
            for position in sorted(allowed):
                if position in taken or position in scored:
                    continue
                unscored.setdefault(self.index.chunks[position].doc_id, []).append(position)
            while any(unscored.values()):
                for positions in unscored.values():
                    if positions:
                        remaining.append((0.0, positions.pop(0)))
            for score, position in remaining:
                if len(hits) >= top_k:
                    break
                taken.add(position)
                hits.append(self._hit(position, score, filtered, padded=True))
        # 契约 §4 还要求“按相关性从高到低”：挑代表片段与补齐都会打乱顺序，
        # 统一在最后按分数排一次。每篇文档只占一格是挑片段的规则，不是排序的规则。
        hits.sort(key=lambda hit: -hit.score)

        return SearchResult(
            hits=hits,
            query=query,
            terms=content_tokens(query),
            expansions=expansions,
            filtered=filtered,
            coverage=self._coverage(query, adjusted, top_k),
        )

    def _coverage(self, query: str, adjusted: list[tuple[float, int]], top_k: int) -> float:
        """问题被最好的那几个片段覆盖了多少。

        只看真正命中的片段：一个词都没命中时（“zzzqqq”），覆盖率就是 0，
        这是定义，不是异常——为了凑满 top_k 补上的片段不参与这个判断。
        """
        candidates = adjusted[: max(1, top_k)]
        if not candidates:
            return 0.0
        terms = content_tokens(query)
        return max(self.index.coverage(terms, position) for _, position in candidates)


def build_retriever(kb_dir: Path, index_path: Path, today: date, rebuild: bool = False) -> Retriever:
    return Retriever(load_index(kb_dir, index_path, rebuild=rebuild), today)
