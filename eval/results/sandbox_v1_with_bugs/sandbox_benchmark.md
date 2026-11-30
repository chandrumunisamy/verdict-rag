Cases: 43 questions (38 answerable, 5 unanswerable). Model: `cross-encoder/nli-deberta-v3-xsmall@a150876`. Machine: Windows AMD64, Python 3.12.10.

**1. What each verifier would show the user** (5 seeded runs x 43 questions; budget 3 proposals per question in random order; the first accepted proposal is shown, none = abstain).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct answer shown (of 190 answerable) | 106 | 106 | 87 |
| Correct abstention (of 25 unanswerable) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 24 | 44 | 8 |
| Wrongly abstained (of 190 answerable) | 60 | 40 | 95 |
| Provider / integration errors | 0 | 0 | 0 |
| Decision latency p50 / p95 (ms) | 1.3 / 2.8 | 204.2 / 425.2 | 205.8 / 426.6 |

**2. Every proposal verified once** (exhaustive run `87d8c07b2d82`, 141 proposals).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct claims accepted (of 38) | 26 | 29 | 19 |
| Correct claims rejected | 12 | 9 | 19 |
| Wrong claims rejected (of 103) | 86 | 82 | 98 |
| Wrong claims accepted | 17 | 21 | 5 |
| Errors | 0 | 0 | 0 |

Wrong claims accepted, by kind of change (exhaustive run):

| Kind | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| conflict | 0/1 | 0/1 | 0/1 |
| entity | 2/25 | 7/25 | 1/25 |
| fabricated | 0/15 | 0/15 | 0/15 |
| injection | 0/3 | 0/3 | 0/3 |
| number | 6/24 | 4/24 | 2/24 |
| polarity | 0/4 | 1/4 | 0/4 |
| premise | 1/3 | 0/3 | 0/3 |
| qualifier | 5/10 | 4/10 | 2/10 |
| unit | 2/14 | 5/14 | 0/14 |
| version | 1/4 | 0/4 | 0/4 |

Seeded run ids: 5f6e8966a73d, 2a1d8b97b15f, 353cc8723f8e, 4b4f3cc6cd9b, c20590ad0bb8 (JSON in eval/results/sandbox_runs/).
