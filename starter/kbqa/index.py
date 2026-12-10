"""纯 Python 的 BM25 索引，带一个磁盘缓存。"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .aliases import AliasTable, build_alias_table
from .chunker import CHUNKER_VERSION, Chunk, chunk_documents
from .loader import Document, load_knowledge_base
from .tokenizer import TOKENIZER_VERSION, tokenize

INDEX_VERSION = "bm25-4"
K1 = 1.5
B = 0.75

#: 正文里显式提到别的文档编号（“详见供应商邮件 KB-022”“口径见 KB-001”）。
_CROSS_REF = re.compile(r"\bKB-\d{3}\b")
#: 正文或文件头里的门店编号。
_STORE_CODE = re.compile(r"\bS\d{2}\b")


def content_key(kb_dir: Path) -> str:
    """缓存键：三个版本号 + 知识库里每个文件的相对路径与内容摘要。

    只哈希版本号的话，评审时把 knowledge_base/ 换成另一份文档，缓存键不变，
    `make rebuild` 会直接拿旧索引接着用——这正是索引感知不到知识库变化的原因。
    """
    digest = hashlib.sha256()
    digest.update(("%s|%s|%s\n" % (INDEX_VERSION, CHUNKER_VERSION, TOKENIZER_VERSION)).encode())
    if kb_dir.is_dir():
        for path in sorted(kb_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("."):
                continue
            digest.update(path.relative_to(kb_dir).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@dataclass
class Posting:
    chunk_index: int
    freq: int


class BM25Index:
    """只依赖标准库的 BM25，几十篇文档够快了。"""

    def __init__(
        self,
        chunks: list[Chunk],
        docs_meta: dict[str, dict],
        aliases: AliasTable,
        key: str,
        warnings: Optional[list[str]] = None,
        texts: Optional[dict[str, str]] = None,
        references: Optional[dict[str, list[str]]] = None,
    ) -> None:
        self.chunks = chunks
        self.docs_meta = docs_meta
        #: doc_id -> 文档可见正文全文。引用要逐字核对，必须留着原文。
        self.texts = texts or {}
        self.aliases = aliases
        self.key = key
        self.warnings = warnings or []
        #: doc_id -> 它在正文里显式提到的其它 doc_id（不含自己）。
        self.references = references or {}
        self.doc_freq: dict[str, int] = {}
        self.postings: dict[str, list[Posting]] = {}
        self.lengths: list[int] = []
        self._build()

    def _tokens_of(self, chunk: Chunk) -> list[str]:
        """入库前做一次别名归一：英文邮件里的 Salmon 也带上“三文鱼poke”的词。

        两边都归一到数据库的写法，中文问句才有机会命中英文文档。
        """
        tokens = tokenize(chunk.text)
        lowered = chunk.text.lower()
        for canonical in self.aliases.strict_mentions(chunk.text):
            if canonical.lower() not in lowered:
                tokens.extend(tokenize(canonical))
        # 门店编号也要归一。别名表里编号在 `store_code_of`，不在 `canonical_of`，
        # 所以 `strict_mentions` 认不出正文里的 “S04”；文件头声明的 `stores: [S04]`
        # 更是一次都没出现在正文里。不补这一层，问句用门店别名（“三明治店”）时
        # 桥就断了——问句侧 `mentions` 能解析出 Arigato Sando，文档侧却没有对应的词。
        codes = set(_STORE_CODE.findall(chunk.text))
        codes.update(self.docs_meta.get(chunk.doc_id, {}).get("stores") or [])
        for code in sorted(codes):
            canonical = self.aliases.by_store_code(code)
            if canonical and canonical.lower() not in lowered:
                tokens.extend(tokenize(canonical))
        return tokens

    def _build(self) -> None:
        for position, chunk in enumerate(self.chunks):
            counts = Counter(self._tokens_of(chunk))
            self.lengths.append(sum(counts.values()) or 1)
            for term, freq in counts.items():
                self.postings.setdefault(term, []).append(Posting(position, freq))
                self.doc_freq[term] = self.doc_freq.get(term, 0) + 1
        self.avg_length = (sum(self.lengths) / len(self.lengths)) if self.lengths else 1.0

    # -- 检索 -------------------------------------------------------------------

    def idf(self, term: str) -> float:
        n = len(self.chunks)
        df = self.doc_freq.get(term, 0)
        if df == 0:
            return 0.0
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def score_terms(
        self, weights: dict[str, float], allowed: Optional[set[int]] = None
    ) -> dict[int, float]:
        """返回 {块下标: 分数}。`allowed` 是元数据过滤之后还留在场上的块。"""
        scores: dict[int, float] = {}
        for term, weight in weights.items():
            idf = self.idf(term)
            if idf <= 0:
                continue
            for posting in self.postings.get(term, ()):
                if allowed is not None and posting.chunk_index not in allowed:
                    continue
                length = self.lengths[posting.chunk_index]
                tf = posting.freq
                part = idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / self.avg_length))
                scores[posting.chunk_index] = scores.get(posting.chunk_index, 0.0) + part * weight
        return scores

    @property
    def max_idf(self) -> float:
        return math.log(1 + (len(self.chunks) + 0.5) / 0.5)

    def _weight_of(self, term: str) -> float:
        """整个语料里都没有的词，权重按最大 IDF 算。

        这正是“知识库里根本没提过这件事”的信号：工资、天气这类问题的词
        在语料里一个都找不到，覆盖率会掉到很低，据此拒答而不是硬答。
        """
        return self.idf(term) if self.doc_freq.get(term) else self.max_idf

    def coverage(self, terms: list[str], chunk_index: int) -> float:
        """查询里有多少（按 IDF 加权的）词真的出现在这个块里。"""
        if not terms:
            return 0.0
        chunk_terms = set(self._tokens_of(self.chunks[chunk_index]))
        unique = set(terms)
        total = sum(self._weight_of(term) for term in unique) or 1.0
        hit = sum(self._weight_of(term) for term in unique if term in chunk_terms)
        return hit / total

    def chunks_of(self, doc_id: str) -> list[Chunk]:
        return [chunk for chunk in self.chunks if chunk.doc_id == doc_id]

    # -- 持久化 -----------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "key": self.key,
            "version": INDEX_VERSION,
            "docs": self.docs_meta,
            "aliases": self.aliases.to_json(),
            "warnings": self.warnings,
            "texts": self.texts,
            "references": self.references,
            "chunks": [chunk.as_dict() for chunk in self.chunks],
        }

    @classmethod
    def from_json(cls, payload: dict) -> "BM25Index":
        chunks = [Chunk(**item) for item in payload["chunks"]]
        return cls(
            chunks=chunks,
            docs_meta=payload["docs"],
            aliases=AliasTable.from_json(payload.get("aliases") or {}),
            key=payload.get("key", ""),
            warnings=payload.get("warnings") or [],
            texts=payload.get("texts") or {},
            references=payload.get("references") or {},
        )


def cross_references(documents: list[Document]) -> dict[str, list[str]]:
    """正文里显式提到的其它文档编号。

    “质检不合格的具体情况与供应商的处理结果，详见供应商邮件 KB-022”——这类
    指引在企业知识库里很常见，而且它指向的往往正是细节所在的文档。
    """
    known = {document.doc_id for document in documents}
    graph: dict[str, list[str]] = {}
    for document in documents:
        found = sorted(
            {ref for ref in _CROSS_REF.findall(document.text)
             if ref in known and ref != document.doc_id}
        )
        if found:
            graph[document.doc_id] = found
    return graph


def build_index(kb_dir: Path) -> BM25Index:
    documents, warnings = load_knowledge_base(kb_dir)
    chunks = chunk_documents(documents)
    docs_meta = {document.doc_id: document.meta() for document in documents}
    aliases = build_alias_table(documents)
    texts = {document.doc_id: document.text for document in documents}
    return BM25Index(
        chunks, docs_meta, aliases, content_key(kb_dir), warnings, texts,
        cross_references(documents),
    )


def save_index(index: BM25Index, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(index.to_json(), handle, ensure_ascii=False)


def load_index(kb_dir: Path, path: Path, rebuild: bool = False) -> BM25Index:
    """缓存命中就直接用，内容对不上就重建。"""
    key = content_key(kb_dir)
    if not rebuild and path.exists():
        try:
            with path.open(encoding="utf-8") as handle:
                payload = json.load(handle)
            if payload.get("key") == key and payload.get("version") == INDEX_VERSION:
                return BM25Index.from_json(payload)
        except (ValueError, KeyError, TypeError):
            pass
    index = build_index(kb_dir)
    save_index(index, path)
    return index


def documents_of(index: BM25Index) -> list[Document]:  # pragma: no cover - 调试辅助
    return list(index.docs_meta.values())
