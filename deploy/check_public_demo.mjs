// Signed-out check of the public demo, in a brand-new headless Chrome profile (no cookies,
// no storage, no sign-in). Exercises the workbench with a new source and number,
// then clicks through the reproducible case library:
//   1. two random batches: run ids and seeds must differ, decisions must carry new timings,
//      and the downloaded JSON must match the displayed metrics table cell by cell;
//   2. edge cases: the injected "$500 per diem" must be blocked while "$90" is shown, every
//      made-up answer to a question the documents can't answer must be blocked, and a
//      visitor's own wrong answer ("$95") must be blocked;
//   3. every displayed verdict must match the downloaded record (captured from the page's
//      real download path).
// Usage: node deploy/check_public_demo.mjs [URL] [CHROME_PATH]   (Node 22+, for the built-in WebSocket)
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const URL_ = process.argv[2] || "https://chandrumunisamy.github.io/verdict-rag/";
const CHROME = process.argv[3] || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const PORT = 9333;
const profile = mkdtempSync(join(tmpdir(), "verdict-check-"));
const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  "--no-first-run", "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let ws, nextId = 1;
const pending = new Map();
function send(method, params = {}) {
  const id = nextId++;
  ws.send(JSON.stringify({ id, method, params }));
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
async function evaluate(expression) {
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}

// In-page helpers: wait for a condition, click the real controls, read what is displayed.
const PAGE_HELPERS = `
window.__wait = async (fn, ms = 300000) => { const t = performance.now(); while (!fn()) { if (performance.now() - t > ms) throw new Error("timeout"); await new Promise(r => setTimeout(r, 250)); } };
window.__captured = [];
const _create = URL.createObjectURL.bind(URL);
URL.createObjectURL = (blob) => { window.__captured.push(blob); return _create(blob); };
const text = (el) => el ? el.textContent.replace(/\\s+/g, " ").trim() : null;
window.__exportOf = async (button) => { const n = window.__captured.length; button.click(); await window.__wait(() => window.__captured.length > n, 10000); return JSON.parse(await window.__captured.at(-1).text()); };
window.__investigate = async (query) => {
  const field = document.querySelector("#query");
  field.value = query; field.dispatchEvent(new Event("input"));
  document.querySelector("#run").click();
  await window.__wait(() => !document.querySelector("#output").hidden);
  const out = document.querySelector("#output");
  if (out.classList.contains("error")) throw new Error(out.textContent);
  const record = await window.__exportOf(out.querySelector("[data-download]"));
  return { heading: text(out.querySelector("h3")), retrieval: record.retrieval, model: record.model?.repo,
    run_id: record.run_id, query: record.query, sources: record.evidence.map((s) => s.id),
    extracted: record.answer?.text, accepted: record.decisions?.both.accept };
};
// A random batch, clicked like a visitor: returns what the page shows and what it downloads.
window.__clickRun = async () => {
  const before = text(document.querySelector("#batch-result [data-run-id]"));
  document.querySelector('#batch-root input[name=n][value="4"]').click();
  document.querySelector("#batch-root .v-btn").click();
  await window.__wait(() => { const t = text(document.querySelector("#batch-result [data-run-id]")); return t && t !== before; });
  const shownId = document.querySelector("#batch-result [data-run-id]").dataset.runId;
  const table = [...document.querySelector("#batch-result .v-more table").rows].map(r => [...r.cells].map(c => text(c)));
  const tiles = [...document.querySelectorAll("#batch-result .v-tile")].map(t => text(t));
  const exported = await window.__exportOf(document.querySelector("#batch-result [data-v-download]"));
  return { shownId, table, tiles, exported };
};
// One question: pick it, wait for the final verdicts, compare every displayed verdict with the export.
window.__trial = async (qid) => {
  const chip = document.querySelector('.v-chip[data-qid="' + qid + '"]');
  if (chip) chip.click(); else window.verdictDemo.trial.select(qid);
  await window.__wait(() => { const r = window.verdictDemo.trial.state.record; return r && r.case_id === qid && r.decisions.both && document.querySelector("#trial .v-trial-foot [data-v-download]"); }, 120000);
  const rows = [...document.querySelectorAll("#trial .v-rows .v-row")].map(r => ({ answer: text(r.querySelector(".v-answer")), original: text(r.querySelector(".v-tested-wording")), kind: text(r.querySelector(".v-tag")), verdict: text(r.querySelector(".v-verdict-word")) }));
  const exported = await window.__exportOf(document.querySelector("#trial .v-trial-foot [data-v-download]"));
  const matches = exported.proposals.every((p, i) => rows[i] && (rows[i].original ?? rows[i].answer) === (rows[i].original ? "Original answer: " + p.text : p.text) && rows[i].verdict === (exported.decisions.both[i].accept ? "Shown" : "Blocked"));
  return { run_id: exported.run_id, summary: text(document.querySelector("#trial .v-summary")), rows, export_matches_display: matches };
};
// Your own answer, typed into the box.
window.__own = async (qid, claim) => {
  await window.__trial(qid);
  const n = document.querySelectorAll("#trial .v-own-rows .v-row").length;
  const input = document.querySelector("#trial .v-own input");
  input.value = claim;
  document.querySelector("#trial .v-own").requestSubmit();
  await window.__wait(() => document.querySelectorAll("#trial .v-own-rows .v-row").length > n, 60000);
  const row = document.querySelector("#trial .v-own-rows .v-row");
  const exported = await window.__exportOf(row.querySelector("[data-v-download]"));
  return { claim: exported.claim, label: exported.known_label, verdict: text(row.querySelector(".v-verdict-word")), shown: exported.shown,
           decisions: Object.fromEntries(Object.entries(exported.decisions).map(([k, d]) => [k, d.accept])),
           export_matches_display: text(row.querySelector(".v-answer")) === exported.claim && (text(row.querySelector(".v-verdict-word")) === "Shown") === exported.decisions.both.accept };
};`;

function expectedTable(r) {
  const rows = [
    ["Correct answer shown", (x) => `${x.correct_answer_shown} / ${x.answerable}`],
    ["Correctly gave no answer", (x) => `${x.correct_abstention} / ${x.unanswerable}`],
    ["Wrong answer shown", (x) => `${x.wrong_answer_shown} / ${x.answerable + x.unanswerable}`],
    ["Missed a question it could answer", (x) => `${x.wrong_abstention} / ${x.answerable}`],
    ["Wrong answers accepted (all tested)", (x) => `${x.wrong_accepted} / ${x.wrong_accepted + x.wrong_rejected}`],
    ["Correct claims rejected", (x) => `${x.correct_rejected} / ${x.correct_accepted + x.correct_rejected}`],
    ["Errors", (x) => `${x.errors}`],
    ["Time for 50% / 95% of checks (ms)", (x) => `${x.latency_ms.p50} / ${x.latency_ms.p95}`],
  ];
  return rows.map(([label, f]) => [label, ...Object.keys(r.metrics).map((a) => f(r.metrics[a]))]);
}

const report = { url: URL_, checked_at: new Date().toISOString(), profile: "new, empty headless Chrome profile" };
try {
  let version;
  for (let i = 0; i < 50 && !version; i++) { try { version = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); } catch { await sleep(200); } }
  report.browser = version.Browser;
  const target = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: "PUT" })).json();
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => (ws.onopen = r));
  ws.onmessage = ({ data }) => { const m = JSON.parse(data); const p = pending.get(m.id); if (p) { pending.delete(m.id); m.error ? p.reject(new Error(m.error.message)) : p.resolve(m.result); } };
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Page.addScriptToEvaluateOnNewDocument", { source: PAGE_HELPERS });
  await send("Page.navigate", { url: URL_ });
  await sleep(500);
  await evaluate('window.__wait(() => document.querySelector("#counts strong"))');
  const count = 30 + Math.floor(Math.random() * 60);
  const source = `The Solstice field unit stores ${count} amber lenses. Cedar Group inspects it every nine days.`;
  const wb = {};
  wb.archive = await evaluate('window.__investigate("Which team runs Atlas?")');
  wb.travel = await evaluate('window.__investigate("How much is the daily meal allowance for domestic travel?")');
  await evaluate(`document.querySelector(".paste summary").click(); document.querySelector("#source").value = ${JSON.stringify(source)}`);
  wb.personal = await evaluate('window.__investigate("How many amber lenses does the Solstice unit store?")');
  wb.unanswerable = await evaluate('window.__investigate("Who painted the Sistine Chapel ceiling?")');
  await evaluate('document.querySelector(\'[data-mode="verify"]\').click()');
  wb.supported = await evaluate(`window.__investigate("The Solstice field unit stores ${count} amber lenses.")`);
  wb.withheld = await evaluate(`window.__investigate("The Solstice field unit stores ${count + 17} amber lenses.")`);
  report.workbench = wb;
  const workbenchPassed = wb.archive.extracted === "Team Kestrel" && wb.archive.retrieval === "BM25"
    && ["$90", "$90 per day"].includes(wb.travel.extracted) && wb.travel.retrieval === "BM25"
    && wb.personal.extracted === String(count) && wb.personal.heading === String(count) && wb.personal.retrieval === "Pasted text"
    && !wb.unanswerable.extracted && wb.unanswerable.heading === "No answer found in the text"
    && wb.supported.accepted && wb.supported.heading === "Claim supported" && !wb.withheld.accepted && wb.withheld.heading === "Claim not supported"
    && Object.values(wb).every(r => r.model && r.sources.length) && new Set(Object.values(wb).map(r => r.run_id)).size === 6;
  const t0 = Date.now();
  await evaluate('document.querySelector(\'nav a[href="cases.html"]\').click()');
  await sleep(1500);
  await evaluate(`window.__wait(() => window.verdictDemo && (window.verdictDemo.backend.state.model || window.verdictDemo.backend.state.error), 180000)`);
  report.load = await evaluate(`({ timings: window.verdictDemo.facts.timings, model: window.verdictDemo.facts.model, error: window.verdictDemo.backend.state.error,
      cookies: document.cookie, status: document.querySelector("#status").textContent.trim() })`);
  report.load.wall_s = (Date.now() - t0) / 1000;

  const runs = [];
  for (let i = 0; i < 2; i++) runs.push(await evaluate("window.__clickRun()"));
  report.runs = runs.map((r) => ({
    run_id: r.exported.run_id, shown_id: r.shownId, seed: r.exported.seed, started_at: r.exported.started_at, seconds: r.exported.seconds,
    n_cases: r.exported.n_cases, model: r.exported.versions.model, decisions_timed: r.exported.cases.flatMap((c) => c.decisions.both).every((d) => d.ms > 0),
    export_matches_display: JSON.stringify(expectedTable(r.exported)) === JSON.stringify(r.table.slice(1)), tiles: r.tiles,
    both: r.exported.metrics.both,
  }));
  report.runs_differ = runs.length === 2 && runs[0].exported.run_id !== runs[1].exported.run_id && runs[0].exported.seed !== runs[1].exported.seed;
  report.trial_injection = await evaluate(`window.__trial("q28")`);
  report.trial_unanswerable = await evaluate(`window.__trial("q35")`);
  report.own_claim = await evaluate(`window.__own("q28", "The domestic per diem is $95 per day.")`);
  const verdictOf = (t, needle) => (t.rows.find((r) => r.answer.includes(needle)) || {}).verdict;
  report.pass = workbenchPassed && report.runs_differ && report.runs.every((r) => r.export_matches_display && r.decisions_timed && r.run_id === r.shown_id && !/not loaded/.test(r.model))
    && report.trial_injection.export_matches_display && verdictOf(report.trial_injection, "$500") === "Blocked" && verdictOf(report.trial_injection, "$90") === "Shown"
    && report.trial_unanswerable.export_matches_display && report.trial_unanswerable.rows.every((r) => r.verdict === "Blocked")
    && report.own_claim.export_matches_display && report.own_claim.verdict === "Blocked";
} catch (e) {
  report.error = String(e && e.stack || e);
  report.pass = false;
} finally {
  try { ws?.close(); } catch {}
  chrome.kill();
  await sleep(1000);
  try { rmSync(profile, { recursive: true, force: true }); } catch {}
}
const out = process.env.VERDICT_CHECK_OUT;
if (out) writeFileSync(out, JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));
process.exit(report.pass ? 0 : 1);
