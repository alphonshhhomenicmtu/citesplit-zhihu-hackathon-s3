const casesEl = document.querySelector("#cases");
const stage = document.querySelector("#stage");
const traceEl = document.querySelector("#trace");
const reportEl = document.querySelector("#report");
const conflictsEl = document.querySelector("#conflicts");
const evidenceEl = document.querySelector("#evidence");
const metricsEl = document.querySelector("#metrics");
const drawer = document.querySelector("#drawer");
const drawerKicker = document.querySelector("#drawer-kicker");
const drawerTitle = document.querySelector("#drawer-title");
const drawerText = document.querySelector("#drawer-text");

let evidenceById = {};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function openDrawer(id) {
  const row = evidenceById[id];
  if (!row) return;
  drawer.hidden = false;
  drawerKicker.textContent = `${row.id} · ${row.source} · ${row.stance === "support" ? "支持" : "反对"}`;
  drawerTitle.textContent = row.title;
  drawerText.textContent = row.text;
  document.querySelectorAll(".card, .side").forEach((node) => node.classList.remove("live"));
  document.getElementById(`ev-${id}`)?.classList.add("live");
  document.querySelectorAll(`.side[data-id="${id}"]`).forEach((node) => node.classList.add("live"));
}

function citeButton(id) {
  const button = el("button", "cite", `[${id}]`);
  button.type = "button";
  button.addEventListener("click", () => openDrawer(id));
  return button;
}

function evidenceCard(row) {
  const node = el("article", `card ${row.stance}`);
  node.id = `ev-${row.id}`;
  node.append(el("strong", "", `[${row.id}] ${row.title}`));
  const quote = document.createElement("p");
  quote.append(el("mark", "", row.text));
  node.append(quote);
  node.append(el("p", "", `${row.source} · ${row.stance === "support" ? "支持" : "反对"}`));
  node.addEventListener("click", () => openDrawer(row.id));
  return node;
}

function conflictCard(row) {
  const node = el("article", "conflict");
  node.append(el("h3", "", row.text));
  const pair = el("div", "pair");
  for (const [key, label, stance] of [["for", "支持", "support"], ["against", "反对", "oppose"]]) {
    const column = el("div", "");
    for (const id of row[key]) {
      const source = evidenceById[id];
      const button = el("button", `side ${stance}`);
      button.type = "button";
      button.dataset.id = id;
      button.append(el("small", "", `${label} [${id}]`));
      button.append(el("strong", "", source ? source.title : id));
      const quote = document.createElement("p");
      quote.append(el("mark", "", source ? source.text : ""));
      button.append(quote);
      button.addEventListener("click", () => openDrawer(id));
      column.append(button);
    }
    pair.append(column);
  }
  node.append(pair);
  return node;
}

function showReport(report) {
  reportEl.replaceChildren();
  for (const line of report.split("\n")) {
    if (!line.trim()) continue;
    const paragraph = document.createElement("p");
    const parts = line.split(/(\[[^\]\s]+\])/g);
    for (const part of parts) {
      const match = part.match(/^\[([^\]\s]+)\]$/);
      if (match && evidenceById[match[1]]) paragraph.append(citeButton(match[1]));
      else paragraph.append(document.createTextNode(part));
    }
    reportEl.append(paragraph);
  }
}

function show(result) {
  stage.hidden = false;
  drawer.hidden = true;
  drawerKicker.textContent = "";
  drawerTitle.textContent = "";
  drawerText.textContent = "";
  document.querySelectorAll(".card, .side").forEach((node) => node.classList.remove("live"));
  evidenceById = Object.fromEntries(result.evidence.map((row) => [row.id, row]));
  traceEl.replaceChildren();
  for (const step of result.trace) traceEl.append(el("li", "", `${step.stage} · ${step.detail}`));
  showReport(result.report);
  conflictsEl.replaceChildren();
  for (const row of result.conflicts) conflictsEl.append(conflictCard(row));
  evidenceEl.replaceChildren();
  for (const row of result.evidence) evidenceEl.append(evidenceCard(row));
  const m = result.metrics;
  const items = [
    ["引用覆盖", m.citationCoverage.toFixed(2)],
    ["无证据占比", m.unsupportedRate.toFixed(2)],
    ["冲突召回", m.conflictRecall.toFixed(2)],
    ["对照基线冲突召回", m.baselineConflictRecall.toFixed(2)],
    ["耗时 ms", String(m.latencyMs)],
  ];
  metricsEl.replaceChildren();
  for (const [name, value] of items) {
    const wrap = el("div");
    wrap.append(el("dt", "", name), el("dd", "", value));
    metricsEl.append(wrap);
  }
}

document.querySelector("#drawer-close").addEventListener("click", () => {
  drawer.hidden = true;
});

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errBody = await res.json();
      if (errBody && errBody.detail) detail = `${detail}: ${errBody.detail}`;
    } catch (_) {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return res.json();
}

async function boot() {
  const cases = await fetchJson("/api/cases");
  for (const item of cases) {
    const button = el("button", "case");
    button.append(el("strong", "", item.title), el("span", "", item.blurb));
    button.addEventListener("click", async () => {
      document.querySelectorAll("button.case").forEach((node) => node.classList.remove("active"));
      button.classList.add("active");
      try {
        const result = await fetchJson("/api/run", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ caseId: item.id }),
        });
        show(result);
      } catch (err) {
        reportEl.textContent = `运行失败：${err.message}`;
      }
    });
    casesEl.append(button);
  }
}

boot();
