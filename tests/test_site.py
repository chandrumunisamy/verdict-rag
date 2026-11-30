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


def test_every_shipped_case_can_be_run_and_verified_as_the_browser_does(tmp_path):
    """Regression: the site once shipped "fabricated": null for answerable questions, which broke
    "Verify your own claim" in the browser while every server-side test passed."""
    import asyncio

    from verdict.sandbox import core

    out = tmp_path / "_site"
    build(SETTINGS, out)
    cases = json.loads((out / "data" / "cases.json").read_text(encoding="utf-8"))
    evidence = json.loads((out / "data" / "evidence.json").read_text(encoding="utf-8"))["evidence"]
    ev = lambda c: (evidence[c["qid"]], None)  # noqa: E731
    for c in cases:
        claim = c["claim"] if c["answerable"] else c["fabricated"][0]
        v = asyncio.run(core.verify_claim(c, claim, ev, None))
        assert v["known_label"]["should_accept"] is c["answerable"]
        assert asyncio.run(core.verify_claim(c, "Something nobody proposed.", ev, None))["known_label"] is None
    run = asyncio.run(core.run(cases, ev, None, seed=1))
    assert run["n_cases"] == 43
