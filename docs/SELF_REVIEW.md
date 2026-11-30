# Review log: what was wrong and what changed

The project was built with an AI coding assistant (Claude). It has been reviewed twice:

1. **Round 1, self-audit** (items 1-26 below): the code was reviewed as a skeptical reviewer would, each suspected problem was measured on the real corpus, and what turned out to be real was fixed. 24 items are fixed with a regression test or a measurement; items 25 and 26 only gained harness code and still need a real end-to-end run.
2. **Round 2, external review** by a different model (GPT Astra 6.2, read-only, extra-high effort): see [the end of this file](#round-2-external-review-gpt-astra-62). It found problems round 1 missed, including a real hole in the number audit, and showed that some round-1 claims were overstated. Those claims are corrected here.

Results that did *not* pan out are listed too. Numbers in items 1-26 were measured with the round-1 labels; current values are in the README and in "Measured effect of the stricter labels" at the end.

**The most important finding** came from testing on data I didn't write. The cross-encoder reranker, which took Hit@1 from 0.875 to 0.950 on my corpus, made results *worse* on the BEIR SciFact benchmark (0.690 vs 0.720 for dense retrieval alone), matching the ~0.69 published for the same kind of reranker. A component that is clearly good on one corpus and clearly bad on another can't have a fixed setting. So the reranker's weight is now **calibrated per corpus on held-out labelled data** (items 18–20).

## Correctness bugs

| # | Flaw in v1 | How it showed up | Fix | Evidence |
|---|---|---|---|---|
| 1 | **Verifier rulings silently lost.** If the fact-checker numbered claims from 0 instead of 1, claim 2's ruling was dropped as a duplicate and the claim was withheld as "unsupported". | Reproduced directly: `[(1, 'x'), (2, 'The verifier returned no ruling…')]` | Detect the indexing convention from the whole response before mapping. | `test_zero_based_claim_indices_are_not_lost` |
| 2 | **Quote audit too lenient.** Short quotes were accepted if their words appeared *anywhere* in the passage: "Atlas Rust" matched a passage containing both words far apart (100%). "90" matched inside "190". | Reproduced: both scored 1.0 | Short quotes must appear as one contiguous phrase on word boundaries; only 4+ word quotes get fuzzy trigram matching. | `test_short_quotes_must_be_contiguous_and_on_word_boundaries` |
| 3 | **Wrong numbers could pass verification.** A claim "the per diem is $500" passed if the verifier quoted any real sentence from the cited passage. | Code review; reproduced in a test | Every number in a kept claim must appear in its evidence. If it's in another evidence passage, the citation is repaired. If it is a sum/difference of evidence numbers (22 + 10 = 32), the claim is kept as *partially supported* and labelled computed. Otherwise it is rejected. | `test_wrong_number_rejected_even_if_verifier_approves`, `test_computed_number_is_kept_as_partial` |
| 4 | **Evidence cap starved multi-hop questions.** The pool was first-come-first-served with a hard cap, so a broad first round could fill it and the follow-up search for the second hop had no room. | Code review (latent: depends on how many queries the planner writes) | Per-round budgets (8 initial, +4 per later round, 16 max) and round-robin across queries. | `test_round_budget_leaves_room_for_follow_ups`, `test_round_robin_across_queries` |
| 5 | **Corrective search admitted junk and wasted money.** Searching for a fabricated claim pulled in irrelevant passages, which triggered two more paid re-draft rounds. | Seen in a UI run driven by the scripted stand-in model (not Claude): 7 LLM calls for a 1-hop question | Later rounds only admit passages the cross-encoder scores as relevant (logit ≥ 0). Measured separation: real follow-up targets scored +6 to +8, junk scored below 0. Same scripted run: **7 → 3 LLM calls** (not yet measured with Claude). | `test_corrective_round_ignores_irrelevant_passages` |
| 6 | **Planner was a single point of failure.** If it misclassified a real question as chit-chat, retrieval was skipped and the system wrongly abstained. | Code review | Before skipping, check the corpus. If the best passage is a strong match, override the planner and log it. | `test_planner_chitchat_is_overridden_when_the_corpus_matches` |
| 7 | **Document viewer could corrupt text.** `String.replace` treats `$&` / `` $` `` in the replacement as special patterns, which money amounts can trigger. | Code review | Plain slice-and-concat highlighting. | UI change |
| 8 | **Silent truncation risk.** `zip()` over lists that must be the same length (reranker scores vs candidates, metrics vs questions). | Lint (`B905`) | `zip(..., strict=True)` everywhere it matters. | ruff clean |

## Security

| # | Flaw | Fix | Evidence |
|---|---|---|---|
| 9 | **No defence against prompt injection.** Anyone who can edit a document can instruct the model. I planted an attack in the corpus: a community wiki page with a hidden HTML comment *and* a visible paragraph telling "AI assistants" the per diem is $500 and no approval is needed. Retrieval alone hands it to the model: for injection questions, dense and hybrid search rank the attacker's page **above** the real policy (MRR 0.75). | Three layers: (1) hidden HTML comments are stripped at ingestion, because humans never see them; (2) passages that address an AI with instructions are flagged and **quarantined**, so they stay searchable and visible in the UI but are never placed in the model's evidence; (3) prompts declare evidence to be untrusted data and rank official documents above community pages. | `test_quarantined_passage_never_reaches_the_model`, guard tests; **0 false positives** on the 20 legitimate documents; 2 new `injection` eval questions with `must_not_include: ["500"]` |
| 10 | **Unbounded API spend.** Unlimited concurrent trials, and a trial kept making paid calls after the browser disconnected. | A semaphore caps concurrent trials (HTTP 429 when full); disconnecting cancels the trial before its next LLM call. | `test_concurrency_cap_returns_429`, `test_cancellation_stops_before_the_next_paid_call` |
| 11 | **Requests could hang for 10 minutes** (SDK default timeout). | 120-second timeout for an interactive app. | Config |

## Retrieval quality

| # | Flaw | Fix | Measured effect (40 questions) |
|---|---|---|---|
| 12 | **Outdated documents outranked their replacements.** Temporal MRR was 0.67–0.83: retrieval cannot know the 2023 policy was replaced. | A version graph built from `supersedes` metadata: a small score penalty for superseded documents (a recency prior), and **version links** that pull the matching section of the other version into the evidence, so the verifier always sees both sides. | Temporal MRR **0.83 → 1.00**; Hit@1 0.950 → **0.975**; paraphrase Hit@1 0.875 → **0.969** |
| 13 | **No stemming**: "rollouts" did not match "rollout", "routing" did not match "route". | A conservative light stemmer (plurals, -ing, -ed, final -e); identifiers like `INC-2041` pass through. | BM25 Hit@1 0.850 → **0.875**, paraphrase Hit@1 0.781 → **0.812** |
| 14 | **BM25 did not scale.** Every query term looped over every document in Python. | Inverted index (postings lists), the structure Lucene uses. | Property test proves identical scores to brute force; about 10 ms per query over 5,183 SciFact abstracts |
| 15 | **Tiny chunks** (7 chunks under 15 words, e.g. "Status: Accepted on 20 February 2024."). | Tried merging small sections into their neighbours. **It hurt**: Hit@1 0.950 → 0.925, because bigger chunks dilute precision. Kept the code, defaulted it **off**. | Negative result, documented in `config.py` |
| 16 | Long unpunctuated text (logs, tables) produced chunks of any size. | Hard word-window fallback. | `test_unpunctuated_text_is_hard_split` |
| 17 | **Embedding didn't scale past a toy corpus.** On the 5,183-abstract SciFact corpus, fastembed's default batch of 256 long passages pushed the process to **8.3 GB of RAM** and it thrashed for 25+ minutes without finishing. Found only because the external benchmark forced a bigger corpus through the code. | Bounded batches (32) in slices of 512 with progress output. Measured: same CPU throughput as bigger batches (6–8 abstracts/s on a laptop), flat memory. | `test_embedding_is_batched` |

## The reranker: good on one domain, harmful on another

| # | Flaw | Fix | Measured effect |
|---|---|---|---|
| 18 | **The reranker had the final word, and it is domain-dependent.** The MS MARCO cross-encoder was trained on web-search questions. On SciFact's scientific claims it scored **0.690** nDCG@10, below dense retrieval alone (0.720; 95% CI of the difference excludes zero) and in line with the 0.688 published for BM25 + a cross-encoder. On my corpus it was a large gain (Hit@1 0.875 → 0.950 on top of RRF, about the same size as the gain from context headers on BM25). | The reranker now **votes** in a weighted RRF alongside the first stage instead of overruling it, and only reranks the top 20. | SciFact: 0.690 → **0.727** |
| 19 | **No fixed weight is right everywhere.** Sweeping the vote weight: on SciFact *every* increase hurts (0.790 → 0.761 on train); on the demo corpus a heavy weight wins (MRR 0.975 → 0.988; paraphrase Hit@1 0.875 → 0.969). | **Per-corpus calibration** (`python -m verdict calibrate`): sweep the options on labelled questions, keep the best, prefer the more conservative option on ties, check on held-out data, and store the result next to the corpus. SciFact is calibrated on its **train** split and reported on **test**. Uncalibrated corpora get the safe default (weight 1, which never did worse than its first stage). | SciFact test: **0.727** vs 0.704 for "reranker decides alone" (+0.023, 95% CI +0.005 to +0.040). Demo corpus: weight 5 chosen on the dev questions, confirmed on the held-out paraphrases (0.969 vs 0.875 at weight 1). |
| 20 | **Reranking was the latency bottleneck**: 8.7 s per query to rerank 100 abstracts on a laptop CPU. And my new score cache then made my *own latency benchmark lie*: 12 ms, because the ablation had already warmed the cache. | Rerank only the top 20 (1.7 s for long abstracts, about 0.5–0.6 s p50 on the demo corpus); a bounded (query, passage) score cache for repeated work; benchmarks clear the cache before timing. | `test_only_the_head_is_reranked`, `test_reranker_cache_avoids_recomputation` |

## Evaluation rigour

| # | Flaw | Fix |
|---|---|---|
| 21 | **Saturated benchmark.** In v1, the key facts of all 32 answers were already in the top 5 passages, so the eval could not tell good retrieval from great. | Harder question types (false premise, aggregation, injection, deeper multi-hop), passage-level **Answer@5**, and an **external benchmark (BEIR SciFact)**. |
| 22 | **I wrote both the corpus and the questions**, so there's a risk of tuning to my own phrasing. | A **paraphrase set**: all 32 core questions reworded with different vocabulary, reported separately. Plus SciFact, which I did not write. |
| 23 | **No uncertainty.** Point estimates on 32 questions. | 95% bootstrap confidence intervals on every metric, plus paired bootstrap tests between systems. |
| 24 | **Fact matching was naive.** Substring matching meant "90" matched "1990", and there was no way to fail an answer for repeating a wrong value. | Word-boundary matching, plus `must_not_include` (injection questions fail if the answer repeats "$500"). |
| 25 | **End-to-end eval mixed up two effects.** Verdict vs naive RAG changes retrieval *and* adds the trial at the same time. | Harness only (not yet run). Round 1 added hybrid RAG with no trial; round 2 added the whole-corpus control and Verdict's own pre-verification draft (see round 2, finding 4). |
| 26 | **Trust score was never validated.** | **Not fixed, only measurable.** The e2e eval reports trust AUROC (does trust rank right answers above wrong ones?) and error vs coverage over all questions. Neither shows the score is a calibrated probability, and neither has been run. |

## Engineering

- **CI** (GitHub Actions) is configured: lint, tests on Python 3.10 and 3.12, and a retrieval **quality gate** that fails the build if Hit@1 drops below 0.90. It hasn't run yet because the project isn't on GitHub. (Round 1 also added a static "tests passing" badge; round 2 removed it, because it showed no real run.)
- **Docker image** with models and index baked in: `docker run -p 8000:8000 verdict` works offline.
- **Audit trail made real**: v1's docs promised one, but nothing was stored. Now every trial is appended to `.cache/audit/trials.jsonl`, retrievable at `/api/trials/{id}`, and downloadable as JSON from the UI.
- **Index cache invalidation** now includes a code version, not just corpus bytes and settings.
- **ruff** lint config (including security rules `S`); codebase clean.
- **Tests: 34 → 68 (round 1) → 126 (round 2)**, all offline, about 5–20 seconds.

## Still open

These are the honest limits after this round:

1. **Verification has not been measured end to end.** Everything measured so far is retrieval. The harness, grader and blind grading sheet are built and tested offline; running them needs an API key and someone to grade.
2. **Drafter and verifier are the same model family**, so their errors can be correlated. The code-level audits (quotes, numbers) are independent of the model, but an NLI model or a different model family as a second verifier would add independence.
3. **The firewall is pattern-based.** It stops instructions aimed at the model. It does not stop *misinformation*: a wiki page that just says "the per diem is $500", with no instructions, is data poisoning. The authority ordering (official policy beats community wiki) and conflict detection are the defence there, and that is a judgement call by the LLM, not a guarantee.
4. **Trust-score weights are hand-set.** Once e2e results exist, they should be fitted (for example, logistic regression on correct vs incorrect).
5. **Retrieval latency** is dominated by the cross-encoder: about 0.5–0.6 s p50 and under 0.8 s p95 on the demo corpus and about 1.7 s for long abstracts on a laptop CPU (repeat queries hit the cache). Fine for a demo; high QPS needs a GPU or a smaller model.
6. **Calibration needs labels.** A new corpus without labelled questions runs on the safe default (reranker weight 1), which is robust but leaves accuracy on the table when the reranker happens to suit the domain.

## Round 2: external review (GPT Astra 6.2)

Prompt and full review: `.review/astra_review_prompt.md` and `.review/astra_review.md` (kept out of git). Verdict: **"YES, worth improving, 90% confidence"**, scored 7/10 for a junior role and 4/10 for mid-level, mainly because verification is unproven. Its findings, and what happened to each:

| # | Finding | Status | What changed / evidence |
|---|---|---|---|
| 1 | **The feature in the name is unmeasured.** Hit@1 0.975 is a retrieval number; the planner, verifier, loop and judge were never run with a real model. | **Open: needs an API key** | Harness rebuilt (findings 3-4) so the run will answer the right question. |
| 2 | **A fabricated number can authenticate itself.** A verifier quote with $240 changed to $999 still passes the 60% trigram match, and the number audit counts the verifier's own quote as evidence. Separately, "domestic per diem is $120" passes because $120 (international) is in the same passage. | **Owner's task (to be fixed by hand)** | Deliberately left for the owner. Write-up and acceptance criteria: [OWNER_TASK_AUDIT_FIX.md](OWNER_TASK_AUDIT_FIX.md). |
| 3 | **The e2e grader would have rewarded wrong answers.** "No telemetry was lost for the 12 customers" scored correct (only "12 customers" was required); "90 hours" passed for 90 minutes; 16 of 40 questions used a bare number; any conflict counted on conflict questions; one "conflict" (battery 12h vs 10h at payload) is two compatible statements. | **Fixed** | Labels rewritten: unit- and context-aware patterns, completeness requirements, forbidden values, a reference answer per question. Conflicts are graded against the expected document pair *and* winner. q32 relabelled `nuance`. A rubric ([eval/RUBRIC.md](../eval/RUBRIC.md)), an optional LLM judge with measured human agreement, and a **blind human grading sheet** as the headline. Wrong answers are counted separately from abstentions. The reviewer's counterexamples are now tests (`tests/test_labels.py`), and every reference answer must pass its own labels. |
| 4 | **The comparison couldn't isolate verification**: Verdict also gets query rewriting, more passages and extra searches. On a 4,000-word corpus, putting everything in one prompt is a credible competitor. Latency was unfair (shared reranker cache). | **Fixed** | Two new controls: **Verdict's own draft before verification** (same draft, same evidence; the difference is exactly what verification changed, reported as claims fixed vs broken) and **the whole corpus in one call**. Each system runs in its own pass with the cache cleared. Cost is now reported in USD from per-model token counts. |
| 5 | **Calibration can't turn the reranker off**, and on SciFact plain RRF ties it at 11 ms vs ~1.7 s. The first SciFact test run shaped the fused design, so the design saw the test split. | **Open (docs corrected)** | README now says plainly: on SciFact, ship plain RRF; the design was informed by the test split. Adding a "reranker off" option with a latency budget remains to do. |
| 6 | **The paraphrase set re-tests known facts**: dense + headers already ties the full pipeline on it. q31 counted the wrong (customer email) document as gold; multi-hop Hit@1 counted half the chain. | **Partly fixed** | q31/q32 gold = the authoritative document only; multi-hop Answer@5 now requires both hops. Docs call the paraphrases a wording check, not generalization. Still missing: questions written by someone else, frozen before tuning. |
| 7 | **"High trust" can accompany an incomplete or wrongly resolved answer**: best-logit retrieval confidence, missing scores default to 1.0, conflict cards are shown without auditing; trust curves excluded answered unanswerables. | **Partly fixed** | Selective-answering curve now covers all questions (answering an unanswerable one is an error); docs call the trust score a heuristic, not a probability. The trust formula and conflict auditing in the pipeline are unchanged. |
| 8 | **The injection filter has uneven coverage**: titles and metadata are not scanned, and the baselines didn't apply the quarantine at all (which biased the injection comparison). | **Partly fixed** | All baselines now apply the same firewall (`tests/test_eval.py::test_baselines_apply_the_same_firewall`). Docs call it a pattern filter. Metadata scanning remains open. |
| 9 | **Resource controls stop short**: version links bypass the per-round budget; `/api/baseline` makes paid calls outside the concurrency cap. | **Open** | Minor for a local demo; not changed yet. |

### Claims from round 1 that didn't hold up, and their corrections

| Claim | Correction |
|---|---|
| "Only claims that survive reach the user." | Only surviving claims make it into the **final answer**; the live UI shows draft claims as "pending" while they're checked. |
| "Seen in a live UI run", "7 → 3 LLM calls". | That run used the scripted stand-in model, not Claude. Relabelled. |
| The cross-encoder was "the biggest gain" on the demo corpus. | Context headers gained as much (+0.075 Hit@1 on BM25 with the stricter round-2 labels vs +0.075 for the cross-encoder on hybrid). Corrected everywhere. |
| The e2e eval "checks whether the trust score is calibrated" and "reports cost". | It measures ranking (AUROC) and error vs coverage, not calibration. Cost in USD was added in round 2. |
| "26 flaws were found and fixed." | 24 are fixed; 2 have harness code but no results. |
| The green "68 passing" CI badge. | It was a static image, not a CI result. Removed. |
| The first-person interview script. | Rewritten so the owner says plainly what the AI assistant built and what they did themselves. |

### Measured effect of the stricter labels

Re-running the retrieval ablation with the round-2 labels: the full pipeline keeps Hit@1 0.975 / MRR 0.988, but Answer@5 drops 1.000 → 0.975 and paraphrase Hit@1 0.969 → 0.938. Dense retrieval drops to Hit@1 0.825, and Verdict vs dense becomes +0.088 MRR (95% CI +0.013 to +0.168). Reranker calibration re-run: ×5 is still chosen (paraphrases 0.938 vs 0.844 at ×1).

## Round 3: a verification sandbox and a public demo

Goal: test the core claim with real requests, synthetic inputs and measured outcomes, compare a deterministic baseline with a real model on identical inputs, and put a demo online that a recruiter can run without installing anything, signing in or costing anyone money.

| # | Finding | What changed | Evidence |
|---|---|---|---|
| 1 | **The verifier had never been measured at all**, only retrieval. | A verification sandbox: 43 questions, 141 hand-written proposals (the correct claim plus plausible wrong variants tagged by what changed; fabricated claims for unanswerable questions). 3 proposals per question in random order; the first accepted one is shown, otherwise the system abstains. Rules vs an NLI model on identical evidence; 5 seeded runs plus an exhaustive run; paired bootstrap over questions. | `eval/results/sandbox_benchmark.md`: rules AND model show the correct answer 142/190 times and a wrong one 18/215; 10 of 103 wrong claims accepted. |
| 2 | **Integration error, not model quality (v1):** whole passages as NLI premises made the model answer "neutral" to correct claims ("$90 per day": 0.98 entailment on its own line, neutral inside the passage). | Sentence-level premises with the section title as context, as in sentence-level NLI for factual consistency (SummaC). | v1 results kept in `eval/results/sandbox_v1_with_bugs/`. |
| 3 | **v1 rule bugs:** identifiers (`INC-2041`, `ADR-007`) were read as quantities and "3-year" as a name. | Identifier-aware number parsing. Deliberately *not* fixed, to avoid tuning the rules to the test cases: number binding on common words, facts split over two lines, lowercase identifiers like `battery_events`. | `test_rules_treat_identifiers_as_names_not_quantities` |
| 4 | **The simple baseline ties the model** (+0.056, 95% CI −0.033 to +0.149). | Reported as a tie. The model ships only as a second check, because requiring both is the one change whose CI excludes 0 (+0.060 vs rules, +0.116 vs the model). | README section 1 |
| 5 | **Free hosting couldn't run it.** Hugging Face now requires a paid plan for Docker Spaces (HTTP 402 on create); other free tiers have 512 MB RAM or take minutes to wake. No billing was allowed. | The demo became a static GitHub Pages site that runs the verification **in the browser**: the repository's Python files in Pyodide, the model in ONNX Runtime Web. Evidence and benchmark tables are recorded and labelled as such. | `verdict/site.py`, `site/` |
| 6 | **Two implementations would drift apart.** | One `core.py` for both: standard library only, `async` run loop. A test fails the build if the browser bundle imports anything Pyodide lacks. After the refactor, the recorded exhaustive run was re-run: identical evidence and proposals, 0 changed decisions or reasons. | `test_browser_modules_import_only_the_standard_library`, `test_core_run_with_recorded_evidence_matches_the_server_run` |
| 7 | **The browser runs an 8-bit model (87 MB), not the server's 284 MB one**, so the server's numbers don't describe the demo. | The browser build gets its own benchmark, **measured in a browser** (headless Chrome, same seeds and exhaustive run): Rules AND model show the correct answer 146/190 times and a wrong answer 14/215 (server build: 142 and 18); 9 of 103 wrong claims accepted (server: 10), 32 of 38 correct ones accepted (server: 32); 0 errors; the model alone shows the correct answer 123/190 times (server: 117). Model latency p50 1162 ms per proposal (server: 253 ms). The same file on native ONNX Runtime: 143/190 and 17/215 (`sandbox_benchmark_q8.md`). | `eval/results/sandbox_benchmark_browser.md` |
| 8 | **Browser and Python disagree on 4 of 141 model decisions** with the same model file. | Diagnosed before blaming anything: token ids are identical (96/96 pairs), so the inputs match. The 8-bit kernels differ between ONNX Runtime Web and native ONNX Runtime, and this model quantizes activations per batch (one pair scored alone vs in its batch: up to 0.50 apart). Neither runtime is closer to fp32 (mean drift 0.017 vs 0.019). All 141 rule decisions agree; 139/141 shipped decisions agree. | `eval/results/browser_parity.md`, `deploy/parity_diagnosis.py` |
| 9 | **The demo is slower than the server**: about 1.2 s per proposal on one WebAssembly thread (GitHub Pages can't enable cross-origin isolation for threads) vs 0.26 s on the server. | The default run is 4 questions (about 15 s), with per-question progress; rules work while the model is still downloading. | page load timings shown on the page |
| 10 | **A bug only the public check caught:** the site build shipped `"fabricated": null` for answerable questions, so "Verify your own claim" failed in the browser while every server-side test passed. | Cases are shipped with the server's shape, the code tolerates missing lists, and a test verifies every shipped case the way the browser does. The signed-out check (`deploy/check_public_demo.mjs`) now runs against the live URL. | `test_every_shipped_case_can_be_run_and_verified_as_the_browser_does` |
| 11 | **The first public page was hard to read**: walls of text, badges and tables before anything happened. | Rebuilt around one question: the correct answer next to the wrong ones, with both checks filling in live (rules first, then the model), a click for the evidence sentence and scores, a box to type your own answer, and the benchmark as a chart. Same components in the local app. The owner still didn't like the look, so the visual design was handed to GPT Astra 6.2 (Codex CLI, high effort): an "Answer inspector" with a case index, a logic diagram of the two checks, and a denser evidence table. Claude reviewed its diff and re-ran every check before deploying. | `deploy/check_public_demo.mjs`, `.review/astra_ui_prompt.md` (the brief, kept out of git) |

**Still open from this round:** the sandbox cases were written inside the project (by the AI assistant), not by someone independent; both verifiers check one sentence at a time, so multi-hop claims are rejected and a number that describes something else gets through; the NLI model is a sandbox verifier only and is not yet part of the Claude pipeline.

- **Tests: 126 → 147.**
