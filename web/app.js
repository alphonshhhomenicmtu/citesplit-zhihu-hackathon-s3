const casesEl = document.querySelector("#cases");
const stage = document.querySelector("#stage");
const statusEl = document.querySelector("#status");
const retryEl = document.querySelector("#retry");
const traceEl = document.querySelector("#trace");
const reportEl = document.querySelector("#report");
const conflictsEl = document.querySelector("#conflicts");
const evidenceEl = document.querySelector("#evidence");
const metricsEl = document.querySelector("#metrics");
const drawer = document.querySelector("#drawer");
const drawerKicker = document.querySelector("#drawer-kicker");
const drawerTitle = document.querySelector("#drawer-title");
const drawerText = document.querySelector("#drawer-text");
const drawerBasis = document.querySelector("#drawer-basis");

const sources = new Map([
  ["offline-corpus", "离线样例：未请求知乎"],
  ["offline-corpus-fallback", "知乎检索不可用，已切换为离线样例"],
  ["mixed", "部分子问题已退回离线样例，来源按条标记"],
  ["zhihu-cli", "知乎检索结果：未标注立场的摘录不进入结论"],
]);
const labels = new Map([["support", "支持"], ["oppose", "反对"], ["unclassified", "未判定立场"]]);
let evidenceById = new Map();
let activeRun = null;
let retry = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function resetOutput() {
  stage.hidden = true;
  drawer.hidden = true;
  drawerBasis.hidden = true;
  for (const node of [drawerKicker, drawerTitle, drawerText, drawerBasis, traceEl, reportEl, conflictsEl, evidenceEl, metricsEl]) {
    node.replaceChildren();
  }
  evidenceById = new Map();
}

function notice(text, action = null) {
  retry = action;
  statusEl.textContent = text;
  retryEl.hidden = !action;
}

function openDrawer(id) {
  const row = evidenceById.get(id);
  if (!row) return;
  drawer.hidden = false;
  const origin = row.origin === "zhihu-cli" ? "知乎检索" : "离线样例";
  const inferred = row.stanceBasis === "lexical-cue" && typeof row.stanceSpan === "string" && row.stanceSpan;
  drawerKicker.textContent = [row.id, row.source, origin, labels.get(row.stance) + (inferred ? "（规则判定）" : "")].join(" · ");
  drawerTitle.textContent = row.title;
  drawerText.textContent = row.text;
  drawerBasis.textContent = inferred ? "判定依据句：" + row.stanceSpan : "";
  drawerBasis.hidden = !inferred;
  for (const node of document.querySelectorAll(".card, .side")) {
    node.classList.toggle("live", node.dataset.id === id);
  }
}

function citeButton(id) {
  const button = el("button", "cite", "[" + id + "]");
  button.type = "button";
  button.addEventListener("click", () => openDrawer(id));
  return button;
}

function evidenceCard(row) {
  const node = el("article", "card " + row.stance);
  node.dataset.id = row.id;
  node.append(citeButton(row.id), el("strong", "", row.title));
  const quote = el("p", "");
  quote.append(el("mark", "", row.text));
  const basis = row.stanceBasis === "lexical-cue" ? "（规则判定）" : "";
  node.append(quote, el("p", "", [row.source, labels.get(row.stance) + basis,
    row.origin === "zhihu-cli" ? "知乎检索" : "离线样例"].join(" · ")));
  return node;
}

function conflictCard(row) {
  const node = el("article", "conflict");
  node.append(el("h3", "", row.text));
  const pair = el("div", "pair");
  for (const [key, stance] of [["for", "support"], ["against", "oppose"]]) {
    const column = el("div", "");
    for (const id of row[key]) {
      const source = evidenceById.get(id);
      const button = el("button", "side " + stance);
      button.type = "button";
      button.dataset.id = id;
      button.append(el("small", "", labels.get(stance) + " [" + id + "]"), el("strong", "", source.title));
      const quote = el("p", "");
      quote.append(el("mark", "", source.text));
      button.append(quote);
      button.addEventListener("click", () => openDrawer(id));
      column.append(button);
    }
    pair.append(column);
  }
  node.append(pair);
  return node;
}

function showReport(result) {
  const judgments = new Map([
    ["supported", "现有摘录支持"], ["opposed", "现有摘录反对，未发现支持摘录"],
    ["contested", "存在冲突证据"], ["unsupported", "证据不足，不下结论"],
  ]);
  reportEl.append(el("h3", "", result.title));
  for (const claim of result.claims) {
    const origin = claim.origin === "offline-corpus" ? "（离线样例）" : (claim.inferred ? "（规则判定）" : "");
    const paragraph = el("p", "", claim.text + "：" + origin + judgments.get(claim.status) + "。");
    for (const id of claim.citations) paragraph.append(citeButton(id));
    reportEl.append(paragraph);
  }
}

class UiError extends Error {
  constructor(code) {
    super(code);
    this.code = code;
  }
}

const textFields = (value, ...keys) => value && keys.every((key) => typeof value[key] === "string");
const safeId = (value) => typeof value === "string" && /^[a-zA-Z0-9_-]{1,96}$/.test(value);

function validateRun(result, caseId) {
  const fail = () => { throw new UiError("invalid"); };
  if (!textFields(result, "source", "report", "title") || !sources.has(result.source) || result.caseId !== caseId ||
      !["trace", "evidence", "conflicts", "claims"].every((key) => Array.isArray(result[key])) ||
      !result.metrics || !result.trace.every((step) => textFields(step, "stage", "detail"))) fail();
  const index = new Map();
  for (const row of result.evidence) {
    if (!textFields(row, "title", "text", "source", "origin", "stance") ||
        !["offline-corpus", "zhihu-cli"].includes(row.origin) || !labels.has(row.stance) ||
        !safeId(row.id) || !safeId(row.subquestionId) || index.has(row.id)) fail();
    index.set(row.id, row);
  }
  const has = (id, sid, stance) => {
    const record = index.get(id);
    return record && record.subquestionId === sid && record.stance === stance;
  };
  const claims = new Map();
  for (const row of result.claims) {
    if (!textFields(row, "text", "status", "origin") || !safeId(row.subquestionId) ||
        !["supported", "opposed", "contested", "unsupported"].includes(row.status) ||
        !["offline-corpus", "zhihu-cli"].includes(row.origin) ||
        claims.has(row.subquestionId) || !Array.isArray(row.citations) ||
        new Set(row.citations).size !== row.citations.length) fail();
    let support = 0;
    let oppose = 0;
    for (const id of row.citations) {
      const hit = index.get(id);
      if (!hit || hit.subquestionId !== row.subquestionId || hit.origin !== row.origin) fail();
      if (hit.stance === "support") support++;
      else if (hit.stance === "oppose") oppose++;
      else fail();
    }
    const actual = support && oppose ? "contested" : support ? "supported" : oppose ? "opposed" : "unsupported";
    if (actual !== row.status) fail();
    claims.set(row.subquestionId, row);
  }
  const origins = new Set([...claims.values()].map((claim) => claim.origin));
  if (!origins.size || [...index.values()].some((row) => claims.get(row.subquestionId)?.origin !== row.origin)) fail();
  if (result.source === "mixed" ? origins.size !== 2 :
      origins.size !== 1 || !origins.has(result.source === "zhihu-cli" ? "zhihu-cli" : "offline-corpus")) fail();
  const shown = new Set();
  for (const row of result.conflicts) {
    if (!textFields(row, "text", "subquestionId")) fail();
    const claim = claims.get(row.subquestionId);
    if (!claim || claim.status !== "contested" || claim.text !== row.text ||
        shown.has(row.subquestionId) || !["for", "against"].every((key) => Array.isArray(row[key]) && row[key].length)) fail();
    const combined = [...row.for, ...row.against];
    if (new Set(combined).size !== combined.length ||
        combined.length !== claim.citations.length || !combined.every((id) => claim.citations.includes(id)) ||
        !row.for.every((id) => has(id, row.subquestionId, "support")) ||
        !row.against.every((id) => has(id, row.subquestionId, "oppose"))) fail();
    shown.add(row.subquestionId);
  }
  if ([...claims.values()].filter((row) => row.status === "contested").length !== shown.size) fail();
  const m = result.metrics;
  for (const key of ["citationCoverage", "unsupportedRate", "observedConflictRate", "conflictRecall", "baselineConflictRecall"]) {
    if (m[key] !== null && (!Number.isFinite(m[key]) || m[key] < 0 || m[key] > 1)) fail();
  }
  if (!Number.isFinite(m.latencyMs) || m.latencyMs < 0) fail();
  return index;
}

function show(result, caseId) {
  const checked = validateRun(result, caseId);
  resetOutput();
  evidenceById = checked;
  for (const step of result.trace) traceEl.append(el("li", "", step.stage + " · " + step.detail));
  showReport(result);
  for (const row of result.conflicts) conflictsEl.append(conflictCard(row));
  if (!result.conflicts.length) conflictsEl.append(el("p", "", "没有足够的双边证据来展示冲突。"));
  for (const row of result.evidence) evidenceEl.append(evidenceCard(row));
  const m = result.metrics;
  const fmt = (number) => number === null ? "—" : number.toFixed(2);
  for (const [name, value] of [
    ["引用覆盖", fmt(m.citationCoverage)], ["无证据占比", fmt(m.unsupportedRate)],
    ["双边冲突占比", fmt(m.observedConflictRate)], ["离线冲突召回", fmt(m.conflictRecall)],
    ["离线基线召回", fmt(m.baselineConflictRecall)], ["耗时 ms", String(m.latencyMs)],
  ]) {
    const wrap = el("div");
    wrap.append(el("dt", "", name), el("dd", "", value));
    metricsEl.append(wrap);
  }
  stage.hidden = false;
  notice(sources.get(result.source));
}

async function readJson(response, controller) {
  const maximum = 1024 * 1024;
  const advertised = Number(response.headers?.get("content-length"));
  if (Number.isFinite(advertised) && advertised > maximum) {
    controller.abort();
    throw new UiError("invalid");
  }
  if (!response.body?.getReader) return response.json();
  const reader = response.body.getReader();
  try {
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let bytes = 0;
    let text = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) return JSON.parse(text + decoder.decode());
      bytes += value.byteLength;
      if (bytes > maximum) {
        controller.abort();
        throw new UiError("invalid");
      }
      text += decoder.decode(value, { stream: true });
    }
  } finally {
    reader.releaseLock();
  }
}

async function fetchJson(url, { signal, ...options } = {}, timeoutMs = 10000) {
  if (signal?.aborted) throw new UiError("cancelled");
  const controller = new AbortController();
  let timer;
  let onAbort;
  const stop = new Promise((_, reject) => {
    const abort = (code) => {
      reject(new UiError(code));
      controller.abort();
    };
    onAbort = () => abort("cancelled");
    signal?.addEventListener("abort", onAbort, { once: true });
    timer = setTimeout(() => abort("timeout"), timeoutMs);
  });
  const request = async () => {
    let response;
    try {
      response = await fetch(url, { ...options, signal: controller.signal, cache: "no-store" });
    } catch (_) {
      throw new UiError("network");
    }
    if (!response.ok) throw new UiError(response.status === 429 ? "rate-limit" : "http");
    try {
      return await readJson(response, controller);
    } catch (_) {
      throw new UiError("invalid");
    }
  };
  try {
    return await Promise.race([stop, request()]);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}

function errorText(err) {
  const messages = new Map([
    ["timeout", "请求超时，请重试。"], ["network", "无法连接服务，请检查网络后重试。"],
    ["rate-limit", "请求过多，请稍后重试。"], ["invalid", "服务返回的内容无法核对，请重试。"],
  ]);
  return messages.get(err?.code) || "服务暂不可用，请重试。";
}

async function runCase(item, button) {
  activeRun?.abort();
  const controller = new AbortController();
  activeRun = controller;
  for (const node of document.querySelectorAll("button.case")) {
    node.classList.toggle("active", node === button);
    node.setAttribute("aria-pressed", String(node === button));
  }
  resetOutput();
  notice("正在检索并核对出处…");
  casesEl.setAttribute("aria-busy", "true");
  try {
    const result = await fetchJson("/api/run", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ caseId: item.id }), signal: controller.signal,
    });
    if (activeRun === controller) show(result, item.id);
  } catch (err) {
    if (activeRun !== controller) return;
    resetOutput();
    notice(errorText(err), () => runCase(item, button));
  } finally {
    if (activeRun === controller) {
      activeRun = null;
      casesEl.setAttribute("aria-busy", "false");
    }
  }
}

async function boot() {
  notice("正在加载题目…");
  try {
    const cases = await fetchJson("/api/cases");
    if (!Array.isArray(cases) || !cases.length ||
        !cases.every((item) => textFields(item, "title", "blurb") && safeId(item.id)) ||
        new Set(cases.map((item) => item.id)).size !== cases.length) throw new UiError("invalid");
    casesEl.replaceChildren();
    for (const item of cases) {
      const button = el("button", "case");
      button.type = "button";
      button.setAttribute("aria-pressed", "false");
      button.append(el("strong", "", item.title), el("span", "", item.blurb));
      button.addEventListener("click", () => runCase(item, button));
      casesEl.append(button);
    }
    notice("请选择一个题目。");
  } catch (err) {
    notice(errorText(err), boot);
  }
}

document.querySelector("#drawer-close").addEventListener("click", () => { drawer.hidden = true; });
document.addEventListener?.("keydown", (event) => {
  if (event.key === "Escape" && !drawer.hidden) drawer.hidden = true;
});
retryEl.addEventListener("click", () => retry?.());
boot();
