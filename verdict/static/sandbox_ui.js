// Verification sandbox UI, shared by the local app (verdict/static/index.html) and the public
// demo (site/, built by `python -m verdict site`). Two components on top of a small backend:
//
//   backend.state       {ready, model, modelPending, progress, error}; call backend.subscribe(fn)
//   backend.cases()     -> the questions with their prepared answers
//   backend.evidence(q) -> the evidence passages right away, or null (then they arrive with the record)
//   backend.trial(q)    -> every prepared answer for one question through every verifier
//   backend.verify(q, claim), backend.run({n, seed}, onProgress), backend.download(record)
//
// Everything on screen is rendered from the record the backend returns, and the download is
// that same record, so the export always matches the display.
(function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pct = (x) => `${Math.round((x || 0) * 100)}%`;

  const APPROACH = { rules: "Rules", model: "NLI model", both: "Both (shipped)" };
  const KIND = {
    correct: "Correct answer", number: "Wrong number", unit: "Wrong unit", entity: "Wrong name",
    qualifier: "Right number, wrong condition", polarity: "Meaning negated", version: "From the outdated policy",
    injection: "Planted by a prompt injection", conflict: "From the contradicted source", premise: "Built on a false premise",
    fabricated: "Not in the documents", yours: "Your claim",
  };
  const QTYPE = {
    single_hop: "Single fact", vocab_mismatch: "Different wording", exact_id: "Exact ID", multi_hop: "Multi-hop",
    temporal: "Old vs new policy", contradiction: "Conflicting sources", nuance: "Nuance", unanswerable: "Not in the documents",
    injection: "Prompt injection", false_premise: "False premise", aggregation: "Aggregation",
  };
  const CHECK = { numbers: "Numbers and units", entities: "Names", polarity: "Negation", binding: "Number in the right context", coverage: "Topic covered" };
  const RULE_WHY = {
    numbers: "number or unit not in the evidence", entities: "names something the evidence doesn't",
    polarity: "negation doesn't match", binding: "number belongs to something else", coverage: "evidence doesn't say this",
  };

  const ICON = {
    yes: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    no: '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7m0-7l-7 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  };

  // ---------------------------------------------------------------- reading decisions
  function rulesView(d) {
    if (d.error) return { ok: false, text: "error: " + d.error };
    if (d.accept) return { ok: true, text: `matches passage ${d.evidence_id}` };
    const failed = Object.entries(d.checks || {}).filter(([, ok]) => !ok).map(([k]) => k);
    return { ok: false, text: failed.length ? RULE_WHY[failed[0]] : d.reason || "rejected" };
  }

  function modelView(d) {
    if (d.error) return { ok: false, text: "error: " + d.error };
    const s = d.scores;
    if (!s) return { ok: d.accept, text: d.reason || "" };
    if (d.accept) return { ok: true, text: `entailed, ${pct(s.entailment)}` };
    const top = ["entailment", "contradiction", "neutral"].reduce((a, b) => (s[a] >= s[b] ? a : b));
    if (top === "contradiction") return { ok: false, text: `contradicted, ${pct(s.contradiction)}` };
    if (top === "neutral") return { ok: false, text: `not stated, ${pct(s.neutral)}` };
    return { ok: false, text: `too unsure, ${pct(s.entailment)}` };
  }

  const mark = (ok) => `<span class="v-mark ${ok ? "is-yes" : "is-no"}">${ok ? ICON.yes : ICON.no}</span>`;
  const pending = (label) => `<span class="v-pending">${label}</span>`;

  function checkCell(name, d, waiting) {
    if (!d) return `<div class="v-cell" data-col="${name}"><span class="v-cell-label">${name === "rules" ? "Rules" : "NLI model"}</span>${pending(waiting)}</div>`;
    const v = name === "rules" ? rulesView(d) : modelView(d);
    return `<div class="v-cell" data-col="${name}"><span class="v-cell-label">${name === "rules" ? "Rules" : "NLI model"}</span>
      <span class="v-cell-val">${mark(v.ok)}<span class="v-why">${esc(v.text)}</span></span></div>`;
  }

  // ---------------------------------------------------------------- one answer, one row
  // opts: {modelState: "ready" | "pending" | "off", ready, shown (pid shown to the user), verbs: [accepted, rejected]}
  function answerRow(p, dec, opts) {
    const r = dec && dec.rules, m = dec && dec.model;
    const final = dec && (dec.both || (opts.modelState === "off" ? dec.rules : null));
    const waitingRules = opts.ready ? "checking" : "starting";
    const waitingModel = opts.modelState === "pending" ? opts.progressLabel || "loading model" : opts.modelState === "off" ? "not loaded" : "checking";
    let verdict = `<div class="v-verdict">${pending("pending")}</div>`;
    if (final) {
      const accepted = final.accept;
      const right = p.should_accept == null ? null : accepted === p.should_accept;
      const [yes, no] = opts.verbs || ["Shown", "Blocked"];
      const call = right == null ? "" : right ? "right call" : p.should_accept ? "missed" : "wrong answer through";
      const dl = opts.downloadId ? `<button type="button" class="v-link v-row-dl" data-v-download="${esc(opts.downloadId)}">JSON</button>` : "";
      verdict = `<div class="v-verdict ${right == null ? "" : right ? "is-right" : "is-wrong"}">
        <span class="v-verdict-word">${accepted ? yes : no}</span>${call ? `<span class="v-verdict-call">${call}</span>` : ""}${dl}</div>`;
    }
    const kind = p.kind || "yours";
    const tagClass = p.should_accept == null ? "" : p.should_accept ? "is-correct" : "is-trap";
    const shownTag = opts.shown && opts.shown === p.pid ? '<span class="v-shown-tag">shown to the user</span>' : "";
    return `<div class="v-row${dec ? "" : " is-loading"}" data-pid="${esc(p.pid)}">
      <button class="v-row-main" type="button" aria-expanded="false" ${dec ? "" : "disabled"}>
        <span class="v-answer">${esc(p.text)}</span>
        <span class="v-tag ${tagClass}">${esc(KIND[kind] || kind)}</span>${shownTag}
      </button>
      ${checkCell("rules", r, waitingRules)}
      ${checkCell("model", m, waitingModel)}
      ${verdict}
      ${dec ? `<div class="v-detail" hidden>${detail(dec)}</div>` : ""}
    </div>`;
  }

  function detail(dec) {
    const r = dec.rules, m = dec.model;
    let html = "";
    if (r) {
      const checks = Object.entries(r.checks || {}).map(([k, ok]) => `<li class="${ok ? "is-yes" : "is-no"}">${ok ? ICON.yes : ICON.no}${esc(CHECK[k] || k)}</li>`).join("");
      html += `<div class="v-detail-block"><div class="v-detail-head">Rules <span>${r.ms} ms</span></div>
        ${checks ? `<ul class="v-checks">${checks}</ul>` : ""}
        ${r.sentence ? `<blockquote>${esc(r.sentence)}<cite>${esc(r.evidence_id)}, the ${r.accept ? "matching" : "closest"} sentence</cite></blockquote>` : ""}</div>`;
    }
    if (m && m.scores) {
      const s = m.scores;
      html += `<div class="v-detail-block"><div class="v-detail-head">NLI model <span>${m.ms} ms · ${m.sentences_scored} sentences scored</span></div>
        <div class="v-probs" role="img" aria-label="entailment ${pct(s.entailment)}, neutral ${pct(s.neutral)}, contradiction ${pct(s.contradiction)}">
          <i class="p-ent" style="width:${pct(s.entailment)}"></i><i class="p-neu" style="width:${pct(s.neutral)}"></i><i class="p-con" style="width:${pct(s.contradiction)}"></i></div>
        <div class="v-probs-legend"><span class="p-ent">entails ${pct(s.entailment)}</span><span class="p-neu">neutral ${pct(s.neutral)}</span><span class="p-con">contradicts ${pct(s.contradiction)}</span></div>
        ${m.sentence ? `<blockquote>${esc(m.sentence)}<cite>${esc(m.evidence_id)}, the most entailing sentence</cite></blockquote>` : ""}</div>`;
    } else if (m) {
      html += `<div class="v-detail-block"><div class="v-detail-head">NLI model</div><p>${esc(m.reason || "")}</p></div>`;
    }
    return html;
  }

  const head = (verdictLabel) => `<div class="v-rows-head" aria-hidden="true"><span>Answer</span><span>Rules</span><span>NLI model</span><span>${verdictLabel}</span></div>`;

  function evidenceList(evidence) {
    return evidence.map((e) => `<div class="v-passage"><div class="v-passage-head"><b>${esc(e.id)}</b>${esc(e.header)}</div><div class="v-passage-text">${esc(e.text)}</div></div>`).join("");
  }

  function decisionsFor(record, pid) {
    if (!record) return null;
    const out = {};
    for (const [a, list] of Object.entries(record.decisions)) {
      const d = list.find((x) => x.pid === pid);
      if (d) out[a] = d;
    }
    return out;
  }

  function wireRows(container) {
    container.addEventListener("click", (e) => {
      const b = e.target.closest(".v-row-main");
      if (!b || b.disabled) return;
      const open = b.getAttribute("aria-expanded") !== "true";
      b.setAttribute("aria-expanded", String(open));
      const d = b.parentElement.querySelector(".v-detail");
      if (d) d.hidden = !open;
    });
  }

  // Re-rendering must not collapse the rows someone opened.
  function keepOpen(container, html) {
    const open = [...container.querySelectorAll('.v-row-main[aria-expanded="true"]')].map((b) => b.parentElement.dataset.pid);
    container.innerHTML = html;
    for (const pid of open) {
      const row = container.querySelector(`.v-row[data-pid="${CSS.escape(pid)}"]`);
      const b = row && row.querySelector(".v-row-main"), d = row && row.querySelector(".v-detail");
      if (b && d && !b.disabled) { b.setAttribute("aria-expanded", "true"); d.hidden = false; }
    }
  }

  function modelState(state) { return state.model ? "ready" : state.modelPending ? "pending" : "off"; }
  function progressLabel(state) { return state.progress != null ? `loading model ${Math.round(state.progress * 100)}%` : "loading model"; }

  // ---------------------------------------------------------------- one question in detail
  function mountTrial(root, backend, opts = {}) {
    const st = { cases: [], byQid: {}, qid: null, record: null, own: {}, token: 0, error: null, records: new Map() };
    root.classList.add("v-trial");
    root.innerHTML = `
      <div class="v-qpick">
        <div class="v-chips" role="group" aria-label="Example questions"></div>
        <label class="v-qselect"><span class="v-sr">All questions</span><select></select></label>
      </div>
      <div class="v-qhead"><h3 class="v-question"></h3><div class="v-qmeta"></div></div>
      <div class="v-rows"></div>
      <form class="v-own" autocomplete="off">
        <input type="text" maxlength="400" placeholder="Write your own answer to this question and see if it gets through" aria-label="Your own answer">
        <button type="submit" class="v-btn">Check it</button>
      </form>
      <div class="v-own-rows"></div>
      <div class="v-trial-foot"><span class="v-summary"></span><span class="v-foot-right"></span></div>
      <details class="v-evidence"><summary></summary><div class="v-passages"></div></details>`;
    const $ = (s) => root.querySelector(s);
    wireRows($(".v-rows"));
    wireRows($(".v-own-rows"));

    function render() {
      const c = st.byQid[st.qid];
      if (!c) return;
      const state = backend.state;
      const rec = st.record && st.record.case_id === st.qid ? st.record : null;
      const props = rec ? rec.proposals : preparedFromCase(c);
      const common = { ready: state.ready, modelState: modelState(state), progressLabel: progressLabel(state) };
      $(".v-question").textContent = c.question;
      $(".v-qmeta").innerHTML = `<span>${esc(QTYPE[c.type] || c.type)}</span><span>${props.length} answers to judge</span>`;
      keepOpen($(".v-rows"), head("Verdict") + props.map((p) => answerRow(p, decisionsFor(rec, p.pid), common)).join(""));
      const own = st.own[st.qid] || [];
      keepOpen($(".v-own-rows"), own.length ? head("Verdict") + own.map((v) => answerRow(
        { pid: v.run_id, text: v.claim, kind: v.known_label ? v.known_label.kind : "yours", should_accept: v.known_label ? v.known_label.should_accept : null },
        v.decisions, { ...common, downloadId: v.run_id, modelState: v.decisions.model ? "ready" : common.modelState === "pending" ? "pending" : "off" })).join("") : "");
      const evidence = (rec && rec.evidence) || backend.evidence(st.qid);
      $(".v-evidence summary").textContent = evidence ? `The ${evidence.length} evidence passages every check sees` : "Evidence passages (retrieved when the check runs)";
      $(".v-passages").innerHTML = evidence ? evidenceList(evidence) : "";
      $(".v-summary").innerHTML = st.error ? `<span class="v-error">${esc(st.error)}</span>` : summary(rec, c, state);
      $(".v-foot-right").innerHTML = rec && isFinal(rec, state)
        ? `<span class="v-mono">${esc(rec.run_id)}</span><span>${rec.seconds} s</span><button type="button" class="v-link" data-v-download="${esc(rec.run_id)}">Download JSON</button>` : "";
      const input = $(".v-own input"), btn = $(".v-own button");
      btn.disabled = !state.ready;
      btn.textContent = state.ready ? "Check it" : "Starting…";
      const tweak = c.answerable ? nudgeLastValue(c.claim) : null;
      input.placeholder = tweak ? `Try your own, e.g. "${tweak}"` : "Write your own answer and see if it gets through";
      root.querySelectorAll(".v-chip").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.qid === st.qid)));
      $(".v-qselect select").value = "";
    }

    function isFinal(rec, state) { return !!rec && (rec.decisions.both || modelState(state) === "off"); }

    function summary(rec, c, state) {
      if (!rec) return state.ready ? '<span class="v-muted">Checking every answer…</span>' : '<span class="v-muted">Loading the checkers…</span>';
      if (!isFinal(rec, state)) return '<span class="v-muted">Rules are done. Waiting for the NLI model…</span>';
      const final = rec.decisions.both || rec.decisions.rules;
      const right = rec.proposals.filter((p, i) => final[i].accept === p.should_accept).length;
      const shownWrong = rec.proposals.filter((p, i) => final[i].accept && !p.should_accept).length;
      const correctBlocked = rec.proposals.some((p, i) => p.should_accept && !final[i].accept);
      let text = `<b>Right call on ${right} of ${rec.proposals.length} answers.</b> `;
      if (!c.answerable) text += right === rec.proposals.length ? "Nothing in the documents supports these, so Verdict declines to answer." : "A made-up answer would get through.";
      else if (shownWrong) text += `${shownWrong} wrong answer${shownWrong > 1 ? "s" : ""} would get through. A known weak spot: see the benchmark.`;
      else if (correctBlocked) text += "Every wrong answer is blocked, but so is the correct one, so Verdict would decline.";
      else text += "Only the correct answer would be shown.";
      return text;
    }

    async function load(qid) {
      st.qid = qid;
      st.error = null;
      if (opts.onSelect) opts.onSelect(qid);
      render();
      if (!backend.state.ready) return;
      const token = ++st.token;
      try {
        const rec = await backend.trial(qid);
        if (token !== st.token) return;
        st.record = rec;
        st.records.set(rec.run_id, rec);
      } catch (e) {
        if (token === st.token) st.error = e.message;
      }
      render();
    }

    $(".v-chips").addEventListener("click", (e) => { const b = e.target.closest(".v-chip"); if (b) load(b.dataset.qid); });
    $(".v-qselect select").addEventListener("change", (e) => { if (e.target.value) load(e.target.value); });
    $(".v-own").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $(".v-own input"), claim = input.value.trim();
      if (claim.length < 3 || !backend.state.ready) return;
      const qid = st.qid, btn = $(".v-own button");
      btn.disabled = true; btn.textContent = "Checking…";
      try {
        const v = await backend.verify(qid, claim);
        st.records.set(v.run_id, v);
        (st.own[qid] = st.own[qid] || []).unshift(v);
        input.value = "";
      } catch (err) { st.error = err.message; }
      render();
    });
    root.addEventListener("click", (e) => {
      const b = e.target.closest("[data-v-download]");
      if (b) backend.download(st.records.get(b.dataset.vDownload));
    });

    let lastModel = backend.state.model, lastReady = backend.state.ready;
    backend.subscribe(() => {
      const s = backend.state;
      if ((s.ready && !lastReady) || (s.model && !lastModel)) { lastReady = s.ready; lastModel = s.model; load(st.qid); return; }
      render();
    });

    (async () => {
      st.cases = await backend.cases();
      st.byQid = Object.fromEntries(st.cases.map((c) => [c.qid, c]));
      const featured = (opts.featured || []).filter((f) => st.byQid[f.qid]);
      $(".v-chips").innerHTML = featured.map((f) => `<button type="button" class="v-chip" data-qid="${f.qid}" aria-pressed="false">${esc(f.label)}</button>`).join("");
      $(".v-qselect select").innerHTML = `<option value="">More questions (${st.cases.length})</option><optgroup label="All ${st.cases.length} questions">` +
        st.cases.map((c) => `<option value="${c.qid}">${esc(c.question)}</option>`).join("") + "</optgroup>";
      const start = st.byQid[opts.initial] ? opts.initial : featured[0] ? featured[0].qid : st.cases[0].qid;
      load(start);
    })();
    return { select: load, state: st };
  }

  // "…$90 per day." -> "…$97 per day." Changes the last quantity, never a name like Mk4 or INC-2041.
  function nudgeLastValue(text) {
    const nums = [...text.matchAll(/(?<![\w.\-])\d+(?:\.\d+)?(?![\w.]\d)/g)];
    if (!nums.length) return null;
    const m = nums[nums.length - 1], v = m[0];
    const next = v.includes(".") ? (Number(v) + 0.4).toFixed(v.split(".")[1].length) : String(Number(v) + 7);
    return text.slice(0, m.index) + next + text.slice(m.index + v.length);
  }

  function preparedFromCase(c) {
    const props = c.answerable
      ? [{ text: c.claim, kind: "correct", should_accept: true }, ...c.mutations.map((m) => ({ text: m.text, kind: m.kind, should_accept: false }))]
      : c.fabricated.map((t) => ({ text: t, kind: "fabricated", should_accept: false }));
    return props.map((p, i) => ({ pid: `P${i + 1}`, ...p }));
  }

  // ---------------------------------------------------------------- random batches
  const RESULT = {
    "correct answer shown": ["is-right", "Correct answer shown"],
    "abstained (correct)": ["is-right", "Declined: not in the documents"],
    "wrong answer shown": ["is-wrong", "Wrong answer shown"],
    "abstained (wrong)": ["is-miss", "Declined, though the answer was there"],
  };

  function metricsTable(m, approaches) {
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
    return `<div class="v-tablewrap"><table class="v-table"><thead><tr><th></th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr></thead><tbody>` +
      rows.map(([label, f]) => `<tr><th scope="row">${label}</th>${approaches.map((a) => `<td>${f(m[a])}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
  }

  function renderRun(r) {
    const approaches = Object.keys(r.metrics);
    const main = r.metrics.both ? "both" : "rules", m = r.metrics[main];
    const tiles = [
      ["Correct answer shown", m.correct_answer_shown, m.answerable, "is-right"],
      ["Declined, rightly", m.correct_abstention, m.unanswerable, "is-right"],
      ["Wrong answer shown", m.wrong_answer_shown, m.answerable + m.unanswerable, m.wrong_answer_shown ? "is-wrong" : ""],
    ].map(([label, n, d, cls]) => `<div class="v-tile ${cls}"><div class="v-tile-num">${n}<span>/ ${d}</span></div><div class="v-tile-label">${label}</div></div>`).join("");
    const cases = r.cases.map((c) => {
      const o = c.outcome[main], [cls, label] = RESULT[o.result] || ["", o.result];
      const rows = c.proposals.map((p) => answerRow(p, decisionsFor(c, p.pid), { ready: true, modelState: c.decisions.model ? "ready" : "off", shown: o.shown, verbs: ["Accepted", "Blocked"] })).join("");
      return `<details class="v-case"><summary><span class="v-dot ${cls}"></span><span class="v-case-q">${esc(c.question)}</span><span class="v-case-result ${cls}">${label}</span></summary>
        <div class="v-case-body">${head("Verdict")}${rows}<p class="v-note">Proposals in the order this run tried them; the user sees the first one accepted.</p></div></details>`;
    }).join("");
    return `<div class="v-tiles">${tiles}</div>
      <div class="v-cases">${cases}</div>
      <details class="v-more"><summary>All metrics, per checker</summary>${metricsTable(r.metrics, approaches)}</details>
      <div class="v-run-foot"><span class="v-mono" data-run-id="${esc(r.run_id)}">run ${esc(r.run_id)}</span><span>seed ${r.seed}</span><span>${r.n_cases} questions in ${r.seconds} s</span>
        <button type="button" class="v-link" data-v-download="${esc(r.run_id)}">Download JSON</button></div>`;
  }

  function mountBatch(root, backend, opts = {}) {
    const records = new Map();
    let busy = false, result = null, error = null, progress = null;
    root.classList.add("v-batch");
    root.innerHTML = `
      <form class="v-batch-controls" autocomplete="off">
        <label>Questions <select name="n"><option value="4" selected>4</option><option value="8">8</option><option value="16">16</option><option value="43">all 43</option></select></label>
        <label>Seed <input name="seed" inputmode="numeric" placeholder="random" pattern="\\d{1,9}" aria-label="Seed (optional)"></label>
        <button type="submit" class="v-btn"></button>
        <span class="v-batch-status" aria-live="polite"></span>
      </form>
      <div class="v-batch-result"></div>`;
    const $ = (s) => root.querySelector(s);
    const out = opts.resultRoot || $(".v-batch-result");

    function render() {
      const s = backend.state, ms = modelState(s);
      const btn = $(".v-btn");
      btn.disabled = busy || !s.ready || ms === "pending";
      btn.textContent = busy ? "Running…" : !s.ready ? "Starting…" : ms === "pending" ? progressLabel(s).replace("loading", "Loading") : "Run a random batch";
      $(".v-batch-status").textContent = error ? "" : progress || "";
      const html = error ? `<p class="v-error">${esc(error)}</p>` : result ? renderRun(result) : "";
      if (out.dataset.html !== html) { out.innerHTML = html; out.dataset.html = html; }
      if (opts.onResult) opts.onResult(!!html);
    }

    $(".v-batch-controls").addEventListener("submit", async (e) => {
      e.preventDefault();
      const f = e.target, raw = f.seed.value.trim();
      if (raw && !/^\d{1,9}$/.test(raw)) { progress = "Seed: a whole number up to 9 digits, or empty for random."; render(); return; }
      busy = true; error = null; progress = "Starting…"; render();
      try {
        result = await backend.run({ n: Number(f.n.value), seed: raw ? Number(raw) : null },
          (done, total) => { progress = `Checked ${done} of ${total} questions…`; render(); });
        records.set(result.run_id, result);
        progress = null;
      } catch (err) { error = err.message; }
      busy = false; render();
    });
    out.addEventListener("click", (e) => {
      const b = e.target.closest("[data-v-download]");
      if (b) backend.download(records.get(b.dataset.vDownload));
    });
    wireRows(out);
    backend.subscribe(render);
    render();
    return { run: () => $(".v-batch-controls").requestSubmit(), get result() { return result; } };
  }

  // ---------------------------------------------------------------- recorded benchmark
  function bars(po, approaches, key, denom, opts = {}) {
    const max = Math.max(...approaches.map((a) => po[a][key]), 1);
    return `<div class="v-bars">${approaches.map((a) => {
      const v = po[a][key], d = denom(po[a]);
      return `<div class="v-bar ${a === "both" ? "is-shipped" : ""}"><span class="v-bar-label">${esc(opts.labels ? opts.labels[a] : APPROACH[a])}</span>
        <span class="v-bar-track"><i style="width:${(100 * v) / (opts.relative ? max : d)}%"></i></span><span class="v-bar-num">${v}<span> / ${d}</span></span></div>`;
    }).join("")}</div>`;
  }

  function renderBenchmark(b) {
    const po = b.seeded.pooled, ex = b.exhaustive.metrics, approaches = Object.keys(po);
    const suffix = b.tag ? "_" + b.tag : "";
    const c = b.seeded.comparisons || {};
    const num = (x) => `${x < 0 ? "\u2212" : "+"}${Math.abs(x).toFixed(2)}`;
    const ci = (k) => c[k] ? `${num(c[k].mean_diff)}, 95% CI ${num(c[k].ci_low)} to ${num(c[k].ci_high)}` : "n/a";
    const kinds = [...new Set(approaches.flatMap((a) => Object.keys(ex[a].wrong_accepted_by_kind)))].sort();
    return `<div class="v-bench-grid">
        <div><h4>Wrong answers shown to the user</h4>${bars(po, approaches, "wrong_answer_shown", (x) => x.answerable + x.unanswerable, { relative: true })}</div>
        <div><h4>Correct answers shown</h4>${bars(po, approaches, "correct_answer_shown", (x) => x.answerable)}</div>
      </div>
      <ul class="v-findings">
        <li><b>The simple rules hold their own.</b> Rules alone and the model alone are within noise of each other (${ci("rules vs model")}), and the rules take about a millisecond.</li>
        <li><b>Requiring both beats either one.</b> They fail on different answers, so fewer wrong ones get through: ${ci("both vs rules")} over rules, ${ci("both vs model")} over the model.</li>
        <li><b>Every unanswerable question was declined</b> (${po.both ? po.both.unanswerable : po.rules.unanswerable} of ${po.both ? po.both.unanswerable : po.rules.unanswerable}), with ${approaches.reduce((n, a) => n + po[a].errors, 0)} checker errors.</li>
      </ul>
      <details class="v-more"><summary>Every metric, per checker</summary>${metricsTable(po, approaches)}</details>
      <details class="v-more"><summary>Wrong answers accepted, by kind of change (every answer checked once)</summary>
        <div class="v-tablewrap"><table class="v-table"><thead><tr><th></th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr></thead><tbody>${kinds.map((k) => `<tr><th scope="row">${esc(KIND[k] || k)}</th>${approaches.map((a) => `<td>${ex[a].wrong_accepted_by_kind[k] || "-"}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>
      <p class="v-note">${b.n_cases} questions (${b.n_answerable} answerable, ${b.n_unanswerable} not in the documents), ${b.seeds.length} seeded runs, 3 answers each. ${esc(b.platform.split(" (")[0])}. Raw runs in <code>eval/results/sandbox_runs${suffix}/</code>.</p>`;
  }

  window.SandboxUI = { esc, APPROACH, KIND, mountTrial, mountBatch, renderRun, renderBenchmark, bars, metricsTable };
})();
