"""Fast startup: the page and recorded results are served while models load in the background."""

import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

import verdict.server
from verdict.boot import LazyApp
from verdict.config import SETTINGS


def test_page_is_served_while_models_load(monkeypatch):
    release = threading.Event()

    def slow_create_app(settings, load_nli=True):
        release.wait(5)  # stands in for loading the index and three models
        app = FastAPI()

        @app.get("/api/status")
        def status():
            return {"llm": False, "sandbox_model": "fake"}

        @app.post("/api/sandbox/run")
        def run():
            return {"run_id": "abc"}

        return app

    monkeypatch.setattr(verdict.server, "create_app", slow_create_app)
    client = TestClient(LazyApp(SETTINGS))
    # Before the models are ready: page, question list and recorded benchmark work; live runs say "warming up".
    assert client.get("/").status_code == 200
    assert client.get("/api/status").json()["warming_up"] is True
    assert client.get("/api/sandbox/benchmark").json()["recorded"] is True
    assert len(client.get("/api/sandbox/cases").json()) == 43
    warming = client.post("/api/sandbox/run", json={})
    assert warming.status_code == 503 and warming.headers["retry-after"] == "5"
    # After loading: requests reach the real app, and status reports how long startup took.
    release.set()
    for _ in range(50):
        st = client.get("/api/status").json()
        if not st["warming_up"]:
            break
        time.sleep(0.05)
    assert st["warming_up"] is False and st["sandbox_model"] == "fake" and st["ready_after_seconds"] is not None
    assert client.post("/api/sandbox/run", json={}).json() == {"run_id": "abc"}


def test_startup_failure_is_reported(monkeypatch):
    def broken(settings, load_nli=True):
        raise RuntimeError("model download failed")

    monkeypatch.setattr(verdict.server, "create_app", broken)
    client = TestClient(LazyApp(SETTINGS))
    for _ in range(50):
        st = client.get("/api/status").json()
        if st["error"]:
            break
        time.sleep(0.02)
    assert "model download failed" in st["error"] and st["warming_up"] is False
