"""External benchmark: BEIR SciFact (Thakur et al., 2021).

The Quillon corpus is small and hand-written, so good numbers on it prove little on
their own. SciFact is a standard public retrieval benchmark: 5,183 scientific
abstracts, 300 test queries with expert relevance labels. Running the same retrievers
here (1) checks that the from-scratch BM25 and the embedding setup behave like the
published ones, and (2) shows whether the pipeline holds up on data I did not write.

It also exposed the most important finding of the self-review: the MS MARCO
cross-encoder that helps on the demo corpus *hurts* on scientific claims. So the
reranker's weight is calibrated on SciFact's **train** split and reported on **test**,
the same protocol a real deployment would follow on its own labelled data.

Metrics follow BEIR: nDCG@10 (ranking quality of the first page) and Recall@100.
The dataset (~3 MB zip) is downloaded once into .cache/beir and read in place.
"""

from __future__ import annotations

import json
import math
import statistics
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from .calibration import label as option_label
from .calibration import sweep
from .config import Settings
from .evaluation import bootstrap_ci, paired_bootstrap
from .retrieval import HybridIndex
from .retrieval.index import default_embedder, default_reranker
from .types import Chunk

URL = "https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip"
PUBLISHED = {
    "bm25": ("BM25 (Elasticsearch), BEIR paper", 0.665),
    "dense": ("bge-small-en-v1.5, model card (MTEB SciFact test)", 0.713),
    "rerank": ("BM25 + MS MARCO cross-encoder, BEIR paper (via a secondary summary)", 0.688),
}

Corpus = dict[str, tuple[str, str]]
Qrels = dict[str, dict[str, int]]


def download(cache: Path) -> Path:
    target = cache / "download" / "scifact.zip"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL, target)  # noqa: S310 - fixed https URL
    return target


def load(zip_path: Path, split: str = "test") -> tuple[Corpus, dict[str, str], Qrels]:
    """Read corpus, queries and qrels for one split straight from the zip (nothing is extracted)."""
    if split not in ("train", "test"):
        raise ValueError("split must be 'train' or 'test'")
    with zipfile.ZipFile(zip_path) as z:
        corpus = {}
        for line in z.read("scifact/corpus.jsonl").decode("utf-8").splitlines():
            d = json.loads(line)
            corpus[str(d["_id"])] = (d.get("title", ""), d.get("text", ""))
        queries = {str(q["_id"]): q["text"] for q in map(json.loads, z.read("scifact/queries.jsonl").decode().splitlines())}
        qrels: Qrels = {}
        for i, line in enumerate(z.read(f"scifact/qrels/{split}.tsv").decode().splitlines()):
            if i == 0:
                continue  # header
            qid, did, score = line.split("\t")
            if int(score) > 0:
                qrels.setdefault(qid, {})[did] = int(score)
    return corpus, {q: queries[q] for q in qrels}, qrels


def ndcg_at_k(ranked: list[str], rels: dict[str, int], k: int = 10) -> float:
    dcg = sum(rels.get(d, 0) / math.log2(i + 2) for i, d in enumerate(ranked[:k]))
    ideal = sorted(rels.values(), reverse=True)[:k]
    idcg = sum(r / math.log2(i + 2) for i, r in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def recall_at_k(ranked: list[str], rels: dict[str, int], k: int = 100) -> float:
    return len(set(ranked[:k]) & set(rels)) / len(rels)


def _mean_ndcg(index: HybridIndex, queries: dict[str, str], qrels: Qrels, mode: str = "hybrid_rerank") -> float:
    return statistics.fmean(
        ndcg_at_k([h.chunk.doc_id for h in index.search(q, k=10, mode=mode)], qrels[qid]) for qid, q in queries.items())


def run(settings: Settings, limit: int = 0, calibration_queries: int = 150) -> dict[str, Any]:
    cache = settings.index_dir.parent / "beir"
    zip_path = download(cache)
    corpus, queries, qrels = load(zip_path, "test")
    _, train_q, train_qrels = load(zip_path, "train")
    if limit:
        queries = dict(list(queries.items())[:limit])
    train_q = dict(sorted(train_q.items())[:calibration_queries])

    chunks = [Chunk(chunk_id=did, doc_id=did, title=t, section="", text=x) for did, (t, x) in corpus.items()]
    embedder = default_embedder(settings)
    vec_file = cache / f"scifact-{settings.embedding_model.replace('/', '_')}.npy"
    if vec_file.exists():
        vectors = np.load(vec_file)
    else:
        t0 = time.perf_counter()
        vectors = embedder.embed_documents([c.indexed_text(True) for c in chunks], progress=True)
        np.save(vec_file, vectors)
        print(f"embedded {len(chunks)} abstracts in {time.perf_counter() - t0:.0f}s")
    reranker = default_reranker(settings)  # caches scores: every rerank option reuses one pass

    def make(stem: bool = True, strategy: str = "fuse", weight: float = 1.0) -> HybridIndex:
        return HybridIndex(chunks, embedder, reranker, contextual=True, candidates=100, stem=stem, vectors=vectors,
                           rerank_depth=settings.rerank_depth, rerank_strategy=strategy, rerank_weight=weight)

    # 1. Calibrate the reranker's weight on the TRAIN split.
    print(f"calibrating the reranker on {len(train_q)} train queries...", flush=True)
    calib = sweep(make(), lambda idx: _mean_ndcg(idx, train_q, train_qrels))
    chosen = (calib["chosen"]["strategy"], calib["chosen"]["weight"])
    print(f"  chosen: {option_label(chosen)}", flush=True)

    # 2. Report everything on the TEST split.
    configs = [  # label, mode, index options
        ("BM25 (no stemming)", "bm25", dict(stem=False)),
        ("BM25 (light stemming)", "bm25", {}),
        ("Dense (bge-small)", "dense", {}),
        ("Hybrid RRF", "hybrid", {}),
        ("+ reranker decides alone", "hybrid_rerank", dict(strategy="replace")),
        (f"+ {option_label(chosen)} (calibrated on train) = Verdict", "hybrid_rerank",
         dict(strategy=chosen[0], weight=chosen[1])),
    ]
    rows, per_query, timed = [], {}, False
    for name, mode, opts in configs:
        index = make(**opts)
        ndcg, rec, ms = [], [], []
        for qid, text in queries.items():
            t = time.perf_counter()
            ranked = [h.chunk.doc_id for h in index.search(text, k=100, mode=mode)]
            ms.append((time.perf_counter() - t) * 1000)
            ndcg.append(ndcg_at_k(ranked, qrels[qid]))
            rec.append(recall_at_k(ranked, qrels[qid]))
        per_query[name] = ndcg
        ms.sort()
        # Later rerank rows reuse cached cross-encoder scores, so only the first one's timing is real.
        real_time = mode != "hybrid_rerank" or not timed
        timed = timed or mode == "hybrid_rerank"
        rows.append({"label": name, "mode": mode, "ndcg@10": round(statistics.fmean(ndcg), 3),
                     "ndcg_ci": bootstrap_ci(ndcg), "recall@100": round(statistics.fmean(rec), 3),
                     "p50_ms": round(ms[len(ms) // 2]) if real_time else None})
        print(f"  {name:58s} nDCG@10 {rows[-1]['ndcg@10']:.3f}  R@100 {rows[-1]['recall@100']:.3f}", flush=True)

    verdict = configs[-1][0]
    return {
        "dataset": "BEIR SciFact (test)", "n_docs": len(chunks), "n_queries": len(queries), "rows": rows,
        "published": PUBLISHED, "rerank_depth": settings.rerank_depth,
        "calibration": {**calib, "split": "train", "n_queries": len(train_q), "metric": "nDCG@10"},
        "comparisons": {
            "Verdict vs reranker deciding alone": paired_bootstrap(per_query[verdict], per_query["+ reranker decides alone"]),
            "Verdict vs hybrid RRF": paired_bootstrap(per_query[verdict], per_query["Hybrid RRF"]),
            "Verdict vs dense": paired_bootstrap(per_query[verdict], per_query["Dense (bge-small)"]),
            "Verdict vs BM25": paired_bootstrap(per_query[verdict], per_query["BM25 (light stemming)"]),
        },
    }


def markdown(res: dict[str, Any]) -> str:
    lines = [
        f"{res['dataset']}: {res['n_docs']:,} abstracts, {res['n_queries']} queries. Same code as the main "
        f"pipeline; first-stage depth 100, cross-encoder on the top {res['rerank_depth']}.\n",
        "| Retriever | nDCG@10 [95% CI] | Recall@100 | p50 latency |", "|---|---|---|---|",
    ]
    for r in res["rows"]:
        lat = f"{r['p50_ms']} ms" if r["p50_ms"] is not None else "(cached scores)"
        lines.append(f"| {r['label']} | {r['ndcg@10']:.3f} [{r['ndcg_ci'][0]:.3f}, {r['ndcg_ci'][1]:.3f}] | "
                     f"{r['recall@100']:.3f} | {lat} |")
    cal = res["calibration"]
    lines += ["", f"Reranker calibration on {cal['n_queries']} **train** queries ({cal['metric']}):", "",
              "| Option | Train nDCG@10 |", "|---|---|"]
    lines += [f"| {o['label']}{' **(chosen)**' if o == cal['chosen'] else ''} | {o['dev']:.3f} |" for o in cal["options"]]
    lines += ["", "Published reference points (nDCG@10):", ""]
    lines += [f"- {name}: {score:.3f}" for name, score in res["published"].values()]
    lines += ["", "Paired bootstrap on nDCG@10 (same queries, 2000 resamples):", ""]
    for name, s in res["comparisons"].items():
        lines.append(f"- {name}: {s['mean_diff']:+.3f} (95% CI {s['ci_low']:+.3f} to {s['ci_high']:+.3f})")
    return "\n".join(lines) + "\n"
