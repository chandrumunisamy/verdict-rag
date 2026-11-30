"""Build the public demo: a static site where the verification sandbox runs in the browser.

    python -m verdict site [--out _site]           assemble the site (no models needed)
    python -m verdict sandbox --export-evidence    re-record the evidence it uses (needs the index)

GitHub Pages serves static files only, so the demo splits the work honestly:
  LIVE, on every click, in the visitor's browser: proposal sampling (Python's own
      ``random``, so a seed gives the same workload as on the server), the rule checker,
      the NLI model (8-bit build through ONNX Runtime Web), outcomes and metrics.
  RECORDED: the evidence for each question, retrieved offline by the Python hybrid
      index (retrieval is deterministic, so a server run retrieves the same passages),
      and the benchmark tables.
The Python files in BROWSER_MODULES are copied byte for byte and run by Pyodide; the page
shows their SHA-256 so anyone can check them against the repository.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings

ROOT = Path(__file__).resolve().parent.parent
SITE_SRC = ROOT / "site"
SHARED_UI = Path(__file__).parent / "static" / "sandbox_ui.js"
EVIDENCE = "sandbox_evidence.json"
BROWSER_MODULES = [
    "verdict/__init__.py",
    "verdict/text.py",
    "verdict/grounding.py",
    "verdict/sandbox/__init__.py",
    "verdict/sandbox/rules.py",
    "verdict/sandbox/core.py",
]


def export_evidence(settings: Settings, index) -> Path:
    """Record the evidence every verifier sees for each sandbox question (server retrieval)."""
    from .sandbox import runner

    evidence = {c["qid"]: runner.gather_evidence(index, c["question"]) for c in runner.load_cases(settings)}
    out = settings.eval_dir / "results" / EVIDENCE
    out.write_text(json.dumps({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "versions": {"embedding": settings.embedding_model, "reranker": settings.reranker_model,
                     "rerank_weight": settings.rerank_weight, "sandbox": "v2"},
        "evidence": evidence}, indent=1), encoding="utf-8")
    return out


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(settings: Settings, out: Path) -> dict[str, Any]:
    from .sandbox import runner
    from .sandbox.nli import VARIANTS

    results = settings.eval_dir / "results"
    if not (results / EVIDENCE).exists():
        raise SystemExit(f"missing {results / EVIDENCE}: run  python -m verdict sandbox --export-evidence")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE_SRC, out)
    shutil.copy2(SHARED_UI, out / SHARED_UI.name)
    for rel in BROWSER_MODULES:
        dst = out / "py" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dst)

    data = out / "data"
    data.mkdir(exist_ok=True)
    keys = ("qid", "question", "type", "answerable", "claim", "mutations", "fabricated")
    cases = [{k: c[k] for k in keys if k in c} for c in runner.load_cases(settings)]  # same shape as the server's
    (data / "cases.json").write_text(json.dumps(cases, indent=1), encoding="utf-8")
    shutil.copy2(results / EVIDENCE, data / "evidence.json")
    for stem in ("sandbox_benchmark", "sandbox_benchmark_browser"):
        if (results / f"{stem}.json").exists():
            shutil.copy2(results / f"{stem}.json", data / f"{stem.replace('sandbox_', '')}.json")

    repo, revision, onnx_file, _ = VARIANTS["browser-q8"]
    manifest = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "commit": os.environ.get("GITHUB_SHA", "")[:7] or "local build",
        "python_files": {rel: _sha(ROOT / rel) for rel in BROWSER_MODULES},
        # download size (model + tokenizer, from the Hub's file listing) for the progress bar
        "model": {"repo": repo, "revision": revision, "file": onnx_file, "dtype": "q8", "download_bytes": 95_900_000},
        "evidence_generated_at": json.loads((results / EVIDENCE).read_text(encoding="utf-8"))["generated_at"],
    }
    (data / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return manifest
