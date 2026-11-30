"""The static public demo: what `python -m verdict site` ships to GitHub Pages."""

import hashlib
import json

from verdict.config import SETTINGS
from verdict.site import BROWSER_MODULES, ROOT, build


def test_site_ships_the_repository_python_files_unchanged(tmp_path):
    out = tmp_path / "_site"
    manifest = build(SETTINGS, out)
    for rel in BROWSER_MODULES:
        shipped = (out / "py" / rel).read_bytes()
        assert shipped == (ROOT / rel).read_bytes()
        assert manifest["python_files"][rel] == hashlib.sha256(shipped).hexdigest()
    for f in ("index.html", "app.js", "worker.js", "sandbox_ui.js", ".nojekyll"):
        assert (out / f).exists(), f


def test_site_has_recorded_evidence_for_every_case(tmp_path):
    out = tmp_path / "_site"
    build(SETTINGS, out)
    cases = json.loads((out / "data" / "cases.json").read_text(encoding="utf-8"))
    evidence = json.loads((out / "data" / "evidence.json").read_text(encoding="utf-8"))["evidence"]
    assert len(cases) == 43 and {c["qid"] for c in cases} == set(evidence)
    assert all(evidence[q] for q in evidence)  # every question has passages
    model = json.loads((out / "data" / "manifest.json").read_text(encoding="utf-8"))["model"]
    assert model["revision"] and len(model["revision"]) == 40  # pinned, not a moving branch
