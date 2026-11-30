Cases: 43 questions (38 answerable, 5 unanswerable). Model: `cross-encoder/nli-deberta-v3-xsmall@a150876`. Machine: Windows AMD64, Python 3.12.10.

**1. What each verifier would show the user** (5 seeded runs x 43 questions; budget 3 proposals per question in random order; the first accepted proposal is shown, none = abstain).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct answer shown (of 190 answerable) | 129 | 117 | 142 |
| Correct abstention (of 25 unanswerable) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 31 | 43 | 18 |
| Wrongly abstained (of 190 answerable) | 30 | 30 | 30 |
| Provider / integration errors | 0 | 0 | 0 |
| Decision latency p50 / p95 (ms) | 1.3 / 3.2 | 253.4 / 563.1 | 255.0 / 564.9 |

**2. Every proposal verified once** (exhaustive run `66ad340cf5a4`, 141 proposals).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct claims accepted (of 38) | 32 | 32 | 32 |
| Correct claims rejected | 6 | 6 | 6 |
| Wrong claims rejected (of 103) | 83 | 84 | 93 |
| Wrong claims accepted | 20 | 19 | 10 |
| Errors | 0 | 0 | 0 |

Wrong claims accepted, by kind of change (exhaustive run):

| Kind | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| conflict | 0/1 | 0/1 | 0/1 |
| entity | 3/25 | 6/25 | 2/25 |
| fabricated | 0/15 | 0/15 | 0/15 |
| injection | 0/3 | 0/3 | 0/3 |
| number | 7/24 | 6/24 | 5/24 |
| polarity | 1/4 | 1/4 | 0/4 |
| premise | 1/3 | 0/3 | 0/3 |
| qualifier | 5/10 | 3/10 | 3/10 |
| unit | 2/14 | 3/14 | 0/14 |
| version | 1/4 | 0/4 | 0/4 |

Paired bootstrap over the 43 questions (per-question success rate across the seeds; 2000 resamples). A CI that excludes 0 means the difference is unlikely to be luck *on these cases*:

- rules vs model: +0.056 (95% CI -0.033 to +0.149)
- both vs rules: +0.060 (95% CI +0.023 to +0.107)
- both vs model: +0.116 (95% CI +0.047 to +0.195)

Seeded run ids: f81adab53e3d, 94686d62e9fe, bdcfd3994154, e258996e44e3, 7f20dc895afc (JSON in eval/results/sandbox_runs/).
