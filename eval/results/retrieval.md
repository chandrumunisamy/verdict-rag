40 answerable questions; Answer@5 = all key facts inside the top-5 passages; paraphrase Hit@1 over 32 reworded questions. Brackets: 95% bootstrap CI.

| Retriever | Hit@1 | MRR | Answer@5 | Paraphrase Hit@1 |
|---|---|---|---|---|
| BM25 | 0.750 [0.60, 0.88] | 0.833 [0.73, 0.93] | 0.825 | 0.656 |
| BM25 + context headers | 0.825 [0.70, 0.93] | 0.883 [0.79, 0.96] | 0.900 | 0.750 |
| BM25 + headers + stemming | 0.875 [0.78, 0.97] | 0.921 [0.85, 0.98] | 0.900 | 0.781 |
| Dense (bge-small) | 0.825 [0.70, 0.93] | 0.899 [0.82, 0.96] | 0.925 | 0.844 |
| Dense + context headers | 0.825 [0.70, 0.93] | 0.912 [0.85, 0.96] | 0.975 | 0.938 |
| Hybrid RRF (headers, stemming) | 0.875 [0.78, 0.97] | 0.933 [0.88, 0.98] | 0.925 | 0.781 |
| + cross-encoder (calibrated vote) | 0.950 [0.88, 1.00] | 0.975 [0.94, 1.00] | 0.975 | 0.844 |
| + recency prior = Verdict | 0.975 [0.93, 1.00] | 0.988 [0.96, 1.00] | 0.975 | 0.938 |

Paired bootstrap on MRR (same questions, 2000 resamples):

- verdict vs dense mrr: +0.088 (95% CI +0.013 to +0.168)
- verdict vs bm25 mrr: +0.154 (95% CI +0.054 to +0.254)

MRR by question type:

| Retriever | aggregation | contradiction | exact_id | false_premise | injection | multi_hop | nuance | single_hop | temporal | vocab_mismatch |
|---|---|---|---|---|---|---|---|---|---|---|
| BM25 | 1.00 | 1.00 | 0.50 | 0.78 | 1.00 | 0.90 | 1.00 | 0.93 | 0.83 | 0.60 |
| BM25 + context headers | 1.00 | 0.50 | 1.00 | 0.78 | 1.00 | 0.90 | 1.00 | 0.96 | 0.83 | 0.60 |
| BM25 + headers + stemming | 1.00 | 1.00 | 1.00 | 0.78 | 1.00 | 1.00 | 1.00 | 1.00 | 0.83 | 0.60 |
| Dense (bge-small) | 1.00 | 1.00 | 0.66 | 1.00 | 0.75 | 1.00 | 0.33 | 0.96 | 0.67 | 1.00 |
| Dense + context headers | 1.00 | 1.00 | 0.75 | 1.00 | 0.75 | 0.90 | 1.00 | 1.00 | 0.67 | 0.90 |
| Hybrid RRF (headers, stemming) | 1.00 | 1.00 | 1.00 | 0.83 | 0.75 | 1.00 | 1.00 | 1.00 | 0.67 | 0.87 |
| + cross-encoder (calibrated vote) | 1.00 | 1.00 | 1.00 | 1.00 | 0.75 | 1.00 | 1.00 | 1.00 | 0.83 | 1.00 |
| + recency prior = Verdict | 1.00 | 1.00 | 1.00 | 1.00 | 0.75 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

Top-1 cross-encoder score (logit) for answerable vs unanswerable questions:

| | mean | min | max |
|---|---|---|---|
| answerable | 6.09 | -8.1 | 9.81 |
| unanswerable | 1.27 | -3.57 | 8.03 |

Full retrieval latency on CPU: p50 590 ms, p95 762 ms per query.
