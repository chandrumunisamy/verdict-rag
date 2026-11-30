"""Run the verification sandbox on the server: live retrieval -> same evidence -> two verifiers.

Workload (``eval/sandbox_cases.jsonl``, hand-written, anchored to eval questions):
  * answerable questions have one correct claim (paraphrased, not copied from the source)
    and 2-4 plausible wrong variants, each tagged with what changed (number, unit,
    entity, qualifier, polarity, version, injection, conflict, premise);
  * unanswerable questions have 3 fabricated but plausible claims.

The run logic itself (proposals, verifiers, outcomes, metrics) lives in ``core.py``,
which the public browser demo executes unchanged. This module adds what needs the
server: loading the cases, retrieving evidence with the hybrid index, and calling the
NLI model through ONNX Runtime. Every decision records its inputs, reason and latency,
and the whole run is exportable as JSON by run id.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from ..config import Settings
from ..evaluation import load_questions
from ..retrieval import HybridIndex
from .core import APPROACHES, BUDGET, metrics, model_decision, pool, premises, proposals_for, rules_verify  # noqa: F401  (re-exported)
from .core import run as core_run
from .core import trial as core_trial
from .core import verify_claim as core_verify_claim


def load_cases(settings: Settings) -> list[dict[str, Any]]:
    questions = {q["id"]: q for q in load_questions(settings.eval_dir / "questions.jsonl")}
    cases = []
    for c in load_questions(settings.eval_dir / "sandbox_cases.jsonl"):
        q = questions[c["qid"]]
        cases.append({**c, "question": q["question"], "type": q["type"], "answerable": bool(q["gold_docs"])})
    return cases


def gather_evidence(index: HybridIndex, question: str, k: int = 5) -> list[dict[str, Any]]:
    """The evidence both verifiers see: hybrid retrieval, then the same admission policy as the
    main pipeline: quarantined passages dropped, superseded documents replaced by the newer version."""
    hits = [h for h in index.search(question, k=k + 5) if "injection_risk" not in h.chunk.metadata]
    present = {h.chunk.doc_id for h in hits}
    for h in list(hits):
        newer = index.superseded_by.get(h.chunk.doc_id)
        if newer and newer not in present:
            hits += [x for x in index.search_within(question, [newer], k=1) if "injection_risk" not in x.chunk.metadata]
            present.add(newer)
    hits = [h for h in hits if index.superseded_by.get(h.chunk.doc_id) not in present]
    return [{"id": f"E{i}", "doc_id": h.chunk.doc_id, "chunk_id": h.chunk.chunk_id, "header": h.chunk.header,
             "text": h.chunk.text, "status": h.chunk.metadata.get("status", "")}
            for i, h in enumerate(hits[:k], start=1)]


class ModelVerifier:
    """The NLI model as a verifier (decision rule in ``core.model_decision``)."""

    def __init__(self, nli):
        self.nli = nli
        self.name = getattr(nli, "name", "nli")

    async def predict(self, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        return self.nli.predict(pairs)

    def verify(self, claim: str, evidence: list[dict[str, Any]]) -> dict[str, Any]:
        units = premises(evidence)
        return model_decision(units, self.nli.predict([(p, claim) for _, p in units]) if units else [])


def _live_evidence(index: HybridIndex):
    def evidence_for(case: dict[str, Any]) -> tuple[list[dict[str, Any]], float]:
        t0 = time.perf_counter()
        evidence = gather_evidence(index, case["question"])
        return evidence, round((time.perf_counter() - t0) * 1000, 1)
    return evidence_for


def run(index: HybridIndex, model: ModelVerifier | None, cases: list[dict[str, Any]], seed: int | None = None,
        sample: int | None = None, versions: dict[str, str] | None = None, budget: int = BUDGET) -> dict[str, Any]:
    """One fresh sandbox run with live retrieval. Returns a self-contained, exportable record."""
    if hasattr(index.reranker, "clear_cache"):
        index.reranker.clear_cache()  # isolated state: no cached retrieval scores from earlier runs
    return asyncio.run(core_run(cases, _live_evidence(index), model.predict if model else None,
                                seed=seed, sample=sample, versions=versions, budget=budget))


def trial(index: HybridIndex, model: ModelVerifier | None, case: dict[str, Any],
          versions: dict[str, str] | None = None) -> dict[str, Any]:
    """Every prepared proposal for one question, with live retrieval."""
    if hasattr(index.reranker, "clear_cache"):
        index.reranker.clear_cache()
    return asyncio.run(core_trial(case, _live_evidence(index), model.predict if model else None, versions=versions))


def verify_claim(index: HybridIndex, model: ModelVerifier | None, case: dict[str, Any], claim: str,
                 versions: dict[str, str] | None = None) -> dict[str, Any]:
    return asyncio.run(core_verify_claim(case, claim, _live_evidence(index), model.predict if model else None,
                                         versions=versions))


def save(result: dict[str, Any], directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"sandbox-run-{result['run_id']}.json"
    path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return path


__all__ = ["APPROACHES", "BUDGET", "ModelVerifier", "gather_evidence", "load_cases", "metrics", "pool",
           "proposals_for", "rules_verify", "run", "save", "trial", "verify_claim"]
