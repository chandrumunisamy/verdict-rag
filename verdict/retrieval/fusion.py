"""Reciprocal Rank Fusion (Cormack, Clarke & Buettcher, SIGIR 2009).

BM25 scores (unbounded) and cosine similarities (-1..1) live on different scales, so
adding them is meaningless. RRF ignores scores and fuses *ranks*:

    RRF(d) = sum over rankers r of  w_r / (k + rank_r(d))

A document ranked highly by either retriever floats to the top; one ranked highly by
both wins. k=60 damps the influence of any single top position. Optional weights let
a more trusted ranker (e.g. a cross-encoder validated on your domain) count for more
without being allowed to overrule the others outright.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence


def reciprocal_rank_fusion(rankings: Sequence[Sequence[int]], k: int = 60,
                           weights: Sequence[float] | None = None) -> list[tuple[int, float]]:
    """Fuse ranked lists of item ids. Returns ``(item_id, score)`` best-first."""
    weights = weights or [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError("one weight per ranking")
    fused: dict[int, float] = defaultdict(float)
    for ranking, w in zip(rankings, weights, strict=True):
        for rank, item in enumerate(ranking, start=1):
            fused[item] += w / (k + rank)
    return sorted(fused.items(), key=lambda kv: (-kv[1], kv[0]))
