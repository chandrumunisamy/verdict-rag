"""Structured-output schemas. Claude is constrained to return exactly these shapes
(JSON-schema constrained decoding), so the pipeline never parses free text."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class QueryPlan(BaseModel):
    """Stage 1 - the Clerk files the case: what kind of question is this, what to search."""

    intent: Literal["lookup", "multi_hop", "comparison", "not_a_question"]
    search_queries: list[str] = Field(
        description="1 to 3 standalone keyword-rich search queries that together cover the question."
    )
    reasoning: str = Field(description="One short sentence explaining the plan.")


class DraftClaim(BaseModel):
    text: str = Field(description="One atomic factual statement, written as a full sentence.")
    source_ids: list[str] = Field(description='Evidence ids that support it, e.g. ["S2"].')


class Draft(BaseModel):
    """Stage 3 - the Advocate's testimony: an answer broken into citable claims."""

    answerable: bool = Field(description="False if the evidence does not contain the answer.")
    claims: list[DraftClaim]
    follow_up_queries: list[str] = Field(
        description="Searches for facts that are still missing (e.g. the next hop). Empty if none."
    )


ClaimVerdict = Literal["supported", "partially_supported", "contradicted", "unsupported"]


class ClaimCheck(BaseModel):
    claim_index: int
    verdict: ClaimVerdict
    source_id: str = Field(description='The evidence id the quote comes from, or "" if none.')
    quote: str = Field(description='Exact words copied from that evidence, or "" if none.')
    explanation: str = Field(description="One sentence.")


class Conflict(BaseModel):
    topic: str
    source_a: str
    statement_a: str
    source_b: str
    statement_b: str
    preferred_source: str = Field(description='Id of the more authoritative source, or "" if unresolved.')
    resolution: str = Field(description="Why that source wins (newer, supersedes, more specific...) or why it is unresolved.")


class CrossExamination(BaseModel):
    """Stage 4 - the Skeptic's ruling on every claim, plus disagreements between sources."""

    checks: list[ClaimCheck]
    conflicts: list[Conflict]


class BaselineAnswer(BaseModel):
    """Output of the naive single-call RAG baseline used for comparison."""

    answerable: bool
    answer: str
