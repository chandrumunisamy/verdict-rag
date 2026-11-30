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

  // Keep the tested wording in the record and source quotes.
  const readableCaseText = (value) => value
    .replace(/\bdomestic per diem for business travel\b/gi, "daily allowance for work trips within the country")
    .replace(/\bcurrent domestic per diem according to the latest guidance\b/gi, "current daily allowance for trips within the country")
    .replace(/\bper diem for international trips\b/gi, "daily allowance for trips abroad")
    .replace(/\b(domestic|international) per diem\b/gi, (_, region) =>
      region.toLowerCase() === "domestic" ? "allowance for trips within the country" : "allowance for trips abroad")
    .replace(/\bper diem\b/gi, "daily travel allowance");

  const APPROACH = { rules: "Rules", model: "Model", both: "Both checks" };
  const KIND = {
    correct: "Correct answer", number: "Wrong number", unit: "Wrong unit", entity: "Wrong name",
    qualifier: "Right number, wrong condition", polarity: "Meaning reversed", version: "From the outdated policy",
    injection: "From misleading instructions", conflict: "From the contradicted source", premise: "Based on a wrong assumption",
    fabricated: "Not in the documents", yours: "Your claim",
  };
  const QTYPE = {
    single_hop: "One fact", vocab_mismatch: "Different wording", exact_id: "Exact ID", multi_hop: "Combines facts",
    temporal: "Old vs new policy", contradiction: "Conflicting sources", nuance: "Small details", unanswerable: "Not in the documents",
    injection: "Misleading instructions", false_premise: "Wrong assumption", aggregation: "Totals or counts",
  };
  const CHECK = { numbers: "Numbers and units", entities: "Names", polarity: "Meaning stays the same", binding: "Number in the right context", coverage: "Topic covered" };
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
    if (d.accept) return { ok: true, text: `supported, ${pct(s.entailment)}` };
    const top = ["entailment", "contradiction", "neutral"].reduce((a, b) => (s[a] >= s[b] ? a : b));
    if (top === "contradiction") return { ok: false, text: `contradicted, ${pct(s.contradiction)}` };
    if (top === "neutral") return { ok: false, text: `not stated, ${pct(s.neutral)}` };
    return { ok: false, text: `uncertain, ${pct(s.entailment)}` };
  }

  const mark = (ok) => `<span class="v-mark ${ok ? "is-yes" : "is-no"}">${ok ? ICON.yes : ICON.no}</span>`;
  const pending = (label) => `<span class="v-pending">${label}</span>`;

  function checkCell(name, d, waiting) {
    if (!d) return `<div class="v-cell" data-col="${name}"><span class="v-cell-label">${name === "rules" ? "Rules" : "Model"}</span>${pending(waiting)}</div>`;
    const v = name === "rules" ? rulesView(d) : modelView(d);
    return `<div class="v-cell" data-col="${name}"><span class="v-cell-label">${name === "rules" ? "Rules" : "Model"}</span>
      <span class="v-cell-val">${mark(v.ok)}<span class="v-why">${esc(v.text)}</span></span></div>`;
  }

  // ---------------------------------------------------------------- one answer, one row
  // opts: {modelState: "ready" | "pending" | "off", ready, shown (pid shown to the user), verbs: [accepted, rejected]}
  function answerRow(p, dec, opts) {
    const r = dec && dec.rules, m = dec && dec.model;
    const final = dec && (dec.both || (opts.rulesOnly ? dec.rules : null));
    const waitingRules = opts.ready ? "Checking" : opts.unavailable ? "Unavailable" : "Starting";
    const waitingModel = opts.modelState === "pending" ? "Loading" : opts.modelState === "off" ? "Unavailable" : "Checking";
    const dl = opts.downloadId ? `<button type="button" class="v-link v-row-dl" data-v-download="${esc(opts.downloadId)}">Download</button>` : "";
    let verdict = `<div class="v-verdict">${pending(opts.modelState === "off" ? "Unavailable" : "Pending")}${dl}</div>`;
    if (final) {
      const accepted = final.accept;
      const right = p.should_accept == null ? null : accepted === p.should_accept;
      const [yes, no] = opts.verbs || ["Shown", "Blocked"];
      const call = right == null ? "" : right ? "right call" : p.should_accept ? "missed" : "wrong answer through";
      verdict = `<div class="v-verdict ${accepted ? "is-accepted" : "is-blocked"} ${right == null ? "" : right ? "is-right" : "is-wrong"}">
        <span class="v-verdict-word">${accepted ? yes : no}</span>${call ? `<span class="v-verdict-call">${call}</span>` : ""}${dl}</div>`;
    }
    const kind = p.kind || "yours";
    const tagClass = p.should_accept == null ? "" : p.should_accept ? "is-correct" : "is-trap";
    const text = opts.downloadId ? p.text : readableCaseText(p.text);
    const shownTag = opts.shown && opts.shown === p.pid ? '<span class="v-shown-tag">shown to the user</span>' : "";
    return `<div class="v-row${dec ? "" : " is-loading"}" data-pid="${esc(p.pid)}">
      <button class="v-row-main" type="button" aria-expanded="false" ${dec ? "" : "disabled"}>
        <span class="v-answer">${esc(text)}</span>
        <span class="v-tag ${tagClass}">${esc(KIND[kind] || kind)}</span>${shownTag}
      </button>
      ${checkCell("rules", r, waitingRules)}
      ${checkCell("model", m, waitingModel)}
      ${verdict}
      ${dec ? `<div class="v-detail" hidden>${text !== p.text ? `<p class="v-tested-wording">Original answer: ${esc(p.text)}</p>` : ""}${detail(dec)}</div>` : ""}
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
      html += `<div class="v-detail-block"><div class="v-detail-head">Model <span>${m.ms} ms · ${m.sentences_scored} sentences scored</span></div>
        <div class="v-probs" role="img" aria-label="Supports ${pct(s.entailment)}, unclear ${pct(s.neutral)}, disagrees ${pct(s.contradiction)}">
          <i class="p-ent" style="width:${pct(s.entailment)}"></i><i class="p-neu" style="width:${pct(s.neutral)}"></i><i class="p-con" style="width:${pct(s.contradiction)}"></i></div>
        <div class="v-probs-legend"><span class="p-ent">supports ${pct(s.entailment)}</span><span class="p-neu">unclear ${pct(s.neutral)}</span><span class="p-con">disagrees ${pct(s.contradiction)}</span></div>
        ${m.sentence ? `<blockquote>${esc(m.sentence)}<cite>${esc(m.evidence_id)}, the sentence the model checked</cite></blockquote>` : ""}</div>`;
    } else if (m) {
      html += `<div class="v-detail-block"><div class="v-detail-head">Model</div><p>${esc(m.reason || "")}</p></div>`;
    }
    return html;
  }

  const head = (verdictLabel) => `<div class="v-rows-head" aria-hidden="true"><span>Answer</span><span>Rules</span><span>Model</span><span>${verdictLabel}</span></div>`;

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

  // A model result fills in the same rows someone may already be inspecting.
  function keepOpen(container, html) {
    const focus = document.activeElement;
    const activeRow = container.contains(focus) && focus.closest(".v-row");
    const open = [...container.querySelectorAll('.v-row-main[aria-expanded="true"]')].map((b) => b.parentElement.dataset.pid);
    container.innerHTML = html;
    for (const pid of open) {
      const row = container.querySelector(`.v-row[data-pid="${CSS.escape(pid)}"]`);
      const b = row && row.querySelector(".v-row-main"), d = row && row.querySelector(".v-detail");
      if (b && d && !b.disabled) { b.setAttribute("aria-expanded", "true"); d.hidden = false; }
    }
    if (activeRow) {
      const selector = focus.matches("[data-v-download]") ? "[data-v-download]" : ".v-row-main";
      container.querySelector(`.v-row[data-pid="${CSS.escape(activeRow.dataset.pid)}"] ${selector}`)?.focus({ preventScroll: true });
    }
  }

  function modelState(state) { return state.model ? "ready" : state.modelPending ? "pending" : "off"; }

  // ---------------------------------------------------------------- one question in detail
  function mountTrial(root, backend, opts = {}) {
    const st = { cases: [], byQid: {}, qid: null, record: null, own: {}, token: 0, error: null, records: new Map() };
    const checkingOwn = new Set();
    let finishModelLoad;
    const modelSettled = new Promise((resolve) => { finishModelLoad = resolve; });
    root.classList.add("v-trial");
    root.innerHTML = `
      <div class="v-qpick">
        <div class="v-index-title">Case index</div>
        <div class="v-chips" role="group" aria-label="Example questions"></div>
        <button class="v-browse" type="button" aria-haspopup="dialog" disabled>Browse cases <span></span></button>
        <dialog class="v-picker" aria-labelledby="${esc(root.id)}-picker-title">
          <div class="v-picker-top"><h2 id="${esc(root.id)}-picker-title">Choose a case</h2>
            <button type="button" class="v-picker-close" aria-label="Close case picker">×</button></div>
          <div class="v-find"><input type="search" aria-label="Search cases" autocomplete="off" placeholder="Search by question or case ID" autofocus>
            <button type="button" class="v-clear" aria-label="Clear search" hidden>×</button></div>
          <p class="v-found" role="status"></p><div class="v-options"></div>
        </dialog>
        <aside class="v-source-preview" hidden>
          <div class="v-source-label"></div><strong></strong><blockquote></blockquote>
          <button type="button" class="v-link">Read source passages ↓</button>
        </aside>
      </div>
      <div class="v-sheet">
      <div class="v-qhead"><div class="v-qmeta"></div><h3 class="v-question">Loading questions…</h3><p class="v-qhint"></p></div>
      <div class="v-rows"></div>
      <form class="v-own" autocomplete="off">
        <label class="v-own-label" for="${esc(root.id)}-claim">Test your own answer</label>
        <input type="text" id="${esc(root.id)}-claim" minlength="3" maxlength="400" required placeholder="Type an answer to check">
        <button type="submit" class="v-btn" disabled>Check answer</button>
      </form>
      <div class="v-own-rows"></div>
      <div class="v-trial-foot"><span class="v-summary" role="status"></span><span class="v-foot-right"></span></div>
      <details class="v-evidence"><summary>Evidence passages</summary><div class="v-passages"></div></details></div>`;
    const $ = (s) => root.querySelector(s);
    wireRows($(".v-rows"));
    wireRows($(".v-own-rows"));

    function render() {
      const c = st.byQid[st.qid];
      if (!c) return;
      const state = backend.state;
      const rec = st.record && st.record.case_id === st.qid ? st.record : null;
      const props = rec ? rec.proposals : preparedFromCase(c);
      const common = { ready: state.ready, modelState: modelState(state), unavailable: !!state.error };
      $(".v-question").textContent = readableCaseText(c.question);
      $(".v-qmeta").innerHTML = `<span>${esc(c.qid.toUpperCase())}</span><span>${esc(QTYPE[c.type] || c.type)}</span>`;
      $(".v-qhint").textContent = `${props.length} sample answers. Select one to see why it passed or failed.`;
      keepOpen($(".v-rows"), head("Verdict") + props.map((p) => answerRow(p, decisionsFor(rec, p.pid), common)).join(""));
      const own = st.own[st.qid] || [];
      keepOpen($(".v-own-rows"), own.length ? head("Verdict") + own.map((v, i) => answerRow(
        { pid: `own-${own.length - i}`, text: v.claim, kind: v.known_label ? v.known_label.kind : "yours", should_accept: v.known_label ? v.known_label.should_accept : null },
        v.decisions, { ...common, downloadId: v.run_id })).join("") : "");
      const evidence = (rec && rec.evidence) || backend.evidence(st.qid);
      const first = evidence?.[0];
      $(".v-source-preview").hidden = !first;
      if (first) {
        $(".v-source-label").textContent = `${opts.sourceLabel || "Retrieved source"} · ${first.id}`;
        $(".v-source-preview strong").textContent = first.header.split(" > ")[0];
        const lines = first.text.trim().split(/\r?\n/).filter((line) => line.trim());
        const excerpt = lines[0]?.endsWith(":") && lines.length > 1 ? lines[1] : lines[0];
        $(".v-source-preview blockquote").textContent = (excerpt || "").replace(/^-\s+/, "");
      }
      $(".v-evidence summary").textContent = evidence ? `Source passages (${evidence.length})` : "Source passages";
      $(".v-passages").innerHTML = evidence ? evidenceList(evidence) : "";
      $(".v-summary").innerHTML = st.error ? `<span class="v-error">${esc(st.error)}</span>` : summary(rec, c, state);
      $(".v-foot-right").innerHTML = rec && (rec.decisions.both || common.modelState === "off")
        ? `<span class="v-mono">${esc(rec.run_id)}</span><span>${rec.seconds} s</span><button type="button" class="v-link" data-v-download="${esc(rec.run_id)}">Download results</button>` : "";
      const input = $(".v-own input"), btn = $(".v-own button");
      btn.disabled = !state.ready || checkingOwn.has(st.qid);
      btn.textContent = checkingOwn.has(st.qid) ? "Checking…" : common.modelState === "off" && state.ready ? "Check rules" : "Check answer";
      input.placeholder = state.modelPending ? "You can type while the checks load" : "Type an answer to check";
      root.querySelectorAll(".v-chip").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.qid === st.qid)));
    }

    function summary(rec, c, state) {
      if (!state.model && !state.modelPending) return state.ready ? "Only the rule check is available. A final verdict requires the model." : "The checkers could not start.";
      if (!rec) return state.ready ? "Checking the sample answers…" : "Getting the rules ready…";
      if (!rec.decisions.both) return state.model ? "Rules complete. Scoring the answers with the model…" : "Rules complete. Loading the model…";
      const final = rec.decisions.both;
      const right = rec.proposals.filter((p, i) => final[i].accept === p.should_accept).length;
      const shownWrong = rec.proposals.filter((p, i) => final[i].accept && !p.should_accept).length;
      const correctBlocked = rec.proposals.some((p, i) => p.should_accept && !final[i].accept);
      let text = `<b>Right call on ${right} of ${rec.proposals.length} answers.</b> `;
      if (!c.answerable) text += right === rec.proposals.length ? "Nothing in the documents supports these, so Verdict declines to answer." : "A made-up answer would get through.";
      else if (shownWrong) text += `${shownWrong} wrong answer${shownWrong > 1 ? "s" : ""} would get through.`;
      else if (correctBlocked) text += "Every wrong answer is blocked, but so is the correct one, so Verdict would decline.";
      else text += "Only the correct answer would be shown.";
      return text;
    }

    async function load(qid, keepRules = false) {
      if (!st.byQid[qid]) return;
      if (!keepRules) st.record = null;
      if (st.qid !== qid) {
        $(".v-rows").replaceChildren();
        $(".v-own-rows").replaceChildren();
        $(".v-own input").value = "";
        $(".v-evidence").open = false;
      }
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
    const picker = $(".v-picker"), search = $(".v-find input"), options = $(".v-options");
    const aliases = new Map((opts.featured || []).map((f) => [f.qid, f.label]));
    function filterCases() {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      const cases = st.cases.filter((c) => {
        const text = [c.qid, c.question, readableCaseText(c.question), aliases.get(c.qid)].join(" ").toLowerCase();
        return words.every((word) => text.includes(word));
      });
      $(".v-clear").hidden = !search.value;
      $(".v-found").textContent = cases.length ? `${cases.length} ${cases.length === 1 ? "case" : "cases"}` : "No matching cases. Try another search.";
      options.innerHTML = cases.map((c) => `<button type="button" data-case="${esc(c.qid)}" aria-current="${c.qid === st.qid}">
        <span class="v-option-id">${esc(c.qid.toUpperCase())}</span><span>${esc(readableCaseText(c.question))}</span>
        ${c.qid === st.qid ? ICON.yes : ""}</button>`).join("");
      options.scrollTop = 0;
    }
    $(".v-browse").addEventListener("click", () => {
      search.value = "";
      filterCases();
      picker.showModal();
      search.focus();
    });
    $(".v-picker-close").addEventListener("click", () => picker.close());
    picker.addEventListener("close", () => $(".v-browse").focus());
    search.addEventListener("input", filterCases);
    $(".v-clear").addEventListener("click", () => { search.value = ""; filterCases(); search.focus(); });
    picker.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); picker.close(); return; }
      const items = [...options.children];
      if (!items.length) return;
      if (e.target === search && e.key === "Enter") { e.preventDefault(); items[0].click(); return; }
      if (!["ArrowDown", "ArrowUp"].includes(e.key) || (e.target !== search && !options.contains(e.target))) return;
      e.preventDefault();
      const index = items.indexOf(e.target);
      const next = e.key === "ArrowDown" ? Math.min(index + 1, items.length - 1) : index - 1;
      (items[next] || search).focus();
    });
    options.addEventListener("click", (e) => {
      const option = e.target.closest("[data-case]");
      if (!option) return;
      picker.close();
      if (option.dataset.case !== st.qid) load(option.dataset.case);
    });
    $(".v-source-preview button").addEventListener("click", () => {
      $(".v-evidence").open = true;
      $(".v-evidence summary").focus();
    });
    $(".v-own").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = $(".v-own input"), claim = input.value.trim();
      if (claim.length < 3 || $(".v-own button").disabled) return;
      const qid = st.qid;
      checkingOwn.add(qid);
      $(".v-own button").disabled = true;
      $(".v-own button").textContent = "Checking…";
      try {
        const v = await backend.verify(qid, claim);
        st.records.set(v.run_id, v);
        const own = st.own[qid] ||= [];
        own.unshift(v);
        if (st.qid === qid && input.value.trim() === claim) input.value = "";
        if (!v.decisions.both) {
          if (st.qid === qid) render();
          if (backend.state.modelPending) await modelSettled;
          if (backend.state.model) {
            const complete = await backend.verify(qid, claim);
            st.records.set(complete.run_id, complete);
            own[own.indexOf(v)] = complete;
          }
        }
      } catch (err) { if (st.qid === qid) st.error = err.message; }
      checkingOwn.delete(qid);
      render();
    });
    root.addEventListener("click", (e) => {
      const b = e.target.closest("[data-v-download]");
      if (b) backend.download(st.records.get(b.dataset.vDownload));
    });

    let lastReady = backend.state.ready, lastModel = modelState(backend.state), lastEvidence = null;
    backend.subscribe(() => {
      const s = backend.state;
      if (!s.modelPending) finishModelLoad();
      const model = modelState(s), evidence = backend.evidence(st.qid);
      const run = (s.ready && !lastReady) || (s.model && lastModel !== model);
      const changed = model !== lastModel || evidence !== lastEvidence;
      lastReady = s.ready; lastModel = model; lastEvidence = evidence;
      if (run) load(st.qid, true);
      else if (changed) render();
    });

    (async () => {
      st.cases = await backend.cases().catch(() => null);
      if (!st.cases?.length) { $(".v-question").textContent = "Could not load the cases"; return; }
      st.byQid = Object.fromEntries(st.cases.map((c) => [c.qid, c]));
      const featured = (opts.featured || []).filter((f) => st.byQid[f.qid]);
      $(".v-chips").innerHTML = featured.map((f) => `<button type="button" class="v-chip" data-qid="${esc(f.qid)}" aria-pressed="false"><span class="v-chip-id">${esc(f.qid.toUpperCase())}</span><span class="v-chip-label">${esc(f.label)}</span></button>`).join("");
      $(".v-browse span").textContent = st.cases.length;
      $(".v-browse").disabled = false;
      const start = st.byQid[opts.initial] ? opts.initial : featured[0] ? featured[0].qid : st.cases[0].qid;
      load(start);
    })();
    return { select: load, state: st };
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
      ["Correctly gave no answer", (x) => `${x.correct_abstention} / ${x.unanswerable}`],
      ["Wrong answer shown", (x) => `${x.wrong_answer_shown} / ${x.answerable + x.unanswerable}`],
      ["Missed a question it could answer", (x) => `${x.wrong_abstention} / ${x.answerable}`],
      ["Wrong answers accepted (all tested)", (x) => `${x.wrong_accepted} / ${x.wrong_accepted + x.wrong_rejected}`],
      ["Correct claims rejected", (x) => `${x.correct_rejected} / ${x.correct_accepted + x.correct_rejected}`],
      ["Errors", (x) => `${x.errors}`],
      ["Time for 50% / 95% of checks (ms)", (x) => `${x.latency_ms.p50} / ${x.latency_ms.p95}`],
    ];
    return `<div class="v-tablewrap"><table class="v-table"><thead><tr><th></th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr></thead><tbody>` +
      rows.map(([label, f]) => `<tr><th scope="row">${label}</th>${approaches.map((a) => `<td>${f(m[a])}</td>`).join("")}</tr>`).join("") + "</tbody></table></div>";
  }

  function renderRun(r) {
    const approaches = Object.keys(r.metrics);
    const main = r.metrics.both ? "both" : "rules", m = r.metrics[main];
    const tiles = [
      ["Correct answer shown", m.correct_answer_shown, m.answerable, "is-right"],
      ["Correctly gave no answer", m.correct_abstention, m.unanswerable, "is-right"],
      ["Wrong answer shown", m.wrong_answer_shown, m.answerable + m.unanswerable, m.wrong_answer_shown ? "is-wrong" : ""],
    ].map(([label, n, d, cls]) => `<div class="v-tile ${cls}"><div class="v-tile-num">${n}<span>/ ${d}</span></div><div class="v-tile-label">${label}</div></div>`).join("");
    const cases = r.cases.map((c) => {
      const o = c.outcome[main], [cls, label] = RESULT[o.result] || ["", o.result];
      const rows = c.proposals.map((p) => answerRow(p, decisionsFor(c, p.pid), { ready: true, modelState: c.decisions.model ? "ready" : "off", rulesOnly: main === "rules", shown: o.shown, verbs: ["Accepted", "Blocked"] })).join("");
      return `<details class="v-case"><summary><span class="v-dot ${cls}"></span><span class="v-case-q">${esc(readableCaseText(c.question))}</span><span class="v-case-result ${cls}">${label}</span></summary>
        <div class="v-case-body">${head("Verdict")}${rows}<p class="v-note">Answers appear in the order tested. The first accepted answer is shown.</p></div></details>`;
    }).join("");
    return `${main === "rules" ? '<p class="v-note">Rules-only run. The model was unavailable.</p>' : ""}<div class="v-tiles">${tiles}</div>
      <div class="v-cases">${cases}</div>
      <details class="v-more"><summary>Full results by check</summary>${metricsTable(r.metrics, approaches)}</details>
      <div class="v-run-foot"><span class="v-mono" data-run-id="${esc(r.run_id)}">run ${esc(r.run_id)}</span><span>repeat number ${r.seed}</span><span>${r.n_cases} questions in ${r.seconds} s</span>
        <button type="button" class="v-link" data-v-download="${esc(r.run_id)}">Download results</button></div>`;
  }

  function mountBatch(root, backend, opts = {}) {
    const records = new Map();
    let busy = false, result = null, error = null, progress = null;
    root.classList.add("v-batch");
    root.innerHTML = `
      <form class="v-batch-controls" autocomplete="off">
        <fieldset class="v-size"><legend>Questions</legend><div class="v-size-options"></div></fieldset>
        <label class="v-seed"><span>Repeat number <small>Optional</small></span>
          <span class="v-seed-field"><b aria-hidden="true">#</b><input name="seed" inputmode="numeric" placeholder="Random" pattern="\\d{1,9}" title="Use the same number to repeat a set. Leave it blank for a random set." aria-label="Repeat number (optional)"></span></label>
        <button type="submit" class="v-btn"></button>
        <span class="v-batch-status" aria-live="polite"></span>
      </form>
      <div class="v-batch-result"></div>`;
    const $ = (s) => root.querySelector(s);
    const out = opts.resultRoot || $(".v-batch-result");
    const sizesRoot = $(".v-size-options");
    backend.cases().then((cases) => {
      if (!cases?.length) return;
      const sizes = [4, 8, 16].filter((n) => n < cases.length);
      sizesRoot.innerHTML = [...sizes, cases.length].map((n, i) => `<label><input type="radio" name="n" value="${n}" ${i === 0 ? "checked" : ""}>
        <span>${n === cases.length ? "All " : ""}${n}</span></label>`).join("");
      render();
    }).catch(() => { error = "The question library could not load."; render(); });

    function render() {
      const s = backend.state, ms = modelState(s);
      const btn = $(".v-btn");
      btn.disabled = busy || !sizesRoot.childElementCount || !s.ready || ms === "pending";
      $(".v-size").disabled = busy;
      $(".v-seed input").disabled = busy;
      btn.textContent = busy ? "Running…" : ms === "off" && s.ready ? "Run rules only" : "Run batch";
      $(".v-batch-status").textContent = error || progress || (!s.ready ? s.error ? "Checkers unavailable" : "Starting the checkers…" : ms === "pending" ? "Waiting for the model…" : "");
    }

    $(".v-batch-controls").addEventListener("submit", async (e) => {
      e.preventDefault();
      if ($(".v-btn").disabled) return;
      const f = e.target, raw = f.seed.value.trim();
      if (raw && !/^\d{1,9}$/.test(raw)) { progress = "Enter up to 9 digits, or leave it blank for a random set."; render(); return; }
      busy = true; error = null; progress = "Starting…"; render();
      try {
        result = await backend.run({ n: Number(f.n.value), seed: raw ? Number(raw) : null },
          (done, total) => { progress = `Checked ${done} of ${total} questions…`; render(); });
        records.set(result.run_id, result);
        out.innerHTML = renderRun(result);
        if (opts.onResult) opts.onResult(true);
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
    const main = po.both || po.rules;
    const perQuestion = main.proposals / (main.answerable + main.unanswerable);
    const comparisons = Object.entries(b.seeded.comparisons || {});
    const points = (n) => `${n > 0 ? "+" : ""}${(100 * n).toFixed(1)}`;
    const kinds = [...new Set(approaches.flatMap((a) => Object.keys(ex[a].wrong_accepted_by_kind)))].sort();
    return `<div class="v-bench-grid">
        <div><h4>Wrong answers shown</h4>${bars(po, approaches, "wrong_answer_shown", (x) => x.answerable + x.unanswerable)}</div>
        <div><h4>Correct answers shown</h4>${bars(po, approaches, "correct_answer_shown", (x) => x.answerable)}</div>
      </div>
      <p class="v-findings">${po.both ? "With both checks" : "With rules alone"}, Verdict declined ${main.correct_abstention} of ${main.unanswerable} unanswerable questions and ${main.wrong_abstention} of ${main.answerable} answerable questions.</p>
      <details class="v-more"><summary>Full results by check</summary>${metricsTable(po, approaches)}</details>
      ${comparisons.length ? `<details class="v-more"><summary>Compare success rates</summary>
        <p class="v-note">A check succeeds when it shows the right answer or skips a question the documents cannot answer. The table shows the difference in percentage points and a range for that estimate.</p>
        <div class="v-tablewrap"><table class="v-table"><thead><tr><th>Comparison</th><th>Difference</th><th>95% interval</th></tr></thead><tbody>
        ${comparisons.map(([name, c]) => `<tr><th scope="row">${esc(name)}</th><td>${points(c.mean_diff)}</td><td>${points(c.ci_low)} to ${points(c.ci_high)}</td></tr>`).join("")}</tbody></table></div></details>` : ""}
      <details class="v-more"><summary>Which kinds of wrong answers passed?</summary>
        <div class="v-tablewrap"><table class="v-table"><thead><tr><th></th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr></thead><tbody>${kinds.map((k) => `<tr><th scope="row">${esc(KIND[k] || k)}</th>${approaches.map((a) => `<td>${ex[a].wrong_accepted_by_kind[k] || "-"}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>
      <p class="v-note">${b.n_cases} questions · ${b.seeds.length} runs · ${Number(perQuestion.toFixed(2))} sample answers per question on average. ${esc(b.platform.split(" (")[0])}. Raw runs in <code>eval/results/sandbox_runs${esc(suffix)}/</code>.</p>`;
  }

  window.SandboxUI = { esc, APPROACH, KIND, mountTrial, mountBatch, renderRun, renderBenchmark, bars, metricsTable };
})();
