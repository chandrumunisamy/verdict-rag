"""The deterministic baseline verifier: plain rules, no model.

A claim is SUPPORTED if one evidence sentence (with its section header) passes every
check below; otherwise it is REJECTED with the reason from the closest candidate.

1. numbers  - every number in the claim occurs in the sentence, with a compatible unit
              ("90 minutes" does not match "90 hours"; "$90" matches "$90").
2. entities - every name-like word in the claim (capitalised or containing a digit:
              Mk3, INC-2107, Marcus) occurs in the sentence or its header.
3. polarity - the claim and the sentence agree on negation (no / not / never ...).
4. binding  - a claim word that occurs elsewhere in the same passage must occur in the
              chosen sentence too. "domestic ... $120" fails when "domestic" is on another
              line than "$120": the number is attached to something else.
5. coverage - at least half of the claim's content words occur in the sentence or header
              (tolerates paraphrase, rejects unrelated sentences).

The rules were written from these principles before the benchmark cases were run.
They cannot read order or direction ("from 95 to 180" vs "from 180 to 95") and they
rely on surface words, so paraphrase and unseen qualifiers are their known weak spots.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..grounding import _NUMBER_WORDS
from ..text import tokenize

COVERAGE = 0.5
NEGATIONS = {"no", "not", "never", "none", "nothing", "without", "cannot", "nobody", "neither", "nor"}
_UNITS = {
    "ms": "ms", "millisecond": "ms", "milliseconds": "ms",
    "second": "second", "seconds": "second", "sec": "second", "secs": "second",
    "minute": "minute", "minutes": "minute", "min": "minute", "mins": "minute",
    "hour": "hour", "hours": "hour", "hr": "hour", "hrs": "hour",
    "day": "day", "days": "day", "week": "week", "weeks": "week",
    "month": "month", "months": "month", "year": "year", "years": "year",
    "kg": "kg", "kilogram": "kg", "kilograms": "kg", "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb",
    "m/s": "m/s", "%": "percent",
}
# Digits glued to letters or a hyphen are identifiers (INC-2041, ADR-007, p99, Ed25519),
# not quantities; the entity check covers them. (v1 counted them as numbers: a bug.)
_NUM = re.compile(r"(\$)?(?<![\w.\-])(\d[\d,]*(?:\.\d+)?)(?:\s*-\s*|\s*)(m/s|%|[a-z]+)?", re.I)
_QUANTITY_WORD = re.compile(r"\$?\d[\d,.]*(?:-[a-z]+)?", re.I)
_NUMWORD = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b", re.I)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+\-./']*")
_SPLIT = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z0-9\"'(-])")


def numbers(text: str) -> list[tuple[float, str | None]]:
    """(value, canonical unit or None) for every number; "$" means unit "usd"."""
    text = _NUMWORD.sub(lambda m: str(_NUMBER_WORDS[m.group(1).lower()]), text)
    out = []
    for m in _NUM.finditer(text):
        try:
            value = float(m.group(2).replace(",", ""))
        except ValueError:
            continue
        unit = _UNITS.get((m.group(3) or "").lower())
        if m.group(1) and unit is None:
            unit = "usd"
        out.append((value, unit))
    return out


def negated(text: str) -> bool:
    words = {w.lower() for w in re.findall(r"[A-Za-z']+", text)}
    return bool(words & NEGATIONS) or any(w.endswith("n't") for w in words)


def entities(claim: str) -> list[str]:
    """Name-like words (capitalised, or containing a digit), skipping the first word and pure numbers."""
    found = []
    for i, w in enumerate(_WORD.findall(claim)):
        w = w.strip(".'")
        # Quantities ("3-year", "2,400") are checked by the number rule, not as names. (v1 bug.)
        if i == 0 or not w or _QUANTITY_WORD.fullmatch(w):
            continue
        if w[0].isupper() or any(c.isdigit() for c in w):
            toks = tokenize(w, stem=True)
            if toks:
                found.append(toks[0])
    return found


@dataclass
class RuleDecision:
    supported: bool
    reason: str
    evidence_id: str = ""
    sentence: str = ""
    checks: dict[str, bool] = field(default_factory=dict)


def _check(claim: str, sentence: str, header: str, passage_tokens: set[str]) -> tuple[dict[str, bool], float]:
    c_toks = set(tokenize(claim, stem=True))
    s_toks = set(tokenize(sentence, stem=True)) | set(tokenize(header, stem=True))
    s_nums = numbers(sentence)
    nums_ok = all(any(v == sv and (u is None or su is None or u == su) for sv, su in s_nums) for v, u in numbers(claim))
    coverage = len(c_toks & s_toks) / len(c_toks) if c_toks else 0.0
    checks = {
        "numbers": nums_ok,
        "entities": all(e in s_toks for e in entities(claim)),
        "polarity": negated(claim) == negated(sentence),
        "binding": not ((c_toks & passage_tokens) - s_toks),
        "coverage": coverage >= COVERAGE,
    }
    return checks, coverage


def verify(claim: str, evidence: list[dict]) -> RuleDecision:
    """``evidence``: [{"id", "header", "text"}]. Deterministic; no model involved."""
    best: tuple[int, float, RuleDecision] | None = None
    for ev in evidence:
        passage_tokens = set(tokenize(ev["text"], stem=True))
        for sentence in (s.strip(" -*\t") for s in _SPLIT.split(ev["text"])):
            if not sentence:
                continue
            checks, coverage = _check(claim, sentence, ev["header"], passage_tokens)
            passed = sum(checks.values())
            if passed == len(checks):
                return RuleDecision(True, "every check passed", ev["id"], sentence, checks)
            failed = [k for k, ok in checks.items() if not ok]
            d = RuleDecision(False, f"closest sentence fails: {', '.join(failed)}", ev["id"], sentence, checks)
            if best is None or (passed, coverage) > best[:2]:
                best = (passed, coverage, d)
    return best[2] if best else RuleDecision(False, "no evidence")
