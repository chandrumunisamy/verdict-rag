Cases: 43 questions (38 answerable, 5 unanswerable). Model: `Xenova/nli-deberta-v3-xsmall@2a4f614 q8 (ONNX Runtime Web, in your browser)`. Machine: Headless Chrome 158 (WebAssembly, 1 thread, ONNX Runtime Web via Transformers.js 3.8.1), Windows 11 laptop, 12 logical cores.

**1. What each verifier would show the user** (5 seeded runs x 43 questions; budget 3 proposals per question in random order; the first accepted proposal is shown, none = abstain).

| | Rules (deterministic) | NLI model | Rules AND model (both must accept) |
|---|---|---|---|
| Correct answer shown (of 190 answerable) | 129 | 123 | 146 |
| Correct abstention (of 25 unanswerable) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 31 | 42 | 14 |
| Wrongly abstained (of 190 answerable) | 30 | 25 | 30 |
| Provider / integration errors | 0 | 0 | 0 |
| Decision latency p50 / p95 (ms) | 1.9 / 4.8 | 1162.4 / 1980.7 | 1164.1 / 1984.5 |

**2. Every proposal verified once** (exhaustive run `5c4b05b73b24`, 141 proposals).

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
| qualifier | 5/10 | 4/10 | 2/10 |
| unit | 2/14 | 3/14 | 0/14 |
| version | 1/4 | 1/4 | 1/4 |

Paired bootstrap over the 43 questions (per-question success rate across the seeds; 2000 resamples). A CI that excludes 0 means the difference is unlikely to be luck *on these cases*:

- rules vs model: +0.028 (95% CI -0.065 to +0.135)
- both vs rules: +0.079 (95% CI +0.033 to +0.144)
- both vs model: +0.107 (95% CI +0.042 to +0.191)

Seeded run ids: e12125f755b3, e2b36f86aaae, a6c529787b1b, 03606be89157, 03bbb9a63017 (JSON in eval/results/sandbox_runs_browser/).
