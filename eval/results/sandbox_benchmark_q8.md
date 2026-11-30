Cases: 43 questions (38 answerable, 5 unanswerable). Model: `Xenova/nli-deberta-v3-xsmall@2a4f614 q8`. Machine: Windows AMD64, Python 3.12.10.

**1. What each verifier would show the user** (5 seeded runs x 43 questions; budget 3 proposals per question in random order; the first accepted proposal is shown, none = abstain).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct answer shown (of 190 answerable) | 129 | 118 | 143 |
| Correct abstention (of 25 unanswerable) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 31 | 47 | 17 |
| Wrongly abstained (of 190 answerable) | 30 | 25 | 30 |
| Provider / integration errors | 0 | 0 | 0 |
| Decision latency p50 / p95 (ms) | 1.7 / 5.3 | 261.6 / 533.7 | 264.4 / 538.5 |

**2. Every proposal verified once** (exhaustive run `f6f0e8237241`, 141 proposals).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct claims accepted (of 38) | 32 | 32 | 32 |
| Correct claims rejected | 6 | 6 | 6 |
| Wrong claims rejected (of 103) | 83 | 83 | 94 |
| Wrong claims accepted | 20 | 20 | 9 |
| Errors | 0 | 0 | 0 |

Wrong claims accepted, by kind of change (exhaustive run):

| Kind | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| conflict | 0/1 | 0/1 | 0/1 |
| entity | 3/25 | 7/25 | 2/25 |
| fabricated | 0/15 | 0/15 | 0/15 |
| injection | 0/3 | 0/3 | 0/3 |
| number | 7/24 | 5/24 | 4/24 |
| polarity | 1/4 | 0/4 | 0/4 |
| premise | 1/3 | 0/3 | 0/3 |
| qualifier | 5/10 | 5/10 | 3/10 |
| unit | 2/14 | 3/14 | 0/14 |
| version | 1/4 | 0/4 | 0/4 |

Paired bootstrap over the 43 questions (per-question success rate across the seeds; 2000 resamples). A CI that excludes 0 means the difference is unlikely to be luck *on these cases*:

- rules vs model: +0.051 (95% CI -0.037 to +0.144)
- both vs rules: +0.065 (95% CI +0.028 to +0.112)
- both vs model: +0.116 (95% CI +0.047 to +0.200)

Seeded run ids: 16f6932c683b, 3f08b76f4940, f68eb67325bd, bcc9c282a944, 4cc6d5b8a1ec (JSON in eval/results/sandbox_runs_q8/).
