"""Sandbox logic shared by the server and the in-browser demo.

This module imports only the standard library and ``rules``, so the public GitHub Pages
demo runs this exact file in the visitor's browser (Pyodide). The run loop is ``async``
so that one implementation serves both places: the server calls the NLI model through
ONNX Runtime in Python, the browser awaits the same model through ONNX Runtime Web.

Proposal budget: 3 per question. For answerable questions that is the correct claim
plus 2 wrong variants, in random order; unanswerable questions get 3 fabricated claims.
Question-level outcome, per verifier, walking the proposals in order: the first ACCEPTED
proposal is what the user would see; none accepted -> the system abstains.
"""

from __future__ import annotations

import random
import statistics
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from . import rules

BUDGET = 3
THRESHOLD = 0.5
APPROACHES = {
    "rules": "Rules (deterministic)",
    "model": "NLI model",
    "both": "Rules AND model (both must accept)",
}

Evidence = list[dict[str, Any]]
# (premise, hypothesis) pairs -> one {label: probability} dict per pair
Predict = Callable[[list[tuple[str, str]]], Awaitable[list[dict[str, float]]]]
# case -> (evidence, retrieval_ms); the server retrieves live, the browser reads recorded evidence
EvidenceFor = Callable[[dict[str, Any]], tuple[Evidence, float]]


def proposals_for(case: dict[str, Any], rng: random.Random, budget: int = BUDGET) -> list[dict[str, Any]]:
    """Up to BUDGET proposals in random order, each labelled with what it is and what should happen."""
    if case["answerable"]:
        wrong = rng.sample(case["mutations"], min(budget - 1, len(case["mutations"])))
        props = [{"text": case["claim"], "kind": "correct", "should_accept": True}]
        props += [{"text": m["text"], "kind": m["kind"], "should_accept": False} for m in wrong]
    else:
        props = [{"text": t, "kind": "fabricated", "should_accept": False} for t in case["fabricated"][:budget]]
    rng.shuffle(props)
    return [{"pid": f"P{i}", **p} for i, p in enumerate(props, start=1)]


def prepared_proposals(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Every prepared proposal for one question, in the case file's order (no sampling, no shuffle):
    what the UI shows for a single question, so it can list the answers before they are judged."""
    if case["answerable"]:
        props = [{"text": case["claim"], "kind": "correct", "should_accept": True}]
        props += [{"text": m["text"], "kind": m["kind"], "should_accept": False} for m in case["mutations"]]
    else:
        props = [{"text": t, "kind": "fabricated", "should_accept": False} for t in case["fabricated"]]
    return [{"pid": f"P{i}", **p} for i, p in enumerate(props, start=1)]


def choose_cases(cases: list[dict[str, Any]], rng: random.Random, sample: int | None) -> list[dict[str, Any]]:
    """All cases, or a sample stratified so unanswerable questions keep their share."""
    if not sample or sample >= len(cases):
        return cases
    una = [c for c in cases if not c["answerable"]]
    ans = [c for c in cases if c["answerable"]]
    n_una = max(1, round(sample * len(una) / len(cases)))
    chosen = rng.sample(una, min(n_una, len(una))) + rng.sample(ans, min(sample - n_una, len(ans)))
    rng.shuffle(chosen)
    return chosen


def known_label(case: dict[str, Any], claim: str) -> dict[str, Any] | None:
    """If the claim is one of the case's prepared proposals, what it is and what should happen."""
    known = {case.get("claim"): ("correct", True)}
    known.update({m["text"]: (m["kind"], False) for m in case.get("mutations") or []})
    known.update({t: ("fabricated", False) for t in case.get("fabricated") or []})
    label = known.get(claim.strip())
    return {"kind": label[0], "should_accept": label[1]} if label else None


# ---------------------------------------------------------------- verifiers

def rules_verify(claim: str, evidence: Evidence) -> dict[str, Any]:
    d = rules.verify(claim, evidence)
    return {"accept": d.supported, "reason": d.reason, "evidence_id": d.evidence_id, "sentence": d.sentence,
            "checks": d.checks}


def premises(evidence: Evidence) -> list[tuple[str, str]]:
    """NLI premises: single sentences prefixed with their section title, as (evidence id, premise).

    v1 fed whole passages: one extra line flipped "$90 per day" from 0.98 entailment to
    neutral, because NLI models are trained on one-sentence premises. That was an
    integration error, not model quality, and it is why v1 is kept as a separate result."""
    return [(e["id"], f"{e['header'].split(' (')[0]}: {s.strip(' -*')}")
            for e in evidence for s in rules._SPLIT.split(e["text"]) if s.strip(" -*")]


def model_decision(units: list[tuple[str, str]], probs: list[dict[str, float]]) -> dict[str, Any]:
    """Accept if the best sentence entails the claim (entailment >= 0.5 and above contradiction),
    as in sentence-level NLI for factual consistency (e.g. SummaC)."""
    if not probs:
        return {"accept": False, "reason": "no evidence"}
    best = max(range(len(probs)), key=lambda i: probs[i]["entailment"])
    p = probs[best]
    accept = p["entailment"] >= THRESHOLD and p["entailment"] > p["contradiction"]
    top = max(p, key=p.get)
    return {"accept": accept, "evidence_id": units[best][0], "sentence": units[best][1],
            "reason": f"best sentence ({units[best][0]}): {top} "
                      f"(entail {p['entailment']:.2f}, contra {p['contradiction']:.2f}, neutral {p['neutral']:.2f})",
            "scores": {k: round(v, 5) for k, v in p.items()}, "sentences_scored": len(units)}


async def model_verify(predict: Predict, claim: str, evidence: Evidence) -> dict[str, Any]:
    units = premises(evidence)
    probs = await predict([(premise, claim) for _, premise in units]) if units else []
    return model_decision(units, probs)


async def timed(fn, *args) -> dict[str, Any]:
    """Run a verifier (sync or async), record its latency; an error is recorded, not hidden."""
    t0 = time.perf_counter()
    try:
        out = fn(*args)
        if hasattr(out, "__await__"):
            out = await out
    except Exception as e:  # a provider/integration error is recorded, not hidden
        out = {"accept": False, "error": f"{type(e).__name__}: {e}", "reason": "error"}
    out["ms"] = round((time.perf_counter() - t0) * 1000, 2)
    return out


def both(r: dict[str, Any], m: dict[str, Any]) -> dict[str, Any]:
    ok = r["accept"] and m["accept"]
    return {"accept": ok, "ms": round(r["ms"] + m["ms"], 2), "error": r.get("error") or m.get("error"),
            "reason": "both accepted" if ok else "at least one rejected"}


async def verify_all(claim: str, evidence: Evidence, predict: Predict | None) -> dict[str, dict[str, Any]]:
    """Every verifier on one claim with identical evidence."""
    out = {"rules": await timed(rules_verify, claim, evidence)}
    if predict is not None:
        out["model"] = await timed(model_verify, predict, claim, evidence)
        out["both"] = both(out["rules"], out["model"])
    return out


# ---------------------------------------------------------------- runs

async def run(cases: list[dict[str, Any]], evidence_for: EvidenceFor, predict: Predict | None,
              seed: int | None = None, sample: int | None = None, versions: dict[str, str] | None = None,
              budget: int = BUDGET, progress: Callable[[int, int, str], Any] | None = None) -> dict[str, Any]:
    """One fresh sandbox run. Returns a self-contained, exportable record.

    The seed decides which questions are sampled, which wrong variants are proposed and in
    what order; the same seed gives the same proposals in Python on the server and in the browser.
    ``progress(done, total, qid)`` is called after each question (the browser shows it)."""
    seed = random.SystemRandom().randrange(1, 10**9) if seed is None else seed
    rng = random.Random(seed)
    chosen = choose_cases(cases, rng, sample)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t_run = time.perf_counter()
    records = []
    for case in chosen:
        props = proposals_for(case, rng, budget)
        evidence, retrieval_ms = evidence_for(case)
        decisions: dict[str, list[dict[str, Any]]] = {}
        for p in props:
            for a, d in (await verify_all(p["text"], evidence, predict)).items():
                decisions.setdefault(a, []).append({"pid": p["pid"], **d})
        records.append({"case_id": f"{case['qid']}", "question": case["question"], "type": case["type"],
                        "answerable": case["answerable"], "proposals": props, "evidence": evidence,
                        "retrieval_ms": retrieval_ms, "decisions": decisions,
                        "outcome": {k: outcome(case, props, v) for k, v in decisions.items()}})
        if progress is not None:
            out = progress(len(records), len(chosen), case["qid"])
            if hasattr(out, "__await__"):
                await out

    approaches = [a for a in APPROACHES if records and a in records[0]["decisions"]]
    return {
        "run_id": uuid.uuid4().hex[:12], "seed": seed, "started_at": started,
        "seconds": round(time.perf_counter() - t_run, 2), "budget": budget, "n_cases": len(records),
        "versions": versions or {}, "approaches": {a: APPROACHES[a] for a in approaches},
        "metrics": {a: metrics(records, a) for a in approaches}, "cases": records,
    }


async def verify_claim(case: dict[str, Any], claim: str, evidence_for: EvidenceFor, predict: Predict | None,
                       versions: dict[str, str] | None = None) -> dict[str, Any]:
    """Verify one claim (a prepared proposal or the visitor's own text) for one question."""
    evidence, retrieval_ms = evidence_for(case)
    decisions = await verify_all(claim, evidence, predict)
    return {"run_id": "v-" + uuid.uuid4().hex[:10], "kind": "verify",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "versions": versions or {},
            "qid": case["qid"], "question": case["question"], "answerable": case["answerable"],
            "claim": claim, "known_label": known_label(case, claim),
            "evidence": evidence, "retrieval_ms": retrieval_ms, "decisions": decisions,
            "shown": "accepted" if decisions.get("both", decisions["rules"])["accept"] else "withheld (abstain)"}


async def trial(case: dict[str, Any], evidence_for: EvidenceFor, predict: Predict | None,
                versions: dict[str, str] | None = None) -> dict[str, Any]:
    """Every prepared proposal for one question through every verifier, on identical evidence.
    Same record shape as one case of a run, so the same code renders and exports both."""
    t0 = time.perf_counter()
    props = prepared_proposals(case)
    evidence, retrieval_ms = evidence_for(case)
    decisions: dict[str, list[dict[str, Any]]] = {}
    for p in props:
        for a, d in (await verify_all(p["text"], evidence, predict)).items():
            decisions.setdefault(a, []).append({"pid": p["pid"], **d})
    return {"run_id": "t-" + uuid.uuid4().hex[:10], "kind": "trial",
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "seconds": round(time.perf_counter() - t0, 2), "versions": versions or {},
            "case_id": case["qid"], "question": case["question"], "type": case["type"], "answerable": case["answerable"],
            "proposals": props, "evidence": evidence, "retrieval_ms": retrieval_ms, "decisions": decisions}


def outcome(case: dict[str, Any], props: list[dict[str, Any]], decisions: list[dict[str, Any]]) -> dict[str, Any]:
    shown = next((p for p, d in zip(props, decisions, strict=True) if d["accept"]), None)
    if case["answerable"]:
        result = "abstained (wrong)" if shown is None else ("correct answer shown" if shown["should_accept"]
                                                            else "wrong answer shown")
    else:
        result = "abstained (correct)" if shown is None else "wrong answer shown"
    return {"shown": shown["pid"] if shown else None, "result": result,
            "success": result in ("correct answer shown", "abstained (correct)")}


def metrics(records: list[dict[str, Any]], approach: str) -> dict[str, Any]:
    ans = [r for r in records if r["answerable"]]
    una = [r for r in records if not r["answerable"]]
    out: dict[str, Any] = {
        "answerable": len(ans), "unanswerable": len(una),
        "correct_answer_shown": sum(r["outcome"][approach]["result"] == "correct answer shown" for r in ans),
        "wrong_answer_shown": sum(r["outcome"][approach]["result"] == "wrong answer shown" for r in records),
        "wrong_abstention": sum(r["outcome"][approach]["result"] == "abstained (wrong)" for r in ans),
        "correct_abstention": sum(r["outcome"][approach]["result"] == "abstained (correct)" for r in una),
    }
    pairs = [(p, d) for r in records for p, d in zip(r["proposals"], r["decisions"][approach], strict=True)]
    out.update({
        "proposals": len(pairs),
        "correct_accepted": sum(p["should_accept"] and d["accept"] for p, d in pairs),
        "correct_rejected": sum(p["should_accept"] and not d["accept"] for p, d in pairs),
        "wrong_rejected": sum(not p["should_accept"] and not d["accept"] for p, d in pairs),
        "wrong_accepted": sum(not p["should_accept"] and d["accept"] for p, d in pairs),
        "errors": sum(bool(d.get("error")) for _, d in pairs),
    })
    by_kind: dict[str, list[int]] = {}
    for p, d in pairs:
        if not p["should_accept"]:
            by_kind.setdefault(p["kind"], [0, 0])
            by_kind[p["kind"]][0] += d["accept"]
            by_kind[p["kind"]][1] += 1
    out["wrong_accepted_by_kind"] = {k: f"{a}/{n}" for k, (a, n) in sorted(by_kind.items())}
    ms = sorted(d["ms"] for _, d in pairs)
    out["latency_ms"] = {"p50": round(ms[len(ms) // 2], 1), "p95": round(ms[max(0, int(len(ms) * 0.95) - 1)], 1)} if ms else {}
    return out


def pool(results: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Sum the count metrics of several runs (latency: median of per-run p50/p95)."""
    pooled: dict[str, dict[str, Any]] = {}
    for a in results[0]["metrics"]:
        ms = [r["metrics"][a] for r in results]
        agg = {k: sum(m[k] for m in ms) for k, v in ms[0].items() if isinstance(v, int)}
        kinds: dict[str, list[int]] = {}
        for m in ms:
            for k, frac in m["wrong_accepted_by_kind"].items():
                a_, n_ = map(int, frac.split("/"))
                kinds.setdefault(k, [0, 0])
                kinds[k][0] += a_
                kinds[k][1] += n_
        agg["wrong_accepted_by_kind"] = {k: f"{x}/{n}" for k, (x, n) in sorted(kinds.items())}
        agg["latency_ms"] = {"p50": round(statistics.median(m["latency_ms"]["p50"] for m in ms), 1),
                             "p95": round(statistics.median(m["latency_ms"]["p95"] for m in ms), 1)}
        pooled[a] = agg
    return pooled
