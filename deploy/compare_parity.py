"""Browser vs Python parity for the browser build of the NLI model.

    python deploy/compare_parity.py BROWSER_RUN.json [PYTHON_RUN.json] [--repeat BROWSER_RUN2.json]

BROWSER_RUN: the exhaustive run made in a browser on the public page
    (window.verdictDemo.run({n: 43, seed: 0, budget: 99}), then "Download this run").
PYTHON_RUN:  the exhaustive run of `python -m verdict sandbox --nli browser-q8`
    (default: the one named in eval/results/sandbox_benchmark_q8.json).
Same seed, same evidence, same model file; differences can only come from the runtime
(tokenizer implementation, ONNX Runtime Web vs ONNX Runtime). Writes
eval/results/browser_parity.{json,md}.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "eval" / "results"


def compare(browser: dict, python: dict) -> dict:
    assert browser["seed"] == python["seed"] and browser["budget"] == python["budget"], "not the same workload"
    out = {"browser_run": browser["run_id"], "python_run": python["run_id"], "browser_versions": browser["versions"],
           "python_versions": python["versions"], "proposals": 0, "same_proposals": True, "same_evidence": True,
           "decisions": {}, "max_abs_score_diff": 0.0, "same_best_sentence": 0, "disagreements": []}
    for b, p in zip(browser["cases"], python["cases"], strict=True):
        out["same_proposals"] &= b["proposals"] == p["proposals"]
        out["same_evidence"] &= [e["chunk_id"] for e in b["evidence"]] == [e["chunk_id"] for e in p["evidence"]]
        for a in ("rules", "model", "both"):
            agree = sum(x["accept"] == y["accept"] for x, y in zip(b["decisions"][a], p["decisions"][a], strict=True))
            d = out["decisions"].setdefault(a, [0, 0])
            d[0] += agree
            d[1] += len(b["decisions"][a])
        for x, y, prop in zip(b["decisions"]["model"], p["decisions"]["model"], b["proposals"], strict=True):
            out["proposals"] += 1
            out["same_best_sentence"] += x.get("sentence") == y.get("sentence")
            if x.get("scores") and y.get("scores") and x.get("sentence") == y.get("sentence"):
                diff = max(abs(x["scores"][k] - y["scores"][k]) for k in x["scores"])
                out["max_abs_score_diff"] = max(out["max_abs_score_diff"], round(diff, 5))
            if x["accept"] != y["accept"]:
                out["disagreements"].append({"case": b["case_id"], "pid": prop["pid"], "claim": prop["text"],
                                             "browser": x["reason"], "python": y["reason"]})
    out["decisions"] = {a: f"{n}/{t}" for a, (n, t) in out["decisions"].items()}
    return out


def markdown(r: dict) -> str:
    lines = [f"Browser run `{r['browser_run']}` vs Python run `{r['python_run']}` (seed 0, every proposal once).", "",
             f"- Model: browser `{r['browser_versions'].get('model')}`; Python `{r['python_versions'].get('model')}`",
             f"- Same proposals: {r['same_proposals']}; same evidence: {r['same_evidence']}",
             "- Decisions that agree: " + ", ".join(f"{a} {v}" for a, v in r["decisions"].items()),
             f"- Same best-matching sentence for the model: {r['same_best_sentence']}/{r['proposals']}",
             f"- Largest probability difference where both picked the same best sentence: {r['max_abs_score_diff']}"]
    lines += [f"- Disagreement: {d['case']} {d['pid']} \"{d['claim']}\": browser {d['browser']}; python {d['python']}"
              for d in r["disagreements"]]
    return "\n".join(lines) + "\n"


def repeat(a: dict, b: dict) -> str:
    """Two browser runs of the same workload: are the browser's results deterministic?"""
    same = total = 0
    diff = 0.0
    for x, y in zip(a["cases"], b["cases"], strict=True):
        for ap in ("rules", "model", "both"):
            for d1, d2 in zip(x["decisions"][ap], y["decisions"][ap], strict=True):
                total += 1
                same += d1["accept"] == d2["accept"]
                if d1.get("scores") and d2.get("scores"):
                    diff = max(diff, max(abs(d1["scores"][k] - d2["scores"][k]) for k in d1["scores"]))
    ua = b["versions"].get("user_agent", "another browser")
    return (f"- Repeat in a second browser (`{b['run_id']}`, {ua.split(') ')[-1] if ua else ua}): "
            f"{same}/{total} decisions identical, largest probability difference {diff}")


DIAGNOSIS = """
Diagnosis (integration first, `deploy/parity_diagnosis.py`): token ids are identical for 96/96 checked
pairs, so both runtimes get the same inputs. The 8-bit arithmetic differs between ONNX Runtime Web and
native ONNX Runtime, and this model quantizes activations per batch (in Python, one pair scored alone vs
in its batch moves a probability by up to 0.50). Against the fp32 model, the browser drifts 0.017 on
average (max 0.19) and Python 0.019 (max 0.47): neither is closer. So the public demo's benchmark is
measured in a browser (`sandbox_benchmark_browser.md`), not borrowed from Python.
"""


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("browser_run")
    ap.add_argument("python_run", nargs="?")
    ap.add_argument("--repeat", help="a second browser run of the same workload (determinism check)")
    args = ap.parse_args()
    browser = json.loads(Path(args.browser_run).read_text(encoding="utf-8"))
    if args.python_run:
        python = json.loads(Path(args.python_run).read_text(encoding="utf-8"))
    else:
        run_id = json.loads((RESULTS / "sandbox_benchmark_q8.json").read_text(encoding="utf-8"))["exhaustive"]["run_id"]
        python = json.loads((RESULTS / "sandbox_runs_q8" / f"sandbox-run-{run_id}.json").read_text(encoding="utf-8"))
    res = compare(browser, python)
    md = markdown(res)
    if args.repeat:
        md += repeat(browser, json.loads(Path(args.repeat).read_text(encoding="utf-8"))) + "\n"
    md += DIAGNOSIS
    (RESULTS / "browser_parity.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (RESULTS / "browser_parity.md").write_text(md, encoding="utf-8")
    print(md)
