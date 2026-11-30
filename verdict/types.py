"""Plain data objects shared across the pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Document:
    doc_id: str
    title: str
    path: str
    text: str
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    title: str
    section: str  # heading breadcrumb, e.g. "Flights and Rail"
    text: str
    metadata: dict[str, str] = field(default_factory=dict)
    position: int = 0

    @property
    def header(self) -> str:
        """Contextual header: tells the retriever *where* this text came from.

        A chunk like "The p99 latency must stay under 120 ms." is ambiguous on its own;
        "Atlas Path Planner > Service Level Objectives" makes it findable.
        """
        bits = [self.title]
        if self.section:
            bits.append(self.section)
        meta = []
        if d := self.metadata.get("effective_date"):
            meta.append(f"effective {d}")
        if s := self.metadata.get("status"):
            meta.append(s)
        head = " > ".join(bits)
        return f"{head} ({', '.join(meta)})" if meta else head

    def indexed_text(self, contextual: bool = True) -> str:
        return f"{self.header}\n{self.text}" if contextual else self.text

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Chunk:
        return cls(**d)


@dataclass
class Hit:
    """A retrieved chunk plus the evidence of *why* it was retrieved."""

    chunk: Chunk
    score: float  # final score used for ordering
    bm25_rank: int | None = None
    dense_rank: int | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk": self.chunk.to_dict(),
            "header": self.chunk.header,
            "score": self.score,
            "bm25_rank": self.bm25_rank,
            "dense_rank": self.dense_rank,
            "rrf_score": self.rrf_score,
            "rerank_score": self.rerank_score,
        }
