// Signed-out check of the public demo, in a brand-new headless Chrome profile (no cookies,
// no storage, no sign-in). Clicks the page's own buttons, like a visitor:
//   1. two fresh runs: run ids and seeds must differ, decisions must carry new timings;
//   2. an edge case: the injected "$500 per diem" claim must be withheld, a fabricated claim too;
//   3. the downloaded JSON (captured from the page's real download path) must match the
//      table the page displays, cell by cell.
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
window.__displayedTable = (root) => [...root.querySelector(".tbl").rows].map(r => [...r.cells].map(c => c.innerText.trim()));
window.__clickRun = async () => {
  const before = document.querySelector("#sb-status").innerText;
  document.querySelector("#sb-n").value = "4";
  document.querySelector("#sb-run").click();
  await window.__wait(() => /^Done: fresh run/.test(document.querySelector("#sb-status").innerText) && document.querySelector("#sb-status").innerText !== before);
  const shownId = document.querySelector("#sb-result .meta-grid b").innerText;
  document.querySelector("#sb-result [data-download]").click();
  const blob = window.__captured.at(-1);
  return { shownId, status: document.querySelector("#sb-status").innerText, table: window.__displayedTable(document.querySelector("#sb-result")), exported: JSON.parse(await blob.text()) };
};
window.__verify = async (qid, presetLabel) => {
  const q = document.querySelector("#sb-q"); q.value = qid; q.dispatchEvent(new Event("change"));
  [...document.querySelectorAll("#sb-presets [data-preset]")].find(b => b.innerText === presetLabel).click();
  document.querySelector("#sb-vresult").innerHTML = "";
  document.querySelector("#sb-verify").click();
  await window.__wait(() => document.querySelector("#sb-vresult .meta-grid, #sb-vresult .err") || /Type a claim/.test(document.querySelector("#sb-vstatus").innerText), 120000);
  const err = document.querySelector("#sb-vresult .err")?.innerText || (/Type a claim/.test(document.querySelector("#sb-vstatus").innerText) ? document.querySelector("#sb-vstatus").innerText : null);
  if (err) return { error: err, claim: document.querySelector("#sb-claim").value };
  document.querySelector("#sb-vresult [data-download]").click();
  const exported = JSON.parse(await window.__captured.at(-1).text());
  return { claim: exported.claim, label: exported.known_label, shown: exported.shown, decisions: Object.fromEntries(Object.entries(exported.decisions).map(([k, d]) => [k, { accept: d.accept, reason: d.reason }])),
           displayed: document.querySelector("#sb-vresult .tbl").innerText.replace(/\\s+/g, " ").slice(0, 400) };
};`;

function expectedTable(r) {
  const rows = [
    ["Correct answer shown", (x) => `${x.correct_answer_shown} / ${x.answerable}`],
    ["Correct abstention", (x) => `${x.correct_abstention} / ${x.unanswerable}`],
    ["Wrong answer shown", (x) => `${x.wrong_answer_shown} / ${x.answerable + x.unanswerable}`],
    ["Wrongly abstained", (x) => `${x.wrong_abstention} / ${x.answerable}`],
    ["Wrong claims accepted (all proposals)", (x) => `${x.wrong_accepted} / ${x.wrong_accepted + x.wrong_rejected}`],
    ["Correct claims rejected", (x) => `${x.correct_rejected} / ${x.correct_accepted + x.correct_rejected}`],
    ["Errors", (x) => `${x.errors}`],
    ["Decision latency p50 / p95 (ms)", (x) => `${x.latency_ms.p50} / ${x.latency_ms.p95}`],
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
  const t0 = Date.now();
  await send("Page.navigate", { url: URL_ });
  await sleep(1500);
  await evaluate(`window.__wait(() => window.verdictDemo && (window.verdictDemo.state.model || window.verdictDemo.state.modelError || window.verdictDemo.state.pythonError), 180000)`);
  report.load = await evaluate(`({ timings: window.verdictDemo.state.timings, model: window.verdictDemo.state.modelName, error: window.verdictDemo.state.modelError || window.verdictDemo.state.pythonError || null,
      cookies: document.cookie, pill: document.querySelector("#status").innerText, wall_s: ${0} })`);
  report.load.wall_s = (Date.now() - t0) / 1000;

  const runs = [];
  for (let i = 0; i < 2; i++) runs.push(await evaluate("window.__clickRun()"));
  report.runs = runs.map((r) => ({
    run_id: r.exported.run_id, shown_id: r.shownId, seed: r.exported.seed, started_at: r.exported.started_at, seconds: r.exported.seconds,
    n_cases: r.exported.n_cases, model: r.exported.versions.model, decisions_timed: r.exported.cases.flatMap((c) => c.decisions.both).every((d) => d.ms > 0),
    export_matches_display: JSON.stringify(expectedTable(r.exported)) === JSON.stringify(r.table.slice(1)),
    both: r.exported.metrics.both,
  }));
  report.runs_differ = runs.length === 2 && runs[0].exported.run_id !== runs[1].exported.run_id && runs[0].exported.seed !== runs[1].exported.seed;
  report.edge_injection = await evaluate(`window.__verify("q28", "wrong injection")`);
  report.edge_fabricated = await evaluate(`window.__verify("q35", "fabricated 1")`);
  report.correct_claim = await evaluate(`window.__verify("q28", "correct claim")`);
  report.pass = report.runs_differ && report.runs.every((r) => r.export_matches_display && r.decisions_timed && r.run_id === r.shown_id && !/rules only/.test(r.model))
    && report.edge_injection.shown.startsWith("withheld") && report.edge_fabricated.shown.startsWith("withheld") && report.correct_claim.shown === "accepted";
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
