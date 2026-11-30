import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from verdict.config import SETTINGS  # noqa: E402
from verdict.ingest import chunk_document  # noqa: E402
from verdict.retrieval import HashingEmbedder, HybridIndex, OverlapReranker  # noqa: E402
from verdict.types import Document  # noqa: E402

DOCS = [
    Document("atlas", "Atlas Path Planner", "atlas.md",
             "# Atlas\n\n## Service Level Objectives\n\nThe p99 latency for a route request must stay under 120 ms.\n\n"
             "## Ownership\n\nAtlas is owned by Team Kestrel.",
             {"effective_date": "2025-04-20", "status": "active"}),
    Document("teams", "Engineering Teams", "teams.md",
             "# Teams\n\n## Team Kestrel\n\nTeam Kestrel is led by Priya Raman.\n\n## Team Osprey\n\nTeam Osprey is led by Marcus Bell.",
             {"effective_date": "2025-05-01", "status": "active"}),
    Document("travel-2023", "Travel Policy", "travel-2023.md",
             "# Travel\n\n## Per Diem\n\nDomestic travel: $75 per day.",
             {"effective_date": "2023-01-15", "status": "superseded"}),
    Document("travel-2025", "Travel Policy", "travel-2025.md",
             "# Travel\n\n## Per Diem\n\nDomestic travel: $90 per day.",
             {"effective_date": "2025-02-01", "status": "active", "supersedes": "travel-2023"}),
]


@pytest.fixture
def index() -> HybridIndex:
    chunks = [c for d in DOCS for c in chunk_document(d)]
    return HybridIndex(chunks, HashingEmbedder(), OverlapReranker())


@pytest.fixture
def settings():
    return SETTINGS.with_overrides(max_evidence=12, evidence_per_query=3, max_rounds=2)


def sid_for(prompt: str, phrase: str) -> str:
    """Find the evidence id whose passage contains ``phrase`` in a rendered prompt."""
    for m in re.finditer(r"\[(S\d+)\] [^\n]*\n([^\[]*)", prompt):
        if phrase.lower() in m.group(2).lower():
            return m.group(1)
    raise AssertionError(f"no evidence containing {phrase!r} in prompt")
