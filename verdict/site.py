"""Build the public demo: a static site where the verification sandbox runs in the browser.

    python -m verdict site [--out _site]           assemble the site (no models needed)
    python -m verdict sandbox --export-evidence    re-record the evidence it uses (needs the index)

The workbench retrieves from a corpus-wide BM25 index on each submission and runs a
QA reader or claim verifier locally. The separate, reproducible case library uses:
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
SHARED_UI = [Path(__file__).parent / "static" / name for name in ("sandbox_ui.js", "sandbox.css")]
EVIDENCE = "sandbox_evidence.json"
BROWSER_MODULES = [
    "verdict/__init__.py",
    "verdict/text.py",
    "verdict/guard.py",
    "verdict/grounding.py",
    "verdict/sandbox/__init__.py",
    "verdict/sandbox/rules.py",
    "verdict/sandbox/core.py",
    "verdict/sandbox/workbench.py",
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


def export_archive(settings: Settings, data: Path) -> None:
    """Export the searchable documents and BM25 term weights, independent of any question."""
    from .ingest import chunk_document, load_documents
    from .retrieval.bm25 import BM25

    docs = load_documents(settings.corpus_dir)
    superseded = {d.metadata.get("supersedes") for d in docs}
    passages, documents, indexed_texts = [], [], []
    for doc in docs:
        documents.append({"title": doc.title, "path": doc.path, "collection": doc.path.split("/")[0]})
        if doc.doc_id in superseded or doc.metadata.get("status") == "superseded":
            continue
        for chunk in chunk_document(doc, settings.chunk_max_words, settings.chunk_overlap_words, settings.chunk_min_words):
            if chunk.metadata.get("injection_risk"):
                continue
            indexed_texts.append(chunk.indexed_text(settings.contextual_headers))
            passages.append({"id": chunk.chunk_id, "title": doc.title, "section": chunk.section,
                             "header": chunk.header, "text": chunk.text, "path": doc.path})
    bm25 = BM25(stem=settings.bm25_stem).fit(indexed_texts)
    postings = {}
    for term in bm25.postings:
        ids, weights = bm25.term_scores(term)
        postings[term] = list(zip(ids.tolist(), weights.round(8).tolist(), strict=True))
    (data / "archive.json").write_text(json.dumps({"passages": passages, "postings": postings, "stem": bm25.stem},
                                                  separators=(",", ":")), encoding="utf-8")
    (data / "documents.json").write_text(json.dumps(documents), encoding="utf-8")


def build(settings: Settings, out: Path) -> dict[str, Any]:
    from .sandbox import runner
    from .sandbox.nli import VARIANTS

    results = settings.eval_dir / "results"
    if not (results / EVIDENCE).exists():
        raise SystemExit(f"missing {results / EVIDENCE}: run  python -m verdict sandbox --export-evidence")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE_SRC, out)
    for f in SHARED_UI:  # the same components the local app uses
        shutil.copy2(f, out / f.name)
    for rel in BROWSER_MODULES:
        dst = out / "py" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dst)

    data = out / "data"
    data.mkdir(exist_ok=True)
    export_archive(settings, data)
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
        "reader": {"repo": "onnx-community/tinyroberta-squad2-ONNX", "revision": "7c9f69b7e6228375169a4553bcfa6639152e3a69",
                   "dtype": "q8", "download_bytes": 85_700_000},
        "evidence_generated_at": json.loads((results / EVIDENCE).read_text(encoding="utf-8"))["generated_at"],
    }
    (data / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return manifest
