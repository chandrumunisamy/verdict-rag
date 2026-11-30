"""API tests: the SSE trial stream, the retriever comparison and offline mode."""

import json

from conftest import sid_for
from fastapi.testclient import TestClient
from test_trial import auto_exam

from verdict.llm import ScriptedLLM
from verdict.schemas import BaselineAnswer, CrossExamination, Draft, DraftClaim, QueryPlan
from verdict.server import create_app


def scripted():
    return ScriptedLLM({
        QueryPlan: lambda s, u: QueryPlan(intent="lookup", search_queries=["p99 latency route request"], reasoning="t"),
        Draft: lambda s, u: Draft(answerable=True, follow_up_queries=[], claims=[
            DraftClaim(text="The p99 latency for a route request must stay under 120 ms.", source_ids=[sid_for(u, "120 ms")])]),
        CrossExamination: auto_exam,
        BaselineAnswer: lambda s, u: BaselineAnswer(answerable=True, answer="120 ms [S1]"),
    })


def test_status_and_search_work_offline(index):
    client = TestClient(create_app(index=index, llm=None))
    st = client.get("/api/status").json()
    assert st["chunks"] == len(index.chunks)
    res = client.get("/api/search", params={"q": "Priya Raman"}).json()
    assert set(res) == {"bm25", "dense", "hybrid", "hybrid_rerank"}
    assert res["hybrid_rerank"][0]["chunk"]["doc_id"] == "teams"
    assert client.get("/", follow_redirects=True).status_code == 200


def test_ask_streams_trial_events(index):
    client = TestClient(create_app(index=index, llm=scripted()))
    with client.stream("GET", "/api/ask", params={"q": "What is the Atlas latency SLO?"}) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    stages = [e["stage"] for e in events]
    assert stages[0] == "start" and stages[-1] == "result"
    assert {"plan", "retrieve", "draft", "cross_examine", "verdict"} <= set(stages)
    result = events[-1]["result"]
    assert "120 ms" in result["answer"] and result["claims"][0]["kept"] is True


def test_baseline_endpoint(index):
    client = TestClient(create_app(index=index, llm=scripted()))
    out = client.get("/api/baseline", params={"q": "Atlas latency?"}).json()
    assert out["answer"] == "120 ms [S1]" and out["llm_calls"] == 1


def test_llm_endpoints_return_503_without_credentials(index):
    client = TestClient(create_app(index=index, llm=None))
    assert client.get("/api/ask", params={"q": "x"}).status_code == 503


def test_concurrency_cap_returns_429(index, settings):
    import threading
    import time

    gate = threading.Event()
    slow = scripted()
    original = slow.structured

    def blocking(**kw):
        gate.wait(5)
        return original(**kw)

    slow.structured = blocking
    client = TestClient(create_app(settings.with_overrides(max_concurrent_trials=1), index=index, llm=slow))
    first = threading.Thread(target=lambda: client.get("/api/ask", params={"q": "latency"}))
    first.start()
    time.sleep(0.3)
    assert client.get("/api/ask", params={"q": "latency"}).status_code == 429
    gate.set()
    first.join(5)


def test_trial_record_is_retrievable_and_audited(index, tmp_path):
    log = tmp_path / "trials.jsonl"
    client = TestClient(create_app(index=index, llm=scripted(), audit_log=log))
    with client.stream("GET", "/api/ask", params={"q": "What is the Atlas latency SLO?"}) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    tid = events[-1]["result"]["trial_id"]
    assert client.get(f"/api/trials/{tid}").json()["trial_id"] == tid
    assert json.loads(log.read_text().splitlines()[-1])["trial_id"] == tid
