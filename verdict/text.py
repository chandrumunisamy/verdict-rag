"""Word tokenizer and light stemmer shared by BM25, the rule checker and the browser demo.

Standard library only, so the public demo can run it in the visitor's browser (Pyodide).
"""

from __future__ import annotations

import re

_TOKEN = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")
STOPWORDS = frozenset([
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "has",
    "have", "how", "i", "if", "in", "is", "it", "its", "me", "my", "of", "on", "or", "our",
    "that", "the", "their", "this", "to", "was", "we", "what", "when", "where", "which", "who", "why", "will",
    "with", "you", "your",
])
_DOUBLE = re.compile(r"([b-df-hj-np-tv-z])\1$")


def light_stem(tok: str) -> str:
    """A deliberately conservative English suffix stripper.

    Handles the inflections that matter for retrieval (plurals, -ing, -ed, final -e)
    so "rollouts" ~ "rollout", "routing" ~ "route", "approved" ~ "approve", without
    the over-stemming of a full Porter stemmer. Identifiers and numbers pass through."""
    if len(tok) <= 3 or not tok.isalpha():
        return tok
    if tok.endswith("ies") and len(tok) > 4:
        tok = tok[:-3] + "y"
    elif tok.endswith("sses"):
        tok = tok[:-2]
    elif tok.endswith("s") and not tok.endswith(("ss", "us", "is")):
        tok = tok[:-1]
    for suffix in ("ing", "ed"):
        if tok.endswith(suffix) and len(tok) - len(suffix) >= 4:
            tok = tok[: -len(suffix)]
            if _DOUBLE.search(tok) and not tok.endswith(("ll", "ss", "zz")):
                tok = tok[:-1]
            break
    if tok.endswith("e") and len(tok) > 4:
        tok = tok[:-1]
    return tok


def tokenize(text: str, stem: bool = False) -> list[str]:
    """Lowercase word tokens. Compound tokens (``inc-2041``, ``motor_events``) are kept
    whole *and* split into parts, so both "INC-2041" and "2041" match."""
    out: list[str] = []
    for tok in _TOKEN.findall(text.lower()):
        if tok in STOPWORDS:
            continue
        out.append(light_stem(tok) if stem else tok)
        if any(sep in tok for sep in "-_."):
            for part in re.split(r"[-_.]", tok):
                if part and part not in STOPWORDS:
                    out.append(light_stem(part) if stem else part)
    return out
