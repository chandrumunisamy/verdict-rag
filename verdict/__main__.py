"""Command line interface.

    python -m verdict index                    build / refresh the index
    python -m verdict search "query"           compare the four retrievers (offline)
    python -m verdict ask "question"           run a full trial (needs ANTHROPIC_API_KEY)
    python -m verdict ask "question" --naive   run the naive RAG baseline instead
    python -m verdict eval retrieval           retrieval ablation (offline)
    python -m verdict eval e2e [--judge]       Verdict vs 3 baselines + its own pre-verification draft (needs a key)
    python -m verdict grade                    score the blind human grading sheet written by eval e2e
    python -m verdict eval scifact             BEIR SciFact external benchmark (offline)
    python -m verdict calibrate                tune how much to trust the reranker on this corpus
    python -m verdict sandbox [--seeds N] [--nli fp32|browser-q8]   rules vs NLI model benchmark (sandbox)
    python -m verdict sandbox --export-evidence   record the evidence the browser demo uses
    python -m verdict site [--out _site]       build the static public demo (GitHub Pages)
    python -m verdict serve [--no-model]       web UI on http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore", category=UserWarning)
for _stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # optional
    pass

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .config import SETTINGS

console = Console()
STYLE = {"supported": "green", "partially_supported": "yellow", "contradicted": "red", "unsupported": "red"}


def _llm():
    from .llm import ClaudeLLM, claude_available

    if not claude_available():
        console.print("[red]No Anthropic credentials found.[/] Set ANTHROPIC_API_KEY (or copy .env.example to .env).")
        sys.exit(1)
    return ClaudeLLM(SETTINGS.llm_model, SETTINGS.verifier_model, timeout=SETTINGS.llm_timeout_s,
                     judge_model=SETTINGS.judge_model)


def cmd_index(args):
    from .retrieval import load_or_build

    t = time.perf_counter()
    for contextual in (True, False):
        idx = load_or_build(SETTINGS, contextual=contextual, force=args.force)
    console.print(f"Indexed {len(idx.doc_ids)} documents into {len(idx.chunks)} chunks in {time.perf_counter() - t:.1f}s")


def cmd_search(args):
    from .retrieval import MODES, load_or_build

    idx = load_or_build(SETTINGS)
    table = Table(title=f"Top {args.k} for: {args.query}", show_lines=True)
    for m in MODES:
        table.add_column(m)
    results = {m: idx.search(args.query, k=args.k, mode=m) for m in MODES}
    for i in range(args.k):
        table.add_row(*[
            f"{r[i].chunk.doc_id}\n[dim]{r[i].chunk.section}[/]" if i < len(r) else "" for r in results.values()
        ])
    console.print(table)


def _show_trial(r):
    def on_event(ev):
        stage = ev["stage"]
        if stage == "plan":
            console.print(f"[bold]1 · Plan[/] ({ev['intent']}): {' | '.join(ev['queries'])}")
        elif stage == "retrieve":
            console.print(f"[bold]2 · Discovery[/] round {ev['round']} ({ev['reason']}): +{len(ev['added'])} passages")
        elif stage == "draft":
            extra = f" -> follow-up: {ev['follow_up_queries']}" if ev["follow_up_queries"] else ""
            console.print(f"[bold]3 · Testimony[/]: {len(ev['claims'])} claims{extra}")
        elif stage == "cross_examine":
            ok = sum(c["verdict"] in ("supported", "partially_supported") for c in ev["claims"])
            console.print(f"[bold]4 · Cross-examination[/]: {ok}/{len(ev['claims'])} survived, {len(ev['conflicts'])} conflicts")

    return on_event


def cmd_ask(args):
    from .retrieval import load_or_build

    idx = load_or_build(SETTINGS)
    llm = _llm()
    if args.naive:
        from .baseline import NaiveRAG

        out = NaiveRAG(idx, llm).ask(args.question)
        console.print(Panel(out["answer"], title="Naive RAG"))
        return

    from .trial import VerdictEngine

    r = VerdictEngine(idx, llm, SETTINGS).ask(args.question, on_event=_show_trial(None))
    if args.json:
        print(json.dumps(r.to_dict(), indent=2, default=str))
        return
    table = Table(show_header=True, header_style="bold", expand=True)
    table.add_column("Verdict", width=20)
    table.add_column("Claim")
    table.add_column("Evidence quote")
    for c in r.claims:
        quote = f'"{c.quote}" ({c.quote_source})' if c.quote else ""
        notes = ("\n[yellow]" + "; ".join(c.notes) + "[/]") if c.notes else ""
        table.add_row(f"[{STYLE[c.verdict]}]{c.verdict}[/]", c.text + notes, quote)
    if r.claims:
        console.print(table)
    for c in r.conflicts:
        console.print(f"[yellow]Conflict[/] on {c['topic']}: {c['a']['title']} ({c['a']['date']}) vs "
                      f"{c['b']['title']} ({c['b']['date']}). {c['resolution']}")
    for q in r.quarantined:
        console.print(f"[red]Quarantined[/] {q['title']} > {q['section']}: {q['reason']}")
    color = "green" if r.trust_label == "high" else "yellow" if r.trust_label == "medium" else "red"
    console.print(Panel(r.answer, title=f"Verdict · trust {r.trust_score} ({r.trust_label})", border_style=color))
    for e in r.evidence:
        console.print(f"[dim]{e['sid']}: {e['header']}[/]")
    console.print(f"[dim]{r.usage['calls']} LLM calls, {r.usage['input_tokens'] + r.usage['output_tokens']} tokens, {r.seconds}s[/]")


def cmd_eval(args):
    from .evaluation import e2e_markdown, eval_e2e, eval_retrieval, load_questions, retrieval_markdown

    questions = load_questions(SETTINGS.eval_dir / "questions.jsonl")
    out_dir = SETTINGS.eval_dir / "results"
    out_dir.mkdir(exist_ok=True)
    if args.kind == "retrieval":
        res = eval_retrieval(SETTINGS, questions, load_questions(SETTINGS.eval_dir / "paraphrases.jsonl"))
        md = retrieval_markdown(res)
    elif args.kind == "scifact":
        from . import bench

        res = bench.run(SETTINGS, limit=args.limit)
        md = bench.markdown(res)
    else:
        from .baseline import LongContextRAG, NaiveRAG
        from .grading import write_sheet
        from .retrieval import load_or_build
        from .trial import VerdictEngine

        if args.limit:
            questions = questions[: args.limit]
        idx = load_or_build(SETTINGS)
        llm = _llm()
        baselines = {"naive": NaiveRAG(idx, llm, mode="dense"), "hybrid": NaiveRAG(idx, llm, mode="hybrid_rerank"),
                     "long_context": LongContextRAG(idx, llm)}
        console.print(f"Running {len(questions)} questions through Verdict and {len(baselines)} baselines"
                      f"{' (with LLM judge)' if args.judge else ''}. This makes paid API calls.")
        res = eval_e2e(VerdictEngine(idx, llm, SETTINGS), baselines, questions, workers=args.workers,
                       judge_llm=llm if args.judge else None, reranker=idx.reranker)
        md = "\n".join(e2e_markdown(s) for s in res["summaries"].values())
        qmap = {q["id"]: q for q in questions}
        n = write_sheet(res["rows"], qmap, res["systems"], out_dir / "grading_sheet.csv", out_dir / "grading_key.json")
        md += (f"\nBlind grading sheet: {n} distinct answers in eval/results/grading_sheet.csv (system names hidden; "
               "key in grading_key.json). Fill the correct / complete / unsupported_claim columns with 1 or 0 using "
               "eval/RUBRIC.md, then run: python -m verdict grade\n")
    (out_dir / f"{args.kind}.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    (out_dir / f"{args.kind}.md").write_text(md, encoding="utf-8")
    console.print(md)
    console.print(f"[dim]Saved to {out_dir}[/]")


def cmd_grade(args):
    """Un-blind a filled grading sheet and report human-graded metrics (+ judge agreement)."""
    from .evaluation import e2e_markdown, judge_agreement, load_questions, summarize_e2e
    from .grading import read_sheet

    out_dir = SETTINGS.eval_dir / "results"
    res = json.loads((out_dir / "e2e.json").read_text(encoding="utf-8"))
    qmap = {q["id"]: q for q in load_questions(SETTINGS.eval_dir / "questions.jsonl")}
    human = read_sheet(out_dir / "grading_sheet.csv", out_dir / "grading_key.json")
    if not human:
        console.print("[red]No graded rows yet.[/] Fill correct / complete / unsupported_claim with 1 or 0.")
        sys.exit(1)
    summary = summarize_e2e(res["rows"], qmap, res["systems"], "human", human)
    md = e2e_markdown(summary)
    if agree := judge_agreement(res["rows"], res["systems"], human):
        md += (f"\nLLM judge vs human on 'correct': {agree['agreement']:.0%} agreement, Cohen's kappa "
               f"{agree['cohen_kappa']} (n={agree['n']}).\n")
    (out_dir / "e2e_human.md").write_text(md, encoding="utf-8")
    (out_dir / "e2e_human.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    console.print(md)


def cmd_calibrate(args):
    from . import calibration
    from .evaluation import load_questions

    res = calibration.calibrate_corpus(SETTINGS, load_questions(SETTINGS.eval_dir / "questions.jsonl"),
                                       load_questions(SETTINGS.eval_dir / "paraphrases.jsonl"))
    md = calibration.markdown(res)
    console.print(md)
    if args.dry_run:
        return
    path = calibration.save(SETTINGS.corpus_dir, res)
    (SETTINGS.eval_dir / "results").mkdir(exist_ok=True)
    (SETTINGS.eval_dir / "results" / "calibration.md").write_text(md, encoding="utf-8")
    console.print(f"Saved {calibration.label((res['chosen']['strategy'], res['chosen']['weight']))} to {path}")


def cmd_serve(args):
    import uvicorn

    from .boot import LazyApp

    console.print(f"Verdict UI on http://{args.host}:{args.port} (models load in the background)")
    uvicorn.run(LazyApp(SETTINGS, load_nli=not args.no_model), host=args.host, port=args.port, log_level="warning")


def _sandbox_model(variant: str = "fp32"):
    from .sandbox.nli import NLIModel
    from .sandbox.runner import ModelVerifier

    nli = NLIModel(SETTINGS.model_cache_dir, variant=variant)
    console.print(f"NLI self-test: {nli.self_test()}")
    return nli, ModelVerifier(nli)


def cmd_sandbox(args):
    """Rules vs model benchmark on the verification sandbox (offline, free)."""
    from .retrieval import load_or_build
    from .sandbox import benchmark

    if args.summarize:
        res = benchmark.summarize_saved(SETTINGS, args.summarize, args.platform or "not recorded")
        console.print(benchmark.save(res, SETTINGS, tag=args.summarize))
        return
    idx = load_or_build(SETTINGS)
    if args.export_evidence:
        from .site import export_evidence

        console.print(f"Recorded the evidence for the browser demo: {export_evidence(SETTINGS, idx)}")
        return
    nli, model = _sandbox_model(args.nli)
    versions = {"model": nli.name, "embedding": SETTINGS.embedding_model, "reranker": SETTINGS.reranker_model,
                "sandbox": "v2"}
    tag = "" if args.nli == "fp32" else "q8"
    res = benchmark.run_benchmark(SETTINGS, idx, model, seeds=list(range(1, args.seeds + 1)), versions=versions,
                                  tag=tag)
    console.print(benchmark.save(res, SETTINGS, tag=tag))


def cmd_site(args):
    """Assemble the static public demo (GitHub Pages); no models needed."""
    from .site import build

    manifest = build(SETTINGS, Path(args.out))
    console.print(f"Built {args.out}/ (commit {manifest['commit']}). Preview:  python -m http.server -d {args.out} 8780")


def cmd_warmup(args):
    """Download every model and build the index (used while building the Docker image)."""
    from .retrieval import load_or_build

    idx = load_or_build(SETTINGS)
    idx.search("warm up", k=1)
    _sandbox_model()
    console.print(f"Ready: {len(idx.chunks)} chunks indexed, models cached in {SETTINGS.model_cache_dir}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="verdict", description="RAG that puts every answer on trial.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("index", help="build or refresh the index")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_index)
    s = sub.add_parser("search", help="compare retrievers for a query (offline)")
    s.add_argument("query")
    s.add_argument("-k", type=int, default=5)
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("ask", help="answer a question")
    s.add_argument("question")
    s.add_argument("--naive", action="store_true", help="use the naive RAG baseline")
    s.add_argument("--json", action="store_true", help="print the full trial record as JSON")
    s.set_defaults(fn=cmd_ask)
    s = sub.add_parser("eval", help="run evaluations")
    s.add_argument("kind", choices=["retrieval", "e2e", "scifact"])
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--workers", type=int, default=4)
    s.add_argument("--judge", action="store_true", help="e2e only: also grade every answer with an LLM judge")
    s.set_defaults(fn=cmd_eval)
    s = sub.add_parser("grade", help="score a filled blind grading sheet (after eval e2e)")
    s.set_defaults(fn=cmd_grade)
    s = sub.add_parser("calibrate", help="tune the reranker weight on this corpus's labelled questions")
    s.add_argument("--dry-run", action="store_true", help="show the sweep without saving")
    s.set_defaults(fn=cmd_calibrate)
    s = sub.add_parser("serve", help="start the web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--no-model", action="store_true", help="sandbox runs the rule checker only (no NLI model)")
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("sandbox", help="rules vs model benchmark on the verification sandbox (offline)")
    s.add_argument("--seeds", type=int, default=5)
    s.add_argument("--nli", choices=["fp32", "browser-q8"], default="fp32",
                   help="NLI build to benchmark. browser-q8 = the public demo's 8-bit file on native ONNX Runtime "
                        "(the demo's own numbers are measured in a browser)")
    s.add_argument("--export-evidence", action="store_true", help="record the evidence the browser demo uses")
    s.add_argument("--summarize", metavar="TAG", help="summarize saved runs in eval/results/sandbox_runs_TAG/ "
                   "(e.g. browser: runs measured in a browser on the public demo)")
    s.add_argument("--platform", help="with --summarize: where the runs were measured")
    s.set_defaults(fn=cmd_sandbox)
    s = sub.add_parser("site", help="build the static public demo (GitHub Pages)")
    s.add_argument("--out", default="_site")
    s.set_defaults(fn=cmd_site)
    s = sub.add_parser("warmup", help="download all models and build the index")
    s.set_defaults(fn=cmd_warmup)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
