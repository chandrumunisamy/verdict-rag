// Runs the sandbox off the main thread: the repository's Python files in Pyodide, and the
// NLI model in ONNX Runtime Web (via Transformers.js). Messages in: {type: "run" | "verify"};
// messages out: status updates, then {type: "result", id, record} or {type: "error", id, message}.
import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/pyodide.mjs";

const T0 = performance.now();
const since = () => Math.round(performance.now() - T0) / 1000;
const post = (m) => self.postMessage(m);
const getText = (path) => fetch(new URL(path, import.meta.url)).then((r) => {
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return r.text();
});

// Same three pairs as verdict/sandbox/nli.py: if label order or pair encoding were wrong,
// the model is refused instead of silently corrupting every decision.
const SANITY = [
  ["A man is eating pizza at a table.", "A man is eating food.", "entailment"],
  ["A man is eating pizza at a table.", "Nobody is eating.", "contradiction"],
  ["A man is eating pizza at a table.", "The man is a famous chef.", "neutral"],
];

let manifest, pyodide, tokenizer, model, id2label, modelName = null;
const live = new URL(self.location.href).searchParams.has("live");
let readerPromise, verifierPromise;

function reportDownload(config, type) {
  const files = {};
  return (p) => {
    if (p.status !== "progress" || p.loaded == null) return;
    files[p.file] = p.loaded;
    const loaded = Object.values(files).reduce((sum, n) => sum + n, 0);
    post({ type, loaded, total: config.download_bytes });
  };
}

// One batch per proposal, in the order Python sends it, exactly like the server. This matters
// for the 8-bit model: its activations are quantized per batch (scale from the batch's min/max,
// padding included), so a different batching would change the scores slightly.
async function predict(pairs) {
  pairs = Array.from(pairs, (p) => Array.from(p));
  const inputs = tokenizer(pairs.map((p) => p[0]), { text_pair: pairs.map((p) => p[1]), padding: true, truncation: true });
  const { logits } = await model(inputs);
  const [n, k] = logits.dims, d = logits.data, out = [];
  for (let i = 0; i < n; i++) {
    let m = -Infinity;
    for (let j = 0; j < k; j++) m = Math.max(m, d[i * k + j]);
    const e = []; let s = 0;
    for (let j = 0; j < k; j++) { e.push(Math.exp(d[i * k + j] - m)); s += e[j]; }
    const row = {};
    for (let j = 0; j < k; j++) row[id2label[j]] = e[j] / s;
    out.push(row);
  }
  return out;
}

async function loadModel() {
  const { AutoTokenizer, AutoModelForSequenceClassification, env } =
    await import("https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1");
  env.allowLocalModels = false;
  env.backends.onnx.wasm.numThreads = 1;  // GitHub Pages is not cross-origin isolated: no wasm threads
  const { repo, revision, dtype } = manifest.model;
  const progress_callback = reportDownload(manifest.model, "model-progress");
  // Both downloads start together, so the progress bar counts the model file from the start.
  [tokenizer, model] = await Promise.all([
    AutoTokenizer.from_pretrained(repo, { revision, progress_callback }),
    AutoModelForSequenceClassification.from_pretrained(repo, { revision, dtype, device: "wasm", progress_callback }),
  ]);
  id2label = Object.fromEntries(Object.entries(model.config.id2label).map(([k, v]) => [Number(k), v.toLowerCase()]));
  const t = performance.now();
  const got = (await predict(SANITY.map(([p, h]) => [p, h]))).map((o) => Object.keys(o).reduce((a, b) => (o[a] >= o[b] ? a : b)));
  const expected = SANITY.map((s) => s[2]);
  if (got.join() !== expected.join()) throw new Error(`NLI self-test failed: expected ${expected}, got ${got}`);
  modelName = `${repo}@${revision.slice(0, 7)} ${dtype} (ONNX Runtime Web, in your browser)`;
  post({ type: "model-ready", at: since(), name: modelName, selftest: { passed: true, labels: got, ms: Math.round(performance.now() - t) } });
}

async function loadPython() {
  manifest = JSON.parse(await getText("data/manifest.json"));
  post({ type: "manifest", manifest });
  pyodide = await loadPyodide();
  for (const rel of Object.keys(manifest.python_files)) {
    pyodide.FS.mkdirTree("/home/pyodide/" + rel.split("/").slice(0, -1).join("/"));
    pyodide.FS.writeFile("/home/pyodide/" + rel, await getText("py/" + rel));
  }
  pyodide.globals.set("js_predict", predict);
  pyodide.globals.set("js_progress", (done, total, qid) => post({ type: "progress", done, total, qid }));
  pyodide.runPython(`
import json, sys
sys.path.insert(0, "/home/pyodide")
from pyodide.ffi import to_js
from verdict.sandbox import core, workbench

def evidence_for(case):
    return EVIDENCE[case["qid"]], None  # recorded, so no retrieval time is claimed

async def predict(pairs):
    return (await js_predict(to_js([list(p) for p in pairs]))).to_py()

def retrieve_js(query, pasted):
    return json.dumps(workbench.personal_source(pasted) if pasted is not None else workbench.search(ARCHIVE, query))

async def check_js(claim, evidence):
    # Bound peak memory for user text with many short sentences.
    async def predict_batches(pairs):
        probabilities = []
        for start in range(0, len(pairs), 24):
            probabilities.extend(await predict(pairs[start:start + 24]))
        return probabilities
    return json.dumps(await core.verify_all(claim, json.loads(evidence), predict_batches))

async def run_js(n, seed, budget, use_model, versions):
    rec = await core.run(CASES, evidence_for, predict if use_model else None, seed=seed, sample=n,
                         versions=json.loads(versions), budget=budget, progress=js_progress)
    rec["kind"] = "run"
    return json.dumps(rec)

async def trial_js(qid, use_model, versions):
    return json.dumps(await core.trial(BY_QID[qid], evidence_for, predict if use_model else None,
                                       versions=json.loads(versions)))

async def verify_js(qid, claim, use_model, versions):
    return json.dumps(await core.verify_claim(BY_QID[qid], claim, evidence_for, predict if use_model else None,
                                              versions=json.loads(versions)))
`);
  if (live) {
    pyodide.globals.set("archive_json", await getText("data/archive.json"));
    pyodide.runPython("ARCHIVE = json.loads(archive_json); del archive_json");
  } else {
    const [cases, evidence] = await Promise.all([getText("data/cases.json"), getText("data/evidence.json")]);
    pyodide.globals.set("cases_json", cases);
    pyodide.globals.set("evidence_json", evidence);
    pyodide.runPython('CASES = json.loads(cases_json)\nBY_QID = {c["qid"]: c for c in CASES}\nEVIDENCE = json.loads(evidence_json)["evidence"]');
  }
  post({ type: "python-ready", at: since(), python: pyodide.runPython("import sys; sys.version.split()[0]"), pyodide: pyodide.version });
}

function versions() {
  return JSON.stringify({
    model: modelName || "not loaded yet (rules only)", where: "browser", evidence: "recorded " + manifest.evidence_generated_at,
    site_commit: manifest.commit, pyodide: pyodide.version, sandbox: "v2",
  });
}

const ready = loadPython().catch((e) => { post({ type: "python-error", message: String(e) }); throw e; });
if (!live) ready.then(loadModel).catch((e) => post({ type: "model-error", message: String(e && e.message || e) }));

async function investigate({ mode, query, source }) {
  const start = performance.now();
  const invoke = async (name, ...args) => {
    const fn = pyodide.globals.get(name);
    try { return JSON.parse(await fn(...args)); } finally { fn.destroy(); }
  };
  const evidence = await invoke("retrieve_js", query, source);
  const record = { run_id: crypto.randomUUID(), mode, query, evidence, retrieval_ms: Math.round(performance.now() - start),
    retrieval: source == null ? "BM25" : "Pasted text", model: null, answer: null };
  if (evidence.length) {
    const config = mode === "ask" ? manifest.reader : manifest.model;
    post({ type: "stage", text: mode === "ask" ? "Opening the QA reader…" : "Opening the claim verifier…" });
    record.model = { repo: config.repo, revision: config.revision, dtype: config.dtype };
    if (mode === "ask") {
      readerPromise ??= import("./reader.js").then(({ loadReader }) =>
        loadReader(config, reportDownload(config, "reader-progress"))).catch((e) => { readerPromise = null; throw e; });
      const read = await readerPromise;
      post({ type: "stage", text: "Reading the retrieved passages…" });
      record.answer = await read(query, evidence);
    } else {
      verifierPromise ??= loadModel().catch((e) => { verifierPromise = null; throw e; });
      await verifierPromise;
      post({ type: "stage", text: "Checking the claim against the evidence…" });
      record.decisions = await invoke("check_js", query, JSON.stringify(evidence));
      if (record.decisions.both.error) throw new Error(record.decisions.both.error);
    }
  }
  record.elapsed_ms = Math.round(performance.now() - start);
  return record;
}

self.onmessage = async ({ data: m }) => {
  try {
    await ready;
    if (m.type === "investigate" && live) {
      post({ type: "result", id: m.id, record: await investigate(m) });
      return;
    }
    const useModel = modelName !== null;
    let out;
    if (m.type === "run") out = await pyodide.globals.get("run_js")(m.n, m.seed ?? null, m.budget ?? 3, useModel, versions());
    else if (m.type === "verify") out = await pyodide.globals.get("verify_js")(m.qid, m.claim, useModel, versions());
    else if (m.type === "trial") out = await pyodide.globals.get("trial_js")(m.qid, useModel, versions());
    else throw new Error("unknown request " + m.type);
    post({ type: "result", id: m.id, record: JSON.parse(out) });
  } catch (e) {
    post({ type: "error", id: m.id, message: String(e && e.message || e) });
  }
};
