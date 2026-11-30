"""BM25 (Okapi) with an inverted index, implemented from scratch.

Why keep a 1990s keyword ranker next to neural embeddings? Embeddings are great at
meaning ("money for my desk at home" ~ "home office stipend") but weak at exact
tokens: incident IDs (INC-2041), table names (motor_events), version numbers. BM25 is
the opposite. Fusing both gives the best of each; the eval shows it.

    score(q, d) = sum over terms t in q of
        IDF(t) * tf(t, d) * (k1 + 1) / (tf(t, d) + k1 * (1 - b + b * |d| / avgdl))

Scoring walks a postings list per query term (term -> docs containing it), so a query
only touches documents that share a term with it - the same structure Lucene and
Elasticsearch use - instead of looping over the whole corpus in Python.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from ..text import STOPWORDS, light_stem, tokenize  # noqa: F401  (re-exported)


class BM25:
    def __init__(self, k1: float = 1.5, b: float = 0.75, stem: bool = True):
        self.k1, self.b, self.stem = k1, b, stem
        self.n_docs = 0
        self.postings: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        self.idf: dict[str, float] = {}
        self.norm = np.zeros(0)

    def fit(self, texts: list[str]) -> BM25:
        self.n_docs = len(texts)
        lists: dict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
        lengths = np.zeros(self.n_docs)
        for doc_id, text in enumerate(texts):
            counts = Counter(tokenize(text, self.stem))
            lengths[doc_id] = sum(counts.values())
            for term, tf in counts.items():
                docs, tfs = lists[term]
                docs.append(doc_id)
                tfs.append(tf)
        self.postings = {t: (np.array(d, dtype=np.int64), np.array(f, dtype=np.float64)) for t, (d, f) in lists.items()}
        # Lucene-style IDF: never negative, even for terms in most documents.
        self.idf = {t: math.log(1 + (self.n_docs - len(d) + 0.5) / (len(d) + 0.5)) for t, (d, _) in self.postings.items()}
        avgdl = float(lengths.mean()) if self.n_docs else 0.0
        # Document-length normalization, precomputed once per document.
        self.norm = self.k1 * (1 - self.b + self.b * lengths / max(avgdl, 1e-9))
        return self

    def term_scores(self, term: str) -> tuple[np.ndarray, np.ndarray]:
        docs, tf = self.postings[term]
        return docs, self.idf[term] * tf * (self.k1 + 1) / (tf + self.norm[docs])

    def scores(self, query: str) -> np.ndarray:
        scores = np.zeros(self.n_docs)
        for term in set(tokenize(query, self.stem)):
            if term not in self.postings:
                continue
            docs, weights = self.term_scores(term)
            scores[docs] += weights
        return scores
