from verdict.evaluation import retrieval_metrics
from verdict.grading import fact_matches
from verdict.grounding import parse_source_ids, quote_support
from verdict.ingest import chunk_document, parse_front_matter, split_sections
from verdict.types import Document


def test_front_matter_parsing():
    meta, body = parse_front_matter('---\ntitle: "Travel Policy"\nversion: 3.0\n---\n# Hello\n')
    assert meta == {"title": "Travel Policy", "version": "3.0"}
    assert body.startswith("# Hello")


def test_sections_follow_heading_hierarchy():
    secs = split_sections("# T\nintro\n## A\na text\n### A1\ndeep\n## B\nb text")
    assert [(p, t) for p, t in secs] == [
        (["T"], "intro"), (["T", "A"], "a text"), (["T", "A", "A1"], "deep"), (["T", "B"], "b text")
    ]


def test_headings_inside_code_blocks_are_ignored():
    secs = split_sections("# T\n```\n# not a heading\n```\n")
    assert len(secs) == 1


def test_chunks_carry_breadcrumbs_and_contextual_header():
    doc = Document("d", "Atlas Overview", "d.md", "# Atlas\n\n## SLOs\n\np99 under 120 ms.",
                   {"effective_date": "2025-04-20", "status": "active"})
    (chunk,) = chunk_document(doc)
    assert chunk.section == "SLOs"
    assert chunk.header == "Atlas Overview > SLOs (effective 2025-04-20, active)"
    assert chunk.indexed_text(contextual=True).startswith("Atlas Overview > SLOs")
    assert chunk.indexed_text(contextual=False) == "p99 under 120 ms."


def test_long_sections_are_split_with_overlap():
    para = " ".join(f"Sentence number {i} is here." for i in range(80))
    doc = Document("d", "T", "d.md", f"# T\n\n## S\n\n{para}")
    chunks = chunk_document(doc, max_words=60, overlap_words=10)
    assert len(chunks) > 1
    assert all(len(c.text.split()) <= 60 + 12 for c in chunks)
    assert chunks[1].text.startswith("...")


def test_quote_support_accepts_verbatim_and_rejects_invented():
    src = "Atlas Path Planner > SLOs\nThe p99 latency for a route request must stay under 120 ms."
    assert quote_support("must stay under 120 ms", src) == 1.0
    assert quote_support("The p99 latency — for a route request must stay under 120 ms!", src) == 1.0
    assert quote_support("latency must never exceed 300 ms under any load", src) < 0.6


def test_parse_source_ids():
    assert parse_source_ids(["[S2]", "s3", "S2, S10"]) == ["S2", "S3", "S10"]


def test_retrieval_metrics():
    m = retrieval_metrics(["a", "b", "c"], {"b", "z"})
    assert m["hit@1"] == 0 and m["hit@3"] == 1 and m["recall@3"] == 0.5 and m["mrr"] == 0.5


def test_fact_matching_normalizes_money_and_case():
    assert fact_matches("The license costs $2,400 per robot.", "2400")
    assert fact_matches("Led by Priya Raman.", "priya raman")
    assert not fact_matches("It is $75.", "90")
    assert not fact_matches("It was 1990, or 2.90.", "90")  # word and decimal boundaries
