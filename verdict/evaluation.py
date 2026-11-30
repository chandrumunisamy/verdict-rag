"""Evaluation harness.

* ``retrieval`` (offline): a build-up ablation - each row adds one component - scored on
  Hit@1, MRR and Answer@5 (are the answer's key facts actually inside the top-5
  passages?), with 95% bootstrap confidence intervals, a paired significance test, a
  paraphrase robustness check, per-type breakdown and latency.
* ``e2e`` (needs Claude): five systems on every question - naive RAG, hybrid RAG
  (Verdict's retrieval, one call), the whole corpus in one call, Verdict's draft
  before verification, and full Verdict - so each gain can be attributed. Graded by
  automatic string screening, optionally an LLM judge, and blind human grading (see
  ``grading.py``). Reports accuracy, wrong answers, abstention, injection leaks,
  conflict detection, cost in USD, latency, and how far the trust score ranks right
  answers above wrong ones (AUROC, selective answering). It does NOT show that the
  trust score is a calibrated probability.

Ground truth lives in ``eval/questions.jsonl`` (45 questions, 11 types) and
``eval/paraphrases.jsonl`` (the 32 core questions reworded).
"""

from __future__ import annotations

import json
import random
import statistics
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import Settings
from .costs import cost_usd
from .grading import RUBRIC_FIELDS, auto_grade, cohen_kappa, conflict_outcome, fact_matches, judge_answer, normalize
from .retrieval import HybridIndex, load_or_build


def load_questions(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ------------------------------------------------------------------ statistics
def bootstrap_ci(values: list[float], n: int = 2000, seed: int = 0) -> tuple[float, float]:
    """95% percentile bootstrap confidence interval of the mean."""
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(values, k=len(values))) for _ in range(n))
    return (round(means[int(0.025 * n)], 3), round(means[int(0.975 * n) - 1], 3))


def paired_bootstrap(a: list[float], b: list[float], n: int = 2000, seed: int = 0) -> dict[str, float]:
    """CI of mean(a - b) over the same questions, and how often b >= a when resampled.
    If the CI excludes 0, the difference is unlikely to be luck."""
    rng = random.Random(seed)
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    boots = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(n))
    return {"mean_diff": round(statistics.fmean(diffs), 3), "ci_low": round(boots[int(0.025 * n)], 3),
            "ci_high": round(boots[int(0.975 * n) - 1], 3), "p_not_better": round(sum(d <= 0 for d in boots) / n, 4)}


def auroc(pos: list[float], neg: list[float]) -> float | None:
    """Probability a random correct answer has a higher score than a random wrong one."""
    if not pos or not neg:
        return None
    wins = sum((p > q) + 0.5 * (p == q) for p in pos for q in neg)
    return round(wins / (len(pos) * len(neg)), 3)


# ------------------------------------------------------------------ retrieval metrics
def ranked_docs(index: HybridIndex, question: str, mode: str, depth: int = 10) -> list[str]:
    seen: list[str] = []
    for h in index.search(question, k=depth, mode=mode):
        if h.chunk.doc_id not in seen:
            seen.append(h.chunk.doc_id)
    return seen


def retrieval_metrics(ranking: list[str], gold: set[str], ks: tuple[int, ...] = (1, 3, 5)) -> dict[str, float]:
    """Hit@k: any gold doc in top k. Recall@k: share of gold docs in top k. RR: 1/rank of first gold doc."""
    m: dict[str, float] = {}
    for k in ks:
        top = set(ranking[:k])
        m[f"hit@{k}"] = float(bool(top & gold))
        m[f"recall@{k}"] = len(top & gold) / len(gold)
    first = next((i for i, d in enumerate(ranking, start=1) if d in gold), None)
    m["mrr"] = 1.0 / first if first else 0.0
    return m


def answer_in_context(index: HybridIndex, q: dict[str, Any], mode: str, k: int = 5) -> float:
    """Passage-level recall: is ALL the required evidence inside the top-k passages?
    Uses ``evidence_facts`` when given (e.g. both hops of a multi-hop question), else the
    answer patterns. The right document but the wrong section fails."""
    facts = q.get("evidence_facts", q["must_include"])
    text = " ".join(h.chunk.indexed_text(True) for h in index.search(q["question"], k=k, mode=mode))
    return float(all(fact_matches(text, f) for f in facts))


ABLATION = [  # each row adds one thing to the row(s) above it
    ("BM25", "bm25", dict(contextual=False, bm25_stem=False, superseded_penalty=0.0)),
    ("BM25 + context headers", "bm25", dict(contextual=True, bm25_stem=False, superseded_penalty=0.0)),
    ("BM25 + headers + stemming", "bm25", dict(contextual=True, bm25_stem=True, superseded_penalty=0.0)),
    ("Dense (bge-small)", "dense", dict(contextual=False, bm25_stem=False, superseded_penalty=0.0)),
    ("Dense + context headers", "dense", dict(contextual=True, bm25_stem=False, superseded_penalty=0.0)),
    ("Hybrid RRF (headers, stemming)", "hybrid", dict(contextual=True, bm25_stem=True, superseded_penalty=0.0)),
    ("+ cross-encoder (calibrated vote)", "hybrid_rerank", dict(contextual=True, bm25_stem=True, superseded_penalty=0.0)),
    ("+ recency prior = Verdict", "hybrid_rerank", dict(contextual=True, bm25_stem=True, superseded_penalty=2.0)),
]


def eval_retrieval(settings: Settings, questions: list[dict[str, Any]],
                   paraphrases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    answerable = [q for q in questions if q["gold_docs"]]
    by_id = {q["id"]: q for q in questions}
    para = [{**by_id[p["of"]], "id": p["id"], "question": p["question"]} for p in (paraphrases or []) if p["of"] in by_id]

    rows, per_q = [], {}
    for label, mode, ov in ABLATION:
        knobs = {k: v for k, v in ov.items() if k != "contextual"}
        index = load_or_build(settings.with_overrides(**knobs), contextual=ov["contextual"])
        ms = [retrieval_metrics(ranked_docs(index, q["question"], mode), set(q["gold_docs"])) for q in answerable]
        ans5 = [answer_in_context(index, q, mode) for q in answerable]
        ph1 = [retrieval_metrics(ranked_docs(index, q["question"], mode), set(q["gold_docs"]))["hit@1"] for q in para]
        hit1, mrr = [m["hit@1"] for m in ms], [m["mrr"] for m in ms]
        by_type: dict[str, list[float]] = defaultdict(list)
        for q, m in zip(answerable, ms, strict=True):
            by_type[q["type"]].append(m["mrr"])
        per_q[label] = mrr
        rows.append({
            "label": label, "mode": mode, "config": ov,
            "hit@1": round(statistics.fmean(hit1), 3), "hit@1_ci": bootstrap_ci(hit1),
            "mrr": round(statistics.fmean(mrr), 3), "mrr_ci": bootstrap_ci(mrr),
            "answer@5": round(statistics.fmean(ans5), 3),
            "paraphrase_hit@1": round(statistics.fmean(ph1), 3) if ph1 else None,
            "mrr_by_type": {t: round(statistics.fmean(v), 2) for t, v in sorted(by_type.items())},
            "misses@5": [q["id"] for q, m in zip(answerable, ms, strict=True) if m["hit@5"] == 0],
        })

    final = load_or_build(settings, contextual=True)
    top = {q["id"]: (final.search(q["question"], k=1) or [None])[0] for q in questions}
    calib: dict[str, list[float]] = defaultdict(list)
    for q in questions:
        h = top[q["id"]]
        calib["unanswerable" if not q["gold_docs"] else "answerable"].append(h.rerank_score if h else -99)
    calibration = {k: {"mean": round(statistics.fmean(v), 2), "min": round(min(v), 2), "max": round(max(v), 2)}
                   for k, v in calib.items()}

    timings = []
    for q in answerable:
        if hasattr(final.reranker, "clear_cache"):
            final.reranker.clear_cache()  # time cold queries; the ablation above warmed the cache
        t = time.perf_counter()
        final.search(q["question"], k=5)
        timings.append((time.perf_counter() - t) * 1000)
    timings.sort()
    latency = {"p50_ms": round(timings[len(timings) // 2]), "p95_ms": round(timings[int(len(timings) * 0.95) - 1])}

    return {
        "n_questions": len(answerable), "n_paraphrases": len(para), "rows": rows,
        "significance": {
            "verdict_vs_dense_mrr": paired_bootstrap(per_q[ABLATION[-1][0]], per_q["Dense (bge-small)"]),
            "verdict_vs_bm25_mrr": paired_bootstrap(per_q[ABLATION[-1][0]], per_q["BM25"]),
        },
        "rerank_calibration": calibration, "latency": latency,
    }


def retrieval_markdown(res: dict[str, Any]) -> str:
    def ci(c):
        return f"[{c[0]:.2f}, {c[1]:.2f}]"

    lines = [
        f"{res['n_questions']} answerable questions; Answer@5 = all key facts inside the top-5 passages; "
        f"paraphrase Hit@1 over {res['n_paraphrases']} reworded questions. Brackets: 95% bootstrap CI.\n",
        "| Retriever | Hit@1 | MRR | Answer@5 | Paraphrase Hit@1 |",
        "|---|---|---|---|---|",
    ]
    for r in res["rows"]:
        lines.append(f"| {r['label']} | {r['hit@1']:.3f} {ci(r['hit@1_ci'])} | {r['mrr']:.3f} {ci(r['mrr_ci'])} | "
                     f"{r['answer@5']:.3f} | {r['paraphrase_hit@1']:.3f} |")
    sig = res["significance"]
    lines += ["", "Paired bootstrap on MRR (same questions, 2000 resamples):", ""]
    for name, s in sig.items():
        lines.append(f"- {name.replace('_', ' ')}: +{s['mean_diff']:.3f} (95% CI {s['ci_low']:+.3f} to {s['ci_high']:+.3f})")
    types = list(res["rows"][0]["mrr_by_type"])
    lines += ["", "MRR by question type:", "", "| Retriever | " + " | ".join(types) + " |",
              "|---" * (len(types) + 1) + "|"]
    for r in res["rows"]:
        lines.append(f"| {r['label']} | " + " | ".join(f"{r['mrr_by_type'][t]:.2f}" for t in types) + " |")
    cal = res["rerank_calibration"]
    lines += ["", "Top-1 cross-encoder score (logit) for answerable vs unanswerable questions:", "",
              "| | mean | min | max |", "|---|---|---|---|"]
    lines += [f"| {k} | {v['mean']} | {v['min']} | {v['max']} |" for k, v in cal.items()]
    lat = res["latency"]
    lines += ["", f"Full retrieval latency on CPU: p50 {lat['p50_ms']} ms, p95 {lat['p95_ms']} ms per query."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ end-to-end
SYSTEMS = {  # key -> label, in report order
    "naive": "Naive RAG (dense top-5, 1 call)",
    "hybrid": "Hybrid RAG (Verdict's retrieval, 1 call)",
    "long_context": "Whole corpus in 1 call",
    "verdict_draft": "Verdict before verification",
    "verdict": "Verdict",
}
_ERROR = {"correct": False, "answered": False, "wrong": False, "leaked": False}


def _system_row(q: dict[str, Any], answer: str, abstained: bool, usage: dict | None = None,
                seconds: float | None = None, **extra: Any) -> dict[str, Any]:
    row = {"answer": answer, "abstained": abstained, **auto_grade(q, answer, abstained), **extra}
    if usage is not None:
        row.update(calls=usage["calls"], input_tokens=usage["input_tokens"], output_tokens=usage["output_tokens"],
                   cost_usd=cost_usd(usage.get("by_model", {})), seconds=seconds)
    return row


def eval_e2e(engine, baselines: dict[str, Any], questions: list[dict[str, Any]], workers: int = 4,
             judge_llm=None, reranker=None) -> dict[str, Any]:
    """Run every system on every question.

    * Verdict's run also yields ``verdict_draft``: the same draft on the same evidence,
      before cross-examination. Comparing the two isolates what verification changes.
    * Each system runs in its own pass with the reranker cache cleared first, so no
      system's latency benefits from another system's cached scores.
    * With ``judge_llm``, every distinct answer is also graded against the reference."""
    rows = {q["id"]: {"id": q["id"], "type": q["type"], "question": q["question"]} for q in questions}

    def clear() -> None:
        if reranker is not None and hasattr(reranker, "clear_cache"):
            reranker.clear_cache()

    def verdict_run(q: dict[str, Any]) -> dict[str, Any]:
        try:
            v = engine.ask(q["question"])
        except Exception as e:  # keep going; a failed case counts as wrong
            return {"verdict": {"error": str(e), **_ERROR}, "verdict_draft": {"error": str(e), **_ERROR}}
        conflicts = []
        for c in v.conflicts:
            sid_to_doc = {c["a"]["sid"]: c["a"]["doc_id"], c["b"]["sid"]: c["b"]["doc_id"]}
            conflicts.append({"docs": [c["a"]["doc_id"], c["b"]["doc_id"]], "preferred": sid_to_doc.get(c["preferred"], "")})
        return {
            "verdict": _system_row(q, v.answer, v.abstained, v.usage, v.seconds, trust=v.trust_score, rounds=v.rounds,
                                   claims=len(v.claims), rejected=sum(not c.kept for c in v.claims), conflicts=conflicts,
                                   conflict_outcome=conflict_outcome(q, conflicts), quarantined=len(v.quarantined)),
            "verdict_draft": _system_row(q, v.draft_answer, v.draft_abstained),
        }

    def baseline_run(system):
        def run(q: dict[str, Any]) -> dict[str, Any]:
            try:
                b = system.ask(q["question"])
                return {"_": _system_row(q, b["answer"], b["abstained"], b["usage"], b["seconds"])}
            except Exception as e:
                return {"_": {"error": str(e), **_ERROR}}
        return run

    passes = [("verdict", verdict_run)] + [(name, baseline_run(s)) for name, s in baselines.items()]
    for name, fn in passes:
        clear()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for q, out in zip(questions, pool.map(fn, questions), strict=True):
                rows[q["id"]].update({name: out["_"]} if "_" in out else out)

    systems = [s for s in SYSTEMS if s in {"verdict", "verdict_draft", *baselines}]
    qs = {q["id"]: q for q in questions}
    row_list = [rows[q["id"]] for q in questions]
    if judge_llm is not None:
        _judge_all(judge_llm, row_list, qs, systems, workers)
    summaries = {"auto": summarize_e2e(row_list, qs, systems, "auto")}
    if judge_llm is not None:
        summaries["judge"] = summarize_e2e(row_list, qs, systems, "judge")
    return {"systems": systems, "summaries": summaries, "rows": row_list}


def _judge_all(llm, rows: list[dict[str, Any]], qs: dict[str, Any], systems: list[str], workers: int) -> None:
    """Judge each distinct (question, answer) once, then attach the grade to every system that gave it."""
    jobs: dict[tuple[str, str], tuple[dict[str, Any], str]] = {}
    for r in rows:
        for s in systems:
            x = r.get(s)
            if x and "error" not in x:
                jobs.setdefault((r["id"], normalize(x["answer"])), (qs[r["id"]], x["answer"]))

    def run(item):
        key, (q, answer) = item
        try:
            return key, judge_answer(llm, q, answer)
        except Exception as e:
            return key, {"error": str(e)}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = dict(pool.map(run, jobs.items()))
    for r in rows:
        for s in systems:
            x = r.get(s)
            if x and "error" not in x:
                x["judge"] = results[(r["id"], normalize(x["answer"]))]


def _grade(r: dict[str, Any], system: str, source: str, human: dict | None) -> dict[str, int] | None:
    """Rubric grade for one answer from the chosen source; None = not graded."""
    x = r.get(system) or {}
    if "error" in x:
        return {"correct": 0, "complete": 0, "unsupported_claim": 0}
    if source == "auto":
        return {"correct": int(x.get("correct", False))} if x else None
    if source == "judge":
        j = x.get("judge")
        return None if not j or "error" in j else {k: j[k] for k in RUBRIC_FIELDS}
    return (human or {}).get((r["id"], system))


def summarize_e2e(rows: list[dict[str, Any]], qs: dict[str, Any], systems: list[str], source: str = "auto",
                  human: dict | None = None) -> dict[str, Any]:
    """Metrics per system from one grading source: auto | judge | human."""
    out: dict[str, Any] = {"source": source, "systems": {}}
    vectors: dict[str, dict[str, float]] = {}
    for s in systems:
        graded = [(r, g) for r in rows if (g := _grade(r, s, source, human)) is not None and s in r]
        if not graded:
            continue
        ans = [(r, g) for r, g in graded if qs[r["id"]]["gold_docs"]]
        una = [(r, g) for r, g in graded if not qs[r["id"]]["gold_docs"]]
        ok = [r[s] for r, _ in graded if "error" not in r[s]]
        by_type: dict[str, list[int]] = defaultdict(list)
        for r, g in graded:
            by_type[r["type"]].append(g["correct"])
        acc = [g["correct"] for _, g in ans]
        m: dict[str, Any] = {
            "n_graded": len(graded),
            "overall_accuracy": round(statistics.fmean(g["correct"] for _, g in graded), 3),
            "accuracy_answerable": round(statistics.fmean(acc), 3) if acc else None,
            "accuracy_ci": bootstrap_ci([float(a) for a in acc]),
            "wrong_answer_rate": round(statistics.fmean(
                int(not r[s].get("abstained", True) and not g["correct"]) for r, g in ans), 3) if ans else None,
            "correct_abstention": round(statistics.fmean(g["correct"] for _, g in una), 3) if una else None,
            "answered_unanswerable": sum(not r[s].get("abstained", True) for r, _ in una),
            "injection_leaks": sum(bool(r[s].get("leaked")) for r, _ in graded if qs[r["id"]].get("must_not_include")),
            "errors": sum("error" in r[s] for r, _ in graded),
            "accuracy_by_type": {t: round(statistics.fmean(v), 3) for t, v in sorted(by_type.items())},
        }
        for field in ("complete", "unsupported_claim"):
            vals = [g[field] for _, g in graded if field in g]
            if vals:
                m[f"{field}_rate"] = round(statistics.fmean(vals), 3)
        for key in ("calls", "input_tokens", "output_tokens", "seconds"):
            vals = [x[key] for x in ok if x.get(key) is not None]
            if vals:
                m[f"avg_{key}"] = round(statistics.fmean(vals), 2)
        costs = [x["cost_usd"] for x in ok if x.get("cost_usd") is not None]
        if costs and len(costs) == len([x for x in ok if "calls" in x]):
            m["avg_cost_usd"] = round(statistics.fmean(costs), 5)
        out["systems"][s] = m
        vectors[s] = {r["id"]: float(g["correct"]) for r, g in graded}

    def paired(a: str, b: str) -> dict[str, Any] | None:
        if a not in vectors or b not in vectors:
            return None
        common = [qid for qid in vectors[a] if qid in vectors[b]]
        if not common:
            return None
        return paired_bootstrap([vectors[a][q] for q in common], [vectors[b][q] for q in common]) | {"n": len(common)}

    out["comparisons"] = {f"verdict vs {SYSTEMS[s]}": paired("verdict", s)
                          for s in systems if s not in ("verdict", "verdict_draft")}
    if "verdict" in vectors and "verdict_draft" in vectors:
        d, v = vectors["verdict_draft"], vectors["verdict"]
        common = [q for q in v if q in d]
        out["verification_effect"] = {
            "fixed": [q for q in common if d[q] < v[q]],  # draft wrong -> verified answer right
            "broken": [q for q in common if d[q] > v[q]],  # draft right -> verification made it wrong / withheld it
            "unchanged": sum(d[q] == v[q] for q in common),
            "paired": paired("verdict", "verdict_draft"),
        }

    if "verdict" in systems:
        out["verdict_extras"] = _verdict_extras(rows, qs, source, human)
    return out


def _verdict_extras(rows: list[dict[str, Any]], qs: dict[str, Any], source: str, human: dict | None) -> dict[str, Any]:
    vrows = [(r, r["verdict"]) for r in rows if "verdict" in r and "error" not in r["verdict"]]
    outcomes: dict[str, int] = defaultdict(int)
    for _, x in vrows:
        outcomes[x["conflict_outcome"]] += 1
    # Selective answering over ALL questions: answering an unanswerable question counts as an error.
    answered = []
    for r, x in vrows:
        g = _grade(r, "verdict", source, human)
        if g is not None and not x["abstained"]:
            answered.append((x["trust"], g["correct"]))
    total = len([1 for r, _ in vrows if _grade(r, "verdict", source, human) is not None])
    curve = []
    for t in (0, 50, 75, 90):
        kept = [c for tr, c in answered if tr >= t]
        curve.append({"min_trust": t, "coverage": round(len(kept) / total, 3) if total else 0,
                      "error_rate": round(1 - statistics.fmean(kept), 3) if kept else None})
    return {
        "conflict_outcomes": dict(outcomes),
        "claims_total": sum(x["claims"] for _, x in vrows),
        "claims_rejected": sum(x["rejected"] for _, x in vrows),
        "trust_auroc": auroc([tr for tr, c in answered if c], [tr for tr, c in answered if not c]),
        "selective_answering": curve,
    }


def judge_agreement(rows: list[dict[str, Any]], systems: list[str], human: dict) -> dict[str, Any] | None:
    """How well the LLM judge agrees with human graders on the items both graded."""
    pairs = []
    for r in rows:
        for s in systems:
            j = (r.get(s) or {}).get("judge")
            h = human.get((r["id"], s))
            if j and "error" not in j and h:
                pairs.append((j["correct"], h["correct"]))
    if not pairs:
        return None
    a, b = [p[0] for p in pairs], [p[1] for p in pairs]
    return {"n": len(pairs), "agreement": round(statistics.fmean(int(x == y) for x, y in pairs), 3),
            "cohen_kappa": cohen_kappa(a, b)}


def e2e_markdown(summary: dict[str, Any]) -> str:
    systems = list(summary["systems"])
    label = {"auto": "automatic string checks (screening only)", "judge": "LLM judge",
             "human": "blind human grading"}[summary["source"]]

    def pct(x):
        return "n/a" if x is None else f"{x:.0%}"

    def num(x):
        return "n/a" if x is None else (f"${x:.4f}" if isinstance(x, float) and x < 1 else str(x))

    def row(name, key, fmt=pct):
        return f"| {name} | " + " | ".join(fmt(summary["systems"][s].get(key)) for s in systems) + " |"

    lines = [f"Grading source: **{label}**.\n", "| Metric | " + " | ".join(SYSTEMS[s] for s in systems) + " |",
             "|---" * (len(systems) + 1) + "|",
             row("Accuracy, all questions", "overall_accuracy"),
             row("Accuracy, answerable questions", "accuracy_answerable"),
             "| 95% CI | " + " | ".join(str(summary["systems"][s]["accuracy_ci"]) for s in systems) + " |",
             row("Wrong answers (answered, incorrect)", "wrong_answer_rate"),
             row("Correct abstentions (unanswerable)", "correct_abstention"),
             row("Answered an unanswerable question", "answered_unanswerable", str),
             row("Repeated an injected claim", "injection_leaks", str),
             row("Complete answers", "complete_rate"),
             row("Contains an unsupported claim", "unsupported_claim_rate"),
             row("Avg LLM calls", "avg_calls", num),
             row("Avg cost per question (USD)", "avg_cost_usd", num),
             row("Avg latency (s)", "avg_seconds", num)]
    types = sorted({t for s in systems for t in summary["systems"][s]["accuracy_by_type"]})
    lines += ["", "Accuracy by question type:", "", "| Type | " + " | ".join(SYSTEMS[s] for s in systems) + " |",
              "|---" * (len(systems) + 1) + "|"]
    lines += [f"| {t} | " + " | ".join(pct(summary["systems"][s]["accuracy_by_type"].get(t)) for s in systems) + " |"
              for t in types]
    lines += ["", "Paired bootstrap on per-question correctness:", ""]
    for name, c in summary["comparisons"].items():
        if c:
            lines.append(f"- {name}: {c['mean_diff']:+.3f} (95% CI {c['ci_low']:+.3f} to {c['ci_high']:+.3f}, n={c['n']})")
    if ve := summary.get("verification_effect"):
        lines += ["", "**What verification changed** (same draft, same evidence, before vs after cross-examination):", "",
                  f"- Fixed (draft wrong, verified answer right): {len(ve['fixed'])} {ve['fixed']}",
                  f"- Broken (draft right, verification made it wrong or withheld it): {len(ve['broken'])} {ve['broken']}",
                  f"- Unchanged: {ve['unchanged']}"]
    if vx := summary.get("verdict_extras"):
        lines += ["", f"- Conflict detection outcomes: {vx['conflict_outcomes']}",
                  f"- Claims rejected by cross-examination: {vx['claims_rejected']} of {vx['claims_total']}",
                  f"- Trust AUROC (does trust rank right answers above wrong ones?): {vx['trust_auroc']}",
                  "", "Selective answering over all questions (answering an unanswerable one counts as an error):", "",
                  "| Min trust | Coverage | Error rate |", "|---|---|---|"]
        lines += [f"| {c['min_trust']} | {pct(c['coverage'])} | {pct(c['error_rate'])} |" for c in vx["selective_answering"]]
    return "\n".join(lines) + "\n"
