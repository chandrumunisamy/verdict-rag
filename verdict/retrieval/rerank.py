"""Second-stage reranking with a cross-encoder.

Bi-encoders (the embedder) encode query and passage *separately*, which is fast but
lossy. A cross-encoder reads ``[query, passage]`` together and scores relevance with
full attention between them: usually more accurate, too slow for a whole corpus, so it
only re-orders the top ~20 candidates the first stage returns.

Caveat, measured on BEIR SciFact: this MS MARCO model was trained on web search
queries and *hurts* on scientific claims when it decides the order alone. That is why
the index fuses its ranking with the first stage instead of letting it overrule it.
"""

from __future__ import annotations

import hashlib
import math
import threading
from pathlib import Path
from typing import Protocol

from .bm25 import tokenize


class Reranker(Protocol):
    name: str

    def score(self, query: str, passages: list[str]) -> list[float]: ...


class CrossEncoderReranker:
    """MS-MARCO MiniLM cross-encoder via ONNX Runtime (~80 MB, CPU)."""

    def __init__(self, model_name: str, cache_dir: Path | None = None, cache_size: int = 50_000):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = model_name
        self._model = TextCrossEncoder(model_name, cache_dir=str(cache_dir) if cache_dir else None)
        # Memo of (query, passage) -> score. Follow-up rounds, version links and repeated
        # questions re-score the same pairs; at ~85 ms per long passage that adds up.
        self._cache: dict[str, float] = {}
        self._cache_size = cache_size
        self._lock = threading.Lock()

    def clear_cache(self) -> None:
        """Benchmarks must time cold queries: a warm cache makes reranking look free."""
        with self._lock:
            self._cache.clear()

    @staticmethod
    def _key(query: str, passage: str) -> str:
        return hashlib.sha1(f"{query}\x00{passage}".encode(), usedforsecurity=False).hexdigest()

    def score(self, query: str, passages: list[str]) -> list[float]:
        if not passages:
            return []
        keys = [self._key(query, p) for p in passages]
        with self._lock:
            missing = [i for i, k in enumerate(keys) if k not in self._cache]
        if missing:
            fresh = [float(s) for s in self._model.rerank(query, [passages[i] for i in missing])]
            with self._lock:
                for i, s in zip(missing, fresh, strict=True):
                    self._cache[keys[i]] = s
                while len(self._cache) > self._cache_size:
                    self._cache.pop(next(iter(self._cache)))  # evict oldest
        with self._lock:
            return [self._cache[k] for k in keys]


class OverlapReranker:
    """Token-overlap scorer used in offline tests."""

    name = "token-overlap"

    def score(self, query: str, passages: list[str]) -> list[float]:
        q = set(tokenize(query))
        return [len(q & set(tokenize(p))) / (len(q) or 1) * 10 - 5 for p in passages]


def sigmoid(x: float) -> float:
    """Map a reranker logit to 0..1 for display and confidence estimates."""
    return 1.0 / (1.0 + math.exp(-x))
