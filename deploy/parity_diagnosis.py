"""Why do the browser and Python disagree on a few borderline model decisions?

Integration first, model second: same model file, same inputs, so either the inputs differ
(tokenization) or the arithmetic does (ONNX Runtime Web vs native ONNX Runtime).

1. python deploy/parity_diagnosis.py dump BROWSER_RUN.json _site/data/diag.json
   Python token ids and 8-bit probabilities for the batches of the disputed proposals
   (plus two agreeing ones), exactly as the sandbox sends them (one batch per proposal).
2. Serve _site locally, open it, and run this in the page's console; save the output:
       const T = await import("https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1");
       const o = {revision: "2a4f614a701367a02d51389039afc998faeda637"};
       const tok = await T.AutoTokenizer.from_pretrained("Xenova/nli-deberta-v3-xsmall", o);
       const m = await T.AutoModelForSequenceClassification.from_pretrained("Xenova/nli-deberta-v3-xsmall", {...o, dtype: "q8"});
       const d = await (await fetch("data/diag.json")).json(), out = [];
       for (const b of d.batches) {
         const enc = tok(b.pairs.map(p => p[0]), {text_pair: b.pairs.map(p => p[1]), padding: true, truncation: true});
         out.push({ids: enc.input_ids.tolist().map(r => r.map(Number)), logits: Array.from((await m(enc)).logits.data)});
       }
       copy(JSON.stringify(out));
3. python deploy/parity_diagnosis.py compare _site/data/diag.json BROWSER_OUT.json

Measured 2026-11-29 (96 pairs, 6 batches): token ids identical for 96/96 pairs; probabilities
differ by up to 0.34 between the runtimes. Against the fp32 model, the browser's 8-bit output
is off by 0.017 on average (max 0.19) and Python's by 0.019 (max 0.47); and in Python alone,
scoring a pair by itself instead of in its batch moves a probability by up to 0.50, because
the 8-bit model quantizes activations per batch. Conclusion: not an integration bug; the
8-bit kernels differ on borderline sentences, so the demo's numbers are measured in the browser.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

LABELS = ["contradiction", "entailment", "neutral"]  # id2label order of both model repos


def dump(run_path: str, out_path: str) -> None:
    from verdict.config import SETTINGS
    from verdict.sandbox import core
    from verdict.sandbox.nli import NLIModel

    nli = NLIModel(SETTINGS.model_cache_dir, variant="browser-q8")
    run = json.loads(Path(run_path).read_text(encoding="utf-8"))
    parity = json.loads(Path("eval/results/browser_parity.json").read_text(encoding="utf-8"))
    want = {(d["case"], d["pid"]) for d in parity["disagreements"]} | {("q28", "P1"), ("q01", "P1")}
    batches = []
    for c in run["cases"]:
        for p in c["proposals"]:
            if (c["case_id"], p["pid"]) in want:
                pairs = [(prem, p["text"]) for _, prem in core.premises(c["evidence"])]
                batches.append({"case": c["case_id"], "pid": p["pid"], "pairs": pairs,
                                "ids": [e.ids for e in nli.tokenizer.encode_batch(pairs)], "probs": nli.predict(pairs)})
    Path(out_path).write_text(json.dumps({"batches": batches}), encoding="utf-8")
    print(len(batches), "batches,", sum(len(b["pairs"]) for b in batches), "pairs")


def compare(diag_path: str, browser_path: str) -> None:
    from verdict.config import SETTINGS
    from verdict.sandbox.nli import NLIModel

    d = json.loads(Path(diag_path).read_text(encoding="utf-8"))
    browser = json.loads(Path(browser_path).read_text(encoding="utf-8"))
    fp32 = NLIModel(SETTINGS.model_cache_dir, variant="fp32")
    q8 = NLIModel(SETTINGS.model_cache_dir, variant="browser-q8")

    def softmax(x):
        x = np.asarray(x, dtype=np.float64).reshape(-1, 3)
        e = np.exp(x - x.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)

    same_ids = sum(row == py for b, o in zip(d["batches"], browser, strict=True)
                   for row, py in zip(o["ids"], b["ids"], strict=True))
    B = np.vstack([softmax(o["logits"]) for o in browser])
    F = np.vstack([[[p[k] for k in LABELS] for p in fp32.predict(b["pairs"])] for b in d["batches"]])
    Q = np.vstack([[[p[k] for k in LABELS] for p in q8.predict(b["pairs"])] for b in d["batches"]])
    single = np.array([[q8.predict([p])[0][k] for k in LABELS] for b in d["batches"] for p in b["pairs"]])
    print(f"pairs: {len(B)}; identical token ids: {same_ids}/{len(B)}")
    print(f"browser vs Python (8-bit): max |p| diff {np.abs(B - Q).max():.3f}")
    print(f"vs fp32, mean / max |p| diff: browser {np.abs(B - F).mean():.4f} / {np.abs(B - F).max():.3f}; "
          f"Python {np.abs(Q - F).mean():.4f} / {np.abs(Q - F).max():.3f}")
    print(f"Python 8-bit, one pair alone vs in its batch: max |p| diff {np.abs(single - Q).max():.3f}")


if __name__ == "__main__":
    {"dump": dump, "compare": compare}[sys.argv[1]](*sys.argv[2:])
