"""ClaudeLLM wiring, tested offline: the real Anthropic SDK talks to a mock HTTP
transport, so we check the exact request we send and how responses are parsed."""

import json

import anthropic
import httpx2
import pytest

from verdict.llm import ClaudeLLM, LLMError, Usage
from verdict.schemas import CrossExamination, Draft, QueryPlan


def fake_client(payload: dict, stop_reason: str = "end_turn", seen: list | None = None):
    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 40},
        })

    return anthropic.Anthropic(
        api_key="test-key", max_retries=0, http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    )


def test_request_shape_and_parsing():
    seen: list = []
    plan = {"intent": "lookup", "search_queries": ["INC-2041 root cause"], "reasoning": "one fact"}
    llm = ClaudeLLM("claude-opus-5-5", client=fake_client(plan, seen=seen))
    per_request = Usage()
    out = llm.structured(system="sys", user="Question: x", schema=QueryPlan, effort="low", usage=per_request)

    assert isinstance(out, QueryPlan) and out.search_queries == ["INC-2041 root cause"]
    req = seen[0]
    body = json.loads(req.content)
    assert req.url.path == "/v1/messages"
    assert "server-side-fallback-2026-07-01" in req.headers["anthropic-beta"]
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "search_queries" in body["output_config"]["format"]["schema"]["properties"]
    assert per_request.calls == 1 and per_request.input_tokens == 120 and llm.usage.calls == 1


def test_verifier_role_uses_verifier_model():
    seen: list = []
    exam = {"checks": [{"claim_index": 1, "verdict": "supported", "source_id": "S1", "quote": "q", "explanation": "e"}],
            "conflicts": []}
    llm = ClaudeLLM("claude-opus-5-5", verifier_model="claude-haiku-5-5", client=fake_client(exam, seen=seen))
    out = llm.structured(system="s", user="u", schema=CrossExamination, role="verifier")
    assert out.checks[0].verdict == "supported"
    assert json.loads(seen[0].content)["model"] == "claude-haiku-5-5"


def test_all_schemas_round_trip():
    draft = {"answerable": True, "claims": [{"text": "A fact.", "source_ids": ["S1"]}], "follow_up_queries": []}
    assert ClaudeLLM("m", client=fake_client(draft)).structured(system="s", user="u", schema=Draft).claims[0].text == "A fact."


def test_refusal_and_malformed_output_raise_llm_error():
    llm = ClaudeLLM("claude-opus-5-5", client=fake_client({}, stop_reason="refusal"))
    with pytest.raises(LLMError):
        llm.structured(system="s", user="u", schema=QueryPlan)
    llm = ClaudeLLM("claude-opus-5-5", client=fake_client({"intent": "lookup"}))
    with pytest.raises(LLMError, match="QueryPlan schema"):
        llm.structured(system="s", user="u", schema=QueryPlan)
