"""The trial: Verdict's answer pipeline.

    1. PLAN            Clerk     classify the question, write search queries
    2. DISCOVERY       Index     hybrid retrieval -> evidence pool [S1..Sn]
                                 + firewall: quarantine passages that try to instruct the model
                                 + version links: pull in the other version of a superseded doc
    3. TESTIMONY       Advocate  draft the answer as atomic, cited claims
         |                       (asks for follow-up searches when a hop is missing)
    4. CROSS-EXAM      Skeptic   rule on every claim, quote the evidence, flag conflicts
         |                       code audits the Skeptic: quotes must exist, numbers must match
         +-- failed claims? search for them; if new evidence turns up, re-draft
    5. VERDICT         Judge     plain code, no LLM: keep only claims that survived,
                                 compute a trust score, surface conflicts, or abstain

Steps 3-4 can loop at most ``max_rounds`` extra times. Every step is emitted as an
event, so the UI can stream the trial live and every answer has an audit trail.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, TypeVar

from pydantic import BaseModel

from .config import SETTINGS, Settings
from .grounding import explain_number, numbers_in, parse_source_ids, quote_support, unverified_numbers
from .llm import LLM, Usage
from .prompts import ADVOCATE, PLANNER, SKEPTIC, render_evidence
from .retrieval import HybridIndex, sigmoid
from .schemas import CrossExamination, Draft, QueryPlan
from .types import Hit

EventHandler = Callable[[dict[str, Any]], None]
T = TypeVar("T", bound=BaseModel)
KEEP = ("supported", "partially_supported")
FAIL = ("unsupported", "contradicted")
ABSTAIN = "I could not find verified evidence for this in the knowledge base."


class TrialCancelled(Exception):
    """Raised between stages when the caller cancels (e.g. the browser disconnected)."""


# --------------------------------------------------------------------------- evidence
@dataclass
class Evidence:
    sid: str
    hit: Hit
    query: str
    round: int
    via: str = "search"  # "search" or "version link from S3"

    @property
    def llm_header(self) -> str:
        c = self.hit.chunk
        extra = f"doc: {c.doc_id}"
        if owner := c.metadata.get("owner"):
            extra += f", owner: {owner}"
        if sup := c.metadata.get("supersedes"):
            extra += f", supersedes: {sup}"
        return f"{c.header} [{extra}]"

    @property
    def full_text(self) -> str:
        return f"{self.llm_header}\n{self.hit.chunk.text}"

    def to_dict(self) -> dict[str, Any]:
        c = self.hit.chunk
        return {
            "sid": self.sid,
            "chunk_id": c.chunk_id,
            "doc_id": c.doc_id,
            "title": c.title,
            "section": c.section,
            "header": c.header,
            "text": c.text,
            "effective_date": c.metadata.get("effective_date", ""),
            "status": c.metadata.get("status", ""),
            "owner": c.metadata.get("owner", ""),
            "bm25_rank": self.hit.bm25_rank,
            "dense_rank": self.hit.dense_rank,
            "rerank_score": self.hit.rerank_score,
            "relevance": round(sigmoid(self.hit.rerank_score), 3) if self.hit.rerank_score is not None else None,
            "query": self.query,
            "round": self.round,
            "via": self.via,
        }


class EvidencePool:
    """Deduplicated evidence with stable ids (S1, S2, ...) across retrieval rounds,
    plus the passages the firewall refused to admit."""

    def __init__(self, max_items: int):
        self.max_items = max_items
        self.items: list[Evidence] = []
        self.quarantined: list[dict[str, Any]] = []
        self._seen: set[str] = set()

    @property
    def full(self) -> bool:
        return len(self.items) >= self.max_items

    def admit(self, hit: Hit, query: str, round_: int, via: str = "search") -> Evidence | None:
        c = hit.chunk
        if c.chunk_id in self._seen or self.full:
            return None
        self._seen.add(c.chunk_id)
        if risk := c.metadata.get("injection_risk"):
            self.quarantined.append({"chunk_id": c.chunk_id, "doc_id": c.doc_id, "title": c.title,
                                     "section": c.section, "text": c.text, "reason": risk, "query": query})
            return None
        ev = Evidence(f"S{len(self.items) + 1}", hit, query, round_, via)
        self.items.append(ev)
        return ev

    def get(self, sid: str) -> Evidence | None:
        return next((e for e in self.items if e.sid == sid), None)

    def render(self) -> str:
        return render_evidence([(e.sid, e.llm_header, e.hit.chunk.text) for e in self.items])


# --------------------------------------------------------------------------- results
@dataclass
class ClaimResult:
    index: int
    text: str
    source_ids: list[str]
    verdict: str
    quote: str = ""
    quote_source: str = ""
    quote_match: float | None = None
    explanation: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def kept(self) -> bool:
        return self.verdict in KEEP


@dataclass
class TrialResult:
    trial_id: str
    question: str
    answer: str
    abstained: bool
    trust_score: int
    trust_label: str
    trust_factors: dict[str, float]
    claims: list[ClaimResult]
    conflicts: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    quarantined: list[dict[str, Any]]
    plan: dict[str, Any]
    rounds: int
    trace: list[dict[str, Any]]
    usage: dict[str, Any]
    seconds: float
    # What the final draft said BEFORE cross-examination, on the same evidence. Grading
    # this next to `answer` isolates what verification itself changed.
    draft_answer: str = ""
    draft_abstained: bool = True

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        for c, src in zip(d["claims"], self.claims, strict=True):
            c["kept"] = src.kept
        return d


@dataclass
class _Run:
    """Everything that belongs to one trial (so concurrent trials never share state)."""

    question: str
    pool: EvidencePool
    on_event: EventHandler | None = None
    cancel: threading.Event | None = None
    trial_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    t0: float = field(default_factory=time.perf_counter)
    usage: Usage = field(default_factory=Usage)
    trace: list[dict[str, Any]] = field(default_factory=list)
    plan: dict[str, Any] = field(default_factory=dict)
    rounds: int = 0

    def emit(self, stage: str, **data: Any) -> None:
        event = {"stage": stage, "t": round(time.perf_counter() - self.t0, 2), **data}
        self.trace.append(event)
        if self.on_event:
            self.on_event(event)

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise TrialCancelled(self.trial_id)


# --------------------------------------------------------------------------- engine
class VerdictEngine:
    def __init__(self, index: HybridIndex, llm: LLM, settings: Settings = SETTINGS):
        self.index = index
        self.llm = llm
        self.s = settings

    # -- public ---------------------------------------------------------------
    def ask(self, question: str, on_event: EventHandler | None = None,
            cancel: threading.Event | None = None) -> TrialResult:
        run = _Run(question, EvidencePool(self.s.max_evidence), on_event, cancel)
        run.emit("start", question=question, trial_id=run.trial_id)

        # 1. PLAN ---------------------------------------------------------------
        plan = self._call(run, PLANNER, f"Question: {question}", QueryPlan, "low")
        queries = _dedupe([q for q in plan.search_queries if q.strip()][:3] + [question])
        run.plan = {"intent": plan.intent, "queries": queries, "reasoning": plan.reasoning}
        if plan.intent == "not_a_question":
            # Don't trust the planner blindly: a misclassified real question would be
            # silently dropped. Only skip retrieval if nothing in the corpus matches well.
            top = self.index.search(question, k=1)
            if not top or (top[0].rerank_score if top[0].rerank_score is not None else top[0].score) < self.s.chitchat_max_score:
                run.emit("plan", **run.plan)
                return self._verdict(run, [], [], chitchat=True)
            run.plan.update(intent="lookup", override="planner said chit-chat, but the knowledge base has a strong match")
        run.emit("plan", **run.plan)

        # 2. DISCOVERY ------------------------------------------------------------
        added = self._gather(run, queries, budget=self.s.initial_evidence)
        run.emit("retrieve", round=0, reason="initial", queries=queries, added=[e.to_dict() for e in added],
                 quarantined=list(run.pool.quarantined))

        feedback = ""
        claims: list[ClaimResult] = []
        conflicts: list[dict[str, Any]] = []
        while True:
            # 3. TESTIMONY --------------------------------------------------------
            draft = self._call(run, ADVOCATE, self._advocate_prompt(run, feedback), Draft, "medium")
            run.emit("draft", round=run.rounds, answerable=draft.answerable,
                     claims=[{"text": c.text, "source_ids": parse_source_ids(c.source_ids)} for c in draft.claims],
                     follow_up_queries=draft.follow_up_queries)

            # Self-ask: the advocate named a missing fact (e.g. the next hop) -> go find it.
            if draft.follow_up_queries and run.rounds < self.s.max_rounds:
                follow = _dedupe(draft.follow_up_queries)[:3]
                if added := self._gather(run, follow, budget=self.s.round_evidence, round_=run.rounds + 1):
                    run.rounds += 1
                    run.emit("retrieve", round=run.rounds, reason="follow_up", queries=follow,
                             added=[e.to_dict() for e in added], quarantined=list(run.pool.quarantined))
                    feedback = ""
                    continue

            if not draft.answerable or not draft.claims:
                claims, conflicts = [], []
                break

            # 4. CROSS-EXAMINATION ---------------------------------------------------
            exam = self._call(run, SKEPTIC, self._skeptic_prompt(run, draft), CrossExamination, "low", role="verifier")
            claims = self._ground(draft, exam, run.pool)
            conflicts = self._conflicts(exam, run.pool)
            run.emit("cross_examine", round=run.rounds, claims=[asdict(c) for c in claims], conflicts=conflicts)

            # Corrective retrieval: search for what failed; re-draft only if new evidence appears.
            failed = [c for c in claims if c.verdict in FAIL]
            if failed and run.rounds < self.s.max_rounds:
                qs = [c.text for c in failed]
                if added := self._gather(run, qs, budget=self.s.round_evidence, round_=run.rounds + 1):
                    run.rounds += 1
                    run.emit("retrieve", round=run.rounds, reason="corrective", queries=qs,
                             added=[e.to_dict() for e in added], quarantined=list(run.pool.quarantined))
                    feedback = _feedback(failed)
                    continue
            break

        # 5. VERDICT --------------------------------------------------------------
        return self._verdict(run, claims, conflicts)

    # -- steps ----------------------------------------------------------------
    def _call(self, run: _Run, system: str, user: str, schema: type[T], effort: str, role: str = "main") -> T:
        run.check()  # cancellation point before every (paid) LLM call
        return self.llm.structured(system=system, user=user, schema=schema, effort=effort, role=role, usage=run.usage)

    def _gather(self, run: _Run, queries: list[str], budget: int, round_: int = 0) -> list[Evidence]:
        """Retrieve for several queries under a per-round budget.

        Round-robin across queries (every query's best passage before any query's
        second best), so one broad query cannot crowd out the others, and each later
        round keeps room for the follow-up facts it was started to find.

        Later rounds search for something specific (a missing hop, a failed claim), so
        they only admit passages the cross-encoder scores as relevant. Searching for a
        fabricated claim otherwise drags in junk and buys another paid re-draft."""
        run.check()

        def relevant(h: Hit) -> bool:
            return round_ == 0 or h.rerank_score is None or h.rerank_score >= self.s.followup_min_score

        results = [(q, [h for h in self.index.search(q, k=self.s.evidence_per_query) if relevant(h)]) for q in queries]
        added: list[Evidence] = []
        for rank in range(self.s.evidence_per_query):
            for q, hits in results:
                if rank < len(hits) and len(added) < budget and (ev := run.pool.admit(hits[rank], q, round_)):
                    added.append(ev)
        if self.s.version_links:
            for ev in list(added):
                versions = self.index.versions_of(ev.hit.chunk.doc_id)
                for h in self.index.search_within(ev.query, versions, k=1) if versions else []:
                    if linked := run.pool.admit(h, ev.query, round_, via=f"version link from {ev.sid}"):
                        added.append(linked)
        return added

    @staticmethod
    def _advocate_prompt(run: _Run, feedback: str) -> str:
        parts = [f"<evidence>\n{run.pool.render()}\n</evidence>", f"Question: {run.question}"]
        if feedback:
            parts.append(feedback)
        return "\n\n".join(parts)

    @staticmethod
    def _skeptic_prompt(run: _Run, draft: Draft) -> str:
        claims = "\n".join(
            f"C{i}. {c.text} (cites: {', '.join(parse_source_ids(c.source_ids)) or 'nothing'})"
            for i, c in enumerate(draft.claims, start=1)
        )
        return (
            f"<evidence>\n{run.pool.render()}\n</evidence>\n\nQuestion: {run.question}\n\n"
            f"<claims>\n{claims}\n</claims>\n\nclaim_index is the number after C (1-based)."
        )

    def _ground(self, draft: Draft, exam: CrossExamination, pool: EvidencePool) -> list[ClaimResult]:
        """Attach the verifier's ruling to each claim, then audit the verifier itself."""
        n = len(draft.claims)
        indices = [chk.claim_index for chk in exam.checks]
        # The prompt asks for 1-based indices; detect a model that answered 0-based anyway.
        offset = 0 if (0 in indices and n not in indices) else 1
        by_index: dict[int, Any] = {}
        for chk in exam.checks:
            i = chk.claim_index - offset
            if 0 <= i < n and i not in by_index:
                by_index[i] = chk

        results = []
        for i, dc in enumerate(draft.claims):
            cited = parse_source_ids(dc.source_ids)
            r = ClaimResult(index=i + 1, text=dc.text, source_ids=cited, verdict="unsupported")
            if bad := [s for s in cited if pool.get(s) is None]:
                r.notes.append(f"cited non-existent evidence {', '.join(bad)}")
                r.source_ids = [s for s in cited if s not in bad]
            chk = by_index.get(i)
            if chk is None:
                r.explanation = "The verifier returned no ruling for this claim."
                results.append(r)
                continue
            r.verdict, r.explanation = chk.verdict, chk.explanation
            r.quote, r.quote_source = chk.quote, (parse_source_ids([chk.source_id]) or [""])[0]

            if r.verdict in ("supported", "partially_supported", "contradicted"):
                ev = pool.get(r.quote_source) if r.quote_source else None
                r.quote_match = round(quote_support(r.quote, ev.full_text), 2) if ev else 0.0
                if r.quote_match < self.s.quote_match_threshold:
                    r.notes.append(f"verifier quote not found in {r.quote_source or 'any source'} "
                                   f"(match {r.quote_match:.0%}); ruling '{r.verdict}' rejected")
                    r.verdict = "unsupported"
                elif r.verdict in KEEP and r.quote_source not in r.source_ids:
                    r.source_ids.append(r.quote_source)  # citation repair
                    r.notes.append(f"citation repaired: evidence found in {r.quote_source}")

            if r.verdict in KEEP:
                self._check_numbers(r, pool)
            results.append(r)
        return results

    @staticmethod
    def _check_numbers(r: ClaimResult, pool: EvidencePool) -> None:
        """Every number in a kept claim must come from its evidence. A number that is a
        sum/difference of evidence numbers is honest arithmetic -> partially supported.
        Any other unknown number is treated as wrong -> unsupported."""
        evidence = [r.quote] + [e.full_text for s in r.source_ids if (e := pool.get(s))]
        for value in unverified_numbers(r.text, evidence):
            if other := next((e for e in pool.items if value in numbers_in(e.full_text)), None):
                r.source_ids.append(other.sid)  # the number is in the evidence, just not in what was cited
                evidence.append(other.full_text)
                r.notes.append(f"citation repaired: {value} is stated in {other.sid}")
            elif how := explain_number(value, evidence):
                r.notes.append(f"{value} is computed ({how}), not stated in the evidence")
                r.verdict = "partially_supported"
            else:
                r.notes.append(f"number {value} does not appear in the cited evidence; claim rejected")
                r.verdict = "unsupported"
                return

    @staticmethod
    def _conflicts(exam: CrossExamination, pool: EvidencePool) -> list[dict[str, Any]]:
        out = []
        for c in exam.conflicts:
            a = (parse_source_ids([c.source_a]) or [""])[0]
            b = (parse_source_ids([c.source_b]) or [""])[0]
            ea, eb = pool.get(a), pool.get(b)
            if not ea or not eb or ea.hit.chunk.doc_id == eb.hit.chunk.doc_id:
                continue
            pref = (parse_source_ids([c.preferred_source]) or [""])[0]

            def side(sid: str, e: Evidence, statement: str) -> dict[str, Any]:
                m = e.hit.chunk.metadata
                return {"sid": sid, "doc_id": e.hit.chunk.doc_id, "title": e.hit.chunk.title,
                        "date": m.get("effective_date", ""), "status": m.get("status", ""), "statement": statement}

            out.append({"topic": c.topic, "a": side(a, ea, c.statement_a), "b": side(b, eb, c.statement_b),
                        "preferred": pref if pref in (a, b) else "", "resolution": c.resolution})
        return out

    def _verdict(self, run: _Run, claims: list[ClaimResult], conflicts: list[dict[str, Any]],
                 chitchat: bool = False) -> TrialResult:
        """The judge is plain code: deterministic, auditable, impossible to sweet-talk."""
        kept = [c for c in claims if c.kept]
        abstained = not kept
        if chitchat:
            answer = "I answer questions about the knowledge base. Ask me about a policy, a service, an incident or a product."
        elif abstained:
            rejected = len(claims) - len(kept)
            answer = ABSTAIN
            if rejected:
                answer += (f" ({rejected} drafted claim{'s' if rejected != 1 else ''} failed cross-examination "
                           f"and {'were' if rejected != 1 else 'was'} withheld.)")
        else:
            answer = " ".join(
                f"{c.text} [{', '.join(c.source_ids)}]"
                + (" (partially supported)" if c.verdict == "partially_supported" else "")
                for c in kept
            )

        # Trust = how much of the draft survived x how relevant the evidence is x conflict penalty.
        n = len(claims)
        support = (sum(c.verdict == "supported" for c in claims)
                   + 0.5 * sum(c.verdict == "partially_supported" for c in claims)) / n if n else 0.0
        cited = {s for c in kept for s in c.source_ids}
        scores = [e.hit.rerank_score for e in run.pool.items if e.sid in cited and e.hit.rerank_score is not None]
        retrieval = sigmoid(max(scores)) if scores else (1.0 if kept else 0.0)
        conflict_factor = 0.85 if any(not c["preferred"] for c in conflicts) else 1.0
        trust = 0 if abstained else round(100 * support * (0.5 + 0.5 * retrieval) * conflict_factor)
        label = "abstained" if abstained else "high" if trust >= 75 else "medium" if trust >= 45 else "low"
        factors = {"claim_support": round(support, 3), "retrieval_confidence": round(retrieval, 3),
                   "conflict_factor": conflict_factor}

        usage = run.usage.snapshot()
        run.emit("verdict", answer=answer, abstained=abstained, trust_score=trust, trust_label=label,
                 trust_factors=factors, conflicts=conflicts, usage=usage)
        return TrialResult(
            trial_id=run.trial_id, question=run.question, answer=answer, abstained=abstained, trust_score=trust,
            trust_label=label, trust_factors=factors, claims=claims, conflicts=conflicts,
            evidence=[e.to_dict() for e in run.pool.items], quarantined=run.pool.quarantined, plan=run.plan,
            rounds=run.rounds, trace=run.trace, usage=usage, seconds=round(time.perf_counter() - run.t0, 2),
            draft_answer=" ".join(f"{c.text} [{', '.join(c.source_ids)}]" for c in claims) if claims else ABSTAIN,
            draft_abstained=not claims,
        )


def _dedupe(items: list[str]) -> list[str]:
    seen, out = set(), []
    for it in items:
        key = it.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(it.strip())
    return out


def _feedback(failed: list[ClaimResult]) -> str:
    lines = "\n".join(f"- \"{c.text}\": {c.verdict}. {c.explanation}" for c in failed)
    return (
        "<review>\nA fact-checker rejected these claims from your previous draft:\n"
        f"{lines}\nNew evidence has been added above. Write a new draft: fix each rejected claim "
        "using the evidence, or drop it if the evidence still does not support it.\n</review>"
    )
