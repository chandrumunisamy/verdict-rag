"""HTTP endpoints for the verification sandbox (public-demo safe: no paid API, test data only).

POST /api/sandbox/run       fresh run: new run id, new random seed, newly measured decisions
POST /api/sandbox/verify    verify one claim (yours or a suggested change) against one question
POST /api/sandbox/trial     every prepared answer for one question through every verifier
GET  /api/sandbox/runs/{id} the exported record of a run or verification (add ?download=1)
GET  /api/sandbox/cases     the questions and suggested changes, for the UI
GET  /api/sandbox/benchmark the RECORDED offline benchmark (eval/results/sandbox_benchmark.*)
"""

from __future__ import annotations

import contextlib
import json
import threading
from collections import OrderedDict
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..config import Settings
from . import runner

MAX_SAMPLE = 43


class RunRequest(BaseModel):
    n: int = Field(8, ge=1, le=MAX_SAMPLE, description="questions to sample")
    seed: int | None = Field(None, ge=0, le=10**9, description="omit for a random seed")


class VerifyRequest(BaseModel):
    qid: str = Field(..., max_length=10)
    claim: str = Field(..., min_length=3, max_length=400)


class TrialRequest(BaseModel):
    qid: str = Field(..., max_length=10)


def register(app: FastAPI, settings: Settings, index, model) -> dict[str, Any]:
    """Attach the sandbox routes. ``model`` is a ModelVerifier or None (rules only)."""
    cases = runner.load_cases(settings)
    by_qid = {c["qid"]: c for c in cases}
    versions = {"model": getattr(model, "name", "not loaded"), "embedding": settings.embedding_model,
                "reranker": settings.reranker_model, "sandbox": "v2"}
    slots = threading.BoundedSemaphore(2)  # CPU-bound: keep the free-tier server responsive
    store: OrderedDict[str, dict[str, Any]] = OrderedDict()
    lock = threading.Lock()
    run_dir = settings.index_dir.parent / "sandbox_runs"

    def keep(record: dict[str, Any]) -> None:
        with lock:
            store[record["run_id"]] = record
            while len(store) > 50:
                store.popitem(last=False)
        with contextlib.suppress(OSError):  # read-only disk: the in-memory copy still serves exports
            runner.save(record, run_dir)

    def busy():
        raise HTTPException(429, "The sandbox is busy with other runs; try again in a few seconds.")

    @app.get("/api/sandbox/cases")
    def list_cases():
        return [{"qid": c["qid"], "question": c["question"], "type": c["type"], "answerable": c["answerable"],
                 "claim": c.get("claim"), "mutations": c.get("mutations", []), "fabricated": c.get("fabricated", [])}
                for c in cases]

    @app.post("/api/sandbox/run")
    def sandbox_run(req: RunRequest):
        if not slots.acquire(blocking=False):
            busy()
        try:
            result = runner.run(index, model, cases, seed=req.seed, sample=req.n, versions=versions)
        finally:
            slots.release()
        result["kind"] = "run"
        keep(result)
        return result

    @app.post("/api/sandbox/trial")
    def sandbox_trial(req: TrialRequest):
        case = by_qid.get(req.qid)
        if case is None:
            raise HTTPException(404, "unknown question id")
        if not slots.acquire(blocking=False):
            busy()
        try:
            record = runner.trial(index, model, case, versions=versions)
        finally:
            slots.release()
        keep(record)
        return record

    @app.post("/api/sandbox/verify")
    def sandbox_verify(req: VerifyRequest):
        case = by_qid.get(req.qid)
        if case is None:
            raise HTTPException(404, "unknown question id")
        if not slots.acquire(blocking=False):
            busy()
        try:
            record = runner.verify_claim(index, model, case, req.claim, versions=versions)
        finally:
            slots.release()
        keep(record)
        return record

    @app.get("/api/sandbox/runs/{run_id}")
    def get_run(run_id: str, download: int = 0):
        with lock:
            record = store.get(run_id)
        if record is None:
            path = run_dir / f"sandbox-run-{run_id}.json"
            if not run_id.replace("-", "").isalnum() or not path.exists():
                raise HTTPException(404, "unknown or expired run id")
            record = json.loads(path.read_text(encoding="utf-8"))
        headers = {"Content-Disposition": f'attachment; filename="verdict-sandbox-{run_id}.json"'} if download else {}
        return JSONResponse(record, headers=headers)

    @app.get("/api/sandbox/benchmark")
    def recorded_benchmark():
        res_dir = settings.eval_dir / "results"
        try:
            data = json.loads((res_dir / "sandbox_benchmark.json").read_text(encoding="utf-8"))
            md = (res_dir / "sandbox_benchmark.md").read_text(encoding="utf-8")
        except OSError as e:
            raise HTTPException(404, "no recorded benchmark; run: python -m verdict sandbox") from e
        return {"recorded": True, "summary": data, "markdown": md}

    return {"model": versions["model"], "cases": len(cases)}
