BEIR SciFact (test): 5,183 abstracts, 300 queries. Same code as the main pipeline; first-stage depth 100, cross-encoder on the top 20.

| Retriever | nDCG@10 [95% CI] | Recall@100 | p50 latency |
|---|---|---|---|
| BM25 (no stemming) | 0.670 [0.623, 0.714] | 0.886 | 10 ms |
| BM25 (light stemming) | 0.684 [0.641, 0.728] | 0.903 | 11 ms |
| Dense (bge-small) | 0.720 [0.676, 0.763] | 0.953 | 11 ms |
| Hybrid RRF | 0.727 [0.684, 0.767] | 0.965 | 11 ms |
| + reranker decides alone | 0.704 [0.662, 0.746] | 0.965 | 1719 ms |
| + reranker vote x1 (calibrated on train) = Verdict | 0.727 [0.685, 0.768] | 0.965 | (cached scores) |

Reranker calibration on 150 **train** queries (nDCG@10):

| Option | Train nDCG@10 |
|---|---|
| reranker vote x1 **(chosen)** | 0.790 |
| reranker vote x2 | 0.779 |
| reranker vote x3 | 0.775 |
| reranker vote x5 | 0.769 |
| reranker decides alone | 0.761 |

Published reference points (nDCG@10):

- BM25 (Elasticsearch), BEIR paper: 0.665
- bge-small-en-v1.5, model card (MTEB SciFact test): 0.713
- BM25 + MS MARCO cross-encoder, BEIR paper (via a secondary summary): 0.688

Paired bootstrap on nDCG@10 (same queries, 2000 resamples):

- Verdict vs reranker deciding alone: +0.023 (95% CI +0.005 to +0.040)
- Verdict vs hybrid RRF: +0.001 (95% CI -0.015 to +0.015)
- Verdict vs dense: +0.007 (95% CI -0.022 to +0.035)
- Verdict vs BM25: +0.043 (95% CI +0.018 to +0.067)
