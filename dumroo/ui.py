"""A small web UI over the cohort API.

Served by the same process as the JSON API, standard library only, one page,
no build step. It calls the API the same way any other client would, so what
the page shows is the API's own answer and its own refusals -- nothing is
computed twice and nothing is stubbed for a screenshot.

Routes added by this module:

    GET /          the page
    GET /ingest    per-file row accounting from the build report
"""

from __future__ import annotations

import json
from pathlib import Path


def ingest_payload(report_path: str) -> dict:
    """Per-file accounting from the build report, or an empty shell.

    The report is written by the pipeline next to the store. If it is missing
    the page still works; it just cannot show what was read.
    """

    path = Path(report_path)
    if not path.exists():
        return {"available": False, "files": {}, "rejected": [], "totals": {}}
    report = json.loads(path.read_text())
    files = report.get("files", {})
    totals = {
        "rows_read": sum(entry.get("rows_read", 0) for entry in files.values()),
        "accepted": sum(entry.get("accepted", 0) for entry in files.values()),
        "rejected": sum(entry.get("rejected", 0) for entry in files.values()),
        "duplicates_removed": sum(entry.get("duplicates_removed", 0) for entry in files.values()),
    }
    return {
        "available": True,
        "files": files,
        "rejected": report.get("rejections", []),
        "totals": totals,
        "created_at": report.get("created_at"),
    }


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mini Clinical Data Platform</title>
<style>
  :root{
    --bg:#0b1016; --panel:#121a23; --panel2:#16202b; --line:#22303d;
    --ink:#e8eef5; --muted:#8fa3b8; --accent:#2fd4b0; --accent2:#7aa2ff;
    --warn:#ffb454; --bad:#ff6b6b;
  }
  *{box-sizing:border-box}
  html,body{margin:0;height:100%}
  body{
    background:radial-gradient(1200px 600px at 15% -10%, #16222e 0%, var(--bg) 60%);
    color:var(--ink);
    font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,Arial,sans-serif;
    -webkit-font-smoothing:antialiased;
  }
  .wrap{max-width:1180px;margin:0 auto;padding:22px 26px 60px}
  header{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:18px}
  .brand{display:flex;align-items:center;gap:12px}
  .mark{width:34px;height:34px;border-radius:9px;background:linear-gradient(140deg,var(--accent),var(--accent2));
        display:grid;place-items:center;color:#06121a;font-weight:800;font-size:15px}
  h1{font-size:17px;margin:0;letter-spacing:.2px}
  .sub{color:var(--muted);font-size:12.5px;margin-top:1px}
  .chips{display:flex;gap:8px;flex-wrap:wrap}
  .chip{border:1px solid var(--line);background:var(--panel);color:var(--muted);
        padding:5px 10px;border-radius:999px;font-size:12px;white-space:nowrap}
  .chip b{color:var(--ink);font-weight:600}
  .grid{display:grid;grid-template-columns:400px 1fr;gap:18px;align-items:start}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:14px}
  .card h2{font-size:12px;letter-spacing:.9px;text-transform:uppercase;color:var(--muted);
           margin:0;padding:14px 16px 0}
  .body{padding:14px 16px 16px}
  label.field{display:block;margin-bottom:12px}
  label.field span{display:block;font-size:12px;color:var(--muted);margin-bottom:5px}
  select,input{width:100%;background:var(--panel2);color:var(--ink);border:1px solid var(--line);
    border-radius:9px;padding:9px 10px;font:inherit;font-size:14px;outline:none}
  select:focus,input:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(47,212,176,.12)}
  .row{display:flex;gap:10px}
  .row>*{flex:1}
  .row .narrow{flex:0 0 92px}
  .check{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:13px;margin:2px 0 14px}
  .check input{width:15px;height:15px;accent-color:var(--accent)}
  .actions{display:flex;gap:10px}
  button{font:inherit;font-size:14px;border-radius:10px;padding:10px 16px;border:1px solid transparent;cursor:pointer}
  .primary{background:linear-gradient(140deg,var(--accent),#28b79a);color:#04140f;font-weight:650}
  .ghost{background:transparent;color:var(--ink);border-color:var(--line)}
  button:hover{filter:brightness(1.06)}
  .spec{margin-top:14px;font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
        color:var(--muted);background:#0d151d;border:1px solid var(--line);border-radius:9px;padding:10px 12px;
        white-space:pre-wrap;word-break:break-word}
  .result-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px}
  .big{font-size:64px;line-height:1;font-weight:750;letter-spacing:-2px;color:var(--ink)}
  .big small{font-size:16px;font-weight:500;color:var(--muted);letter-spacing:0;margin-left:8px}
  .tag{font-size:11.5px;letter-spacing:.8px;text-transform:uppercase;color:var(--muted)}
  .steps{margin-top:18px;display:grid;gap:9px}
  .step{display:grid;grid-template-columns:1fr auto;gap:4px 14px;align-items:center}
  .step .lab{font-size:13.5px;color:#cfdae6}
  .step .n{font-variant-numeric:tabular-nums;font-size:13.5px;color:var(--ink);font-weight:600}
  .bar{grid-column:1/3;height:7px;border-radius:99px;background:#0e1720;overflow:hidden}
  .bar i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--accent2),var(--accent));
         transition:width .5s cubic-bezier(.2,.7,.2,1)}
  .removed{color:var(--warn);font-size:12px;font-weight:500;margin-left:6px}
  .refusal{border:1px solid rgba(255,107,107,.45);background:rgba(255,107,107,.08);border-radius:12px;padding:16px 18px}
  .refusal h3{margin:0 0 6px;font-size:15px;color:#ffd0d0}
  .refusal p{margin:0;color:#f0b9b9;font-size:13.5px}
  .refusal .code{margin-top:10px;font:12px ui-monospace,Menlo,monospace;color:#ffc9c9;opacity:.85}
  table{width:100%;border-collapse:collapse;font-size:13.5px}
  th,td{text-align:right;padding:9px 10px;border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
  th:first-child,td:first-child{text-align:left}
  th{font-size:11.5px;letter-spacing:.7px;text-transform:uppercase;color:var(--muted);font-weight:600}
  tfoot td{border-bottom:none;padding-top:12px;font-weight:650}
  .recon{margin-top:12px;font:13px ui-monospace,Menlo,monospace;color:var(--muted);
         background:#0d151d;border:1px solid var(--line);border-radius:9px;padding:11px 13px}
  .recon b{color:var(--accent);font-weight:650}
  .reasons{display:flex;gap:10px;flex-wrap:wrap;margin-top:14px}
  .reason{border:1px solid var(--line);background:var(--panel2);border-radius:9px;padding:8px 11px;font-size:12.5px;color:var(--muted)}
  .reason b{color:var(--ink);font-variant-numeric:tabular-nums}
  .ledger{margin-top:18px}
  .hidden{display:none}
  .foot{color:#5d7286;font-size:12px;margin-top:16px}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="mark">CD</div>
      <div>
        <h1>Mini Clinical Data Platform</h1>
        <div class="sub">De-identified store, cohort API, disclosure floor enforced at the database edge</div>
      </div>
    </div>
    <div class="chips" id="chips">
      <div class="chip">schema <b>1.0</b></div>
      <div class="chip">min cell <b>10</b></div>
      <div class="chip">date shift <b>off</b></div>
    </div>
  </header>

  <div class="grid">
    <section class="card">
      <h2>Cohort query</h2>
      <div class="body">
        <label class="field"><span>Condition (SNOMED)</span>
          <select id="dx"><option value="44054006">44054006 &middot; Type 2 diabetes</option></select>
        </label>
        <label class="field"><span>Drug</span>
          <select id="drug"><option value="metformin">metformin</option></select>
        </label>
        <div class="row">
          <label class="field"><span>Age at first drug start, from</span>
            <input id="age" type="number" min="0" max="120" value="18">
          </label>
          <label class="field"><span>Lab (LOINC)</span>
            <select id="lab"><option value="4548-4">4548-4 &middot; HbA1c</option></select>
          </label>
        </div>
        <div class="row">
          <label class="field narrow"><span>Operator</span>
            <select id="op"><option>&gt;</option><option>&gt;=</option><option>&lt;</option></select>
          </label>
          <label class="field"><span>Threshold</span>
            <input id="value" type="number" step="0.1" value="5.7">
          </label>
        </div>
        <label class="check"><input id="after" type="checkbox" checked> lab result on a later day than drug start</label>
        <div class="actions">
          <button class="primary" id="run">Run query</button>
          <button class="ghost" id="explain">Explain</button>
        </div>
        <div class="spec" id="spec"></div>
      </div>
    </section>

    <section class="card">
      <h2>Result</h2>
      <div class="body" id="result">
        <div class="result-head">
          <div><div class="tag">matching patients</div><div class="big" id="count">&mdash;</div></div>
          <div class="tag" id="endpoint"></div>
        </div>
        <div class="steps" id="steps"></div>
      </div>
    </section>
  </div>

  <section class="card ledger">
    <h2>Ingest ledger &mdash; every row accounted for</h2>
    <div class="body">
      <table id="ledger-table">
        <thead><tr><th>file</th><th>rows read</th><th>stored</th><th>refused</th><th>duplicates</th></tr></thead>
        <tbody></tbody>
        <tfoot></tfoot>
      </table>
      <div class="recon" id="recon"></div>
      <div class="reasons" id="reasons"></div>
      <div class="foot" id="foot"></div>
    </div>
  </section>
</div>

<script>
const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat("en-US");

function spec() {
  return {
    diagnosis: [$("dx").value],
    drug: $("drug").value,
    age_min: Number($("age").value),
    age_at: "drug_start",
    lab: {
      code: $("lab").value,
      op: $("op").value,
      value: Number($("value").value),
      after_drug_start: $("after").checked,
    },
  };
}

function showSpec() { $("spec").textContent = "POST /cohort/explain\\n" + JSON.stringify(spec()); }

async function post(path) {
  const res = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
                                 body: JSON.stringify(spec())});
  const body = await res.json();
  return {status: res.status, body};
}

function renderSteps(steps) {
  const host = $("steps");
  host.innerHTML = "";
  const top = Math.max(1, ...steps.map((s) => s.count || 0));
  for (const s of steps) {
    const row = document.createElement("div");
    row.className = "step";
    const removed = s.removed ? `<span class="removed">&minus;${nf.format(s.removed)}</span>` : "";
    row.innerHTML = `<div class="lab">${s.label}${removed}</div>
                     <div class="n">${s.suppressed ? "withheld" : nf.format(s.count)}</div>
                     <div class="bar"><i style="width:${Math.max(2, (s.count / top) * 100)}%"></i></div>`;
    host.appendChild(row);
  }
}

async function run(explain) {
  showSpec();
  const {status, body} = await post(explain ? "/cohort/explain" : "/cohort/count");
  const head = $("result");
  const label = explain ? "POST /cohort/explain" : "POST /cohort/count";
  const endpointEl = $("endpoint");
  if (endpointEl) endpointEl.textContent = label;
  if (status === 403) {
    head.innerHTML = `<div class="refusal">
        <h3>Refused &mdash; the count is below the disclosure floor</h3>
        <p>${body.message}</p>
        <div class="code">HTTP 403 &middot; ${body.error} &middot; min_cell ${body.min_cell}</div>
      </div>`;
    return;
  }
  if (status !== 200) {
    head.innerHTML = `<div class="refusal"><h3>Query rejected</h3><p>${body.message || ""}</p></div>`;
    return;
  }
  const value = explain ? body.final : body.count;
  head.innerHTML = `<div class="result-head">
      <div><div class="tag">matching patients</div><div class="big" id="count">${nf.format(value)}</div></div>
      <div class="tag" id="endpoint">${label}</div>
    </div><div class="steps" id="steps"></div>`;
  if (explain) renderSteps(body.steps || body.explanation || []);
}

async function ledger() {
  const meta = await (await fetch("/meta")).json();
  const ing = await (await fetch("/ingest")).json();
  $("chips").innerHTML = [
    `schema <b>${meta.schema_version}</b>`,
    `min cell <b>${meta.min_cell}</b>`,
    `date shift <b>${meta.date_shift_days ? meta.date_shift_days + " days" : "off"}</b>`,
    `<b>${nf.format(Object.values(meta.counts).reduce((a, b) => a + b, 0))}</b> rows stored`,
  ].map((h) => `<div class="chip">${h}</div>`).join("");
  if (!ing.available) { $("recon").textContent = "build report not found next to the store"; return; }
  const tbody = document.querySelector("#ledger-table tbody");
  const order = ["patients.csv", "conditions.csv", "medications.csv", "observations.csv"];
  tbody.innerHTML = order.filter((f) => ing.files[f]).map((f) => {
    const e = ing.files[f];
    return `<tr><td>${f}</td><td>${nf.format(e.rows_read)}</td><td>${nf.format(e.accepted)}</td>
            <td>${nf.format(e.rejected)}</td><td>${nf.format(e.duplicates_removed)}</td></tr>`;
  }).join("");
  const t = ing.totals;
  document.querySelector("#ledger-table tfoot").innerHTML =
    `<tr><td>all four files</td><td>${nf.format(t.rows_read)}</td><td>${nf.format(t.accepted)}</td>
     <td>${nf.format(t.rejected)}</td><td>${nf.format(t.duplicates_removed)}</td></tr>`;
  $("recon").innerHTML = `<b>${nf.format(t.rows_read)}</b> rows read = <b>${nf.format(t.accepted)}</b> stored`
    + ` + <b>${nf.format(t.rejected)}</b> refused &nbsp;&middot;&nbsp; ${nf.format(t.duplicates_removed)} duplicates removed inside the stored set`;
  $("reasons").innerHTML = ing.rejected.slice(0, 6)
    .map((r) => `<div class="reason">${r.source.replace(".csv", "")} &middot; ${r.reason.replace(/_/g, " ")} <b>${nf.format(r.n)}</b></div>`)
    .join("");
  $("foot").textContent = "Every refused row is kept in rejected_rows with its file, line number and reason.";
}

$("run").addEventListener("click", () => run(false));
$("explain").addEventListener("click", () => run(true));
["dx", "drug", "age", "lab", "op", "value", "after"].forEach((id) => $(id).addEventListener("change", showSpec));
showSpec();
ledger();
</script>
</body>
</html>
"""
