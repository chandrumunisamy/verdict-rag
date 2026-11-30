"""Dense retrieval: embed text, store normalized vectors in a NumPy matrix, search with
a single matrix-vector product. For a corpus of thousands of chunks this exact search
is fast enough and avoids running a vector database; swapping in FAISS/pgvector is a
change to ``VectorIndex`` only."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

import numpy as np

from .bm25 import tokenize


class Embedder(Protocol):
    name: str

    def embed_documents(self, texts: list[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.clip(norms, 1e-12, None)


class FastEmbedEmbedder:
    """BGE-small (384-d) running locally through ONNX Runtime. No GPU, no API key."""

    def __init__(self, model_name: str, cache_dir: Path | None = None):
        from fastembed import TextEmbedding

        self.name = model_name
        self._model = TextEmbedding(model_name, cache_dir=str(cache_dir) if cache_dir else None)

    def embed_documents(self, texts: list[str], batch_size: int = 32, progress: bool = False) -> np.ndarray:
        """Embed in bounded batches. fastembed's default batch of 256 long passages made
        attention memory balloon past 8 GB on SciFact and thrash; batches of 16-64 run at
        the same CPU throughput (measured 6-8 abstracts/s on a laptop) with flat memory.
        passage_embed applies the model's passage-side prefix."""
        out = []
        for start in range(0, len(texts), 512):
            part = texts[start : start + 512]
            out.extend(self._model.passage_embed(part, batch_size=batch_size))
            if progress:
                print(f"  embedded {min(start + 512, len(texts))}/{len(texts)}", flush=True)
        return _normalize(np.array(out, dtype=np.float32)) if out else np.zeros((0, 384), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return _normalize(np.array(list(self._model.query_embed(text))[0], dtype=np.float32))


class HashingEmbedder:
    """Deterministic bag-of-words embedder. Used in tests so they run offline in
    milliseconds; it is *not* a semantic model."""

    name = "hashing-bow"

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in tokenize(text):
            h = int(hashlib.md5(tok.encode(), usedforsecurity=False).hexdigest(), 16)
            v[h % self.dim] += 1.0 if (h >> 64) % 2 else -1.0
        return v

    def embed_documents(self, texts: list[str]) -> np.ndarray:
        return _normalize(np.stack([self._vec(t) for t in texts])) if texts else np.zeros((0, self.dim))

    def embed_query(self, text: str) -> np.ndarray:
        return _normalize(self._vec(text))


class VectorIndex:
    def __init__(self, vectors: np.ndarray):
        self.vectors = vectors.astype(np.float32)

    def scores(self, query_vec: np.ndarray) -> np.ndarray:
        """Cosine similarity (vectors are pre-normalized, so a dot product suffices)."""
        if len(self.vectors) == 0:
            return np.zeros(0)
        return self.vectors @ query_vec
