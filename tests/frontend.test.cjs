const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const code = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const caseRows = [{ id: "rag", title: "中文题目", blurb: "介绍" }, { id: "rail", title: "另一题", blurb: "例子" }];

class Node {
  constructor(tag) {
    this.tag = tag;
    this.dataset = {};
    this.className = "";
    this.hidden = false;
    this.textContent = "";
    this.children = [];
    this.listeners = new Map();
    this.attrs = new Map();
    this.classList = {
      toggle: (name, enabled) => {
        const tokens = new Set(this.className.split(" ").filter(Boolean));
        if (enabled) tokens.add(name);
        else tokens.delete(name);
        this.className = [...tokens].join(" ");
      },
    };
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren() { this.children.length = 0; this.textContent = ""; }
  addEventListener(name, callback) { this.listeners.set(name, callback); }
  setAttribute(name, value) { this.attrs.set(name, value); }
  descendants() { return this.children.flatMap((child) => [child, ...child.descendants()]); }
  click() { return this.listeners.get("click")?.({ target: this }); }
  set innerHTML(_) { throw new Error("Unsafe HTML rendering path used"); }
}

function response(data, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

async function harness(defaultFetch = () => response(caseRows)) {
  const roots = new Map();
  const document = {
    querySelector(id) {
      if (!roots.has(id)) roots.set(id, new Node(id));
      return roots.get(id);
    },
    querySelectorAll(selector) {
      const nodes = [...roots.values()].flatMap((root) => root.descendants());
      if (selector === "button.case") return nodes.filter((node) => node.tag === "button" && node.className.split(" ").includes("case"));
      if (selector === ".card, .side") return nodes.filter((node) => node.className.split(" ").some((c) => ["card", "side"].includes(c)));
      throw new Error("Unexpected dynamic selector: " + selector);
    },
    createElement: (tag) => new Node(tag),
  };
  const context = vm.createContext({ document, fetch: defaultFetch, setTimeout, clearTimeout, AbortController, TextDecoder });
  vm.runInContext(code, context);
  await settle();
  return { context, get: (id) => document.querySelector(id), fn: (name) => vm.runInContext(name, context) };
}

function data(caseId = "rag") {
  const title = "真实对照结果：" + caseId;
  const subquestionId = "sq-1";
  const a = { id: "ref_1", subquestionId, stance: "support", title: "支持", source: "来源",
    origin: "offline-corpus", text: "中文 <img> 👋" };
  const b = { ...a, id: "ref_2", stance: "oppose", title: "反对", text: "另一条证据" };
  const claim = { subquestionId, text: "问题里的 [ref_2] 是纯文本 <b>示例</b>", status: "contested",
    origin: "offline-corpus", citations: [a.id, b.id] };
  return { caseId, title, report: "Not a rendering source [ref_1]", source: "offline-corpus",
    trace: [{ stage: "retriever", detail: "离线" }], evidence: [a, b], claims: [claim],
    conflicts: [{ subquestionId, text: claim.text, for: [a.id], against: [b.id] }],
    metrics: { citationCoverage: 1, unsupportedRate: 0, conflictRecall: 1, observedConflictRate: 1,
      baselineConflictRecall: 0, latencyMs: 10 } };
}

test("fetch failure, invalid JSON, HTTP error and rate limit get safe distinct codes", async () => {
  const h = await harness();
  const fetchJson = h.fn("fetchJson");
  const errors = [
    [() => { throw new Error("provider private details"); }, "network"],
    [() => response("provider body", 429), "rate-limit"],
    [() => response("provider body", 502), "http"],
    [() => ({ ok: true, json: async () => { throw new SyntaxError("private body"); } }), "invalid"],
  ];
  for (const [fn, code] of errors) {
    h.context.fetch = fn;
    await assert.rejects(fetchJson("/api/test"), { code, message: code });
  }
});

test("timeout aborts both pending transport and a stalled JSON parser", async () => {
  const h = await harness();
  for (const body of [false, true]) {
    let signal;
    const never = new Promise(() => {});
    h.context.fetch = (_, options) => {
      signal = options.signal;
      return body ? responseWithStalledBody() : never;
    };
    function responseWithStalledBody() { return { ok: true, json: () => never }; }
    await assert.rejects(h.fn("fetchJson")("/api/test", {}, 10), { code: "timeout" });
    assert.equal(signal.aborted, true);
  }
});

test("bootstrap error and empty case list have visible retry, with no hidden-stage dependency", async () => {
  let broken = true;
  const h = await harness(() => response(broken ? [] : caseRows));
  assert.match(h.get("#status").textContent, /无法核对/);
  assert.equal(h.get("#retry").hidden, false);
  broken = false;
  await h.get("#retry").click();
  assert.equal(h.get("#cases").children.length, 2);
  assert.equal(h.get("#retry").hidden, true);
});

test("only newer case wins even if previous transport completes after cancellation", async () => {
  let resolveOld, oldSignal;
  const h = await harness((url, options) => {
    if (url === "/api/cases") return response(caseRows);
    const caseId = JSON.parse(options.body).caseId;
    if (caseId === "rag") {
      oldSignal = options.signal;
      return new Promise((resolve) => { resolveOld = resolve; });
    }
    return response(data(caseId));
  });
  const a = h.get("#cases").children[0];
  const b = h.get("#cases").children[1];
  const first = a.click();
  const second = b.click();
  await second;
  resolveOld(response(data("rag")));
  await first;
  assert.equal(oldSignal.aborted, true);
  assert.equal(h.get("#report").children[0].textContent, data("rail").title);
  assert.equal(b.attrs.get("aria-pressed"), "true");
  assert.equal(h.get("#cases").attrs.get("aria-busy"), "false");
});

test("validated drawer renders Unicode and markup as text and uses only structured citations", async () => {
  const h = await harness((url) => response(url === "/api/cases" ? caseRows : data()));
  await h.get("#cases").children[0].click();
  const paragraph = h.get("#report").children[1];
  assert.match(paragraph.textContent, /\[ref_2\].*<b>/);
  assert.equal(paragraph.children.length, 2);
  assert.equal(h.get("#evidence").descendants().some((node) => node.tag === "img"), false);
  paragraph.children[0].click();
  assert.equal(h.get("#drawer-text").textContent, "中文 <img> 👋");
  assert.equal(h.get("#drawer").hidden, false);
  const marked = h.get("#conflicts").descendants().filter((node) => node.className.split(" ").includes("live"));
  assert.equal(marked.length, 1);
  assert.equal(marked[0].dataset.id, "ref_1");
});

test("schema rejects duplicate, cross-claim, unknown or unsafe citation identifiers", async () => {
  const h = await harness();
  const validate = h.fn("validateRun");
  for (const change of [
    (d) => d.evidence[1].id = d.evidence[0].id,
    (d) => d.evidence[1].subquestionId = "sq-2",
    (d) => d.evidence[1].id = 'bad"] <b>',
    (d) => d.claims[0].citations[0] = "missing",
    (d) => d.conflicts[0].against = [],
    (d) => d.conflicts[0].against[0] = "ref_1",
    (d) => d.metrics.latencyMs = NaN,
    (d) => d.evidence.push({ ...d.evidence[0], id: "orphan", subquestionId: "other" }),
    (d) => d.source = "zhihu-cli",
  ]) {
    const candidate = data();
    change(candidate);
    assert.throws(() => validate(candidate, "rag"), { code: "invalid" });
  }
});

test("failed rerun hides previous report and drawer, then retries the same case", async () => {
  let successful = true;
  const h = await harness((url) => url === "/api/cases" ? response(caseRows) :
    successful ? response(data()) : response("private details", 429));
  const button = h.get("#cases").children[0];
  await button.click();
  h.get("#report").children[1].children[0].click();
  successful = false;
  await button.click();
  assert.equal(h.get("#stage").hidden, true);
  assert.equal(h.get("#drawer").hidden, true);
  assert.equal(h.get("#report").children.length, 0);
  assert.match(h.get("#status").textContent, /过多/);
  successful = true;
  await h.get("#retry").click();
  assert.equal(h.get("#stage").hidden, false);
  assert.equal(h.get("#retry").hidden, true);
});

test("live results with only unclassified evidence show null metrics without a fake split", async () => {
  const live = data();
  live.source = "zhihu-cli";
  live.evidence = live.evidence.map((row) => ({ ...row, origin: "zhihu-cli", stance: "unclassified" }));
  live.claims = live.claims.map((row) => ({ ...row, origin: "zhihu-cli", status: "unsupported", citations: [] }));
  live.conflicts = [];
  live.metrics.citationCoverage = live.metrics.conflictRecall = null;
  const h = await harness((url) => response(url === "/api/cases" ? caseRows : live));
  await h.get("#cases").children[0].click();
  assert.equal(h.get("#stage").hidden, false);
  assert.match(h.get("#conflicts").children[0].textContent, /没有足够/);
  assert.match(h.get("#status").textContent, /未标注/);
  assert.equal(h.get("#metrics").descendants().filter((node) => node.textContent === "—").length, 2);
});

test("oversized streamed JSON is aborted without consuming the rest of the body", async () => {
  const h = await harness();
  let reads = 0, signal;
  h.context.fetch = (_, options) => {
    signal = options.signal;
    return {
      ok: true,
      body: { getReader: () => ({
        read: async () => { reads++; return { value: new Uint8Array(700000) }; },
        releaseLock() {},
      }) },
    };
  };
  await assert.rejects(h.fn("fetchJson")("/api/test"), { code: "invalid" });
  assert.equal(reads, 2);
  assert.equal(signal.aborted, true);
});

test("UTF-8 JSON may split Chinese characters across browser stream chunks", async () => {
  const h = await harness();
  const bytes = Buffer.from('{"text":"知乎🧪"}');
  const fragments = [bytes.subarray(0, 11), bytes.subarray(11, 15), bytes.subarray(15)];
  h.context.fetch = () => ({
    ok: true,
    body: { getReader: () => ({
      read: async () => fragments.length ? { value: fragments.shift() } : { done: true },
      releaseLock() {},
    }) },
  });
  const data = await h.fn("fetchJson")("/api/test");
  assert.equal(data.text, "知乎🧪");
});

test("drawer labels rule-inferred live stances and shows the sentence they rest on", async () => {
  const live = data();
  live.source = "zhihu-cli";
  live.claims = live.claims.map((claim) => ({ ...claim, origin: "zhihu-cli", inferred: true }));
  live.evidence = live.evidence.map((row) => ({ ...row, origin: "zhihu-cli", stanceBasis: "lexical-cue", stanceSpan: "依据句：" + row.id }));
  const h = await harness((url) => response(url === "/api/cases" ? caseRows : live));
  await h.get("#cases").children[0].click();
  h.get("#report").children[1].children[0].click();
  assert.match(h.get("#drawer-kicker").textContent, /规则判定/);
  assert.equal(h.get("#drawer-basis").hidden, false);
  assert.match(h.get("#drawer-basis").textContent, /^判定依据句：依据句：ref_1$/);
});

test("annotated or offline evidence keeps the basis line hidden", async () => {
  const h = await harness((url) => response(url === "/api/cases" ? caseRows : data()));
  await h.get("#cases").children[0].click();
  h.get("#report").children[1].children[0].click();
  assert.equal(h.get("#drawer-basis").hidden, true);
  assert.doesNotMatch(h.get("#drawer-kicker").textContent, /规则判定/);
});

test("report marks rule-inferred live claims and resetOutput clears stale drawerBasis", async () => {
  const live = data("rag");
  live.source = "zhihu-cli";
  live.claims = live.claims.map((claim) => ({ ...claim, origin: "zhihu-cli", inferred: true }));
  live.evidence = live.evidence.map((row) => ({ ...row, origin: "zhihu-cli", stanceBasis: "lexical-cue", stanceSpan: "原文依据句" }));
  let mode = "live";
  const h = await harness((url) => {
    if (url === "/api/cases") return response(caseRows);
    return mode === "live" ? response(live) : response("err", 502);
  });
  await h.get("#cases").children[0].click();
  assert.match(h.get("#report").children[1].textContent, /（规则判定）/);
  h.get("#report").children[1].children[0].click();
  assert.equal(h.get("#drawer-basis").hidden, false);
  assert.match(h.get("#drawer-basis").textContent, /原文依据句/);

  // Switching to a failing case must hide and clear drawerBasis cleanly
  mode = "fail";
  await h.get("#cases").children[1].click();
  assert.equal(h.get("#drawer-basis").hidden, true);
  assert.equal(h.get("#drawer-basis").textContent, "");
});

test("web/index.html declares a same-origin favicon under strict CSP to prevent 404 or CSP noise", () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  assert.match(html, /<link\s+rel="icon"\s+type="image\/svg\+xml"\s+href="\/static\/favicon\.svg"\s*\/>/);
  assert.equal(fs.existsSync(path.join(__dirname, "../web/favicon.svg")), true);
});

