"""LLM access behind a tiny interface: ``structured(system, user, schema) -> schema``.

``ClaudeLLM`` calls the Anthropic Messages API with structured outputs, so every
response is validated into a Pydantic object. ``ScriptedLLM`` replays canned objects,
which lets the whole pipeline be unit-tested offline and deterministically.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    by_model: dict[str, list[int]] = field(default_factory=dict)  # model -> [input_tokens, output_tokens]
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add(self, calls: int, inp: int, out: int, secs: float, model: str = "unknown") -> None:
        with self._lock:
            self.calls += calls
            self.input_tokens += inp
            self.output_tokens += out
            self.seconds += secs
            tokens = self.by_model.setdefault(model, [0, 0])
            tokens[0] += inp
            tokens[1] += out

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "calls": self.calls,
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "llm_seconds": round(self.seconds, 2),
                "by_model": {m: list(t) for m, t in self.by_model.items()},
            }


class LLM(Protocol):
    usage: Usage

    def structured(
        self, *, system: str, user: str, schema: type[T], effort: str = "low", role: str = "main",
        usage: Usage | None = None,
    ) -> T:
        """Return a validated ``schema`` instance. Usage is added to ``self.usage`` and,
        if given, to the per-request ``usage`` (so concurrent requests are counted apart)."""
        ...


def claude_available() -> bool:
    """True if the Anthropic SDK can find credentials (env var or `ant auth login` profile)."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    try:
        import anthropic

        c = anthropic.Anthropic()
        return any(getattr(c, attr, None) for attr in ("api_key", "auth_token", "credentials"))
    except Exception:
        return False


class ClaudeLLM:
    """Claude via the official SDK.

    * Structured outputs: ``messages.parse(output_format=Model)`` constrains decoding to
      the Pydantic schema and returns a validated object.
    * ``effort`` trades depth for latency per role (the verifier runs at ``low``).
    * Server-side refusal fallbacks are enabled (``fallbacks="default"``) so a rare
      safety decline is retried on a fallback model instead of failing the request.
    """

    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, model: str, verifier_model: str | None = None, client=None, max_tokens: int = 16000,
                 timeout: float = 120.0, judge_model: str | None = None):
        import anthropic

        # An interactive app should fail in minutes, not hang for the SDK's 10-minute default.
        self.client = client or anthropic.Anthropic(max_retries=3, timeout=timeout)
        self.models = {"main": model, "verifier": verifier_model or model, "judge": judge_model or model}
        self.max_tokens = max_tokens
        self.usage = Usage()

    def structured(
        self, *, system: str, user: str, schema: type[T], effort: str = "low", role: str = "main",
        usage: Usage | None = None,
    ) -> T:
        import anthropic

        t0 = time.perf_counter()
        try:
            resp = self.client.beta.messages.parse(
                model=self.models.get(role, self.models["main"]),
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config={"effort": effort},
                betas=[self.FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise LLMError("Anthropic authentication failed - check ANTHROPIC_API_KEY") from e
        except anthropic.RateLimitError as e:
            raise LLMError("Rate limited by the Anthropic API (retries exhausted)") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Could not reach the Anthropic API") from e
        except ValueError as e:  # pydantic.ValidationError / JSON errors: partial output (refusal, truncation)
            raise LLMError(f"Model output did not match the {schema.__name__} schema") from e

        u, secs = resp.usage, time.perf_counter() - t0
        for tracker in (self.usage, usage):
            if tracker is not None:
                tracker.add(1, u.input_tokens or 0, u.output_tokens or 0, secs, model=resp.model or "unknown")
        if resp.stop_reason == "refusal":
            raise LLMError("The model declined this request")
        if resp.stop_reason == "max_tokens":
            raise LLMError("Response hit max_tokens before the structured output was complete")
        parsed = resp.parsed_output
        if parsed is None:
            raise LLMError("Model returned no structured output")
        return parsed


class ScriptedLLM:
    """Test double. ``script`` maps a schema class to a list of responses (consumed in
    order) or to a callable ``(system, user) -> response``."""

    def __init__(self, script: dict[type, list | Callable[[str, str], BaseModel]]):
        self.script = {k: (list(v) if isinstance(v, list) else v) for k, v in script.items()}
        self.usage = Usage()
        self.calls: list[tuple[str, str]] = []

    def structured(
        self, *, system: str, user: str, schema: type[T], effort: str = "low", role: str = "main",
        usage: Usage | None = None,
    ) -> T:
        self.calls.append((schema.__name__, user))
        for tracker in (self.usage, usage):
            if tracker is not None:
                tracker.add(1, len(user) // 4, 50, 0.0, model="scripted")
        entry = self.script.get(schema)
        if entry is None:
            raise LLMError(f"ScriptedLLM has no response for {schema.__name__}")
        if callable(entry):
            return entry(system, user)  # type: ignore[return-value]
        if not entry:
            raise LLMError(f"ScriptedLLM ran out of responses for {schema.__name__}")
        return entry.pop(0)
