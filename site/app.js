// The public demo: the shared sandbox components (sandbox_ui.js) on top of an in-browser backend.
// worker.js runs the repository's Python files in Pyodide and the NLI model in ONNX Runtime Web.
const UI = window.SandboxUI;
const $ = (s) => document.querySelector(s);
const esc = UI.esc;
const at = () => Math.round(performance.now()) / 1000;  // seconds since the page started loading

const worker = new Worker(new URL("worker.js", import.meta.url), { type: "module" });
const calls = new Map();
let nextId = 1, onRunProgress = null;
const facts = { timings: {}, manifest: null, runtime: null, model: null, selftest: null };

const getJSON = (url) => fetch(url).then((r) => (r.ok ? r.json() : null)).catch(() => null);
const casesP = getJSON("data/cases.json");
let evidence = null;
getJSON("data/evidence.json").then((e) => { evidence = e && e.evidence; backend.emit(); });

function call(msg) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    calls.set(id, { resolve, reject });
    worker.postMessage({ ...msg, id });
  });
}

const backend = {
  state: { ready: false, model: false, modelPending: true, progress: null, error: null },
  listeners: new Set(),
  subscribe(fn) { this.listeners.add(fn); },
  emit() { this.listeners.forEach((fn) => fn()); paintStatus(); },
  cases: () => casesP,
  evidence: (qid) => (evidence ? evidence[qid] : null),
  trial: (qid) => call({ type: "trial", qid }),
  verify: (qid, claim) => call({ type: "verify", qid, claim }),
  run({ n, seed, budget }, onProgress) {
    onRunProgress = onProgress;
    return call({ type: "run", n, seed: seed ?? null, budget: budget ?? 3 }).finally(() => (onRunProgress = null));
  },
  download(record) {
    const blob = new Blob([JSON.stringify(record, null, 1)], { type: "application/json" });
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `verdict-${record.run_id}.json` });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  },
};

worker.onmessage = ({ data: m }) => {
  const s = backend.state;
  switch (m.type) {
    case "result": case "error": {
      const c = calls.get(m.id); calls.delete(m.id);
      m.type === "result" ? c.resolve(m.record) : c.reject(new Error(m.message));
      return;
    }
    case "progress": if (onRunProgress) onRunProgress(m.done, m.total); return;
    case "manifest": facts.manifest = m.manifest; break;
    case "python-ready": s.ready = true; facts.timings.python = at(); facts.runtime = `Python ${m.python} in Pyodide ${m.pyodide}`; break;
    case "python-error": s.error = "Python could not start in this browser: " + m.message; s.modelPending = false; break;
    case "model-progress": {
      const percent = Math.min(100, Math.round(100 * m.loaded / m.total));
      if (s.progress !== percent / 100) {
        s.progress = percent / 100;
        paintStatus();
      }
      return;
    }
    case "model-ready": s.model = true; s.modelPending = false; s.progress = null; facts.timings.model = at(); facts.model = m.name; facts.selftest = m.selftest; break;
    case "model-error": s.modelPending = false; s.error ||= "The NLI model could not load. " + m.message; break;
  }
  backend.emit();
  renderFacts();
};

worker.onerror = (event) => {
  backend.state.error = event.message || "The browser could not start the verification worker.";
  backend.state.ready = false;
  backend.state.model = false;
  backend.state.modelPending = false;
  for (const request of calls.values()) request.reject(new Error(backend.state.error));
  calls.clear();
  backend.emit();
};

// ---------------------------------------------------------------- header status
function paintStatus() {
  const s = backend.state, el = $("#status");
  let text = "Starting Python in your browser", cls = "";
  if (s.error && !s.ready) { text = "Browser runtime unavailable"; cls = "is-bad"; }
  else if (s.model) { text = "Live in your browser"; cls = "is-live"; }
  else if (s.error) { text = "Rules ready · NLI unavailable"; cls = "is-bad"; }
  else if (s.ready) text = "Rules ready · Loading NLI" + (s.progress == null ? "" : ` ${Math.round(s.progress * 100)}%`);
  el.className = "status " + cls;
  el.querySelector("span").textContent = text;
  el.title = s.error || (s.model ? `Python ${facts.timings.python} s, model ${facts.timings.model} s after page load` : "");
}

// ---------------------------------------------------------------- components
const params = new URLSearchParams(location.search);
const trial = UI.mountTrial($("#trial"), backend, {
  sourceLabel: "Recorded source",
  featured: [
    { qid: "q28", label: "Travel per diem" }, { qid: "q21", label: "Outage length" }, { qid: "q35", label: "Mk3 top speed" },
    { qid: "q19", label: "Speed under load" }, { qid: "q02", label: "Charge time" }, { qid: "q09", label: "Atlas language" },
  ],
  initial: params.get("q") || "q28",
  onSelect(qid) { history.replaceState(null, "", qid === "q28" ? location.pathname + location.hash : `?q=${qid}${location.hash}`); },
});
const batch = UI.mountBatch($("#batch-root"), backend, {
  resultRoot: $("#batch-result"),
  onResult: (has) => { $("#batch-panel").hidden = !has; },
});

// ---------------------------------------------------------------- recorded benchmark
(async () => {
  const builds = [["browser", "Browser model", "data/benchmark_browser.json"], ["server", "Server model", "data/benchmark.json"]];
  const loaded = (await Promise.all(builds.map(async ([k, label, url]) => [k, label, await getJSON(url)]))).filter(([, , b]) => b);
  if (!loaded.length) { $("#bench").textContent = "No recorded benchmark in this build."; return; }
  const show = (k) => {
    const [, , b] = loaded.find((x) => x[0] === k);
    $("#bench").innerHTML = UI.renderBenchmark(b);
    document.querySelectorAll("#bench-tabs button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.k === k)));
  };
  $("#bench-tabs").innerHTML = loaded.map(([k, label]) => `<button type="button" data-k="${k}" aria-pressed="false">${esc(label)}</button>`).join("");
  $("#bench-tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) show(b.dataset.k); });
  show(loaded[0][0]);

})();

// ---------------------------------------------------------------- what runs here
function renderFacts() {
  const mf = facts.manifest;
  if (!mf) return;
  const t = facts.timings;
  const files = Object.entries(mf.python_files).map(([f, h]) => `<div><code>${esc(f)}</code> <span class="v-muted">sha256 ${esc(h.slice(0, 12))}</span></div>`).join("");
  $("#facts").innerHTML = `
    <dt>NLI model</dt><dd><code>${esc(mf.model.repo)}</code> at <code>${esc(mf.model.revision.slice(0, 12))}</code>, file <code>${esc(mf.model.file)}</code>: an 8-bit build of cross-encoder/nli-deberta-v3-xsmall (Apache-2.0)${facts.selftest ? `, self-test passed in ${facts.selftest.ms} ms` : ""}</dd>
    <dt>Python code</dt><dd>${files}<div class="v-muted">Copied unchanged from the repository; compare the hashes with <code>sha256sum</code> on a checkout.</div></dd>
    <dt>Runtime</dt><dd>${esc(facts.runtime || "loading")}; ONNX Runtime Web (WebAssembly, one thread) via Transformers.js 3.8.1</dd>
    <dt>Evidence</dt><dd>Recorded ${esc(mf.evidence_generated_at)} by the server's retrieval</dd>
    <dt>This visit</dt><dd>${t.python ? `Python ready at ${t.python} s` : "Starting"}${t.model ? `, model at ${t.model} s` : ""}</dd>
    <dt>Build</dt><dd>Commit <code>${esc(mf.commit)}</code>, ${esc(mf.built_at)}</dd>`;
}

const sectionLinks = [...document.querySelectorAll(".case-nav a")];
const sections = sectionLinks.map((link) => $(link.hash));
const highlightSection = () => {
  const active = sections.filter((section) => section.getBoundingClientRect().top <= innerHeight * .35).at(-1) || sections[0];
  for (const link of sectionLinks) {
    if (link.hash === "#" + active.id) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
};
const observer = new IntersectionObserver(highlightSection, { rootMargin: "-34% 0px -65% 0px" });
sections.forEach((section) => observer.observe(section));
paintStatus();

// For automated checks: deploy/check_public_demo.mjs drives the page through these.
window.verdictDemo = { backend, trial, batch, facts };
