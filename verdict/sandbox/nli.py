"""The "real model" verifier: a natural-language-inference (NLI) cross-encoder.

Given a premise (an evidence passage) and a hypothesis (a proposed claim), an NLI
model outputs probabilities for entailment / neutral / contradiction. The verifier
accepts a claim if some evidence passage entails it.

Model: cross-encoder/nli-deberta-v3-xsmall (Apache-2.0), pinned to a revision, run
through ONNX Runtime on CPU, so every click is free.

Two builds of the same model are benchmarked:
  * ``fp32``       - the server build (284 MB), the one in the main benchmark;
  * ``browser-q8`` - the 8-bit quantized ONNX file that the public GitHub Pages demo
                     downloads into the visitor's browser (87 MB, Xenova's conversion of
                     the same model, pinned). Quantization changes the scores a little, so
                     this build gets its own benchmark rows instead of borrowing fp32's.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

REPO = "cross-encoder/nli-deberta-v3-xsmall"
REVISION = "a150876415327c80daeff35ca6f68f5ed8cf5c24"  # pinned for reproducible benchmarks
# (repo, revision, ONNX file, short tag)
VARIANTS = {
    "fp32": (REPO, REVISION, "onnx/model.onnx", ""),
    "browser-q8": ("Xenova/nli-deberta-v3-xsmall", "2a4f614a701367a02d51389039afc998faeda637",
                   "onnx/model_quantized.onnx", " q8"),
}

# Integration self-test: if label order or pair encoding were wrong, these would fail
# loudly at startup instead of silently corrupting every benchmark number.
SANITY = [
    ("A man is eating pizza at a table.", "A man is eating food.", "entailment"),
    ("A man is eating pizza at a table.", "Nobody is eating.", "contradiction"),
    ("A man is eating pizza at a table.", "The man is a famous chef.", "neutral"),
]


class NLIModel:
    def __init__(self, cache_dir: Path | None = None, threads: int = 0, variant: str = "fp32"):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        repo, revision, onnx_file, tag = VARIANTS[variant]

        def fetch(name: str) -> str:
            return hf_hub_download(repo, name, revision=revision, cache_dir=str(cache_dir) if cache_dir else None)

        config = json.loads(Path(fetch("config.json")).read_text(encoding="utf-8"))
        self.id2label = {int(k): v.lower() for k, v in config["id2label"].items()}
        self.tokenizer = Tokenizer.from_file(fetch("tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        self.session = ort.InferenceSession(fetch(onnx_file), options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}
        self.variant = variant
        self.name = f"{repo}@{revision[:7]}{tag}"

    def predict(self, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
        """Probabilities per label for (premise, hypothesis) pairs, in one batch."""
        if not pairs:
            return []
        encoded = self.tokenizer.encode_batch(pairs)
        feeds = {"input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                 "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64)}
        if "token_type_ids" in self.inputs:
            feeds["token_type_ids"] = np.array([e.type_ids for e in encoded], dtype=np.int64)
        logits = self.session.run(None, feeds)[0]
        exp = np.exp(logits - logits.max(axis=1, keepdims=True))
        probs = exp / exp.sum(axis=1, keepdims=True)
        return [{self.id2label[j]: float(p[j]) for j in range(p.shape[0])} for p in probs]

    def self_test(self) -> dict[str, object]:
        """Run the sanity pairs; raise if the model disagrees with any of them."""
        t0 = time.perf_counter()
        out = self.predict([(p, h) for p, h, _ in SANITY])
        got = [max(o, key=o.get) for o in out]
        expected = [label for _, _, label in SANITY]
        if got != expected:
            raise RuntimeError(f"NLI integration self-test failed: expected {expected}, got {got}")
        return {"passed": True, "labels": got, "ms": round((time.perf_counter() - t0) * 1000, 1)}
