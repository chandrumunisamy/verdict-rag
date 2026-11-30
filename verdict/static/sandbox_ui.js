// Rendering for the verification sandbox, shared by the server UI (verdict/static/index.html)
// and the static public demo (site/, built by `python -m verdict site`). Pure functions:
// record in, HTML out, so what you see is a rendering of exactly the record you can export.
(function () {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const APPROACH = { rules: "Rules (deterministic)", model: "NLI model", both: "Shipped verdict: rules AND model" };

  const verdictCell = (d) => d ? (d.error ? `<span class="rej">error</span><div class="why">${esc(d.error)}</div>`
    : `<span class="${d.accept ? "acc" : "rej"}">${d.accept ? "✓ accept" : "✗ reject"}</span><div class="why">${esc(d.reason || "")} · ${d.ms} ms</div>`) : "-";

  const retrieval = (ms) => ms == null ? "evidence: recorded offline" : `retrieval ${ms} ms`;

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
    return `<div class="tblwrap"><table class="tbl"><tr><th></th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr>` +
      rows.map(([label, f]) => `<tr><td>${label}</td>${approaches.map((a) => `<td class="num">${f(m[a])}</td>`).join("")}</tr>`).join("") + "</table></div>";
  }

  function evidenceList(evidence) {
    return evidence.map((e) => `<div class="hit"><span class="h">${esc(e.id)} · ${esc(e.header)}</span><div class="muted" style="white-space:pre-wrap">${esc(e.text)}</div></div>`).join("");
  }

  function renderRun(r, opts) {
    const approaches = Object.keys(r.metrics);
    const cases = r.cases.map((c) => {
      const ok = approaches.map((a) => `<span class="${c.outcome[a].success ? "acc" : "rej"}">${c.outcome[a].success ? "✓" : "✗"} ${esc(APPROACH[a].split(":")[0])}</span>`).join(" ");
      const props = c.proposals.map((p, i) => `<tr><td class="num">${p.pid}</td><td>${esc(p.text)}</td>
          <td>${p.should_accept ? '<span class="acc">should accept</span>' : `<span class="rej">should reject</span><div class="why">${esc(p.kind)}</div>`}</td>
          ${approaches.map((a) => `<td>${verdictCell(c.decisions[a][i])}</td>`).join("")}</tr>`).join("");
      const outcomes = approaches.map((a) => `${esc(APPROACH[a])}: <b>${esc(c.outcome[a].result)}</b>${c.outcome[a].shown ? " (" + c.outcome[a].shown + ")" : ""}`).join(" · ");
      return `<details class="case" data-case="${esc(c.case_id)}"><summary><b>${esc(c.case_id)}</b> <span>${esc(c.question)}</span> ${ok}</summary><div>
        <div class="small muted">${outcomes} · ${retrieval(c.retrieval_ms)}</div>
        <div class="tblwrap"><table class="tbl"><tr><th>#</th><th>Proposed answer</th><th>Expected</th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr>${props}</table></div>
        <details style="margin-top:8px"><summary class="small muted">Evidence given to every verifier (${c.evidence.length} passages)</summary>${evidenceList(c.evidence)}</details></div></details>`;
    }).join("");
    return `<div class="meta-grid"><span>Run ID <b>${esc(r.run_id)}</b></span><span>Seed <b>${r.seed}</b></span><span>Started <b>${esc(r.started_at)}</b> UTC</span><span>Took <b>${r.seconds} s</b></span><span>Questions <b>${r.n_cases}</b></span></div>
      <div class="toolbar">${opts.download(r, "Download this run (JSON)")}</div>
      ${metricsTable(r.metrics, approaches)}
      <div class="small muted" style="margin-top:10px">Per question (click to see every proposal, each verifier's decision and reason, and the evidence):</div>${cases}`;
  }

  function renderBenchmark(b) {
    const po = b.seeded.pooled, ex = b.exhaustive.metrics, approaches = Object.keys(po);
    const suffix = b.tag ? "_" + b.tag : "";
    const comps = Object.entries(b.seeded.comparisons || {}).map(([k, v]) => `<li>${esc(k)}: ${v.mean_diff >= 0 ? "+" : ""}${v.mean_diff} (95% CI ${v.ci_low} to ${v.ci_high})</li>`).join("");
    const kinds = [...new Set(approaches.flatMap((a) => Object.keys(ex[a].wrong_accepted_by_kind)))].sort();
    return `<div>${b.n_cases} questions (${b.n_answerable} answerable, ${b.n_unanswerable} unanswerable) × ${b.seeds.length} seeded runs, budget 3 proposals per question. Model <b>${esc(b.versions.model)}</b>. Measured on ${esc(b.platform)}.</div>
      <div style="margin-top:8px"><b>What each verifier would show the user</b> (pooled over the seeded runs):</div>${metricsTable(po, approaches)}
      <div style="margin-top:10px"><b>Paired bootstrap over questions</b> (per-question success rate; CI excluding 0 = unlikely to be luck on these cases):</div><ul>${comps}</ul>
      <div><b>Wrong claims accepted, by kind of change</b> (every proposal verified once):</div>
      <div class="tblwrap"><table class="tbl"><tr><th>Kind</th>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr>${kinds.map((k) => `<tr><td>${esc(k)}</td>${approaches.map((a) => `<td class="num">${ex[a].wrong_accepted_by_kind[k] || "-"}</td>`).join("")}</tr>`).join("")}</table></div>
      <div class="why" style="margin-top:8px">Run ids: exhaustive ${esc(b.exhaustive.run_id)}; seeded ${b.seeded.run_ids.map(esc).join(", ")}. Files: eval/results/sandbox_benchmark${suffix}.json and eval/results/sandbox_runs${suffix}/ in the repository.</div>`;
  }

  function renderVerify(v, opts) {
    const approaches = Object.keys(v.decisions);
    const expected = v.known_label ? (v.known_label.should_accept ? '<span class="acc">should accept</span> (the correct claim)' : `<span class="rej">should reject</span> (${esc(v.known_label.kind)})`) : "your own text: no expected label";
    const cell = (a) => a === "both"
      ? `<span class="${v.decisions.both.accept ? "acc" : "rej"}">${v.decisions.both.accept ? "✓ shown to the user" : "✗ withheld (abstain)"}</span><div class="why">${v.decisions.both.ms.toFixed(1)} ms</div>`
      : verdictCell(v.decisions[a]);
    return `<div class="meta-grid"><span>Request ID <b>${esc(v.run_id)}</b></span><span>${esc(v.started_at)} UTC</span><span>${retrieval(v.retrieval_ms)}</span></div>
      <div>Claim: <b>${esc(v.claim)}</b> · Expected: ${expected}</div>
      <div class="tblwrap"><table class="tbl"><tr>${approaches.map((a) => `<th>${esc(APPROACH[a])}</th>`).join("")}</tr><tr>${approaches.map((a) => `<td>${cell(a)}${v.decisions[a].sentence ? `<div class="why">matched: “${esc(v.decisions[a].sentence)}”</div>` : ""}</td>`).join("")}</tr></table></div>
      <div class="toolbar">${opts.download(v, "Download this verification (JSON)")}</div>
      <details style="margin-top:8px"><summary class="small muted">Evidence (${v.evidence.length} passages, same for both verifiers)</summary>${evidenceList(v.evidence)}</details>`;
  }

  function presets(c) {
    return c.answerable
      ? [{ label: "correct claim", text: c.claim }, ...c.mutations.map((m) => ({ label: `wrong ${m.kind}`, text: m.text }))]
      : c.fabricated.map((t, i) => ({ label: `fabricated ${i + 1}`, text: t }));
  }

  window.SandboxUI = { esc, APPROACH, verdictCell, metricsTable, renderRun, renderBenchmark, renderVerify, presets };
})();
