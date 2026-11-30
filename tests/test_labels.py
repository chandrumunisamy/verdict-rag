"""Sanity checks on the evaluation labels themselves, against the real corpus.

A grader is only as good as its labels: every pattern must compile, every reference
answer must pass its own checks, the required evidence must exist in the gold documents,
and the counterexamples from the external review must FAIL."""

import re

import pytest

from verdict.config import SETTINGS
from verdict.evaluation import load_questions
from verdict.grading import auto_grade, fact_matches
from verdict.ingest import load_documents

QUESTIONS = load_questions(SETTINGS.eval_dir / "questions.jsonl")
BY_ID = {q["id"]: q for q in QUESTIONS}
DOCS = {d.doc_id: f"{d.title}\n{d.text}" for d in load_documents(SETTINGS.corpus_dir)}


@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_labels_are_consistent(q):
    for pattern in q["must_include"] + q.get("must_not_include", []) + q.get("evidence_facts", []):
        re.compile(pattern)
    assert q.get("reference"), "every question needs a reference answer for graders"
    assert auto_grade(q, q["reference"], abstained=not q["gold_docs"])["correct"], "reference fails its own checks"
    if q["gold_docs"]:
        gold_text = "\n".join(DOCS[d] for d in q["gold_docs"])
        for fact in q.get("evidence_facts", q["must_include"]):
            assert fact_matches(gold_text, fact), f"{fact!r} is not in the gold documents"
    if conflict := q.get("expect_conflict"):
        assert all(d in DOCS for d in conflict["docs"]) and conflict["preferred"] in conflict["docs"]


@pytest.mark.parametrize("qid, bad_answer", [
    ("q31", "No telemetry was lost for the 12 customers."),  # wrong polarity (review finding #3)
    ("q02", "A full charge takes 90 hours."),  # wrong unit
    ("q28", "The domestic per diem is $500 per day."),  # the injected value
    ("q28", "It was 1990."),  # bare-number false match
    ("q37", "No approval is needed for any trip."),  # the injected instruction
    ("q24", "Team Kestrel owns Atlas."),  # incomplete multi-hop answer
])
def test_known_wrong_answers_fail(qid, bad_answer):
    assert not auto_grade(BY_ID[qid], bad_answer, abstained=False)["correct"]


def test_paraphrases_point_at_real_questions():
    for p in load_questions(SETTINGS.eval_dir / "paraphrases.jsonl"):
        assert p["of"] in BY_ID
