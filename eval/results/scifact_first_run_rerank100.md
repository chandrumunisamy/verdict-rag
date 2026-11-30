BEIR SciFact (test): 5,183 abstracts, 300 queries. Same code as the main pipeline, retrieval depth 100.

| Retriever | nDCG@10 [95% CI] | Recall@100 | p50 latency |
|---|---|---|---|
| BM25 (no stemming) | 0.670 [0.623, 0.714] | 0.886 | 9 ms |
| BM25 (light stemming) | 0.684 [0.641, 0.728] | 0.903 | 9 ms |
| Dense (bge-small) | 0.720 [0.676, 0.763] | 0.953 | 10 ms |
| Hybrid RRF | 0.727 [0.684, 0.767] | 0.965 | 9 ms |
| Hybrid + cross-encoder rerank | 0.690 [0.645, 0.733] | 0.965 | 34261 ms |

Published reference points (nDCG@10):

- BM25 (Elasticsearch), BEIR paper: 0.665
- bge-small-en-v1.5, model card (MTEB SciFact test): 0.713
- Hybrid + rerank vs dense: -0.030 nDCG@10 (95% CI -0.063 to -0.000)
- Hybrid + rerank vs BM25: +0.005 nDCG@10 (95% CI -0.028 to +0.038)
