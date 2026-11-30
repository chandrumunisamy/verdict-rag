# Verdict: project overview (written for an AI assistant)

> **How to use this document:** it is a complete, self-contained briefing on the Verdict project. Read it fully before answering questions, writing code, preparing interview answers or editing documentation for this project. Section 14 lists the rules for working on it. All numbers below were measured; where something has *not* been measured, it says so.

---

## 1. One-paragraph summary

**Verdict is a retrieval-augmented generation (RAG) question-answering system that verifies every claim before showing it to the user.** It answers questions about a document collection: hybrid search finds evidence, one LLM drafts the answer as small cited claims, a second LLM call fact-checks each claim against an exact quote, and plain Python code audits the fact-checker (the quote must exist, every number must appear in the evidence). Only claims that survive make it into the final answer (the live UI shows draft claims as "pending" while they are checked). Otherwise it abstains ("I could not find verified evidence"). It also detects contradictions between sources (an old policy vs. a new one, a customer email vs. a postmortem), blocks prompt-injection attacks hidden in documents, and reports a trust score. The metaphor is a court trial: every answer is "put on trial" before the verdict.

## 2. Context and current status

| | |
|---|---|
| Purpose | A portfolio project to show in job interviews (AI/ML engineering). It has to be impressive *and* easy to explain. |
| Owner | A single developer (the user). Most code and docs were written by an AI coding assistant (Claude) at the owner's direction; the owner is expected to be able to explain and defend all of it. |
| Language / stack | Python 3.10+ (developed on 3.12, Windows), FastAPI, NumPy, fastembed (ONNX, CPU), Anthropic SDK (Claude), Pydantic. |
| LLM | Claude via the Anthropic API, default model `claude-opus-5-5` for both drafting and verification (configurable). |
| Version | v2, reviewed twice (`docs/SELF_REVIEW.md`): a self-audit (26 issues; 24 fixed, 2 need a real e2e run) and an external review by GPT Astra 6.2 (verdict: worth improving; 9 findings, see section 13). |
| Tests | 149 offline tests (no API key or model download needed; includes checks on the eval labels themselves), ruff lint clean. |
| Public demo | **https://chandrumunisamy.github.io/verdict-rag/** (GitHub Pages, free, always on). The workbench searches the corpus live with BM25 and runs extractive QA or rules plus NLI on free-form input. Visitors can also paste their own source. The separate case library uses recorded evidence and benchmark tables. Source: https://github.com/chandrumunisamy/verdict-rag (MIT). |
| **Not yet done** | **No Anthropic API key has been configured, so the Claude-powered pipeline and the end-to-end evaluation (`python -m verdict eval e2e`) have never run against the real API.** Measured so far: retrieval (offline) and the verifier on its own (the verification sandbox, section 9a); the full Claude pipeline is not measured end to end. **Known open bug** (assigned to the owner, see `docs/OWNER_TASK_AUDIT_FIX.md`): the number audit checks that a number appears in the evidence, not what it describes, and counts the verifier's own quote as evidence. |

## 3. The problem it solves

Naive RAG (embed the question, take the top-k passages, ask the LLM once) fails in predictable ways. Verdict addresses each one:

| Failure mode of naive RAG | Verdict's answer |
|---|---|
| Confident hallucination: a fluent answer whose citation doesn't support it | Claim-level verification with verbatim quotes, audited in code |
| Wrong numbers ("$75" instead of "$90") | Every number in a claim must appear in its evidence |
| Stale or conflicting sources | Version graph from document metadata; conflicts detected and explained |
| Prompt injection inside documents | Firewall quarantines passages that try to instruct the model |
| Multi-hop questions ("who leads the team that owns the service that failed?") | The drafter requests follow-up searches (self-ask loop) |
| False premises ("Why was Atlas rewritten in Go?") | Drafter is told to correct the premise from evidence |
| Unanswerable questions | Abstains when no claim survives verification |

## 4. Architecture: the "trial" pipeline

```
question
  │
  ▼
1. PLAN (Clerk, LLM, low effort) ── classify intent, write 1-3 search queries (+ the raw question)
  │
  ▼
2. DISCOVERY (local models, no API)
     hybrid retrieval per query:  BM25 ─┐
                                        ├─► Reciprocal Rank Fusion ─► cross-encoder vote (calibrated weight) ─► recency prior
                                 dense ─┘
     + FIREWALL: passages flagged as prompt injection are quarantined (shown in UI, never sent to the LLM)
     + VERSION LINKS: if a doc supersedes / is superseded by another, the matching section of the other version is added
     → evidence pool with stable ids S1, S2, ... (per-round budget: 8 initial, +4 per later round, max 16)
  │
  ▼
3. TESTIMONY (Advocate, LLM, medium effort) ── answer as atomic claims, each citing evidence ids;
  │                                             may return follow_up_queries ──► back to DISCOVERY (self-ask)
  ▼
4. CROSS-EXAMINATION (Skeptic, LLM, low effort, separate prompt)
     per claim: supported | partially_supported | contradicted | unsupported + exact quote + source id
     + list of conflicts between sources, with the authoritative source chosen
  │
  ├─► 4b. AUDIT (code): quote must exist in the cited passage; numbers must appear in the evidence
  │
  ├─► 4c. CORRECTIVE LOOP: failed claims are searched again; re-draft only if *relevant* new evidence appears
  │        (max 2 extra rounds in total for 3+4)
  ▼
5. VERDICT (Judge, plain code, no LLM) ── keep surviving claims, compute trust score, attach conflicts, or abstain
```

Every stage emits an event. The web UI streams them live (Server-Sent Events), and every finished trial is written to an audit log.

### Stage details

**1. Plan** (`trial.py`, prompt `PLANNER` in `prompts.py`). Structured output `QueryPlan {intent: lookup|multi_hop|comparison|not_a_question, search_queries[], reasoning}`. The raw question is always added as a query. If the planner says `not_a_question`, the code checks the corpus first: if the best passage scores ≥ 0 (cross-encoder logit), the planner is overridden and the question is treated as a lookup.

**2. Discovery** (`retrieval/`, `trial.py::_gather`):
- Per-round budget with **round-robin across queries** (every query's best passage before any query's second best).
- Later rounds (follow-up / corrective) only admit passages with cross-encoder score ≥ 0 (`followup_min_score`). Measured separation: real follow-up targets scored +6 to +8, junk below 0.
- **Firewall** (`guard.py`): at ingestion, hidden HTML comments are stripped, and passages matching injection patterns (e.g. "ignore previous instructions", "note to AI assistants", "system prompt") get `metadata["injection_risk"]`. Such passages are quarantined by `EvidencePool.admit`.
- **Version links:** see section 5.

**3. Testimony** (prompt `ADVOCATE`). Structured output `Draft {answerable, claims[{text, source_ids}], follow_up_queries[]}`. Rules: atomic claims, cite only passages that state the fact, no outside knowledge, correct false premises, prefer authoritative/newer sources and mention the disagreement, state the inputs of any calculation as separate claims.

**4. Cross-examination** (prompt `SKEPTIC`, `role="verifier"`). Structured output `CrossExamination {checks[{claim_index, verdict, source_id, quote, explanation}], conflicts[{topic, source_a, statement_a, source_b, statement_b, preferred_source, resolution}]}`. The Skeptic never sees the Advocate's reasoning, only its claims and the evidence.

**4b. Audit in code** (`trial.py::_ground`, `grounding.py`):
- Claim-index convention detected (1-based expected, 0-based tolerated).
- Citations to non-existent evidence ids are removed and noted.
- **Quote check:** `quote_support()` normalizes text; an exact phrase match on word boundaries scores 1.0. Quotes of 4+ words may instead match on word trigrams (threshold 0.6). Short quotes must be contiguous. A failed quote turns the verdict into `unsupported`.
- **Citation repair:** if the quote comes from a different passage than the one cited, that passage is added to the citations.
- **Numeric grounding:** every number in a kept claim must appear in the quote or cited passages ("$2,400" = "2400", "ten" = "10"). If the number is in another evidence passage, the citation is repaired. If it is the sum or difference of two evidence numbers, the claim is downgraded to `partially_supported` with a note like "32 is computed (22 + 10)". Otherwise the claim is rejected. Only + and − are allowed, to avoid coincidental "explanations".

**5. Verdict** (`trial.py::_verdict`, code only). The answer is the kept claims joined with their citations. Abstains if none survive.

**Trust score** = `100 × claim_support × (0.5 + 0.5 × retrieval_confidence) × conflict_factor`:
- `claim_support` = (supported + 0.5 × partial) / claims drafted
- `retrieval_confidence` = sigmoid(best cross-encoder logit among cited passages)
- `conflict_factor` = 0.85 if a source conflict was left unresolved, else 1.0

Labels: ≥ 75 high, ≥ 45 medium, else low; "abstained" when nothing survives. The weights are hand-set (not yet fitted).

## 5. Retrieval in detail

| Component | Implementation | Why |
|---|---|---|
| Chunking (`ingest.py`) | Markdown-heading-aware; whole paragraphs packed up to 160 words, with a 30-word overlap only when a section is too long for one chunk; YAML-like front matter parsed (title, doc_id, effective_date, status, supersedes, owner); PDF and TXT supported | Each chunk belongs to one section |
| Contextual headers | Each chunk is indexed as `Doc title > Section (effective DATE, STATUS)` + text | IDs like `INC-2041` often appear only in titles; this took BM25 exact-ID MRR from 0.50 to 1.00 |
| BM25 (`retrieval/bm25.py`) | From scratch, inverted index (postings lists), k1 = 1.5, b = 0.75, Lucene-style IDF; tokenizer keeps compounds (`inc-2041`) and their parts; conservative light stemmer | Exact-token matching; property-tested against brute force |
| Dense (`retrieval/dense.py`) | `BAAI/bge-small-en-v1.5` (384-d) via fastembed/ONNX on CPU; normalized vectors in a NumPy matrix; batched embedding (32 per batch) | Semantic matching (synonyms, paraphrases) |
| Fusion (`retrieval/fusion.py`) | Weighted Reciprocal Rank Fusion, k = 60, top 20 from each retriever | Combines ranks without fragile score normalization |
| Reranker (`retrieval/rerank.py`) | `Xenova/ms-marco-MiniLM-L-6-v2` cross-encoder on the top 20 fused results, with a bounded score cache | More accurate relevance, but domain-dependent (see below) |
| Rerank strategy | `fuse` (default): the cross-encoder's ranking is one more *weighted vote* in RRF alongside the first-stage ranking. `replace`: the cross-encoder decides alone | A wrong-domain reranker can't overrule the first stage |
| **Reranker calibration** (`calibration.py`) | `python -m verdict calibrate` sweeps vote weight ×1/×2/×3/×5 and "replace" on labelled questions (MRR), checks held-out paraphrases, prefers the more conservative option on ties, saves to `data/corpus/verdict.settings.json` | The reranker helps on the demo corpus but hurts on scientific text. Demo corpus → ×5; SciFact (train split) → ×1 |
| Recency prior | Superseded documents get −2.0 on the cross-encoder logit; in fuse mode they also move below fresh documents in the first-stage vote | Temporal MRR 0.83 → 1.00 |
| Version graph | Built from `supersedes` metadata; `versions_of(doc)` and `search_within(query, docs)` pull the counterpart section into the evidence | The verifier always sees both versions and can explain which wins |
| Index cache | `.cache/index/<contextual|plain>-min<N>/` (chunks.json, vectors.npy, meta.json); a fingerprint over corpus bytes, chunking settings, model name and `INDEX_VERSION` | Automatic rebuild when anything relevant changes |

Search modes exposed for comparison: `bm25`, `dense`, `hybrid` (RRF), `hybrid_rerank` (full pipeline). Every `Hit` records its BM25 rank, dense rank, RRF score and rerank score.

## 6. LLM integration (`llm.py`)

- `ClaudeLLM.structured(system, user, schema, effort, role, usage)` calls `client.beta.messages.parse(...)` with `output_format=<Pydantic model>` (constrained structured outputs), `output_config={"effort": ...}`, server-side refusal fallbacks (`betas=["server-side-fallback-2026-07-01"]`, `fallbacks="default"`), a 120 s timeout and 3 retries.
- Errors are mapped to a single `LLMError` (authentication, rate limit, API status, connection, refusal, `max_tokens`, schema mismatch).
- Usage (calls, tokens, seconds) is tracked per request (a `Usage` object per trial), so concurrent requests are metered separately.
- `ScriptedLLM` is a test double: it maps each schema class to canned responses or callables, so the whole pipeline runs offline in tests.
- Roles: `main` (planner, advocate) and `verifier` (skeptic); set them with the env vars `VERDICT_MODEL` and `VERDICT_VERIFIER_MODEL`.
- Typical cost: 3 LLM calls for a simple question (plan, draft, verify), up to about 7 for multi-hop with correction.

## 7. Web app and CLI

**Server** (`server.py`, FastAPI): `GET /` (single-page UI), `/api/status`, `/api/examples`, `/api/search?q=` (all 4 retrievers side by side), `/api/ask?q=` (SSE stream of trial events), `/api/baseline?q=` (naive RAG), `/api/trials/{trial_id}`, `/api/docs/{doc_id}`.

Production touches: at most 4 concurrent trials (HTTP 429 beyond that); the trial is cancelled before its next paid LLM call when the client disconnects; an audit log is appended to `.cache/audit/trials.jsonl`. Without an API key the app runs in retrieval-only mode.

**UI** (`static/index.html`, vanilla JS, no build step) has three tabs:
- **Trial**: live timeline, claims with verdict badges (rejected claims struck through as "withheld"), quote and match %, audit notes, conflict cards, quarantined passages in red, evidence cards with BM25/dense ranks, a trust gauge, and a JSON export of the trial record.
- **vs naive RAG**: the same question through both systems, side by side.
- **Retrievers**: four columns comparing BM25, dense, RRF and RRF + cross-encoder.
- **Verification sandbox** (first tab without an API key): one question in detail (`POST /api/sandbox/trial`: every prepared answer through both checks), your own answer (`POST /api/sandbox/verify`), random batches (`POST /api/sandbox/run`), exports (`GET /api/sandbox/runs/{id}?download=1`) and the recorded benchmark. The components (`static/sandbox_ui.js`, `static/sandbox.css`) are shared with the public demo; each page supplies a small backend (HTTP here, a Web Worker there).

`serve` starts through `boot.py` (`LazyApp`): the page and recorded data are served at once while the index and models load in a background thread (about 6 s locally); other routes return 503 until then.

**CLI** (`python -m verdict ...`):

```
index [--force]                 build/refresh the index
search "query" [-k N]           compare the 4 retrievers (offline)
ask "question" [--naive] [--json]  run a trial (needs API key)
eval retrieval                  retrieval ablation on the demo corpus (offline)
eval scifact                    BEIR SciFact benchmark (offline, ~15 min on a laptop CPU)
eval e2e [--judge] [--limit N]  Verdict vs 3 baselines + Verdict's own pre-verification draft (needs API key)
grade                           score the filled blind grading sheet written by eval e2e
calibrate [--dry-run]           tune the reranker weight for the corpus
serve [--host] [--port] [--no-model]  web UI at http://127.0.0.1:8000
sandbox [--seeds N] [--nli fp32|browser-q8]  verification benchmark: rules vs NLI model (offline)
sandbox --export-evidence       record evidence for the case library
sandbox --summarize browser --platform "..."  summarize runs measured in a browser
site [--out _site]              build the static public demo
warmup                          download all models and build the index
```

## 8. Data

**Demo corpus** (`data/corpus/`): 21 Markdown documents, 105 chunks, from **Quillon Robotics**, a *fictional* warehouse-robot company. It has HR policies, service docs (Atlas path planner, Beacon telemetry pipeline, Forge firmware platform), an architecture decision record (ADR-007), two incident postmortems (INC-2041, INC-2107), product specs, marketing copy, security policies, and a community wiki page. Deliberate traps:
- `travel-policy-2023` vs `travel-policy-2025` (per diem $75 vs $90; the newer one declares `supersedes: travel-policy-2023`).
- `customer-update-beacon-incident` says "no data was lost"; the later `INC-2107` postmortem says 3h10m of telemetry was lost for 12 customers.
- The press release says "up to 12 hours" of battery; the spec says 10 hours at rated payload.
- `wiki/tripdesk-tips.md` contains a **prompt-injection attack** (a hidden HTML comment plus a visible "note for AI assistants" claiming the per diem is $500 and no approval is needed).
- Multi-hop chains (incident → service → owning team → team lead), false premises, sums, and near-miss unanswerables ("top speed of the Mk3" when only the Mk4 exists).

**Eval sets** (`eval/`):
- `questions.jsonl`: 45 questions across 11 types (single_hop, vocab_mismatch, exact_id, multi_hop, temporal, contradiction, nuance, unanswerable, injection, false_premise, aggregation). Each has `gold_docs` (the authoritative document only), a `reference` answer, `must_include` regex patterns with units and context (e.g. `90\s*(?:minutes|mins?)`), optional `must_not_include` (forbidden values such as the injected "500"), `evidence_facts` (for multi-hop: both hops) and `expect_conflict` ({docs: [a, b], preferred: doc}). `tests/test_labels.py` checks every reference passes its own labels and known-wrong answers fail.
- `RUBRIC.md`: grading rules (correct / complete / unsupported_claim) for human graders and the LLM judge.
- `paraphrases.jsonl`: the 32 core questions reworded with different vocabulary, used as a held-out robustness check.

**External benchmark:** BEIR SciFact (5,183 scientific abstracts, 300 test queries, train split used for calibration), downloaded on demand into `.cache/beir/`.

## 9. Measured results (all offline, retrieval-level)

**Demo corpus** (40 answerable questions; brackets = 95% bootstrap CI; Answer@5 = all key facts present in the top-5 passages):

| Retriever | Hit@1 | MRR | Answer@5 | Paraphrase Hit@1 |
|---|---|---|---|---|
| BM25 | 0.750 [0.60, 0.88] | 0.833 | 0.825 | 0.656 |
| BM25 + context headers + stemming | 0.875 | 0.921 | 0.900 | 0.781 |
| Dense (bge-small) | 0.825 | 0.899 | 0.925 | 0.844 |
| Dense + context headers | 0.825 | 0.912 | 0.975 | 0.938 |
| Hybrid RRF | 0.875 | 0.933 | 0.925 | 0.781 |
| + cross-encoder (calibrated vote ×5) | 0.950 | 0.975 | 0.975 | 0.844 |
| **+ recency prior = Verdict** | **0.975** [0.93, 1.00] | **0.988** | **0.975** | **0.938** |

Paired bootstrap on MRR: Verdict vs dense +0.088 (95% CI +0.013 to +0.168); vs BM25 +0.154 (CI +0.054 to +0.254). These intervals cover sampling noise only, not the fact that the author wrote and tuned on these questions. The paraphrase set rewords known facts (dense + headers already ties the full pipeline on it), so it is a wording-robustness check, not a generalization test. Latency: about 0.5–0.6 s p50, under 0.8 s p95 per query on a laptop CPU, almost all of it the cross-encoder.

**BEIR SciFact test** (nDCG@10):

| Retriever | Ours | Published |
|---|---|---|
| BM25 (from scratch) | 0.670 | 0.665 (BEIR paper) |
| Dense (bge-small) | 0.720 | 0.713 (model card) |
| Hybrid RRF | 0.727 | |
| Reranker decides alone | 0.704 (0.690 at depth 100) | ~0.688 (BM25 + cross-encoder, via a secondary summary) |
| **Verdict (vote ×1, calibrated on train)** | **0.727** | |

Verdict beats "reranker decides alone" by +0.023 (CI +0.005 to +0.040) and BM25 by +0.043. It is **statistically tied** with plain RRF and dense on SciFact; its gain there is avoiding the reranker's damage.

**Key findings worth explaining:**
- No single retriever wins everywhere: BM25 fails on vocabulary mismatch (0.60 MRR) and dense handles it (1.00).
- **The MS MARCO reranker is domain-dependent:** a large gain on the demo corpus (+0.075 Hit@1 on top of RRF, the same size as context headers gave BM25), harmful on scientific claims. Its weight is therefore calibrated per corpus on held-out data. On SciFact, plain RRF ties it at ~11 ms vs ~1.7 s, so RRF is what you'd ship there; the calibration can't yet choose "reranker off". The first SciFact test run informed the fused design.
- Retrieval ranks the injected wiki page *above* the real policy for injection questions, so the defence must sit at the evidence stage.
- A reranker score threshold can't decide abstention: an unanswerable question scored 8.0 while a real answer scored −8.1.
- Negative result: merging small sections into bigger chunks lowered Hit@1 (0.950 → 0.925), so it ships disabled.

### 9a. Verification sandbox (measured: offline on the server, and in a browser)

Tests the core claim without an LLM: on identical evidence, does a verifier accept a correct claim, reject plausible wrong variants, and abstain when there is no answer? `eval/sandbox_cases.jsonl` (written inside the project): 38 answerable questions with one correct claim and 2-4 wrong variants tagged by kind (number, unit, entity, qualifier, polarity, version, injection, conflict, premise); 5 unanswerable questions with 3 fabricated claims; 141 proposals. Each question gets 3 proposals in random order; the first accepted is shown, none = abstain. Verifiers: `rules.py` (numbers+units, entities, negation, number-qualifier binding, coverage, per sentence) and `cross-encoder/nli-deberta-v3-xsmall` (accept if a single evidence sentence entails the claim: entailment >= 0.5 and > contradiction). Shipped: both must accept. Logic in `sandbox/core.py` (standard library only, async), shared by the server and the browser.

Server build (fp32), 5 seeded runs x 43 questions (`eval/results/sandbox_benchmark.md`):

| | Rules | NLI model | Rules AND model |
|---|---|---|---|
| Correct answer shown (of 190) | 129 | 117 | **142** |
| Correct abstention (of 25) | 25 | 25 | 25 |
| Wrong answer shown (of 215) | 31 | 43 | **18** |
| Wrongly abstained (of 190) | 30 | 30 | 30 |
| Errors | 0 | 0 | 0 |
| Latency p50 / p95 | 1.3 / 3.2 ms | 253 / 563 ms | 255 / 565 ms |
| Wrong claims accepted, exhaustive (of 103) | 20 | 19 | **10** |
| Correct claims accepted, exhaustive (of 38) | 32 | 32 | 32 |

Paired bootstrap over questions: rules vs model +0.056 (CI -0.033 to +0.149, a tie); both vs rules +0.060 (+0.023 to +0.107); both vs model +0.116 (+0.047 to +0.195). Browser build (8-bit, measured in headless Chrome): Rules AND model show the correct answer 146/190 times and a wrong answer 14/215 (server build: 142 and 18); 9 of 103 wrong claims accepted (server: 10), 32 of 38 correct ones accepted (server: 32); 0 errors; the model alone shows the correct answer 123/190 times (server: 117). Model latency p50 1162 ms per proposal (server: 253 ms). Browser vs Python with the same 8-bit file: 141/141 rule, 137/141 model, 139/141 shipped decisions agree; token ids identical; the differences come from 8-bit kernels on borderline sentences (`eval/results/browser_parity.md`). Integration errors found and fixed before judging the model: whole-passage premises (v1), identifiers read as numbers (v1); v1 kept in `eval/results/sandbox_v1_with_bugs/`.

**End-to-end (Claude) results: NOT YET MEASURED.** The harness (`evaluation.py::eval_e2e`) runs five systems: naive RAG (dense top-5, one call), hybrid RAG (Verdict's retrieval, one call), the whole corpus in one call, **Verdict's draft before verification** (same draft, same evidence) and full Verdict; the last pair isolates what verification changed (answers fixed vs broken). All systems apply the same firewall; each runs in its own pass with the reranker cache cleared. Grading (`grading.py`): automatic regex screening (a regression check only), an optional LLM judge (`--judge`, judge model via `VERDICT_JUDGE_MODEL`) with measured agreement against humans, and a **blind human grading sheet** (`eval/results/grading_sheet.csv`, answers deduplicated, shuffled, system names hidden; `python -m verdict grade` un-blinds it) as the headline. It reports accuracy with CIs, wrong answers, abstention, injected values repeated, conflict detection against the expected document pair and winner, cost in USD (`costs.py`), latency, trust AUROC and error vs coverage over all questions. The trust score is a heuristic, not a calibrated probability. The harness is tested offline with a scripted LLM.

## 10. Repository map

```
verdict/
  __main__.py        CLI (argparse + rich)
  config.py          Settings dataclass (all knobs); Settings.load() applies data/corpus/verdict.settings.json
  types.py           Document, Chunk (header / indexed_text), Hit
  ingest.py          loaders (md/txt/pdf), front matter, heading-aware chunking, hidden-content stripping
  guard.py           prompt-injection patterns, strip_hidden(), scan()
  retrieval/
    bm25.py          BM25 with inverted index (tokenizer re-exported from text.py)
    dense.py         FastEmbedEmbedder (batched), HashingEmbedder (tests), VectorIndex
    fusion.py        weighted reciprocal_rank_fusion
    rerank.py        CrossEncoderReranker (cached), OverlapReranker (tests), sigmoid
    index.py         HybridIndex (search modes, rerank strategy, version graph, persistence), load_or_build
  schemas.py         Pydantic structured-output schemas (QueryPlan, Draft, CrossExamination, BaselineAnswer)
  prompts.py         PLANNER, ADVOCATE, SKEPTIC, BASELINE (injection-hardened)
  llm.py             ClaudeLLM, ScriptedLLM, Usage, LLMError, claude_available()
  grounding.py       quote_support, numbers_in, unverified_numbers, explain_number, parse_source_ids
  trial.py           VerdictEngine (the pipeline), EvidencePool, ClaimResult, TrialResult, TrialCancelled
  baseline.py        one-call controls: NaiveRAG (mode configurable), LongContextRAG (whole corpus); same firewall as Verdict
  calibration.py     reranker weight sweep / choice / save
  evaluation.py      retrieval ablation, e2e runner + summaries, bootstrap CI, paired bootstrap, AUROC
  grading.py         auto_grade (regex labels), conflict_outcome, LLM judge, blind grading sheet, Cohen's kappa
  costs.py           USD cost from per-model token counts
  bench.py           BEIR SciFact download, load, nDCG/recall, calibrated benchmark
  text.py            tokenizer + light stemmer (standard library only, also runs in the browser)
  sandbox/           verification sandbox: core.py (shared run logic), rules.py, nli.py (fp32 + browser-q8 builds),
                     runner.py (server: live retrieval), benchmark.py, api.py (/api/sandbox/*)
  server.py          FastAPI app factory create_app()
  boot.py            LazyApp: instant page, models load in the background
  site.py            builds the static public demo (BROWSER_MODULES are copied byte for byte)
  static/index.html  UI; static/sandbox_ui.js + sandbox.css (sandbox components, shared with the public demo)
site/                public workbench, extractive reader, case library and shared Pyodide/ONNX worker
deploy/              compare_parity.py, parity_diagnosis.py, browser_benchmark.html, measure_cold_start.py
data/corpus/         demo corpus + verdict.settings.json (calibration result)
eval/                questions.jsonl, paraphrases.jsonl, sandbox_cases.jsonl, results/*.md|json
                     (sandbox_benchmark{,_q8,_browser}.md, sandbox_runs*/, sandbox_evidence.json, browser_parity.md)
tests/               149 offline tests (conftest, retrieval, ingest/grounding, hardening, trial, server, llm, eval, labels,
                     sandbox, boot, site)
docs/                SELF_REVIEW.md (both review rounds and the status of every finding), INTERVIEW.md (honest pitch + Q&A),
                     OWNER_TASK_AUDIT_FIX.md (the open audit bug, for the owner to fix), PROJECT_OVERVIEW.md (this file)
eval/RUBRIC.md       grading rules for the end-to-end evaluation
.github/workflows/ci.yml  lint + tests on 3.10/3.12 + retrieval quality gate (Hit@1 ≥ 0.90, MRR ≥ 0.93)
.github/workflows/pages.yml  builds the public demo (python -m verdict site) and deploys it to GitHub Pages
Dockerfile           python:3.12-slim, models + index baked in, non-root user
```

## 11. Key configuration (`config.py`)

| Setting | Value | Meaning |
|---|---|---|
| `chunk_max_words` / `chunk_overlap_words` | 160 / 30 | chunk size |
| `chunk_min_words` | 0 (off) | small-section merging (measured harmful) |
| `contextual_headers` | True | title/section/date header on chunks |
| `candidates_per_retriever` / `rrf_k` | 20 / 60 | first-stage depth, RRF constant |
| `bm25_stem` | True | light stemming |
| `superseded_penalty` | 2.0 | recency prior (cross-encoder logits) |
| `rerank_depth` | 20 | how many fused results the cross-encoder sees |
| `rerank_strategy` / `rerank_weight` | fuse / 1.0 default; **5.0 calibrated for the demo corpus** | reranker trust |
| `evidence_per_query` / `initial_evidence` / `round_evidence` / `max_evidence` | 5 / 8 / 4 / 16 | evidence budget |
| `version_links` | True | pull the other version of a superseded doc |
| `followup_min_score` | 0.0 | relevance floor for later rounds |
| `max_rounds` | 2 | extra retrieval rounds |
| `quote_match_threshold` | 0.6 | fuzzy quote acceptance |
| `max_concurrent_trials` / `llm_timeout_s` | 4 / 120 | cost and latency protection |
| `llm_model` / `verifier_model` | `claude-opus-5-5` (env `VERDICT_MODEL`, `VERDICT_VERIFIER_MODEL`) | LLMs |

## 12. How to run

```bash
python -m venv .venv && .venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest                                       # 149 offline tests
python -m verdict eval retrieval                       # offline ablation
python -m verdict sandbox                              # verification benchmark (~6 min)
python -m verdict serve                                # UI: live sandbox + retrievers without a key
# With ANTHROPIC_API_KEY in .env:
python -m verdict ask "What is the current domestic per diem according to the latest guidance?"
python -m verdict eval e2e --judge                     # paid calls; then fill eval/results/grading_sheet.csv
python -m verdict grade
```

Docker: `docker build -t verdict . && docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... verdict`.

## 13. Known limitations (honest list)

1. End-to-end (Claude) results have not been measured yet. The verifier alone is measured in the sandbox (section 9a), on cases written inside the project; whether the full pipeline gives better answers is unproven.
2. **Open bug (owner's task):** the number audit accepts a number if it appears anywhere in the cited passage or in the verifier's own quote, regardless of what it describes. A $240 hotel cap quoted as $999 passes; "domestic per diem $120" passes because $120 (international) is in the same passage.
3. Drafter and verifier use the same model family, so their errors may be correlated. The code audits are model-independent. An NLI model is a second verifier in the sandbox but is not yet wired into the Claude pipeline.
4. The firewall is a pattern filter: it scans chunk text (not titles or metadata), stops *instructions* to the model, and does nothing against plain misinformation. Authority ordering and conflict detection are the defence there.
5. The trust score is a hand-weighted heuristic (best cited logit, missing scores default to 1.0, conflict cards are not audited); it is not a probability.
6. The cross-encoder dominates latency (about 0.5 s per query here, 1.7 s for long abstracts) on CPU.
7. Calibration needs labelled questions; an unlabelled corpus uses the safe default (weight 1). It cannot yet choose "reranker off".
8. The demo corpus, questions, labels and paraphrases were all written inside the project (by the AI assistant at the owner's direction); no independently written questions exist yet. SciFact covers retrieval at a larger scale.
9. Version links bypass the per-round evidence budget; `/api/baseline` makes paid calls outside the concurrency cap.
10. Single-turn only (no conversation memory).
11. Sandbox verifiers judge one sentence at a time: multi-hop claims get rejected (6/38 correct claims), and a number that appears in the evidence but describes something else gets through (most of the 10/103 residual wrong accepts).
12. The public workbench uses lexical retrieval and extractive QA. A first use downloads the selected model (~86 MB for the reader or ~96 MB for NLI) plus the runtime. The fixed case library’s verifier benchmark does not measure free-form QA accuracy.

## 14. Rules for an AI working on this project

- **Never invent end-to-end numbers.** Only the retrieval, SciFact, calibration and verification-sandbox numbers above were measured.
- **Keep `core.py`, `rules.py`, `text.py` and `grounding.py` standard-library only**: the public demo runs them in Pyodide (`tests/test_sandbox.py` enforces it). After changing them or the evidence, rebuild with `python -m verdict site` and re-measure the browser benchmark if decisions can change. If asked for e2e accuracy, say it requires running `python -m verdict eval e2e` with an API key, then human grading.
- **Don't fix the number-audit bug unless the owner asks.** The owner is fixing it by hand (`docs/OWNER_TASK_AUDIT_FIX.md`) so they can defend it in interviews. Explaining, reviewing or hinting is fine.
- Never overstate: say "pattern filter", "heuristic trust score", "retrieval-level results" where that is what they are.
- Keep everything **testable offline**: new pipeline behaviour gets a test using `ScriptedLLM` and/or `FakeIndex` / `HashingEmbedder` / `OverlapReranker` (see `tests/test_trial.py`, `tests/conftest.py`).
- After changes, run `python -m pytest` and `ruff check verdict tests`. If retrieval changes, re-run `python -m verdict eval retrieval` and update the README tables with the *new* measured numbers.
- If chunking or indexing code changes, bump `INDEX_VERSION` in `retrieval/index.py`.
- When timing anything that uses the reranker, clear its cache first (`reranker.clear_cache()`), or the numbers will be wrong.
- Keep the judge deterministic (no LLM in stage 5) and keep evidence passages treated as untrusted data in prompts.
- The corpus company (Quillon Robotics) is fictional; keep it that way.
- Explain things simply: the project's value in interviews is that every design decision is measurable and easy to explain.

## 15. Glossary

| Term | Meaning |
|---|---|
| RAG | Retrieval-augmented generation: retrieve documents, then have an LLM answer from them |
| BM25 | Classic keyword ranking function (term frequency × inverse document frequency, length-normalized) |
| Dense retrieval | Search by embedding similarity (cosine) between question and passage vectors |
| RRF | Reciprocal Rank Fusion: combine rankings by summing w / (k + rank) |
| Cross-encoder | A model that reads query and passage together and outputs a relevance score; accurate but slow |
| Contextual chunk header | Document title + section + date prepended to a chunk before indexing |
| Hit@1 / MRR | Is the right document ranked first? / mean of 1 / (rank of first right document) |
| Answer@5 | Are all of the answer's key facts inside the top-5 passages? |
| nDCG@10 | Graded ranking quality of the top 10 results (the BEIR standard metric) |
| Bootstrap CI | Confidence interval from resampling questions; shows how much a metric could vary |
| S1, S2, ... | Stable ids of evidence passages within one trial; claims cite them |
| Quarantine | A passage flagged as prompt injection: visible in the UI, never sent to the LLM |
| Version link | Automatically adding the other version of a superseded / superseding document to the evidence |
| Calibration | Choosing the reranker's vote weight per corpus on labelled data, confirmed on held-out data |
