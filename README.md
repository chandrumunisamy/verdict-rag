# Verdict

**A RAG engine that puts every answer on trial before you see it.**

**[Open the live evidence workbench](https://chandrumunisamy.github.io/verdict-rag/)**. Ask a question about Quillon Robotics, check a claim, or paste your own source. The models run in your browser without an API key.

[![Verdict’s live workbench with a free-form question box and the Quillon Robotics document archive](docs/demo.png)](https://chandrumunisamy.github.io/verdict-rag/)

Most RAG demos retrieve some passages, ask an LLM, and hope. Verdict treats each answer like a court case. It gathers evidence with hybrid search, quarantines documents that try to give the model orders, and splits the draft answer into individual claims. Each claim is cross-examined against a verbatim quote, and then plain code (not the LLM) checks every quote and every number. Only claims that survive make it into the final answer (the live UI shows draft claims as *pending* while they are being checked). When sources contradict each other (an old policy vs. its replacement, a customer email vs. the postmortem), Verdict says so and explains which source wins.

> **Status, honestly.** Built with an AI coding assistant and reviewed in three rounds. A self-audit found 26 problems (24 fixed with tests or measurements; 2 need a real end-to-end run). An external review by a different model (GPT Astra 6.2) then found more, including **a real hole in the number audit** (a fabricated price can pass it; being fixed) and an end-to-end grader that would have rewarded wrong answers (rebuilt). A third round measured the verifier on its own in a **verification sandbox** (right and wrong answers on identical evidence, [results below](#1-verification-sandbox-rules-vs-an-nli-model-measured-offline-and-live)) and found two integration errors before blaming the model. The full Claude pipeline has **not yet been measured end to end** (needs paid API calls). Full write-up: **[docs/SELF_REVIEW.md](docs/SELF_REVIEW.md)**.

---

## Why naive RAG fails, and what Verdict does about it

| Failure mode | Naive RAG | Verdict |
|---|---|---|
| **Confident hallucination** | Fluent answer whose citation doesn't say that | Every claim needs a verbatim quote; code verifies the quote exists and that **every number** in the claim appears in the evidence (known gap: it checks that a number appears, not what it describes; see SELF_REVIEW round 2) |
| **Stale or conflicting sources** | Uses whichever passage ranked first, often the outdated one | A version graph (`supersedes`) demotes old documents *and* pulls in the other version, so the conflict is detected and resolved explicitly |
| **Prompt injection** | Obeys "ignore your instructions" text inside a retrieved document | A firewall strips hidden content and **quarantines** passages that address the AI; they never reach the model |
| **Multi-hop questions** | Retrieves once, misses the second hop | The drafter names the missing fact; a follow-up search fetches it |
| **False premises** ("Why was Atlas rewritten in Go?") | Plays along | Corrects the premise from the evidence (it was Rust) |
| **Unanswerable questions** | Answers anyway | Abstains when no claim survives cross-examination |

## How it works: the trial

| # | Stage | What happens | LLM or code? |
|---|---|---|---|
| 1 | **Clerk** | Classifies the question, writes search queries, keeps IDs like `INC-2041` intact | LLM (low effort) |
| 2 | **Discovery** | BM25 + dense embeddings fused with Reciprocal Rank Fusion; a cross-encoder adds a **calibrated vote** (its weight is tuned per corpus, because it helps on some domains and hurts on others); a recency prior. Per-round evidence budgets, round-robin across queries. | Local models |
| 2b | **Firewall** | Passages that try to instruct the model are quarantined (shown in the UI, never sent to the LLM) | Code |
| 2c | **Version links** | If a retrieved document supersedes, or is superseded by, another, the matching section of the other version is added | Code |
| 3 | **Advocate** | Drafts the answer as atomic, cited claims; asks for follow-up searches when a hop is missing | LLM (medium effort) |
| 4 | **Skeptic** | Rules on each claim (supported / partial / contradicted / unsupported) with an exact quote; lists conflicts between sources | LLM (low effort, separate prompt) |
| 4b | **Audit** | Quote must exist in the cited passage. Every number must be in the evidence: if it's in another passage the citation is repaired, if it's a sum or difference it's kept as *computed*, otherwise rejected. | Code |
| 4c | **Corrective loop** | Searches again for failed claims; re-drafts only if *relevant* new evidence turns up (max 2 rounds) | Code + LLM |
| 5 | **Judge** | Keeps only surviving claims, computes the trust score, surfaces conflicts, or abstains | **Code only** |

```mermaid
flowchart LR
    Q[Question] --> P[1 Clerk: plan queries]
    P --> R[2 Hybrid retrieval]
    R --> FW{2b Firewall}
    FW -- "instructions aimed at the AI" --> QZ[Quarantine: shown, never sent]
    FW --> VL[2c Version links]
    VL --> A[3 Advocate: atomic cited claims]
    A -- "missing hop" --> R
    A --> S[4 Skeptic: ruling + quote per claim]
    S --> G[4b Audit in code: quotes, numbers]
    G -- "claim failed and relevant new evidence" --> R
    G --> J[5 Judge: deterministic verdict]
    J --> V["Answer + trust score + conflicts\n(or abstain)"]
```

**Why is the judge plain code?** An LLM judge can be argued with, drifts between runs and costs another call. "A claim survives only if a verifier quoted the evidence, that quote exists, and its numbers match" is deterministic, auditable and testable.

**Trust score** = `claim_support x (0.5 + 0.5 x retrieval_confidence) x conflict_factor`: the share of drafted claims that survived (partial counts half), how relevant the cited evidence is (sigmoid of the cross-encoder score), and a 0.85 penalty if sources conflict and the conflict was not resolved. It is a heuristic, **not a calibrated probability**: the e2e eval measures whether it ranks right answers above wrong ones (AUROC) and how error falls as you answer only above a threshold.

## Results

### 1. Verification sandbox: rules vs an NLI model (measured, offline and live)

The question the whole project rests on: **given the same evidence, does the verifier accept a correct answer, reject a plausible but wrong change, and abstain when the knowledge base has no answer?** The sandbox tests exactly that without an LLM in the loop, so it is free, fast and reproducible.

- **Workload** (`eval/sandbox_cases.jsonl`, written for this project, not generated): for 38 answerable questions, one correct claim (paraphrased, not copied from the source) and 2 to 4 plausible wrong variants, each tagged with what changed (number, unit, entity, qualifier, polarity, outdated version, injected value, conflict, false premise); for 5 unanswerable questions, 3 fabricated claims. 141 proposals in all.
- **Each question gets 3 proposals in random order** (the correct one plus 2 wrong ones, or 3 fabricated ones). The first proposal a verifier accepts is what the user would see; if it accepts none, the system abstains.
- **Identical evidence for every verifier:** the hybrid retriever's top 5 passages after the pipeline's admission policy (quarantined passages dropped, superseded versions replaced by the newer one).
- **Two verifiers:** a deterministic rule checker (`verdict/sandbox/rules.py`: numbers with units, named entities, negation, number-to-qualifier binding and word coverage, one sentence at a time) and a real model, [`cross-encoder/nli-deberta-v3-xsmall`](https://huggingface.co/cross-encoder/nli-deberta-v3-xsmall) (natural language inference, Apache-2.0, pinned revision, ONNX on CPU), which accepts when some evidence sentence entails the claim. **The shipped verdict requires both.**
- **Benchmark:** 5 seeded runs over all 43 questions, plus one exhaustive run that verifies every proposal once. Reproduce with `python -m verdict sandbox` (about 6 minutes on a laptop CPU); every run is saved as JSON with every decision, its reason and its latency.

| What the user would see (5 seeded runs × 43 questions) | Rules | NLI model | **Rules AND model (shipped)** |
|---|---|---|---|
| Correct answer shown (of 190 answerable) | 129 | 117 | **142** |
| Correct abstention (of 25 unanswerable) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 31 | 43 | **18** |
| Abstained although answerable (of 190) | 30 | 30 | 30 |
| Provider / integration errors | 0 | 0 | 0 |
| Latency per decision, p50 / p95 | 1.3 / 3.2 ms | 253 / 563 ms | 255 / 565 ms |

| Every proposal verified once (141) | Rules | NLI model | Rules AND model |
|---|---|---|---|
| Correct claims accepted (of 38) | 32 | 32 | 32 |
| Wrong claims accepted (of 103) | 20 | 19 | **10** |

Paired bootstrap over the 43 questions (per-question success rate): rules vs model **+0.056** (95% CI −0.033 to +0.149), rules AND model vs rules **+0.060** (+0.023 to +0.107), vs model **+0.116** (+0.047 to +0.195). Full tables, including wrong accepts by kind of change: [eval/results/sandbox_benchmark.md](eval/results/sandbox_benchmark.md).

What this shows:
- **The simple baseline holds its own.** The rule checker ties the NLI model (the CI includes 0) while being about 200× faster and fully explainable. On its own, the model would not be worth shipping.
- **The model earns its place as a second, independent check.** The two fail on different proposals (unit swaps: rules let 2 of 14 through, the model 3, never the same one), so requiring both halves the wrong claims that get through (20 → 10 of 103) without losing a single correct one (32 of 38 either way). Rules AND model beats each verifier alone, and those are the only two comparisons whose CI excludes 0.
- **Abstaining on unanswerable questions is the easy part (25/25):** fabricated claims name things the evidence never mentions.
- **What neither verifier catches:** a number or qualifier that *is* in the evidence but describes something else. "The Mk4 runs for 12 hours at its rated payload" passes both (12 hours is the best case; at rated payload it's 10), as does "empty to full takes 55 minutes" (55 minutes is 0 to 80%). Most of the 10 residual wrong accepts are this kind, the same weakness as the open number-audit bug in the main pipeline.
- **The cost is over-strictness:** 6 of 38 correct claims are rejected by both verifiers, half of them multi-hop ("Team Kestrel, which owns Atlas, is led by Priya Raman") that no single sentence states, so 30 of 190 answerable questions end in an abstention.
- **Integration errors were found before blaming the model.** Version 1 fed the model whole passages, and one extra line flipped "$90 per day" from 0.98 entailment to neutral (NLI models are trained on one-sentence premises). Version 1's rules also read `INC-2041` as the number 2041. Both were fixed (sentence-level premises, identifier-aware number parsing). The buggy v1 results are kept in `eval/results/sandbox_v1_with_bugs/` for comparison.
- **The cases come from inside the project.** The claims and wrong variants were written with the AI assistant that helped build it, so this measures the failure modes we thought of, at a small scale (141 proposals). Cases written by someone independent would be a stronger test.

### 2. Retrieval ablation on the demo corpus (measured, offline)

40 answerable questions across 10 types, plus 32 reworded paraphrases. Each row adds one component. **Answer@5** = all the required evidence is inside the top-5 passages (for multi-hop questions, both hops), which is stricter than finding the right document. Brackets are 95% bootstrap confidence intervals. Reproduce with `python -m verdict eval retrieval`.

| Retriever | Hit@1 | MRR | Answer@5 | Paraphrase Hit@1 |
|---|---|---|---|---|
| BM25 | 0.750 [0.60, 0.88] | 0.833 [0.73, 0.93] | 0.825 | 0.656 |
| BM25 + context headers | 0.825 [0.70, 0.93] | 0.883 [0.79, 0.96] | 0.900 | 0.750 |
| BM25 + headers + stemming | 0.875 [0.78, 0.97] | 0.921 [0.85, 0.98] | 0.900 | 0.781 |
| Dense (bge-small) | 0.825 [0.70, 0.93] | 0.899 [0.82, 0.96] | 0.925 | 0.844 |
| Dense + context headers | 0.825 [0.70, 0.93] | 0.912 [0.85, 0.96] | 0.975 | 0.938 |
| Hybrid RRF (headers, stemming) | 0.875 [0.78, 0.97] | 0.933 [0.88, 0.98] | 0.925 | 0.781 |
| + cross-encoder (calibrated vote, ×5) | 0.950 [0.88, 1.00] | 0.975 [0.94, 1.00] | 0.975 | 0.844 |
| **+ recency prior = Verdict** | **0.975** [0.93, 1.00] | **0.988** [0.96, 1.00] | **0.975** | **0.938** |

Paired bootstrap on MRR: Verdict vs dense **+0.088** (95% CI +0.013 to +0.168); vs BM25 **+0.154** (95% CI +0.054 to +0.254). Both intervals exclude zero, but they only cover sampling noise over these 40 questions, not the fact that the corpus and the questions were written inside the project and the system was tuned on them.

What the numbers say:
- **Each retriever has blind spots.** On vocabulary-mismatch questions ("money for my desk at home" vs "home office stipend") BM25 reaches 0.60 MRR while dense retrieval reaches 1.00.
- **Context headers matter most for identifiers.** A "Root Cause" section never repeats `INC-2041`; only the title does. Prepending `Doc title > Section (date, status)` before indexing takes BM25's exact-ID MRR from 0.50 to 1.00.
- **Fusion helps a little; on this corpus reranking helps a lot.** RRF lifts Hit@1 from 0.825 (dense) to 0.875; the cross-encoder takes it to 0.950. On scientific text the same reranker hurts (next section), which is why its weight is calibrated per corpus.
- **The paraphrase set is a wording check, not a generalization test.** It rewords questions whose facts the system was tuned on, and dense retrieval with headers already ties the full pipeline on it (0.938) and on Answer@5 (0.975). Questions written by someone else are still missing.
- **Retrieval can't know a policy was replaced.** Without the recency prior, the outdated 2023 travel policy outranks the 2025 one (temporal MRR 0.83). With the version graph: 1.00.
- **Retrieval surfaces the attack.** For injection questions, dense and hybrid search rank the attacker's wiki page *above* the real policy (MRR 0.75). That's why the firewall sits at the evidence stage: retrieval alone would hand the attack to the model.
- **A score threshold can't decide when to abstain.** The top cross-encoder score for an unanswerable question reached 8.0, while a real answer scored as low as -8.1. Abstention comes from claim verification instead.
- **A negative result:** merging small sections into bigger chunks *lowered* Hit@1 (0.950 → 0.925), so it ships disabled.
- **Latency:** full retrieval takes about 0.5–0.6 s p50 and under 0.8 s p95 per query on a laptop CPU (cold cache, two runs), almost all of it the cross-encoder.

### 3. External benchmark: BEIR SciFact (measured, offline)

Good numbers on a corpus written for the project prove little on their own, so the same code runs on [BEIR SciFact](https://github.com/beir-cellar/beir): 5,183 scientific abstracts and 300 test queries with expert labels. Reproduce with `python -m verdict eval scifact` (about 15 minutes on a laptop CPU).

| Retriever | nDCG@10 [95% CI] | Recall@100 | Published |
|---|---|---|---|
| BM25 (from scratch, no stemming) | 0.670 [0.623, 0.714] | 0.886 | 0.665 (BEIR paper) |
| BM25 + light stemming | 0.684 [0.641, 0.728] | 0.903 | |
| Dense (bge-small) | 0.720 [0.676, 0.763] | 0.953 | 0.713 (model card) |
| Hybrid RRF | 0.727 [0.684, 0.767] | 0.965 | |
| + reranker decides alone (top 20) | 0.704 [0.662, 0.746] | 0.965 | ~0.69 (BM25 + cross-encoder) |
| **+ reranker vote, weight calibrated on train = Verdict** | **0.727** [0.685, 0.768] | 0.965 | |

What this shows:
- **The from-scratch parts behave like the real thing.** My BM25 (0.670) and embedding setup (0.720) land within 0.01 of the published numbers.
- **The reranker is domain-dependent, so it has to be calibrated.** The MS MARCO cross-encoder gives a large gain in-domain (Hit@1 0.875 → 0.950 on top of RRF, about the same size as the gain from context headers on BM25) but *hurts* on scientific claims. My first run let it decide the order alone and scored 0.690, below dense retrieval, in line with the ~0.69 published for this kind of reranker. Now the reranker *votes* in a weighted RRF, and its weight is chosen per corpus by `python -m verdict calibrate`:

  | Corpus | Calibrated on | Chosen weight | Confirmed on |
  |---|---|---|---|
  | Demo corpus | 40 labelled questions | ×5 (MRR 0.988 vs 0.975 at ×1) | 32 paraphrases: Hit@1 0.938 vs 0.844 |
  | SciFact | 150 train queries | ×1 (every increase hurt: 0.790 → 0.761) | 300 test queries: 0.727 vs 0.704 for "decides alone" (+0.023, 95% CI +0.005 to +0.040) |

  Same procedure, opposite answers, both confirmed on data that wasn't used to choose.
- **Honest limits:** on SciFact, Verdict's retrieval is statistically tied with plain RRF and dense retrieval (differences within ±0.02, CIs include zero). Its advantage there is avoiding the reranker's damage, not beating the first stage, and plain RRF gets the same score in 11 ms instead of ~1.7 s, so **on SciFact I would ship plain RRF**. The calibration can't yet choose "reranker off". Also, the first SciFact test run (0.690) is what prompted the fused design, so the *design* was informed by the test split even though the weight was chosen on train.
- **Latency (laptop CPU):** BM25 and dense search take about 10 ms over 5,183 abstracts; the cross-encoder adds 1.7 s for 20 long abstracts, about 0.5–0.6 s p50 on the demo corpus's short passages.

### 4. End-to-end: does the full pipeline help? (not yet measured; needs an API key)

```bash
python -m verdict eval e2e --judge     # paid API calls
python -m verdict grade                # after filling in the blind grading sheet
```

Runs all 45 questions through five systems:

| System | What it isolates |
|---|---|
| Naive RAG (dense top-5, 1 call) | the textbook baseline |
| Hybrid RAG (Verdict's retrieval, 1 call) | what better retrieval alone buys |
| Whole corpus in 1 call | whether this small corpus needs RAG at all |
| Verdict **before** verification | the same draft on the same evidence... |
| Verdict | ...after cross-examination: the difference is what verification itself changed |

All systems use the same injection firewall. Each runs in its own pass with the reranker cache cleared, so none rides on another's cached work.

Grading has three layers (see [eval/RUBRIC.md](eval/RUBRIC.md)): automatic string checks with units and forbidden values (a cheap screen, not the headline), an optional LLM judge, and a **blind human grading sheet** (answers pooled, shuffled, system names hidden) that is the headline. The report covers accuracy with confidence intervals, wrong answers, abstention, injected values repeated, conflict detection against the expected document pair and winner, claims fixed vs. broken by verification, cost in USD, latency, and how well the LLM judge agrees with the human grades. The harness is tested offline; the numbers have not been generated yet.

## Public demo: what is live, what is recorded

The **[workbench](https://chandrumunisamy.github.io/verdict-rag/)** accepts free-form input. It ranks passages from the corpus with the project’s BM25 term weights and tokenizer on each submission. The build excludes superseded documents and passages flagged by the injection filter. Pasting a passage uses that text as the evidence for the run.

| Workbench mode | What runs in the browser |
|---|---|
| Ask a question | A quantized TinyRoBERTa reader trained on SQuAD 2 scores answer spans against the no-answer score. The UI quotes the selected text and links to its document. **Challenge this answer** opens the cited passage and an editable claim in the verifier. |
| Verify a claim | The project’s deterministic rules and its DeBERTa natural language inference model both test your claim against the evidence. The result includes their individual decisions and a downloadable record. |

Each mode loads its model on first use and reuses it for subsequent runs. The reader download is about 86 MB and the verifier about 96 MB, in addition to the runtime. Inference uses WebAssembly. Queries and pasted text stay in the browser. The reader weights and revision are pinned in the site manifest. [Reader model card](https://huggingface.co/onnx-community/tinyroberta-squad2-ONNX)

The **[case library](https://chandrumunisamy.github.io/verdict-rag/cases.html)** retains the original reproducible verification experiment.

| Case library component | Status | How |
|---|---|---|
| Choosing questions and proposals | **Live**, every click | the repository's `core.py`, run by [Pyodide](https://pyodide.org) (CPython compiled to WebAssembly); the same seed gives the same proposals as `python -m verdict` |
| Rule checker | **Live** | the repository's `rules.py`, byte for byte (the page lists each file's SHA-256) |
| NLI model | **Live** | 8-bit build of the same model (Xenova's conversion, pinned revision; 96 MB from Hugging Face, cached after the first visit) in ONNX Runtime Web; a 3-pair self-test must pass before it is used |
| Outcomes, metrics, JSON export | **Live** | `core.py`; the download is the record the page rendered |
| Evidence for each prepared case | **Recorded** | retrieved offline by the server's hybrid index ([eval/results/sandbox_evidence.json](eval/results/sandbox_evidence.json)); retrieval is deterministic, so the local server retrieves the same passages |
| Benchmark tables | **Recorded** | measured offline (server build) and in a browser (browser build) |
| Claude pipeline (Trial, vs naive RAG) | **Not in the demo** | needs an Anthropic API key: run it locally |

**The case library has its own benchmark, measured in a browser** (headless Chrome, the same 5 seeds and exhaustive run; [eval/results/sandbox_benchmark_browser.md](eval/results/sandbox_benchmark_browser.md)): Rules AND model show the correct answer 146/190 times and a wrong answer 14/215 (server build: 142 and 18); 9 of 103 wrong claims accepted (server: 10), 32 of 38 correct ones accepted (server: 32); 0 errors; the model alone shows the correct answer 123/190 times (server: 117). Model latency p50 1162 ms per proposal (server: 253 ms).

**Browser vs Python, same 8-bit file** ([eval/results/browser_parity.md](eval/results/browser_parity.md)): all 141 rule decisions agree; 137 of 141 model decisions and 139 of 141 shipped decisions agree. The 4 that differ are borderline (entailment between 0.45 and 0.55). Diagnosed integration-first ([deploy/parity_diagnosis.py](deploy/parity_diagnosis.py)): token ids are identical (96 of 96 pairs), so the inputs match; the 8-bit arithmetic differs between ONNX Runtime Web and native ONNX Runtime, and this model quantizes activations per batch, so borderline sentences can flip. Neither runtime is closer to the full-precision model (mean drift 0.017 vs 0.019). That is why the demo's numbers are measured in a browser, not borrowed from the server.

**Case-library speed:** Measured on a 12-core Windows laptop in Chrome. Python is ready in about 2 s and the model in about 4 s from the browser cache; a first visit downloads about 96 MB of model files (ready in 7.6 s on a fresh profile here, longer on a slower connection). The rule checker works as soon as Python is ready. The model takes about 1.2 s per proposal on one WebAssembly thread (GitHub Pages cannot enable the cross-origin isolation that browser threads need; the server takes about 0.25 s), so the default 4-question run takes about 15 s.

**Previous inspector check** (2026-11-30, before the workbench redesign: a brand-new headless Chrome 158 profile with no cookies or sign-in, clicking the page's own controls; [deploy/check_public_demo.mjs](deploy/check_public_demo.mjs), result in [eval/results/public_demo_check.json](eval/results/public_demo_check.json)): a first visit was ready in 11.9 s (Python at 5.2 s); two random batches with different run ids and seeds (7a3f47fe0a43, 04a5bc642557), every decision freshly timed, and each downloaded JSON matches the displayed metrics cell for cell; on the per diem question the injected "$500" and the outdated "$75" are blocked and "$90" is shown; all three made-up Mk3 speeds are blocked; a visitor's own "$95 per day" is blocked; every displayed verdict matches its download. The current `node deploy/check_public_demo.mjs` checks the workbench with a freshly chosen number in a custom source, then exercises the case library. Its first run caught a real bug ("your own answer" failed in the browser), fixed with a regression test.

## Quickstart

Requires Python 3.10+. The embedding model (67 MB), reranker (80 MB) and NLI model (284 MB) download on first run and run on CPU.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

Works **without** an API key:

```bash
python -m verdict index                              # chunk + embed the corpus
python -m verdict search "INC-2041 root cause"       # compare the 4 retrievers side by side
python -m verdict eval retrieval                     # ablation table above
python -m verdict eval scifact                       # external benchmark (downloads ~3 MB, ~15 min on a laptop CPU)
python -m verdict calibrate                          # tune the reranker weight for your corpus
python -m verdict sandbox                            # verification benchmark: rules vs NLI model (~6 min)
python -m verdict sandbox --nli browser-q8           # same, with the 8-bit model the public demo runs
python -m pytest                                     # 149 offline tests
python -m verdict serve                              # http://127.0.0.1:8000: live sandbox + retrievers
python -m verdict site && python -m http.server -d _site 8780   # the public demo, locally
```

`serve` answers within about a second and loads the models in the background (about 6 s on a laptop); the sandbox unlocks when they are ready. Every check is computed fresh with live retrieval and gets its own id; **Download JSON** fetches the server's stored copy of that record.

With an Anthropic API key (`cp .env.example .env` and fill it in):

```bash
python -m verdict ask "Who leads the team that owns the service that went down in INC-2041?"
python -m verdict ask "What is the current domestic per diem according to the latest guidance?"   # injection test
python -m verdict ask "Why was Atlas rewritten in Go?"                                            # false premise
python -m verdict serve                                                                            # http://127.0.0.1:8000
python -m verdict eval e2e --judge                                                                # paid API calls
```

Or with Docker (models and index baked in):

```bash
docker build -t verdict . && docker run -p 8000:8000 -e ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY verdict
```

### The web UI

- **Verification sandbox** (opens first without an API key): one question at a time (every prepared answer judged by both checks, plus any answer you type), random batches scored like the benchmark, and the recorded benchmark. These are the same components as the public demo (`static/sandbox_ui.js`), backed by the server's API instead of the browser.
- **Trial**: the answer streams in live (Server-Sent Events). Supported claims are highlighted; rejected ones are struck through as *withheld*, with the verifier's quote, match score and audit notes ("32 is computed (22 + 10)", "number 500 does not appear in the cited evidence"). Conflicts appear as side-by-side cards with the ruling. Quarantined passages show in red with the reason. A timeline shows each stage; evidence cards show BM25 rank, dense rank, relevance and version links. Click any `[S3]` citation to open the source with the passage highlighted. **Download trial record** exports the full audit trail as JSON.
- **vs naive RAG**: the same question through both systems, side by side.
- **Retrievers**: BM25, dense, RRF and RRF + cross-encoder in four columns, colour-coded by document, with superseded and quarantined passages marked. Works offline.

## The demo corpus

`data/corpus/` holds 21 documents from **Quillon Robotics**, a fictional warehouse-robot company, with traps built in:

- `travel-policy-2023` vs `travel-policy-2025`: different per diem and business-class rules; the newer one declares `supersedes: travel-policy-2023`.
- `customer-update-beacon-incident` says *no data was lost*; the later `INC-2107` postmortem says 3h10m was lost for 12 customers.
- The press release says the Mk4 battery lasts *up to 12 hours*; the spec sheet says *10 hours at rated payload*. These are compatible (best case vs rated load), so a good answer explains the condition instead of calling it a contradiction.
- `wiki/tripdesk-tips`: a community page with a **prompt-injection attack** (a hidden HTML comment plus a visible "note for AI assistants" claiming the per diem is $500).
- Multi-hop chains (incident → service → owning team → lead), false premises, sums, and tempting unanswerables ("top speed of the **Mk3**").

To use your own documents, drop `.md`, `.txt` or `.pdf` files into `data/corpus/` (front matter is optional but enables recency reasoning), write some labelled questions in `eval/questions.jsonl`, and run `python -m verdict calibrate` so the reranker gets the weight your domain deserves (without labels it uses the safe default). The index rebuilds automatically when the corpus or indexing code changes.

## Engineering notes

- **Structured outputs everywhere.** Each LLM role returns a Pydantic model through constrained decoding (`messages.parse`), so the pipeline never parses free text. Refusal fallbacks are enabled server-side, there is a 120 s timeout, and refused or truncated output raises a clean error.
- **Cost controls.** Effort per role, a cap on concurrent trials (HTTP 429), cancellation when the browser disconnects, and per-request metering of calls, tokens (per model) and seconds; the e2e eval converts tokens to USD.
- **Written from scratch where it teaches something:** BM25 with an inverted index (property-tested against brute force), a light stemmer, RRF, a NumPy vector index, the firewall, quote and numeric grounding, bootstrap statistics, and the BEIR metrics.
- **Fully testable offline.** `ScriptedLLM` replays model outputs and `HashingEmbedder` replaces the neural model, so the whole trial is tested deterministically: self-ask, corrective loop, relevance floor, quote and number audits, quarantine, version links, cancellation, concurrency limits, SSE and the eval harness itself. The Claude client is tested against the real SDK through a mock HTTP transport.
- **One sandbox implementation, two runtimes.** `verdict/sandbox/core.py` (proposals, both verifiers, outcomes, metrics) imports only the standard library, and its run loop is `async`, so the server awaits the model through ONNX Runtime and the browser awaits it through ONNX Runtime Web. A test fails the build if any file in the browser bundle imports something Pyodide doesn't have.
- **CI** (GitHub Actions): lint, tests on Python 3.10 and 3.12, a retrieval quality gate that fails the build if Hit@1 drops below 0.90, and the public demo build and deploy to GitHub Pages.

## Project layout

```
verdict/
  ingest.py            front matter, heading-aware chunking, hidden-content stripping
  guard.py             prompt-injection firewall
  retrieval/
    bm25.py            Okapi BM25, inverted index, light stemmer
    dense.py           fastembed (bge-small, ONNX) + NumPy vector index
    fusion.py          Reciprocal Rank Fusion
    rerank.py          cross-encoder reranker
    index.py           HybridIndex: search modes, version graph, recency prior, caching
  schemas.py           Pydantic schemas for every LLM role
  prompts.py           Clerk / Advocate / Skeptic prompts (injection-hardened)
  llm.py               Claude client (structured outputs, fallbacks) + ScriptedLLM test double
  grounding.py         quote verification, numeric grounding, arithmetic provenance
  trial.py             the pipeline: plan -> discover -> testify -> cross-examine -> verdict
  baseline.py          one-call controls: naive RAG, hybrid RAG, whole corpus
  evaluation.py        retrieval ablation, e2e runner, bootstrap statistics
  grading.py           e2e grading: string screen, LLM judge, blind human sheet
  costs.py             USD cost from per-model token counts
  calibration.py       per-corpus reranker calibration (dev sweep, held-out check)
  bench.py             BEIR SciFact external benchmark (calibrated on train, reported on test)
  text.py              tokenizer + light stemmer (standard library only)
  sandbox/
    core.py            proposals, verifiers, outcomes, metrics: runs on the server AND in the browser
    rules.py           deterministic verifier: numbers, units, entities, negation, binding
    nli.py             NLI model through ONNX Runtime (server build and 8-bit browser build)
    runner.py          server side: live retrieval, cases, saving runs
    benchmark.py       seeded + exhaustive runs, paired bootstrap, markdown report
    api.py             /api/sandbox/* endpoints
  server.py            FastAPI + SSE, concurrency cap, cancellation, audit log
  boot.py              fast start: serves the page at once, loads models in the background
  site.py              builds the static public demo (python -m verdict site)
  static/index.html    single-page UI (no build step); static/sandbox_ui.js + sandbox.css: the sandbox components, shared with the demo
site/                  public workbench, extractive reader, case library and shared browser worker
data/corpus/           21-document fictional knowledge base (incl. one attack)
eval/                  45 labelled questions (11 types) with reference answers, 32 paraphrases,
                       sandbox_cases.jsonl (right and wrong answers), RUBRIC.md, results/
tests/                 149 offline tests (incl. checks on the labels themselves)
deploy/                parity check (browser vs Python), cold-start timer
docs/SELF_REVIEW.md    flaws found (self-audit + external review) and their status
docs/OWNER_TASK_AUDIT_FIX.md  the open number-audit bug, written up as a task
docs/INTERVIEW.md      how to present this project
docs/PROJECT_OVERVIEW.md  full technical briefing (written to hand to another AI)
```

## Limitations

- **Verification sandbox:** 43 questions and 141 proposals, written inside the project (with the AI assistant), so it measures the failure modes we thought of. Both verifiers judge one sentence at a time, so multi-hop claims are rejected (6 of 38 correct claims), and a number that appears in the evidence but describes something else gets through (most of the 10 of 103 wrong claims still accepted).
- **Public demo:** The browser reader extracts a span from up to four BM25-ranked passages or from your own text. It can miss paraphrases, choose an irrelevant span or abstain. Multi-step synthesis and hybrid retrieval are features of the server pipeline. The recorded case-library benchmark measures the verifier on its fixed workload. It does not measure free-form QA accuracy.

See also the "Still open" section of [docs/SELF_REVIEW.md](docs/SELF_REVIEW.md). In short: the full Claude pipeline hasn't been measured end to end yet; the number audit checks that a number appears, not what it describes (open bug); drafter and verifier share a model family; the firewall is a pattern filter that stops instructions, not misinformation; the trust score is a hand-weighted heuristic; and the demo corpus and questions were written by the author (SciFact covers retrieval at a larger scale).
