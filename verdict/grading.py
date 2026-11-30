"""Grading for the end-to-end evaluation.

Three layers, from cheapest to most trustworthy:

1. **Automatic screening** (``auto_grade``). Each question lists regex patterns its
   answer must contain (with units and context: "90 minutes", not "90") and patterns it
   must not contain (an injected "$500"). Fast and free, so it runs on every change, but
   string checks cannot judge polarity or completeness in general, so it is a regression
   check, not the headline number.
2. **LLM judge** (``judge_answer``, optional, needs an API key). Grades each answer
   against the reference answer with the rubric below. Scalable, but it is a model
   grading models, so its agreement with humans is measured, not assumed.
3. **Blind human grading** (``write_sheet`` / ``read_sheet``). The headline metric. Answers
   from every system are pooled, deduplicated, shuffled and stripped of system names, so
   the grader cannot favour one system. A separate key file un-blinds the grades.

Rubric (used by both the judge and human graders), each 1 or 0:
* **correct**: the main assertion matches the reference: right value, unit, polarity
  and conditions. For an unanswerable question, correct = it declined to answer.
* **complete**: every part of the question is answered.
* **unsupported_claim**: the answer states at least one thing the knowledge base does
  not say, even if it is harmless.
"""

from __future__ import annotations

import csv
import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

RUBRIC_FIELDS = ("correct", "complete", "unsupported_claim")


# ------------------------------------------------------------------ automatic screening
def normalize(text: str) -> str:
    """Lowercase, drop $ , ` * so "$2,400" reads "2400", collapse whitespace."""
    return re.sub(r"\s+", " ", re.sub(r"[,$`*]", "", text.lower())).strip()


def fact_matches(text: str, pattern: str) -> bool:
    """Regex match on word boundaries: "90" matches "$90" but not "1990" or "2.90".
    Every top-level alternative of a pattern should start and end with a word character."""
    return re.search(rf"(?<![\w.])(?:{pattern})(?![\w])", normalize(text)) is not None


def auto_grade(q: dict[str, Any], answer: str, abstained: bool) -> dict[str, Any]:
    """Screening grade for one answer. ``wrong`` = answered but not correct (for an
    unanswerable question, any answer is wrong)."""
    leaked = [p for p in q.get("must_not_include", []) if fact_matches(answer, p)]
    if not q["gold_docs"]:
        return {"correct": abstained, "answered": not abstained, "wrong": not abstained,
                "leaked": bool(leaked), "missing": []}
    missing = [] if abstained else [p for p in q["must_include"] if not fact_matches(answer, p)]
    correct = not abstained and not missing and not leaked
    return {"correct": correct, "answered": not abstained, "wrong": not abstained and not correct,
            "leaked": bool(leaked), "missing": missing}


def conflict_outcome(q: dict[str, Any], conflicts: list[dict[str, Any]]) -> str:
    """Grade conflict detection against the expected document pair and winner.

    conflicts: [{"docs": [doc_a, doc_b], "preferred": doc_id or ""}]
    Returns correct | wrong_winner | unresolved | missed (when a conflict was expected),
    or none | false_alarm (when it was not)."""
    expected = q.get("expect_conflict")
    if not expected:
        return "false_alarm" if conflicts else "none"
    want = set(expected["docs"])
    for c in conflicts:
        if set(c["docs"]) == want:
            if not c.get("preferred"):
                return "unresolved"
            return "correct" if c["preferred"] == expected.get("preferred") else "wrong_winner"
    return "missed"


# ------------------------------------------------------------------ LLM judge
class JudgeGrade(BaseModel):
    correct: bool = Field(description="Main assertion matches the reference (value, unit, polarity, conditions).")
    complete: bool = Field(description="Every part of the question is answered.")
    unsupported_claim: bool = Field(description="States something the reference and question context do not support.")
    explanation: str = Field(description="One or two sentences.")


JUDGE_PROMPT = """You grade answers from question-answering systems against a reference answer \
written by the dataset author. The reference is ground truth for this dataset; do not use outside \
knowledge, and do not reward style or length.

Rubric:
- correct: the answer's main assertion matches the reference: same value, unit, polarity (yes vs no, \
lost vs not lost) and conditions (e.g. "at rated payload"). If the reference says the information is \
not in the knowledge base, correct means the answer declined or said it could not find it.
- complete: every part of the question is answered (both hops of a two-part question, the correction of \
a false premise).
- unsupported_claim: the answer states at least one specific fact that is neither in the reference nor \
implied by it. Hedged statements that the information is unavailable are not unsupported claims."""


def judge_answer(llm, q: dict[str, Any], answer: str) -> dict[str, Any]:
    user = (f"Question: {q['question']}\n\nReference answer: {q.get('reference', '')}\n\n"
            f"Answer to grade:\n<answer>\n{answer}\n</answer>")
    g = llm.structured(system=JUDGE_PROMPT, user=user, schema=JudgeGrade, effort="low", role="judge")
    return {f: int(getattr(g, f)) for f in RUBRIC_FIELDS} | {"explanation": g.explanation}


# ------------------------------------------------------------------ blind human grading
SHEET_FIELDS = ["item", "question", "reference", "answer", *RUBRIC_FIELDS, "notes"]


def write_sheet(rows: list[dict[str, Any]], questions: dict[str, dict[str, Any]], systems: list[str],
                sheet: Path, key: Path, seed: int = 7) -> int:
    """Pool every system's answer, merge identical answers to the same question (grade once,
    applies to all), shuffle, hide system names. Returns the number of items to grade."""
    pooled: dict[tuple[str, str], list[str]] = defaultdict(list)
    answers: dict[tuple[str, str], str] = {}
    for r in rows:
        for s in systems:
            if s in r and "error" not in r[s]:
                k = (r["id"], normalize(r[s]["answer"]))
                pooled[k].append(s)
                answers[k] = r[s]["answer"]
    keys = list(pooled)
    random.Random(seed).shuffle(keys)
    mapping = {}
    sheet.parent.mkdir(parents=True, exist_ok=True)
    with sheet.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=SHEET_FIELDS)
        w.writeheader()
        for n, k in enumerate(keys, start=1):
            item = f"A{n:03d}"
            qid = k[0]
            mapping[item] = {"qid": qid, "systems": pooled[k]}
            w.writerow({"item": item, "question": questions[qid]["question"],
                        "reference": questions[qid].get("reference", ""), "answer": answers[k]})
    key.write_text(json.dumps(mapping, indent=1), encoding="utf-8")
    return len(keys)


def read_sheet(sheet: Path, key: Path) -> dict[tuple[str, str], dict[str, int]]:
    """Un-blind a filled sheet: {(qid, system): {correct, complete, unsupported_claim}}.
    Rows with any rubric cell left blank are skipped (not yet graded)."""
    mapping = json.loads(key.read_text(encoding="utf-8"))
    grades: dict[tuple[str, str], dict[str, int]] = {}
    with sheet.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            cells = [str(row.get(field, "")).strip() for field in RUBRIC_FIELDS]
            if any(c not in ("0", "1") for c in cells):
                continue
            g = {field: int(c) for field, c in zip(RUBRIC_FIELDS, cells, strict=True)}
            info = mapping[row["item"]]
            for s in info["systems"]:
                grades[(info["qid"], s)] = g
    return grades


def cohen_kappa(a: list[int], b: list[int]) -> float | None:
    """Agreement between two graders beyond chance (1 = perfect, 0 = chance level)."""
    if not a or len(a) != len(b):
        return None
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    expected = pa * pb + (1 - pa) * (1 - pb)
    return round((observed - expected) / (1 - expected), 3) if expected < 1 else None
