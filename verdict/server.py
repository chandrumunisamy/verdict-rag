"""FastAPI app: a JSON API plus a single-page UI that streams the trial live (SSE).

Production touches: a cap on concurrent trials (each one spends API money), trials
are cancelled when the browser disconnects, and every finished trial is appended to
an audit log. Without an API key the app runs in retrieval-only mode, so the hybrid
search and the retriever comparison can be demoed offline."""

from __future__ import annotations

import json
import queue
import threading
from collections import OrderedDict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse

from .baseline import NaiveRAG
from .config import SETTINGS, Settings
from .evaluation import load_questions
from .ingest import load_documents
from .llm import LLM, ClaudeLLM, claude_available
from .retrieval import MODES, load_or_build
from .trial import TrialCancelled, VerdictEngine

STATIC = Path(__file__).parent / "static"
SHARED_STATIC = {"sandbox_ui.js": "text/javascript", "sandbox.css": "text/css"}
EXAMPLE_IDS = ["q28", "q31", "q24", "q38", "q39", "q42", "q20", "q15", "q35", "q32"]


def create_app(settings: Settings = SETTINGS, llm: LLM | None = None, index=None,
               audit_log: Path | None = None, nli=None, load_nli: bool = False) -> FastAPI:
    """``nli``: an NLI model for the verification sandbox (tests pass a fake). With
    ``load_nli`` the real local model is loaded and self-tested; otherwise the sandbox
    runs the rule checker only."""
    app = FastAPI(title="Verdict", description="RAG that puts every answer on trial.")
    index = index or load_or_build(settings)
    if nli is None and load_nli:
        from .sandbox.nli import NLIModel

        nli = NLIModel(settings.model_cache_dir)
        nli.self_test()  # refuse to serve a mis-integrated model
    from .sandbox import api as sandbox_api
    from .sandbox.runner import ModelVerifier

    sandbox_info = sandbox_api.register(app, settings, index, ModelVerifier(nli) if nli is not None else None)
    if llm is None and claude_available():
        llm = ClaudeLLM(settings.llm_model, settings.verifier_model, timeout=settings.llm_timeout_s)
    engine = VerdictEngine(index, llm, settings) if llm else None
    baseline = NaiveRAG(index, llm) if llm else None
    docs = {d.doc_id: d for d in load_documents(settings.corpus_dir)}
    questions = {q["id"]: q for q in load_questions(settings.eval_dir / "questions.jsonl")}
    slots = threading.BoundedSemaphore(settings.max_concurrent_trials)
    recent: OrderedDict[str, dict] = OrderedDict()  # last 100 trial records, for /api/trials/{id}
    audit_log = audit_log or settings.index_dir.parent / "audit" / "trials.jsonl"
    audit_lock = threading.Lock()

    def record(result: dict) -> None:
        with audit_lock:  # trials finish on different worker threads
            recent[result["trial_id"]] = result
            while len(recent) > 100:
                recent.popitem(last=False)
            audit_log.parent.mkdir(parents=True, exist_ok=True)
            with audit_log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({k: result[k] for k in ("trial_id", "question", "answer", "abstained", "trust_score",
                                                            "claims", "conflicts", "quarantined", "usage")},
                                   default=str) + "\n")

    def need_llm() -> None:
        if engine is None:
            raise HTTPException(503, "No Anthropic credentials found. Set ANTHROPIC_API_KEY and restart.")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/static/{name}", include_in_schema=False)
    def shared_static(name: str):  # the sandbox UI, shared with the public demo (verdict/site.py)
        if name not in SHARED_STATIC:
            raise HTTPException(404)
        return FileResponse(STATIC / name, media_type=SHARED_STATIC[name])

    @app.get("/api/status")
    def status():
        return {
            "llm": engine is not None,
            "model": settings.llm_model if engine else None,
            "documents": len(docs),
            "chunks": len(index.chunks),
            "quarantined_chunks": sum("injection_risk" in c.metadata for c in index.chunks),
            "embedding_model": settings.embedding_model,
            "reranker_model": settings.reranker_model,
            "contextual_headers": index.contextual,
            "sandbox_model": sandbox_info["model"],
            "sandbox_cases": sandbox_info["cases"],
        }

    @app.get("/api/examples")
    def examples():
        return [{"id": i, "type": questions[i]["type"], "question": questions[i]["question"]}
                for i in EXAMPLE_IDS if i in questions]

    @app.get("/api/search")
    def search(q: str = Query(..., min_length=1, max_length=500), k: int = Query(5, ge=1, le=20)):
        """Run all four retrievers side by side - the ablation, live."""
        return {mode: [h.to_dict() for h in index.search(q, k=k, mode=mode)] for mode in MODES}

    @app.get("/api/ask")
    def ask(q: str = Query(..., min_length=1, max_length=500)):
        need_llm()
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "Too many trials in progress, try again shortly.")
        events: queue.Queue = queue.Queue()
        cancel = threading.Event()

        def work():
            try:
                result = engine.ask(q, on_event=events.put, cancel=cancel).to_dict()
                record(result)
                events.put({"stage": "result", "result": result})
            except TrialCancelled:
                pass
            except Exception as e:  # surfaced to the UI instead of a silent hang
                events.put({"stage": "error", "message": str(e)})
            finally:
                slots.release()
                events.put(None)

        threading.Thread(target=work, daemon=True).start()

        def stream():
            try:
                while (ev := events.get()) is not None:
                    yield f"data: {json.dumps(ev, default=str)}\n\n"
            finally:
                cancel.set()  # client went away: stop before the next paid LLM call

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/trials/{trial_id}")
    def trial(trial_id: str):
        if trial_id not in recent:
            raise HTTPException(404, "unknown or expired trial id")
        return recent[trial_id]

    @app.get("/api/baseline")
    def naive(q: str = Query(..., min_length=1, max_length=500)):
        need_llm()
        return baseline.ask(q)

    @app.get("/api/docs/{doc_id}")
    def document(doc_id: str):
        d = docs.get(doc_id)
        if not d:
            raise HTTPException(404, "unknown document")
        return {"doc_id": d.doc_id, "title": d.title, "path": d.path, "metadata": d.metadata, "text": d.text}

    return app
