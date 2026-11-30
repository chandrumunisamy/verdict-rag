// Main thread: talks to worker.js (Python + model), renders records with the shared
// sandbox_ui.js, and keeps every record so its export is byte-for-byte what was rendered.
const { esc, renderRun, renderVerify, renderBenchmark, presets } = window.SandboxUI;
const $ = (s) => document.querySelector(s);
const PAGE_T0 = 0;  // performance.now() is measured from navigation start
const at = () => Math.round(performance.now() - PAGE_T0) / 1000;

const worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });
const pending = new Map(), records = new Map();
const state = { python: false, model: false, modelError: null, busy: false, timings: {}, manifest: null, modelName: null };
let nextId = 1, cases = [];

function call(msg) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    worker.postMessage({ ...msg, id });
  });
}

const mb = (b) => (b / 1e6).toFixed(0);
worker.onmessage = ({ data: m }) => {
  if (m.type === "result" || m.type === "error") {
    const p = pending.get(m.id); pending.delete(m.id);
    m.type === "result" ? p.resolve(m.record) : p.reject(new Error(m.message));
    return;
  }
  if (m.type === "progress") {
    $("#sb-status").textContent = `Verified ${m.done} of ${m.total} questions (last: ${m.qid})${state.model ? ", about 1.2 s per proposal in your browser" : ""}…`;
    return;
  }
  if (m.type === "manifest") { state.manifest = m.manifest; renderFacts(); }
  if (m.type === "python-ready") { state.python = true; state.timings.python = at(); state.pyVersion = `Python ${m.python}, Pyodide ${m.pyodide}`; }
  if (m.type === "python-error") state.pythonError = m.message;
  if (m.type === "model-progress") {
    $("#load-bar > i").style.width = `${Math.min(100, Math.round((100 * m.loaded) / m.total))}%`;
    state.progress = `Downloading the NLI model: ${mb(Math.min(m.loaded, m.total))} of ${mb(m.total)} MB`;
  }
  if (m.type === "model-ready") { state.model = true; state.timings.model = at(); state.modelName = m.name; state.selftest = m.selftest; }
  if (m.type === "model-error") state.modelError = m.message;
  refresh();
};

function refresh() {
  const t = state.timings;
  let pill, load;
  if (state.pythonError) {
    pill = `<span class="dot bad"></span>Could not start Python`;
    load = `<div class="err">Python failed to load: ${esc(state.pythonError)}. The demo needs a recent desktop or mobile browser with WebAssembly.</div>`;
  } else if (!state.python) {
    pill = `<span class="dot"></span>Loading Python…`;
    load = "Loading Python (Pyodide, about 10 MB) and the repository's sandbox code…";
  } else if (state.modelError) {
    pill = `<span class="dot bad"></span>Rules only: model failed`;
    load = `<div class="err">The NLI model failed to load, so runs use the rule checker only and say so in their record: ${esc(state.modelError)}</div>`;
  } else if (!state.model) {
    pill = `<span class="dot"></span>Rules ready · loading model…`;
    load = `Python ready in ${t.python} s, so you can already run the rule checker. ${esc(state.progress || "Loading the NLI model…")} (first visit only, then cached by your browser).`;
  } else {
    pill = `<span class="dot on"></span>Live in your browser: rules + NLI model`;
    load = `Ready. Python loaded in ${t.python} s, the NLI model in ${t.model} s after this page opened.`;
  }
  $("#status").innerHTML = pill;
  $("#load").innerHTML = load;
  $("#load-bar").hidden = state.model || !!state.modelError || !!state.pythonError;
  const canRun = state.python && !state.busy;
  $("#sb-run").disabled = $("#sb-verify").disabled = !canRun;
  $("#sb-run").textContent = state.model || state.modelError ? "Run fresh sandbox run" : "Run now (rules only, model still loading)";
  $("#sb-verify").textContent = state.model || state.modelError ? "Verify claim" : "Verify (rules only for now)";
  renderFacts();
}

function renderFacts() {
  const mf = state.manifest;
  if (!mf) return;
  const files = Object.entries(mf.python_files).map(([f, h]) => `<div><code>${esc(f)}</code> <span class="faint mono">sha256 ${esc(h.slice(0, 16))}…</span></div>`).join("");
  const m = mf.model;
  $("#facts").innerHTML = `
    <span>NLI model</span><span><code>${esc(m.repo)}</code> at revision <code>${esc(m.revision.slice(0, 12))}</code>, file <code>${esc(m.file)}</code> (8-bit quantized build of cross-encoder/nli-deberta-v3-xsmall, Apache-2.0). ${state.selftest ? `Self-test on 3 known pairs: <span class="acc">passed</span> (${state.selftest.ms} ms).` : ""}</span>
    <span>Python code</span><span>${files}<div class="faint small">Copied byte for byte from the repository at build time; compare with <code>sha256sum</code> on a checkout.</div></span>
    <span>Runtime</span><span>${esc(state.pyVersion || "loading…")}; ONNX Runtime Web (WebAssembly, 1 thread) via Transformers.js 3.8.1</span>
    <span>Evidence</span><span>recorded ${esc(mf.evidence_generated_at)} by the server's retrieval (data/evidence.json)</span>
    <span>Site build</span><span>${esc(mf.commit)}, built ${esc(mf.built_at)}</span>
    <span>Load times</span><span>${state.timings.python ? `Python ${state.timings.python} s` : "…"}${state.timings.model ? `, model ${state.timings.model} s` : ""} after page open (this visit)</span>`;
}

// ---------------------------------------------------------------- exports
const download = (r, label) => `<button class="ghost" data-download="${esc(r.run_id)}">${label}</button>`;
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-download]");
  if (!b) return;
  const r = records.get(b.dataset.download);
  const blob = new Blob([JSON.stringify(r, null, 1)], { type: "application/json" });
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `verdict-sandbox-${r.run_id}.json` });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});

// ---------------------------------------------------------------- actions
async function run(opts = {}) {
  state.busy = true; refresh();
  $("#sb-status").textContent = state.model ? "Running in your browser: every proposal through both verifiers…" : "Running the rule checker…";
  try {
    const r = await call({ type: "run", n: opts.n ?? Number($("#sb-n").value), seed: opts.seed ?? null, budget: opts.budget ?? 3 });
    records.set(r.run_id, r);
    if (!opts.silent) {
      $("#sb-result").innerHTML = renderRun(r, { download });
      $("#sb-status").textContent = `Done: fresh run ${r.run_id}${r.metrics.model ? "" : " (rules only: the model was still loading)"}.`;
    }
    return r;
  } catch (err) {
    $("#sb-status").textContent = "";
    $("#sb-result").innerHTML = `<div class="err">${esc(err.message)}</div>`;
    throw err;
  } finally { state.busy = false; refresh(); }
}

async function verify(qid, claim) {
  state.busy = true; refresh();
  $("#sb-vstatus").textContent = "Verifying…";
  try {
    const v = await call({ type: "verify", qid, claim });
    records.set(v.run_id, v);
    $("#sb-vresult").innerHTML = renderVerify(v, { download });
    $("#sb-vstatus").textContent = "";
    return v;
  } catch (err) {
    $("#sb-vstatus").textContent = "";
    $("#sb-vresult").innerHTML = `<div class="err">${esc(err.message)}</div>`;
    throw err;
  } finally { state.busy = false; refresh(); }
}

$("#sb-run").addEventListener("click", () => {
  const raw = $("#sb-seed").value.trim();
  if (raw && !/^\d{1,9}$/.test(raw)) { $("#sb-status").textContent = "Seed: a whole number up to 9 digits, or empty for random."; return; }
  run({ seed: raw ? Number(raw) : null }).catch(() => {});
});
$("#sb-verify").addEventListener("click", () => {
  const claim = $("#sb-claim").value.trim();
  if (claim.length < 3) { $("#sb-vstatus").textContent = "Type a claim of at least 3 characters."; return; }
  verify($("#sb-q").value, claim).catch(() => {});
});

function pickQuestion() {
  const c = cases.find((x) => x.qid === $("#sb-q").value);
  if (!c) return;
  const ps = presets(c);
  $("#sb-presets").innerHTML = '<span class="small muted">Fill in:</span>' + ps.map((p, i) => `<button class="ghost" data-preset="${i}">${esc(p.label)}</button>`).join("");
  $("#sb-presets").dataset.presets = JSON.stringify(ps.map((p) => p.text));
  $("#sb-claim").value = ps[0].text;
}
$("#sb-q").addEventListener("change", pickQuestion);
$("#sb-presets").addEventListener("click", (e) => {
  const b = e.target.closest("[data-preset]"); if (!b) return;
  $("#sb-claim").value = JSON.parse($("#sb-presets").dataset.presets)[Number(b.dataset.preset)];
});

// ---------------------------------------------------------------- recorded benchmark
async function loadStatic() {
  cases = await fetch("data/cases.json").then((r) => r.json());
  $("#sb-q").innerHTML = cases.map((c) => `<option value="${esc(c.qid)}">${esc(c.qid)} · ${esc(c.type.replace("_", " "))} · ${esc(c.question)}</option>`).join("");
  pickQuestion();
  const sources = [["browser", "Browser build: what this page runs (measured in a browser)", "data/benchmark_browser.json"], ["server", "Server build (fp32, native ONNX Runtime)", "data/benchmark.json"]];
  const loaded = (await Promise.all(sources.map(async ([k, label, url]) => [k, label, await fetch(url).then((r) => (r.ok ? r.json() : null)).catch(() => null)])))
    .filter(([, , b]) => b);
  const show = (k) => {
    const [, , b] = loaded.find((x) => x[0] === k);
    document.querySelectorAll("#bench-tabs button").forEach((x) => x.classList.toggle("active", x.dataset.k === k));
    $("#sb-bench").innerHTML = renderBenchmark(b);
  };
  $("#bench-tabs").innerHTML = loaded.map(([k, label]) => `<button data-k="${k}">${esc(label)}</button>`).join("");
  $("#bench-tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) show(b.dataset.k); });
  if (loaded.length) show(loaded[0][0]); else $("#sb-bench").textContent = "No recorded benchmark in this build.";
}

refresh();
loadStatic();

// For automated checks (and the curious): window.verdictDemo.run({n: 43, seed: 0, budget: 99}) reproduces
// the benchmark's exhaustive run in this browser; records holds every run and verification shown.
window.verdictDemo = { run, verify, records, state };
