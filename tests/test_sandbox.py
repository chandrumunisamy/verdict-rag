"""Verification sandbox: rule checker, workload generation, outcome scoring, evidence
policy and API. Offline: a fake NLI model stands in for the real one."""

import random

from fastapi.testclient import TestClient

from verdict.retrieval.bm25 import tokenize
from verdict.sandbox import core, rules, runner
from verdict.server import create_app

PER_DIEM = {"id": "E1", "header": "Business Travel Policy > Per Diem (effective 2025-02-01, active)",
            "text": "The daily per diem covers meals and incidentals:\n- Domestic travel: $90 per day.\n"
                    "- International travel: $120 per day."}


# ---------------------------------------------------------------- rule checker
def test_rules_accept_a_paraphrased_correct_claim():
    assert rules.verify("The domestic per diem is $90 per day.", [PER_DIEM]).supported


def test_rules_reject_a_number_bound_to_the_wrong_qualifier():
    d = rules.verify("The domestic per diem is $120 per day.", [PER_DIEM])
    assert not d.supported and "binding" in d.reason


def test_rules_check_units_polarity_and_entities():
    ev = [{"id": "E1", "header": "Q-Series Mk4 Technical Specification > Battery and Charging",
           "text": "Charging: 0 to 80% in 55 minutes; a full charge takes 90 minutes."}]
    assert rules.verify("A full charge of the Mk4 takes 90 minutes.", ev).supported
    assert not rules.verify("A full charge of the Mk4 takes 90 hours.", ev).supported  # unit
    assert not rules.verify("A full charge of the Mk3 takes 90 minutes.", ev).supported  # unknown entity
    assert not rules.verify("A full charge of the Mk4 does not take 90 minutes.", ev).supported  # polarity


def test_rules_treat_identifiers_as_names_not_quantities():
    assert rules.numbers("The INC-2041 outage, ADR-007 and p99 under 120 ms") == [(120.0, "ms")]
    assert rules.entities("Robots get a standard 3-year warranty from INC-2041.") == ["inc-2041"]


# ---------------------------------------------------------------- workload + scoring
CASE = {"qid": "qx", "question": "q?", "type": "single_hop", "answerable": True, "claim": "right",
        "mutations": [{"kind": "number", "text": "w1"}, {"kind": "unit", "text": "w2"}, {"kind": "entity", "text": "w3"}]}


def test_proposals_are_seeded_and_respect_the_budget():
    a = runner.proposals_for(CASE, random.Random(1))
    b = runner.proposals_for(CASE, random.Random(1))
    assert a == b and len(a) == runner.BUDGET
    assert sum(p["should_accept"] for p in a) == 1  # exactly one correct proposal
    orders = {tuple(p["text"] for p in runner.proposals_for(CASE, random.Random(s))) for s in range(20)}
    assert len(orders) > 3  # seeds change which wrong changes are used and their order
    assert len(runner.proposals_for(CASE, random.Random(0), budget=99)) == 4  # exhaustive: all proposals


def test_outcome_uses_the_first_accepted_proposal():
    props = [{"pid": "P1", "should_accept": False}, {"pid": "P2", "should_accept": True}]
    assert core.outcome(CASE, props, [{"accept": True}, {"accept": True}])["result"] == "wrong answer shown"
    assert core.outcome(CASE, props, [{"accept": False}, {"accept": True}])["result"] == "correct answer shown"
    assert core.outcome(CASE, props, [{"accept": False}, {"accept": False}])["result"] == "abstained (wrong)"
    una = {**CASE, "answerable": False}
    assert core.outcome(una, props, [{"accept": False}, {"accept": False}])["success"]


def test_evidence_policy_replaces_superseded_versions(index):
    ev = runner.gather_evidence(index, "domestic per diem per day")
    docs = [e["doc_id"] for e in ev]
    assert "travel-2025" in docs and "travel-2023" not in docs


# ---------------------------------------------------------------- API
class FakeNLI:
    name = "fake-nli"

    def predict(self, pairs):
        out = []
        for premise, hyp in pairs:
            covered = set(tokenize(hyp)) <= set(tokenize(premise))
            out.append({"entailment": 0.9 if covered else 0.05, "neutral": 0.05 if covered else 0.9, "contradiction": 0.05})
        return out


def test_each_run_is_fresh_and_its_export_matches(index):
    client = TestClient(create_app(index=index, nli=FakeNLI()))
    r1 = client.post("/api/sandbox/run", json={"n": 4}).json()
    r2 = client.post("/api/sandbox/run", json={"n": 4}).json()
    assert r1["run_id"] != r2["run_id"] and r1["seed"] != r2["seed"]
    assert set(r1["metrics"]) == {"rules", "model", "both"}
    m = r1["metrics"]["rules"]
    assert m["answerable"] + m["unanswerable"] == r1["n_cases"] == 4
    exported = client.get(f"/api/sandbox/runs/{r1['run_id']}?download=1")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.json()["metrics"] == r1["metrics"]


def test_same_seed_reproduces_the_same_workload(index):
    client = TestClient(create_app(index=index, nli=FakeNLI()))
    a = client.post("/api/sandbox/run", json={"n": 5, "seed": 42}).json()
    b = client.post("/api/sandbox/run", json={"n": 5, "seed": 42}).json()
    assert [c["proposals"] for c in a["cases"]] == [c["proposals"] for c in b["cases"]]
    assert a["run_id"] != b["run_id"]


def test_verify_endpoint_labels_known_claims_and_runs_rules_only_without_a_model(index):
    client = TestClient(create_app(index=index))  # no NLI model: rules only
    cases = client.get("/api/sandbox/cases").json()
    q28 = next(c for c in cases if c["qid"] == "q28")
    v = client.post("/api/sandbox/verify", json={"qid": "q28", "claim": q28["mutations"][0]["text"]}).json()
    assert v["known_label"]["should_accept"] is False and set(v["decisions"]) == {"rules"}
    assert client.get(f"/api/sandbox/runs/{v['run_id']}").json()["claim"] == v["claim"]
    assert client.post("/api/sandbox/verify", json={"qid": "nope", "claim": "abc"}).status_code == 404
    assert client.post("/api/sandbox/run", json={"n": 999}).status_code == 422  # sample size is capped


# ---------------------------------------------------------------- browser demo contract
def test_browser_modules_import_only_the_standard_library():
    """The browser bundle runs unchanged in the visitor's browser (Pyodide, no packages):
    every import is the standard library or another file in the bundle."""
    import ast
    import sys
    from pathlib import Path

    from verdict.site import BROWSER_MODULES

    def module(rel: str) -> str:
        return rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")

    bundle = {module(m) for m in BROWSER_MODULES}
    root = Path(core.__file__).parents[2]
    for rel in BROWSER_MODULES:
        package = module(rel) if rel.endswith("__init__.py") else module(rel).rsplit(".", 1)[0]
        for node in ast.walk(ast.parse((root / rel).read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level:
                parts = package.split(".")[: len(package.split(".")) - node.level + 1]
                target = ".".join(parts + ([node.module] if node.module else []))
                assert target in bundle, f"{rel} imports {target}, which is not in the browser bundle"
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for m in [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]:
                    assert m.split(".")[0] in sys.stdlib_module_names | {"__future__"}, f"{rel} imports {m}"


def test_core_run_with_recorded_evidence_matches_the_server_run(index):
    """The browser path (recorded evidence, async predict) gives the same decisions as the server path."""
    import asyncio

    from verdict.config import SETTINGS

    cases = runner.load_cases(SETTINGS)[:6]
    model = runner.ModelVerifier(FakeNLI())
    server = runner.run(index, model, cases, seed=7)
    recorded = {c["case_id"]: c["evidence"] for c in server["cases"]}
    browser = asyncio.run(core.run(cases, lambda c: (recorded[c["qid"]], 0.0), model.predict, seed=7))
    strip = lambda r: [[{k: v for k, v in d.items() if k != "ms"} for d in c["decisions"]["both"] + c["decisions"]["model"]]
                       for c in r["cases"]]
    assert strip(browser) == strip(server)
    assert browser["metrics"]["both"]["correct_answer_shown"] == server["metrics"]["both"]["correct_answer_shown"]


def test_progress_is_reported_once_per_question(index):
    import asyncio

    from verdict.config import SETTINGS

    cases = runner.load_cases(SETTINGS)[:5]
    seen = []
    evidence = {c["qid"]: runner.gather_evidence(index, c["question"]) for c in cases}
    asyncio.run(core.run(cases, lambda c: (evidence[c["qid"]], None), None, seed=3,
                         progress=lambda done, total, qid: seen.append((done, total))))
    assert seen == [(i, 5) for i in range(1, 6)]


def test_runs_measured_elsewhere_are_summarized_like_local_ones(index, tmp_path):
    """The browser benchmark: runs made in a browser, saved as JSON, summarized here."""
    import asyncio
    import dataclasses
    import json
    import shutil

    from verdict.config import SETTINGS
    from verdict.sandbox import benchmark

    settings = dataclasses.replace(SETTINGS, eval_dir=tmp_path / "eval")
    (settings.eval_dir / "results" / "sandbox_runs_browser").mkdir(parents=True)
    for f in ("questions.jsonl", "sandbox_cases.jsonl"):
        shutil.copy(SETTINGS.eval_dir / f, settings.eval_dir / f)
    cases = runner.load_cases(settings)
    evidence = {c["qid"]: runner.gather_evidence(index, c["question"]) for c in cases}
    model = runner.ModelVerifier(FakeNLI())
    for seed, budget in ((0, 99), (1, 3), (2, 3)):
        r = asyncio.run(core.run(cases, lambda c: (evidence[c["qid"]], None), model.predict, seed=seed, budget=budget))
        runner.save(r, settings.eval_dir / "results" / "sandbox_runs_browser")
    res = benchmark.summarize_saved(settings, "browser", "test browser")
    assert res["seeds"] == [1, 2] and res["platform"] == "test browser"
    assert res["exhaustive"]["metrics"]["both"]["proposals"] == 141
    assert res["seeded"]["pooled"]["both"]["answerable"] + res["seeded"]["pooled"]["both"]["unanswerable"] == 2 * 43
    md = benchmark.save(res, settings, tag="browser")
    assert "sandbox_runs_browser" in md
    assert json.loads((settings.eval_dir / "results" / "sandbox_benchmark_browser.json").read_text())["tag"] == "browser"


def test_trial_endpoint_judges_every_prepared_answer_in_file_order(index):
    client = TestClient(create_app(index=index, nli=FakeNLI()))
    t = client.post("/api/sandbox/trial", json={"qid": "q28"}).json()
    assert t["kind"] == "trial" and t["case_id"] == "q28"
    assert [p["kind"] for p in t["proposals"]] == ["correct", "version", "qualifier", "injection"]  # no shuffle
    assert set(t["decisions"]) == {"rules", "model", "both"}
    assert all(len(v) == len(t["proposals"]) for v in t["decisions"].values())
    assert client.get(f"/api/sandbox/runs/{t['run_id']}").json()["proposals"] == t["proposals"]
    assert client.post("/api/sandbox/trial", json={"qid": "nope"}).status_code == 404


def test_shared_ui_files_are_served_and_nothing_else(index):
    client = TestClient(create_app(index=index))
    assert client.get("/static/sandbox_ui.js").status_code == 200
    css = client.get("/static/sandbox.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert client.get("/static/index.html").status_code == 404
