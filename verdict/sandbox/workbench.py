"""Free-form retrieval for the public workbench. No case IDs or prepared answers."""

from __future__ import annotations

import re
import textwrap
from collections import Counter

from ..guard import scan, strip_hidden
from ..text import tokenize


def search(archive: dict, query: str, limit: int = 4) -> list[dict]:
    scores: Counter = Counter()
    for term in sorted(set(tokenize(query, archive["stem"]))):
        for index, weight in archive["postings"].get(term, ()):
            scores[index] += weight
    return [{**archive["passages"][index], "bm25": round(score, 3)}
            for index, score in scores.most_common(limit)]


def personal_source(text: str) -> list[dict]:
    cleaned, _ = strip_hidden(text)
    if scan(cleaned):
        raise ValueError("This passage contains instructions addressed to an AI. Use a factual source passage.")
    # Bound each context for the reader and avoid splitting short sentences at whitespace.
    pieces, current = [], ""
    for part in re.split(r"(?<=[.!?])\s+|\n+", cleaned.strip()):
        part = part.strip()
        if not part:
            continue
        if len(current) + len(part) > 700 and current:
            pieces.append(current)
            current = ""
        if len(part) > 700:
            lines = textwrap.wrap(part, width=700)
            pieces.extend(lines[:-1])
            current = lines[-1]
        else:
            current = (current + " " + part).strip()
    if current:
        pieces.append(current)
    if not pieces:
        raise ValueError("Paste a source passage containing visible text.")
    return [{"id": f"P{i}", "title": "Your source", "header": "Your source", "section": f"Passage {i}", "text": p}
            for i, p in enumerate(pieces, 1)]
