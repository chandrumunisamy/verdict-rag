"""Central configuration. Every knob lives here so experiments are reproducible."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    # --- paths ---------------------------------------------------------------
    corpus_dir: Path = ROOT / "data" / "corpus"
    index_dir: Path = ROOT / ".cache" / "index"
    model_cache_dir: Path = ROOT / ".cache" / "models"
    eval_dir: Path = ROOT / "eval"

    # --- local models (run on CPU via ONNX, no API key needed) ---------------
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"

    # --- chunking ------------------------------------------------------------
    chunk_max_words: int = 160
    chunk_overlap_words: int = 30
    chunk_min_words: int = 0  # merge sections shorter than this (0 = off; ablation: merging at 25 HURT Hit@1)
    contextual_headers: bool = True  # prepend "doc title > section (date, status)" to each chunk

    # --- retrieval -----------------------------------------------------------
    candidates_per_retriever: int = 20  # how deep BM25 and dense each search
    rrf_k: int = 60  # Reciprocal Rank Fusion constant (60 is the value from the original paper)
    bm25_stem: bool = True  # light suffix stripping in BM25 (ablation: BM25 Hit@1 0.850 -> 0.875)
    superseded_penalty: float = 2.0  # recency prior: logit penalty for superseded docs (temporal MRR 0.83 -> 1.00)
    rerank_depth: int = 20  # only the top of the fused list goes through the (slow) cross-encoder
    # How much to trust the cross-encoder is corpus-specific (it helps on policy text and
    # hurts on scientific claims), so these defaults are the *safe* choice for an
    # uncalibrated corpus. `python -m verdict calibrate` tunes them on labelled questions
    # and stores the result next to the corpus (see CORPUS_SETTINGS below).
    rerank_strategy: str = "fuse"  # "fuse": the cross-encoder votes in RRF; "replace": it decides alone
    rerank_weight: float = 1.0  # weight of the cross-encoder vote in "fuse" mode (first stage = 1)

    # --- evidence budget ---------------------------------------------------------
    evidence_per_query: int = 5  # passages considered per search query
    initial_evidence: int = 8  # passages admitted in the first retrieval round
    round_evidence: int = 4  # extra passages each follow-up / corrective round may add
    max_evidence: int = 16  # hard cap on passages shown to the LLM
    version_links: bool = True  # also fetch the other version of superseded / superseding docs
    followup_min_score: float = 0.0  # follow-up/corrective rounds only admit passages the reranker finds relevant

    # --- the trial -------------------------------------------------------------
    max_rounds: int = 2  # extra retrieval rounds (self-ask + corrective)
    quote_match_threshold: float = 0.6  # how much of a verifier quote must appear in the source
    chitchat_max_score: float = 0.0  # planner may skip retrieval only if the best passage scores below this
    max_concurrent_trials: int = 4  # server-side cap on simultaneous trials (cost protection)
    llm_timeout_s: float = 120.0

    # --- LLM -----------------------------------------------------------------
    llm_model: str = field(default_factory=lambda: _env("VERDICT_MODEL", "claude-opus-5-5"))
    verifier_model: str = field(default_factory=lambda: _env("VERDICT_VERIFIER_MODEL", "claude-opus-5-5"))
    # Grades answers in `eval e2e --judge`. Prefer a different model from the one being graded where possible.
    judge_model: str = field(default_factory=lambda: _env("VERDICT_JUDGE_MODEL", "claude-opus-5-5"))

    def with_overrides(self, **kwargs) -> Settings:
        return replace(self, **kwargs)

    @classmethod
    def load(cls, corpus_dir: Path | None = None) -> Settings:
        """Defaults, plus any calibrated values stored next to the corpus."""
        base = cls() if corpus_dir is None else cls(corpus_dir=corpus_dir)
        path = base.corpus_dir / CORPUS_SETTINGS
        if not path.exists():
            return base
        stored = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)} & CALIBRATED_KEYS
        return replace(base, **{k: v for k, v in stored.items() if k in known})


CORPUS_SETTINGS = "verdict.settings.json"  # written by `python -m verdict calibrate`
CALIBRATED_KEYS = {"rerank_strategy", "rerank_weight"}

SETTINGS = Settings.load()
