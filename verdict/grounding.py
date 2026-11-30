"""Deterministic checks that keep the LLM honest.

The verifier is itself an LLM, so its output is audited in code:

* ``quote_support``: a "supported" verdict only counts if the quoted words really
  appear in the cited passage. Catches a model inventing evidence for a verdict.
* ``unverified_numbers``: every number in a claim must appear in its evidence. Wrong
  numbers are the most common and most damaging RAG hallucination ("$75" vs "$90"),
  and also the easiest to check exactly. Derived numbers (22 + 10 = 32 days) are not
  in any source, so they are downgraded to "partially supported" rather than rejected:
  the answer may be right, but it was computed, not quoted.
"""

from __future__ import annotations

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SUBS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b")
_NUMBER_RE = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_SUBS).lower()
    return _NON_ALNUM.sub(" ", text).strip()


def quote_support(quote: str, source: str) -> float:
    """Fraction of the quote that can be found in the source (1.0 = verbatim).

    Exact phrase match after normalization (on word boundaries, so "90" does not
    match inside "190"). Quotes of 4+ words may instead match on word trigrams, which
    tolerates ellipses and small edits but rejects paraphrase and invented text.
    Short quotes get no such slack: they must appear as one contiguous phrase."""
    q, s = normalize(quote), normalize(source)
    if not q:
        return 0.0
    if f" {q} " in f" {s} ":
        return 1.0
    qt, st = q.split(), s.split()
    if len(qt) < 4:
        return 0.0
    q_grams = {tuple(qt[i : i + 3]) for i in range(len(qt) - 2)}
    s_grams = {tuple(st[i : i + 3]) for i in range(len(st) - 2)}
    return len(q_grams & s_grams) / len(q_grams)


def numbers_in(text: str) -> set[str]:
    """Numbers mentioned in text, canonicalized: "$2,400" -> "2400", "02" -> "2",
    "ten" -> "10", "99.95%" -> "99.95"."""
    t = _NUMBER_WORD_RE.sub(lambda m: str(_NUMBER_WORDS[m.group(1)]), unicodedata.normalize("NFKC", text).lower())
    out = set()
    for m in _NUMBER_RE.finditer(t):
        try:
            out.add(f"{float(m.group(0).replace(',', '')):g}")
        except ValueError:
            continue
    return out


def unverified_numbers(claim: str, evidence: list[str]) -> list[str]:
    """Numbers in the claim that appear in none of the evidence texts."""
    found = set().union(*(numbers_in(e) for e in evidence)) if evidence else set()
    return sorted(numbers_in(claim) - found, key=lambda x: float(x))


def explain_number(value: str, evidence: list[str]) -> str | None:
    """If ``value`` is the sum or difference of two numbers in the evidence, return
    the derivation ("22 + 10"); otherwise None. Only + and - are tried: they cover
    totals and deltas, and allowing more operations would let almost any wrong number
    be "explained" by some coincidental product."""
    target = float(value)
    nums = sorted({float(n) for e in evidence for n in numbers_in(e)})
    for i, a in enumerate(nums):
        for b in nums[i:]:
            if abs(a + b - target) < 1e-9:
                return f"{b:g} + {a:g}"
            if abs(b - a - target) < 1e-9 and a != b:
                return f"{b:g} - {a:g}"
    return None


_CITATION = re.compile(r"\bS\d+\b")


def parse_source_ids(ids: list[str]) -> list[str]:
    """Normalize model-written citations like "[S2]", "s2", "S2, S3" to ["S2", "S3"]."""
    out: list[str] = []
    for raw in ids:
        for m in _CITATION.findall(raw.upper()):
            if m not in out:
                out.append(m)
    return out
