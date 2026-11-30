import numpy as np

from verdict.retrieval import BM25, reciprocal_rank_fusion, tokenize


def test_tokenize_keeps_identifiers_whole_and_split():
    toks = tokenize("Root cause of INC-2041 in motor_events?")
    assert "inc-2041" in toks and "2041" in toks
    assert "motor_events" in toks and "motor" in toks
    assert "of" not in toks  # stopword


def test_bm25_ranks_exact_term_match_first():
    docs = ["the cat sat on the mat", "dogs chase cats in the park", "incident INC-2041 root cause"]
    scores = BM25().fit(docs).scores("INC-2041")
    assert int(np.argmax(scores)) == 2
    assert scores[0] == 0


def test_bm25_prefers_rarer_terms():
    docs = ["robot robot robot battery", "robot charging dock", "robot fleet"]
    s = BM25().fit(docs).scores("robot battery")
    assert int(np.argmax(s)) == 0


def test_rrf_rewards_agreement_between_rankers():
    fused = dict(reciprocal_rank_fusion([[1, 2, 3], [3, 2, 1], [2, 9]], k=60))
    assert max(fused, key=fused.get) == 2  # ranked well by all three
    assert fused[9] < fused[2]


def test_rrf_formula():
    fused = dict(reciprocal_rank_fusion([[7]], k=60))
    assert fused[7] == 1 / 61


def test_hybrid_index_modes(index):
    for mode in ("bm25", "dense", "hybrid", "hybrid_rerank"):
        hits = index.search("p99 latency route request", k=2, mode=mode)
        assert hits and hits[0].chunk.doc_id == "atlas", mode
    top = index.search("p99 latency route request", k=1)[0]
    assert top.bm25_rank == 1 and top.rerank_score is not None


def test_index_round_trip(tmp_path, index):
    from verdict.retrieval import HashingEmbedder, HybridIndex, OverlapReranker

    index.save(tmp_path, "fp1")
    assert HybridIndex.stored_fingerprint(tmp_path) == "fp1"
    loaded = HybridIndex.load(tmp_path, HashingEmbedder(), OverlapReranker())
    assert [c.chunk_id for c in loaded.chunks] == [c.chunk_id for c in index.chunks]
    assert loaded.search("Priya Raman", k=1)[0].chunk.doc_id == "teams"
