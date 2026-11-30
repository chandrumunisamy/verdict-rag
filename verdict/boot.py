"""Fast startup for hosted demos.

Loading the index and three ONNX models takes tens of seconds on a small CPU. A visitor
who arrives while a sleeping free-tier server wakes up should still see the page at once.
``LazyApp`` starts answering HTTP immediately with a lightweight "boot" app (the UI, the
question list and the RECORDED benchmark, none of which needs a model) and loads the
full app in a background thread. Live endpoints answer 503 "warming up" until then, and
the UI polls /api/status and enables its buttons when the models are ready.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from .config import Settings
from .evaluation import load_questions


class LazyApp:
    def __init__(self, settings: Settings, load_nli: bool = True):
        self.settings = settings
        self.load_nli = load_nli
        self.real = None
        self.error: str | None = None
        self.t0 = time.perf_counter()
        self.ready_after: float | None = None
        self.boot = self._boot_app()
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        try:
            from .server import create_app

            self.real = create_app(self.settings, load_nli=self.load_nli)
            self.ready_after = round(time.perf_counter() - self.t0, 1)
        except Exception as e:  # surfaced on /api/status instead of a silent hang
            self.error = f"{type(e).__name__}: {e}"

    def _boot_app(self) -> FastAPI:
        from .sandbox.runner import load_cases
        from .server import EXAMPLE_IDS, SHARED_STATIC, STATIC

        app = FastAPI(title="Verdict (starting)")
        questions = {q["id"]: q for q in load_questions(self.settings.eval_dir / "questions.jsonl")}
        cases = load_cases(self.settings)
        results = self.settings.eval_dir / "results"

        @app.get("/", include_in_schema=False)
        def home():
            return FileResponse(STATIC / "index.html")

        @app.get("/static/{name}", include_in_schema=False)
        def shared_static(name: str):  # the sandbox UI, shared with the public demo (verdict/site.py)
            if name not in SHARED_STATIC:
                raise HTTPException(404)
            return FileResponse(STATIC / name, media_type=SHARED_STATIC[name])

        @app.get("/api/status")
        def status() -> dict[str, Any]:
            return {"warming_up": self.error is None, "error": self.error, "llm": False,
                    "seconds_since_start": round(time.perf_counter() - self.t0, 1)}

        @app.get("/api/examples")
        def examples():
            return [{"id": i, "type": questions[i]["type"], "question": questions[i]["question"]} for i in EXAMPLE_IDS]

        @app.get("/api/sandbox/cases")
        def sandbox_cases():
            return [{"qid": c["qid"], "question": c["question"], "type": c["type"], "answerable": c["answerable"],
                     "claim": c.get("claim"), "mutations": c.get("mutations", []), "fabricated": c.get("fabricated", [])}
                    for c in cases]

        @app.get("/api/sandbox/benchmark")
        def benchmark():
            return {"recorded": True,
                    "summary": json.loads((results / "sandbox_benchmark.json").read_text(encoding="utf-8")),
                    "markdown": (results / "sandbox_benchmark.md").read_text(encoding="utf-8")}

        @app.api_route("/{path:path}", methods=["GET", "POST"], include_in_schema=False)
        def warming(path: str):
            return JSONResponse({"detail": "The demo is still loading its models; try again in a few seconds."},
                                status_code=503, headers={"Retry-After": "5"})

        return app

    async def __call__(self, scope, receive, send):
        app = self.real if self.real is not None else self.boot
        if self.real is not None and scope.get("type") == "http" and scope.get("path") == "/api/status":
            return await self._status_with_timing(scope, receive, send)
        await app(scope, receive, send)

    async def _status_with_timing(self, scope, receive, send):
        """Pass the real /api/status through, adding how long startup took."""
        body: list[bytes] = []
        start: dict[str, Any] = {}

        async def capture(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                body.append(message.get("body", b""))

        await self.real(scope, receive, capture)
        data = json.loads(b"".join(body) or b"{}")
        data.update(warming_up=False, ready_after_seconds=self.ready_after)
        await JSONResponse(data, status_code=start.get("status", 200))(scope, receive, send)
