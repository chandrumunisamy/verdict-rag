"""Per-corpus reranker calibration.

The cross-encoder is trained on web-search data (MS MARCO). Measured here, it is
excellent on short policy passages and harmful on scientific claims (BEIR SciFact).
So "how much should the reranker's opinion count?" is not a constant: it's a property
of the corpus, and it has to be measured.

``calibrate`` sweeps the options on labelled questions (dev), keeps the best one,
reports a held-out set next to it so you can see the choice generalizes, and writes the
result next to the corpus. Ties go to the more conservative option (a smaller weight),
because a reranker's weight should be earned, not assumed.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import CORPUS_SETTINGS, Settings
from .retrieval import HybridIndex, load_or_build

# (strategy, weight) from most to least conservative. "replace" = the reranker decides alone.
OPTIONS: list[tuple[str, float]] = [("fuse", 1.0), ("fuse", 2.0), ("fuse", 3.0), ("fuse", 5.0), ("replace", 1.0)]


def label(option: tuple[str, float]) -> str:
    strategy, weight = option
    return "reranker decides alone" if strategy == "replace" else f"reranker vote x{weight:g}"


def sweep(index: HybridIndex, dev: Callable[[HybridIndex], float],
          held_out: Callable[[HybridIndex], float] | None = None) -> dict[str, Any]:
    """Score every option; the index is mutated in place and restored afterwards."""
    saved = (index.rerank_strategy, index.rerank_weight)
    rows = []
    try:
        for strategy, weight in OPTIONS:
            index.rerank_strategy, index.rerank_weight = strategy, weight
            rows.append({"strategy": strategy, "weight": weight, "label": label((strategy, weight)),
                         "dev": round(dev(index), 4), "held_out": round(held_out(index), 4) if held_out else None})
    finally:
        index.rerank_strategy, index.rerank_weight = saved
    best = max(rows, key=lambda r: r["dev"])  # max() keeps the first, i.e. most conservative, on ties
    return {"options": rows, "chosen": best}


def calibrate_corpus(settings: Settings, questions: list[dict[str, Any]],
                     paraphrases: list[dict[str, Any]]) -> dict[str, Any]:
    """Dev = the labelled questions (MRR). Held-out = the reworded paraphrases (Hit@1)."""
    from .evaluation import ranked_docs, retrieval_metrics

    dev_qs = [q for q in questions if q["gold_docs"]]
    by_id = {q["id"]: q for q in dev_qs}
    held = [{**by_id[p["of"]], "question": p["question"]} for p in paraphrases if p["of"] in by_id]
    index = load_or_build(settings)

    def mean_metric(qs: list[dict[str, Any]], metric: str) -> Callable[[HybridIndex], float]:
        return lambda idx: statistics.fmean(
            retrieval_metrics(ranked_docs(idx, q["question"], "hybrid_rerank"), set(q["gold_docs"]))[metric] for q in qs)

    result = sweep(index, mean_metric(dev_qs, "mrr"), mean_metric(held, "hit@1") if held else None)
    result.update(dev_metric="MRR on labelled questions", held_out_metric="Hit@1 on paraphrases",
                  n_dev=len(dev_qs), n_held_out=len(held))
    return result


def save(corpus_dir: Path, result: dict[str, Any]) -> Path:
    chosen = result["chosen"]
    path = corpus_dir / CORPUS_SETTINGS
    path.write_text(json.dumps({"rerank_strategy": chosen["strategy"], "rerank_weight": chosen["weight"],
                                "calibration": result}, indent=2), encoding="utf-8")
    return path


def markdown(result: dict[str, Any]) -> str:
    lines = [f"Dev: {result['dev_metric']} (n={result['n_dev']}). Held-out: {result['held_out_metric']} "
             f"(n={result['n_held_out']}).\n", "| Option | Dev | Held-out |", "|---|---|---|"]
    for r in result["options"]:
        mark = " **(chosen)**" if r == result["chosen"] else ""
        held = f"{r['held_out']:.3f}" if r["held_out"] is not None else "n/a"
        lines.append(f"| {r['label']}{mark} | {r['dev']:.3f} | {held} |")
    return "\n".join(lines) + "\n"
