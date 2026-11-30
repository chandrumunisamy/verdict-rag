"""Rules vs model benchmark on the verification sandbox (offline, free, reproducible).

Two passes, both on identical evidence and proposals for every verifier:
  1. exhaustive  - every proposal in eval/sandbox_cases.jsonl verified once (seed 0),
                   so proposal-level counts don't depend on sampling;
  2. seeded runs - N runs over all cases with a budget of 3 proposals per question in
                   random order, scoring what each verifier would actually show the user.
"""

from __future__ import annotations

import json
import platform
from typing import Any

from ..config import Settings
from ..evaluation import paired_bootstrap
from . import runner


def _names(tag: str) -> tuple[str, str]:
    """(results file stem, runs directory) for a benchmark tag ("" = the main benchmark)."""
    suffix = f"_{tag}" if tag else ""
    return f"sandbox_benchmark{suffix}", f"sandbox_runs{suffix}"


def run_benchmark(settings: Settings, index, model, seeds: list[int], versions: dict[str, str],
                  tag: str = "") -> dict[str, Any]:
    cases = runner.load_cases(settings)
    exhaustive = runner.run(index, model, cases, seed=0, versions=versions, budget=99)
    seeded = [runner.run(index, model, cases, seed=s, versions=versions) for s in seeds]
    out_dir = settings.eval_dir / "results" / _names(tag)[1]
    for r in [exhaustive, *seeded]:
        runner.save(r, out_dir)
    return summarize(cases, exhaustive, seeded, seeds, versions)


def summarize(cases, exhaustive, seeded, seeds, versions) -> dict[str, Any]:
    """Pooled counts, plus a paired bootstrap over QUESTIONS (the seeds reuse the same
    questions, so runs are not independent samples; questions are the unit)."""
    per_q: dict[str, dict[str, float]] = {}
    for a in seeded[0]["metrics"]:
        scores: dict[str, list[int]] = {}
        for r in seeded:
            for c in r["cases"]:
                scores.setdefault(c["case_id"], []).append(int(c["outcome"][a]["success"]))
        per_q[a] = {qid: sum(v) / len(v) for qid, v in scores.items()}
    qids = sorted(per_q[next(iter(per_q))])

    def paired(a: str, b: str) -> dict[str, float]:
        return paired_bootstrap([per_q[a][q] for q in qids], [per_q[b][q] for q in qids])

    comparisons = {}
    if "model" in per_q:
        comparisons = {"rules vs model": paired("rules", "model"), "both vs rules": paired("both", "rules"),
                       "both vs model": paired("both", "model")}
    return {
        "versions": versions, "platform": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "n_cases": len(cases), "n_answerable": sum(c["answerable"] for c in cases),
        "n_unanswerable": sum(not c["answerable"] for c in cases), "seeds": seeds,
        "exhaustive": {"run_id": exhaustive["run_id"], "metrics": exhaustive["metrics"]},
        "seeded": {"run_ids": [r["run_id"] for r in seeded], "pooled": runner.pool(seeded),
                   "per_seed": {r["seed"]: {a: m["correct_answer_shown"] + m["correct_abstention"]
                                           for a, m in r["metrics"].items()} for r in seeded},
                   "success_rate_by_question": per_q, "comparisons": comparisons},
    }


def rebuild(settings: Settings, tag: str = "") -> dict[str, Any]:
    """Recompute the summary from saved run files (no re-running)."""
    stem, runs = _names(tag)
    saved = json.loads((settings.eval_dir / "results" / f"{stem}.json").read_text(encoding="utf-8"))
    runs_dir = settings.eval_dir / "results" / runs

    def load(run_id: str) -> dict[str, Any]:
        return json.loads((runs_dir / f"sandbox-run-{run_id}.json").read_text(encoding="utf-8"))

    exhaustive = load(saved["exhaustive"]["run_id"])
    seeded = [load(i) for i in saved["seeded"]["run_ids"]]
    return summarize(runner.load_cases(settings), exhaustive, seeded, saved["seeds"], saved["versions"])


def summarize_saved(settings: Settings, tag: str, platform_note: str) -> dict[str, Any]:
    """Summarize runs that were made elsewhere and saved here, e.g. the browser build measured in
    a browser (eval/results/sandbox_runs_browser/): one exhaustive run + seeded full runs."""
    runs_dir = settings.eval_dir / "results" / _names(tag)[1]
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(runs_dir.glob("sandbox-run-*.json"))]
    cases = runner.load_cases(settings)
    exhaustive = [r for r in runs if r["budget"] > runner.BUDGET and r["n_cases"] == len(cases)]
    seeded = sorted((r for r in runs if r["budget"] == runner.BUDGET and r["n_cases"] == len(cases)), key=lambda r: r["seed"])
    if len(exhaustive) != 1 or not seeded:
        raise SystemExit(f"{runs_dir}: need exactly 1 exhaustive run and at least 1 seeded full run")
    res = summarize(cases, exhaustive[0], seeded, [r["seed"] for r in seeded], exhaustive[0]["versions"])
    res["platform"] = platform_note
    return res


def markdown(res: dict[str, Any]) -> str:
    approaches = list(res["exhaustive"]["metrics"])
    names = {a: runner.APPROACHES[a] for a in approaches}
    ex = res["exhaustive"]["metrics"]
    po = res["seeded"]["pooled"]

    def row(label, key, src):
        return f"| {label} | " + " | ".join(str(src[a][key]) for a in approaches) + " |"

    head = "| | " + " | ".join(names[a] for a in approaches) + " |\n|---" + "|---" * len(approaches) + "|"
    n_runs = len(res["seeds"])
    q_ans, q_una = po[approaches[0]]["answerable"], po[approaches[0]]["unanswerable"]
    lines = [
        f"Cases: {res['n_cases']} questions ({res['n_answerable']} answerable, {res['n_unanswerable']} unanswerable). "
        f"Model: `{res['versions'].get('model', 'n/a')}`. Machine: {res['platform']}.\n",
        f"**1. What each verifier would show the user** ({n_runs} seeded runs x {res['n_cases']} questions; "
        f"budget 3 proposals per question in random order; the first accepted proposal is shown, none = abstain).\n",
        head,
        row(f"Correct answer shown (of {q_ans} answerable)", "correct_answer_shown", po),
        row(f"Correct abstention (of {q_una} unanswerable)", "correct_abstention", po),
        row(f"Wrong answer shown (of {q_ans + q_una})", "wrong_answer_shown", po),
        row(f"Wrongly abstained (of {q_ans} answerable)", "wrong_abstention", po),
        row("Provider / integration errors", "errors", po),
        "| Decision latency p50 / p95 (ms) | " + " | ".join(
            f"{po[a]['latency_ms']['p50']} / {po[a]['latency_ms']['p95']}" for a in approaches) + " |",
        "",
        f"**2. Every proposal verified once** (exhaustive run `{res['exhaustive']['run_id']}`, "
        f"{ex[approaches[0]]['proposals']} proposals).\n",
        head,
        row(f"Correct claims accepted (of {ex[approaches[0]]['correct_accepted'] + ex[approaches[0]]['correct_rejected']})",
            "correct_accepted", ex),
        row("Correct claims rejected", "correct_rejected", ex),
        row(f"Wrong claims rejected (of {ex[approaches[0]]['wrong_rejected'] + ex[approaches[0]]['wrong_accepted']})",
            "wrong_rejected", ex),
        row("Wrong claims accepted", "wrong_accepted", ex),
        row("Errors", "errors", ex),
        "",
        "Wrong claims accepted, by kind of change (exhaustive run):\n",
        "| Kind | " + " | ".join(names[a] for a in approaches) + " |",
        "|---" * (len(approaches) + 1) + "|",
    ]
    kinds = sorted({k for a in approaches for k in ex[a]["wrong_accepted_by_kind"]})
    lines += [f"| {k} | " + " | ".join(ex[a]["wrong_accepted_by_kind"].get(k, "-") for a in approaches) + " |" for k in kinds]
    comps = res["seeded"].get("comparisons") or {}
    if comps:
        lines += ["", "Paired bootstrap over the 43 questions (per-question success rate across the seeds; "
                  "2000 resamples). A CI that excludes 0 means the difference is unlikely to be luck *on these cases*:", ""]
        lines += [f"- {k}: {v['mean_diff']:+.3f} (95% CI {v['ci_low']:+.3f} to {v['ci_high']:+.3f})" for k, v in comps.items()]
    lines += ["", f"Seeded run ids: {', '.join(res['seeded']['run_ids'])} "
              f"(JSON in eval/results/{_names(res.get('tag', ''))[1]}/)."]
    return "\n".join(lines) + "\n"


def save(res: dict[str, Any], settings: Settings, tag: str = "") -> str:
    res["tag"] = tag
    md = markdown(res)
    out = settings.eval_dir / "results"
    stem = _names(tag)[0]
    (out / f"{stem}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    (out / f"{stem}.md").write_text(md, encoding="utf-8")
    return md
