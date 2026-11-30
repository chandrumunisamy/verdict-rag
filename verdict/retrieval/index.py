"""The hybrid index: BM25 + dense vectors, fused with RRF, re-ordered by a cross-encoder.

    query --+--> BM25 top-20 ---+
            |                   +--> RRF fusion --> cross-encoder rerank --> recency prior --> top-k
            +--> dense top-20 --+

Every returned ``Hit`` records its BM25 rank, dense rank, RRF score and rerank score,
so the UI can show *why* a passage was retrieved.

The index also knows the corpus's version graph (doc B ``supersedes`` doc A). Chunks
from superseded documents get a small score penalty (a recency prior), and the trial
uses ``versions_of`` to pull the counterpart section of the other version into the
evidence, so the verifier always sees both sides of an old-vs-new disagreement.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

from ..config import CORPUS_SETTINGS, Settings
from ..ingest import chunk_corpus, load_documents
from ..types import Chunk, Hit
from .bm25 import BM25
from .dense import Embedder, FastEmbedEmbedder, VectorIndex
from .fusion import reciprocal_rank_fusion
from .rerank import CrossEncoderReranker, Reranker

MODES = ("bm25", "dense", "hybrid", "hybrid_rerank")
INDEX_VERSION = "3"  # bump when chunking or indexing code changes, to invalidate caches


class HybridIndex:
    def __init__(
        self,
        chunks: list[Chunk],
        embedder: Embedder,
        reranker: Reranker | None = None,
        *,
        contextual: bool = True,
        rrf_k: int = 60,
        candidates: int = 20,
        stem: bool = True,
        superseded_penalty: float = 0.0,
        rerank_depth: int = 20,
        rerank_strategy: str = "fuse",
        rerank_weight: float = 1.0,
        vectors: np.ndarray | None = None,
    ):
        if rerank_strategy not in ("replace", "fuse"):
            raise ValueError("rerank_strategy must be 'replace' or 'fuse'")
        self.chunks = chunks
        self.embedder = embedder
        self.reranker = reranker
        self.contextual = contextual
        self.rrf_k = rrf_k
        self.candidates = candidates
        self.superseded_penalty = superseded_penalty
        self.rerank_depth = rerank_depth
        self.rerank_strategy = rerank_strategy
        self.rerank_weight = rerank_weight
        texts = [c.indexed_text(contextual) for c in chunks]
        self.bm25 = BM25(stem=stem).fit(texts)
        self.vectors = VectorIndex(vectors if vectors is not None else embedder.embed_documents(texts))
        self.by_id = {c.chunk_id: c for c in chunks}
        self._build_version_graph()

    # ---- version graph ---------------------------------------------------------
    def _build_version_graph(self) -> None:
        self.superseded_by: dict[str, str] = {}
        stale: set[str] = set()
        for c in self.chunks:
            for old in filter(None, (s.strip() for s in c.metadata.get("supersedes", "").split(","))):
                self.superseded_by[old] = c.doc_id
            if c.metadata.get("status") == "superseded":
                stale.add(c.doc_id)
        self.stale_docs = stale | set(self.superseded_by)

    def versions_of(self, doc_id: str) -> list[str]:
        """Other versions of a document: what it supersedes and what supersedes it."""
        linked = [old for old, new in self.superseded_by.items() if new == doc_id]
        if doc_id in self.superseded_by:
            linked.append(self.superseded_by[doc_id])
        return linked

    @property
    def doc_ids(self) -> list[str]:
        return sorted({c.doc_id for c in self.chunks})

    # ---- search ------------------------------------------------------------------
    def search(self, query: str, k: int = 5, mode: str = "hybrid_rerank") -> list[Hit]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if not self.chunks:
            return []
        depth = min(self.candidates, len(self.chunks))

        bm = self.bm25.scores(query)
        bm_order = [int(i) for i in np.argsort(-bm, kind="stable") if bm[i] > 0][:depth]
        dn = self.vectors.scores(self.embedder.embed_query(query))
        dn_order = [int(i) for i in np.argsort(-dn, kind="stable")][:depth]
        bm_rank = {i: r for r, i in enumerate(bm_order, start=1)}
        dn_rank = {i: r for r, i in enumerate(dn_order, start=1)}

        def hit(i: int, score: float, rrf: float | None = None, rr: float | None = None) -> Hit:
            return Hit(self.chunks[i], score, bm_rank.get(i), dn_rank.get(i), rrf, rr)

        if mode == "bm25":
            return [hit(i, float(bm[i])) for i in bm_order[:k]]
        if mode == "dense":
            return [hit(i, float(dn[i])) for i in dn_order[:k]]

        fused = reciprocal_rank_fusion([bm_order, dn_order], k=self.rrf_k)
        if mode == "hybrid" or self.reranker is None:
            return [hit(i, s, rrf=s) for i, s in fused[:k]]

        # Only the head of the fused list is reranked: the cross-encoder is the slow part
        # (~85 ms per abstract on a laptop CPU), and a deep pool gives an out-of-domain
        # reranker more chances to promote wrong passages. The tail keeps first-stage order.
        head, tail = fused[: self.rerank_depth], fused[self.rerank_depth :]
        rr = self.reranker.score(query, [self.chunks[i].indexed_text(self.contextual) for i, _ in head])
        adjusted = [s_rr - (self.superseded_penalty if self.chunks[i].doc_id in self.stale_docs else 0.0)
                    for (i, _), s_rr in zip(head, rr, strict=True)]
        if self.rerank_strategy == "fuse":
            # The cross-encoder votes in a weighted RRF instead of being the final judge,
            # so a reranker that is wrong for this domain cannot simply overrule BM25 + dense.
            ce_order = [i for (i, _), _a in sorted(zip(head, adjusted, strict=True), key=lambda x: -x[1])]
            first = [i for i, _ in head]
            if self.superseded_penalty:  # the recency prior applies to the first-stage vote too
                first = [i for i in first if self.chunks[i].doc_id not in self.stale_docs] + \
                        [i for i in first if self.chunks[i].doc_id in self.stale_docs]
            final = dict(reciprocal_rank_fusion([first, ce_order], k=self.rrf_k, weights=[1.0, self.rerank_weight]))
        else:
            final = {i: a for (i, _), a in zip(head, adjusted, strict=True)}
        ranked = sorted((hit(i, final[i], rrf=s, rr=s_rr) for (i, s), s_rr in zip(head, rr, strict=True)),
                        key=lambda h: -h.score)
        return (ranked + [hit(i, s, rrf=s) for i, s in tail])[:k]

    def search_within(self, query: str, doc_ids: list[str], k: int = 1) -> list[Hit]:
        """Best chunks for ``query`` inside specific documents (used for version links)."""
        idx = [i for i, c in enumerate(self.chunks) if c.doc_id in set(doc_ids)]
        if not idx:
            return []
        if self.reranker is not None:
            scores = self.reranker.score(query, [self.chunks[i].indexed_text(self.contextual) for i in idx])
            order = sorted(zip(idx, scores, strict=True), key=lambda x: -x[1])[:k]
            return [Hit(self.chunks[i], s, rerank_score=s) for i, s in order]
        dn = self.vectors.scores(self.embedder.embed_query(query))
        order = sorted(idx, key=lambda i: -dn[i])[:k]
        return [Hit(self.chunks[i], float(dn[i])) for i in order]

    # ---- persistence ---------------------------------------------------------
    def save(self, directory: Path, fingerprint: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        np.save(directory / "vectors.npy", self.vectors.vectors)
        (directory / "chunks.json").write_text(
            json.dumps([c.to_dict() for c in self.chunks], indent=1), encoding="utf-8"
        )
        meta = {"fingerprint": fingerprint, "embedder": self.embedder.name, "contextual": self.contextual}
        (directory / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    @staticmethod
    def stored_fingerprint(directory: Path) -> str | None:
        try:
            return json.loads((directory / "meta.json").read_text(encoding="utf-8"))["fingerprint"]
        except (OSError, KeyError, json.JSONDecodeError):
            return None

    @classmethod
    def load(cls, directory: Path, embedder: Embedder, reranker: Reranker | None, **kw) -> HybridIndex:
        chunks = [Chunk.from_dict(d) for d in json.loads((directory / "chunks.json").read_text(encoding="utf-8"))]
        return cls(chunks, embedder, reranker, vectors=np.load(directory / "vectors.npy"), **kw)


def corpus_fingerprint(settings: Settings, contextual: bool) -> str:
    """Changes whenever a corpus file, a chunking knob, the embedding model or the
    indexing code version changes."""
    h = hashlib.sha256()
    for p in sorted(settings.corpus_dir.rglob("*")):
        if p.is_file() and p.name != CORPUS_SETTINGS:  # calibration doesn't change the stored index
            h.update(str(p.relative_to(settings.corpus_dir)).encode())
            h.update(p.read_bytes())
    h.update(
        f"{INDEX_VERSION}|{settings.chunk_max_words}|{settings.chunk_overlap_words}|{settings.chunk_min_words}|"
        f"{settings.embedding_model}|{contextual}".encode()
    )
    return h.hexdigest()[:16]


_MODEL_CACHE: dict[str, object] = {}


def default_embedder(settings: Settings) -> FastEmbedEmbedder:
    key = f"emb:{settings.embedding_model}"
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = FastEmbedEmbedder(settings.embedding_model, settings.model_cache_dir)
    return _MODEL_CACHE[key]  # type: ignore[return-value]


def default_reranker(settings: Settings) -> CrossEncoderReranker:
    key = f"rr:{settings.reranker_model}"
    if key not in _MODEL_CACHE:
        _MODEL_CACHE[key] = CrossEncoderReranker(settings.reranker_model, settings.model_cache_dir)
    return _MODEL_CACHE[key]  # type: ignore[return-value]


def load_or_build(
    settings: Settings,
    *,
    contextual: bool | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    force: bool = False,
) -> HybridIndex:
    """Load the cached index if the corpus is unchanged, otherwise rebuild it."""
    contextual = settings.contextual_headers if contextual is None else contextual
    embedder = embedder or default_embedder(settings)
    reranker = reranker or default_reranker(settings)
    tag = f"{'contextual' if contextual else 'plain'}-min{settings.chunk_min_words}"
    directory = settings.index_dir / tag
    fp = corpus_fingerprint(settings, contextual)
    kw = dict(contextual=contextual, rrf_k=settings.rrf_k, candidates=settings.candidates_per_retriever,
              stem=settings.bm25_stem, superseded_penalty=settings.superseded_penalty,
              rerank_depth=settings.rerank_depth, rerank_strategy=settings.rerank_strategy,
              rerank_weight=settings.rerank_weight)
    if not force and HybridIndex.stored_fingerprint(directory) == fp:
        return HybridIndex.load(directory, embedder, reranker, **kw)
    docs = load_documents(settings.corpus_dir)
    chunks = chunk_corpus(docs, settings.chunk_max_words, settings.chunk_overlap_words, settings.chunk_min_words)
    index = HybridIndex(chunks, embedder, reranker, **kw)
    index.save(directory, fp)
    return index
