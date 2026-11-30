const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);
const icon = (name) => '<svg aria-hidden="true"><use href="assets/icons.svg#' + name + '"/></svg>';
const repo = "https://github.com/chandrumunisamy/verdict-rag/blob/main/data/corpus/";
const sourceUrl = (path) => repo + path.split("/").map(encodeURIComponent).join("/");
const modes = {
  ask: { label: "Your question", placeholder: "What do you want to know?", action: "Find answer",
    hint: "About 86 MB on first use", suggestions: ["Which team runs Atlas?", "How much is the daily meal allowance for domestic travel?"],
    examples: ["Who runs Atlas?", "Daily travel allowance"] },
  verify: { label: "Your claim", placeholder: "Type a statement you want to check.", action: "Check claim",
    hint: "About 96 MB on first use", suggestions: ["Team Kestrel runs Atlas.", "The meal allowance for domestic travel is $95 a day."],
    examples: ["Team Kestrel runs Atlas", "$95 a day for meals"] },
};
const form = $("#investigation"), input = $("#query"), paste = $(".paste"), source = $("#source");
const output = $("#output"), runtime = $("#runtime"), run = $("#run");
let mode = "ask", worker, current, timer;
let copiedSource;
const drafts = { ask: "", verify: "" };
const loaded = new Set();

function updateCounts() {
  for (const field of [input, source]) {
    $("#" + field.id + "-count").textContent = field.value.length.toLocaleString("en") + " / " + field.maxLength.toLocaleString("en");
  }
}

// Keep links to the original inspector and its sections working.
if (new URLSearchParams(location.search).has("q") || ["#try", "#trial", "#batch", "#benchmark", "#how"].includes(location.hash)) {
  location.replace("cases.html" + location.search + location.hash);
}

function chooseMode(next) {
  if (next === mode) return;
  drafts[mode] = input.value;
  mode = next;
  const info = modes[mode];
  for (const b of document.querySelectorAll("[data-mode]")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
  $("#query-label").textContent = info.label;
  $("#query-icon").setAttribute("href", "assets/icons.svg#" + (mode === "ask" ? "search" : "shield"));
  document.querySelectorAll("[data-suggestion]").forEach((b, i) => { b.textContent = info.examples[i]; });
  input.placeholder = info.placeholder;
  input.value = drafts[mode];
  updateCounts();
  input.setCustomValidity("");
  output.hidden = true;
  idle();
}
function idle() {
  run.innerHTML = esc(modes[mode].action) + icon("arrow");
  run.disabled = false;
  $("#cancel").hidden = true;
  form.removeAttribute("aria-busy");
  for (const field of [input, source, ...document.querySelectorAll("[data-mode],[data-suggestion]")]) field.disabled = false;
  runtime.textContent = loaded.has(mode) ? "Model ready on this device" : modes[mode].hint;
}
const cancel = document.createElement("button");
cancel.type = "button"; cancel.id = "cancel"; cancel.textContent = "Cancel"; cancel.hidden = true;
run.after(cancel);
function stopWorker() {
  clearTimeout(timer);
  worker?.terminate(); worker = null; current = null;
  loaded.clear();
}
cancel.addEventListener("click", () => { stopWorker(); idle(); runtime.textContent = "Run cancelled"; input.focus(); });
document.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => chooseMode(b.dataset.mode)));
document.querySelectorAll("[data-suggestion]").forEach((b) => b.addEventListener("click", () => {
  input.value = modes[mode].suggestions[Number(b.dataset.suggestion)]; input.setCustomValidity(""); updateCounts(); output.hidden = true; input.focus();
}));
for (const field of [input, source]) field.addEventListener("input", () => { field.setCustomValidity(""); updateCounts(); output.hidden = true; });
window.addEventListener("pageshow", updateCounts);
paste.addEventListener("toggle", () => {
  if (current) { paste.open = current.personal; return; }
  source.required = paste.open;
  output.hidden = true;
});
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(); }
});

function fail(message) {
  stopWorker();
  idle();
  runtime.textContent = "Run interrupted";
  const raw = String(message);
  const sourceError = raw.match(/(?:ValueError: )(This passage contains[^\n]+|Paste a source[^\n]+)/);
  output.hidden = false;
  output.className = "result error";
  output.innerHTML = '<h3>' + (sourceError ? "Check your source text" : "Something went wrong") +
    '</h3><p>' + (sourceError ? esc(sourceError[1]) : 'Check your internet connection and try again. Verdict downloads the model on first use.') +
    '</p>' + (sourceError ? '' : '<details><summary>Technical details</summary><p>' + esc(raw) + '</p></details>');
  output.focus({ preventScroll: true });
}
function resetTimeout() {
  clearTimeout(timer);
  timer = setTimeout(() => fail("The browser worker stopped responding."), 180000);
}
function getWorker() {
  if (worker) return worker;
  const instance = new Worker(new URL("worker.js?live", import.meta.url), { type: "module" });
  worker = instance;
  instance.onerror = (e) => { if (worker === instance && current) fail(e.message || "The browser could not start the worker."); };
  instance.onmessage = ({ data: m }) => {
    if (worker !== instance || !current) return;
    resetTimeout();
    if (m.type === "stage") runtime.textContent = m.text;
    if (m.type === "python-ready") runtime.textContent = "Finding text to check…";
    if (m.type.endsWith("-progress")) runtime.textContent = "Loading model · " + Math.min(100, Math.round(100 * m.loaded / m.total)) + "%";
    if (m.type === "error" || m.type === "python-error") { fail(m.message); return; }
    if (m.type === "result" && m.id === current.id) {
      clearTimeout(timer);
      const originalSource = current.originalSource;
      current = null;
      if (m.record.model) loaded.add(mode);
      idle();
      runtime.textContent = "Run complete · " + (m.record.elapsed_ms / 1000).toFixed(1) + " s";
      showResult(m.record, originalSource);
    }
  };
  return instance;
}
form.addEventListener("submit", (e) => {
  e.preventDefault();
  if (current) return;
  const query = input.value.trim(), personal = paste.open;
  const sourceText = personal ? source.value.trim() : null;
  if (!query || (personal && !sourceText)) {
    const field = query ? source : input;
    field.setCustomValidity("Enter some text first.");
    field.reportValidity(); return;
  }
  output.hidden = true;
  const originalSource = sourceText && copiedSource?.text.trim() === sourceText ? copiedSource : null;
  current = { id: crypto.randomUUID(), personal, originalSource };
  run.disabled = true; run.textContent = "Running…"; cancel.hidden = false;
  form.setAttribute("aria-busy", "true");
  for (const field of [input, source, ...document.querySelectorAll("[data-mode],[data-suggestion]")]) field.disabled = true;
  runtime.textContent = worker ? "Finding text to check…" : "Getting Verdict ready…";
  resetTimeout();
  try { getWorker().postMessage({ type: "investigate", id: current.id, mode, query, source: sourceText }); }
  catch (err) { fail(err.message); }
});

function quote(text, span) {
  const at = span ? text.indexOf(span) : -1;
  return at < 0 ? esc(text) : esc(text.slice(0, at)) + "<mark>" + esc(span) + "</mark>" + esc(text.slice(at + span.length));
}
function cite(s) {
  const section = /^per diem$/i.test(s.section) ? "Daily travel allowance" : s.section;
  const title = esc(s.title + " · " + section);
  return s.path ? '<a href="' + esc(sourceUrl(s.path)) + '" target="_blank" rel="noopener">' + title + ' ↗</a>' : title;
}
function download(record) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(record, null, 2)], { type: "application/json" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: "verdict-" + record.run_id + ".json" });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function showResult(r, originalSource) {
  const ask = r.mode === "ask", d = r.decisions;
  const supported = Boolean(ask ? r.answer : d?.both.accept);
  const best = r.evidence.find((s) => s.id === (ask ? r.answer?.sourceId : d?.model.evidence_id));
  const heading = ask ? (r.answer?.text ?? "No answer found in the text") : (supported ? "Claim supported" : "Claim not supported");
  let body = "";
  if (!r.evidence.length) body = "<p>Try a different question, mention a document by name, or paste your own text.</p>";
  else if (ask && !r.answer) body = "<p>Try asking in a different way or read the passages below.</p>";
  if (!ask && d) {
    const reasons = { numbers: "Numbers or units do not match.", entities: "A name does not match.", polarity: "The wording changes the meaning.",
      binding: "A detail belongs to something else in the passage.", coverage: "The passage does not cover enough of the claim." };
    const failures = Object.keys(reasons).filter((key) => d.rules.checks?.[key] === false);
    body += '<p class="check"><strong>Rules</strong> ' + (d.rules.accept ? "The details match." : esc(failures.map((key) => reasons[key]).join(" ") || "The details could not be confirmed.")) + '</p>';
    body += '<p class="check"><strong>Model</strong> ' + (d.model.accept ? "The passage supports the claim." : "The passage did not support the claim.") + '</p>';
  }
  if (best) {
    const premise = d?.model.sentence?.replace(best.header.split(" (")[0] + ": ", "");
    body += '<blockquote>' + quote(best.text, ask ? r.answer.text : premise) + '</blockquote><p>' + cite(originalSource || best) + '</p>';
  }
  output.className = "result " + (supported ? "supported" : "withheld");
  output.innerHTML = '<h3>' + esc(heading) + '</h3>' + body +
    (r.evidence.length ? '<details><summary>All passages checked (' + r.evidence.length + ')</summary>' + r.evidence.map((s) =>
      '<div class="evidence-item"><strong>' + cite(originalSource || s) + '</strong><p>' + esc(s.text) + '</p></div>').join("") + '</details>' : '') +
    '<div class="record-foot">' +
    (ask && best ? '<button type="button" data-challenge>Check this answer →</button>' : '') +
    '<button type="button" data-download>Download results ↓</button></div>';
  output.querySelector("[data-download]").addEventListener("click", () => download(r));
  output.querySelector("[data-challenge]")?.addEventListener("click", () => {
    const sentence = best.text.split(/\n+|(?<=[.!?])\s+(?=[A-Z])/u).find((part) => part.includes(r.answer.text));
    chooseMode("verify");
    input.value = sentence && sentence.length <= input.maxLength ? sentence.replace(/^\s*-\s*/, "").trim() : r.answer.text;
    source.value = best.text;
    copiedSource = best.path ? best : null;
    updateCounts();
    paste.open = true;
    input.focus();
    input.select();
  });
  output.hidden = false;
  output.focus({ preventScroll: true });
  output.scrollIntoView({ block: "nearest", behavior: "instant" });
}

const library = $("#library");
async function loadDocuments() {
  const response = await fetch("data/documents.json");
  if (!response.ok) throw new Error("Document index unavailable");
  const docs = await response.json(), groups = new Map();
  for (const doc of docs) {
    if (!groups.has(doc.collection)) groups.set(doc.collection, []);
    groups.get(doc.collection).push(doc);
  }
  $("#counts").innerHTML = "<span><strong>" + docs.length + "</strong> documents</span>";
  $("#document-list").innerHTML = [...groups].map(([name, entries]) => "<h3>" + esc(name) + "</h3>" +
    entries.map((doc) => '<a target="_blank" rel="noopener" href="' + esc(sourceUrl(doc.path)) + '">' + esc(doc.title) + ' ↗</a>').join("")).join("");
}
loadDocuments().catch(() => {
  $("#counts").textContent = "Could not load the document list";
  $("#document-list").innerHTML = '<a href="https://github.com/chandrumunisamy/verdict-rag/tree/main/data/corpus">Browse the archive on GitHub ↗</a>';
});
$("#browse").addEventListener("click", () => library.showModal());
$("#close-library").addEventListener("click", () => library.close());
library.addEventListener("click", (e) => {
  if (e.target !== library) return;
  const box = library.getBoundingClientRect();
  if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) library.close();
});
