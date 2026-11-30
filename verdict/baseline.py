"""Control systems for the end-to-end evaluation. Each answers with ONE LLM call:

* ``NaiveRAG``: textbook RAG. Top-5 passages by one retrieval mode, one call.
  mode="dense" is the classic baseline; mode="hybrid_rerank" gives it Verdict's
  retrieval, which isolates what the trial adds on top of better search.
* ``LongContextRAG``: no retrieval at all. The whole (small) corpus goes into one
  prompt. On a ~4,000-word corpus this is a serious competitor, and if it wins, the
  honest conclusion is "you don't need RAG here".

All systems apply the same evidence-admission policy as Verdict (passages flagged by
the injection firewall are never shown to the model), so comparisons measure the
pipeline, not who got to see the attack.
"""

from __future__ import annotations

import time
from typing import Any

from .llm import LLM, Usage
from .prompts import BASELINE, render_evidence
from .retrieval import HybridIndex
from .schemas import BaselineAnswer
from .types import Chunk


def _admitted(chunk: Chunk) -> bool:
    return "injection_risk" not in chunk.metadata


class _OneCall:
    name = "one-call"

    def __init__(self, llm: LLM):
        self.llm = llm

    def _answer(self, question: str, chunks: list[Chunk], t0: float) -> dict[str, Any]:
        usage = Usage()
        context = render_evidence([(f"S{i}", c.header, c.text) for i, c in enumerate(chunks, start=1)])
        out = self.llm.structured(system=BASELINE, user=f"<context>\n{context}\n</context>\n\nQuestion: {question}",
                                  schema=BaselineAnswer, usage=usage)
        snap = usage.snapshot()
        return {
            "question": question,
            "answer": out.answer,
            "abstained": not out.answerable,
            "evidence": [{"sid": f"S{i}", "doc_id": c.doc_id, "header": c.header, "text": c.text}
                         for i, c in enumerate(chunks, start=1)],
            "llm_calls": snap["calls"],
            "tokens": snap["input_tokens"] + snap["output_tokens"],
            "usage": snap,
            "seconds": round(time.perf_counter() - t0, 2),
        }


class NaiveRAG(_OneCall):
    def __init__(self, index: HybridIndex, llm: LLM, k: int = 5, mode: str = "dense"):
        super().__init__(llm)
        self.index, self.k, self.mode = index, k, mode
        self.name = f"{mode} top-{k}"

    def ask(self, question: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        hits = self.index.search(question, k=self.k + 5, mode=self.mode)  # over-fetch, then apply the firewall
        chunks = [h.chunk for h in hits if _admitted(h.chunk)][: self.k]
        return self._answer(question, chunks, t0)


class LongContextRAG(_OneCall):
    name = "whole corpus, one call"

    def __init__(self, index: HybridIndex, llm: LLM):
        super().__init__(llm)
        self.chunks = [c for c in index.chunks if _admitted(c)]

    def ask(self, question: str) -> dict[str, Any]:
        return self._answer(question, self.chunks, time.perf_counter())
