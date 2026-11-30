# Verdict

Ask who led the team responsible for incident INC-2041. The answer needs evidence of both service ownership and team leadership. Verdict retrieves passages, breaks an answer into claims, and checks each claim against a quotation. You can inspect exactly where a check passes or fails.

[Open the evidence workbench](https://chandrumunisamy.github.io/verdict-rag/) · [Run the prepared cases](https://chandrumunisamy.github.io/verdict-rag/cases.html)

[![Verdict’s live workbench with a free-form question box and the Quillon Robotics document archive](docs/demo.png)](https://chandrumunisamy.github.io/verdict-rag/)

## Try a claim

The public workbench searches a fictional company archive in your browser. Ask a question, open the cited document, then choose **Challenge this answer**. Change a number or swap a name and compare the rule check with the natural language inference model. You can also paste a passage of your own and download the result.

The browser downloads models on first use (about 86 MB for the reader and 96 MB for the verifier, plus the runtime). The prepared case library uses recorded retrieval evidence and runs the verification checks live.

## What the measurements show

| Test | Result | What it measures |
| --- | --- | --- |
| [Browser verification sandbox](eval/results/sandbox_benchmark_browser.md) | Accepted 32 of 38 correct claims and 9 of 103 incorrect claims | Two checks on the same 141 proposals. All cases were constructed within the project. |
| [SciFact retrieval](eval/results/scifact.md) | 0.727 nDCG@10 over 300 queries | Ranking scientific abstracts. Hybrid retrieval alone also scored 0.727 to three decimals. |
| [In-domain retrieval](eval/results/retrieval.md) | 40 labelled questions and 32 paraphrases | How retrieval changes as headers, dense search, and reranking are added. |

A number can appear in the cited passage and still describe the wrong thing. A correct answer that needs two passages can fail a single-sentence check. Both errors appeared in the benchmark. The full Claude answer-generation pipeline still needs an end-to-end evaluation. [Benchmark details](eval/results/sandbox_benchmark.md) · [Review and open issues](docs/SELF_REVIEW.md)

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
python -m verdict eval retrieval                     # compare retrieval variants
python -m verdict eval scifact                       # external benchmark (downloads ~3 MB, ~15 min on a laptop CPU)
python -m verdict calibrate                          # tune the reranker weight for your corpus
python -m verdict sandbox                            # verification benchmark: rules vs NLI model (~6 min)
python -m verdict sandbox --nli browser-q8           # same, with the 8-bit model the public demo runs
python -m pytest                                     # run offline tests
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

## Inside the repo

- [Verification benchmarks](eval/results/) include the offline and browser runs, calibration, and browser/Python parity.
- [Project overview](docs/PROJECT_OVERVIEW.md) describes hybrid retrieval and the synthetic Quillon Robotics corpus.
- [Tests](tests/) exercise the offline pipeline with scripted model outputs. The local Claude pipeline uses an Anthropic API key.
