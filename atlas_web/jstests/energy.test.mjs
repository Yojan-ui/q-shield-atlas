// /energy writes need an operator: what a visitor, a viewer, an expired session and a full store see and send.
import test from "node:test";
import assert from "node:assert/strict";
import { mount } from "../static/js/views/energy.js";
import { ApiError } from "../static/js/api.js";

// just enough DOM for the view (no browser, no dependency)
class El {
  constructor(tag = "") { this.tag = tag; this.attrs = {}; this.kids = []; this.on = {}; this.style = {}; this.own = ""; this.className = ""; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "class") this.className = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k, fn) { this.on[k] = fn; }
  append(...k) { this.kids.push(...k); }
  prepend(k) { this.kids.unshift(k); }
  replaceChildren(...k) { this.own = ""; this.kids = k; }
  set textContent(v) { this.own = String(v); this.kids = []; }
  get textContent() { return this.own + this.kids.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); }
  get lastChild() { return this.kids[this.kids.length - 1]; }
  get children() { return this.kids; }
  get classList() { return { add: (c) => { this.className += ` ${c}`; }, remove: () => {} }; }
  find(pred) { return pred(this) ? this : this.kids.reduce((hit, k) => hit || (k instanceof El ? k.find(pred) : null), null); }
  querySelector(sel) { return this.find((e) => e.className.split(" ").includes(sel.slice(1))); }
  getBoundingClientRect() { return { width: 300, height: 100 }; }
  getContext() { return new Proxy({}, { get: () => () => {} }); }
}
globalThis.Node = El;
globalThis.document = { documentElement: new El(), createElement: (t) => new El(t), createElementNS: (_, t) => new El(t),
  createTextNode: (s) => { const e = new El(); e.textContent = s; return e; }, querySelector: () => new El() };
globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
globalThis.devicePixelRatio = 1;
globalThis.addEventListener = globalThis.removeEventListener = () => {};

const settle = () => new Promise((r) => setImmediate(r));
const line = (ts, flexible) => `${JSON.stringify({ ts, critical: true, flexible, solarmW: 500, solarmA: 100, battV: 3.9, loadmW: 300, loadmA: 80, reason: "test" })}\n`;

// mount the page, plug in a fake serial device, return handles to drive it
async function open(t, me, refusal = null) {
  const posts = [], timers = [];
  let feed;
  t.mock.method(globalThis, "setInterval", (fn, ms) => { timers.push({ fn, ms }); return 0; });
  const port = { open: async () => {}, close: async () => {}, writable: null,
    readable: new ReadableStream({ start: (c) => { feed = (s) => c.enqueue(new TextEncoder().encode(s)); } }) };
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { serial: { requestPort: async () => port } } });
  const root = new El(), ctl = new AbortController();
  const api = {
    get: async () => ({ configured: false, message: "no venue" }),
    post: async (path, body, opts) => {
      posts.push({ path, quiet: !!(opts && opts.quiet), ...(body.readings && { rows: body.readings.length }) });
      if (refusal) throw new ApiError(...refusal);
      return { entry: { index: posts.length, alg: "ML-DSA-65" }, sig_prefix: "ab" };
    },
  };
  await mount({ root, me, api, signal: ctl.signal, ws: "demo", world: { frameStage: () => {}, ready: Promise.resolve({ webgl: false }) } });
  const button = root.find((e) => e.tag === "button" && e.textContent === "Connect device");
  button.on.click();
  await settle();
  t.after(() => ctl.abort());
  const upload = async () => { timers.find((x) => x.ms === 30000).fn(); await settle(); };
  const send = async (...lines) => { for (const l of lines) feed(l); await settle(); };
  const download = () => root.find((e) => e.textContent === "Download session CSV" && e.tag === "button").on.click();
  return { posts, send, upload, download, status: () => root.querySelector(".en-status").textContent, log: () => root.querySelector(".en-log").textContent, text: () => root.textContent };
}

for (const [who, me] of [["a signed-out visitor", null], ["a viewer", { role: "viewer" }]]) {
  test(`${who} keeps seeing readings, posts nothing and is told why`, async (t) => {
    const p = await open(t, me);
    await p.send(line(1000, true), line(2000, false), line(3000, true));
    await p.upload();
    assert.equal(p.posts.length, 0);
    assert.match(p.status(), /3 readings this session/);
    assert.match(p.status(), /not signed and this session is not saved until you sign in as an operator/);
    assert.match(p.log(), /not signed: operator sign-in required/);
  });
}

test("an operator's decisions and session are sent quietly, with no warning", async (t) => {
  const p = await open(t, { role: "operator" });
  await p.send(line(1000, true), line(2000, false));
  await p.upload();
  assert.deepEqual(p.posts, [{ path: "/api/energy/decision", quiet: true }, { path: "/api/energy/session", quiet: true, rows: 2 }]);
  assert.match(p.log(), /#1 · ML-DSA-65/);
  assert.doesNotMatch(p.status(), /not saved|not signed/);
});

test("an expired session is asked once, then nothing more is posted", async (t) => {
  const p = await open(t, { role: "operator" }, [401, "unauthenticated", "sign in"]);
  await p.send(line(1000, true), line(2000, false));
  await p.send(line(3000, true));
  await p.upload();
  assert.equal(p.posts.length, 1);
  assert.match(p.status(), /not saved until you sign in as an operator/);
});

test("a full store is reported as not saved and not retried", async (t) => {
  const p = await open(t, { role: "operator" }, [507, "storage_full", "the energy store is full"]);
  await p.send(line(1000, true));
  await p.upload();
  await p.upload();
  assert.equal(p.posts.length, 1);
  assert.match(p.status(), /Session not saved: the energy store is full/);
});

test("a long unsaved backlog is uploaded 2000 readings at a time", async (t) => {
  const p = await open(t, { role: "operator" });
  await p.send(...Array.from({ length: 2001 }, (_, i) => line(1000 + i, true)));
  await p.upload();
  await p.upload();
  assert.deepEqual(p.posts.map((x) => x.rows), [2000, 1]);
});

test("a visitor can still download the readings as CSV", async (t) => {
  let blob;
  t.mock.method(URL, "createObjectURL", (b) => { blob = b; return "blob:x"; });
  El.prototype.click = () => {};
  const p = await open(t, null);
  await p.send(line(1000, true).replace('"test"', '"low, \\"battery\\""'));
  p.download();
  const [head, row] = (await blob.text()).split("\n");
  assert.equal(head, "rx,ts,solarV,solarmA,solarmW,battV,loadmA,loadmW,critical,flexible,reason");
  assert.match(row, /,1000,,100,500,3\.9,80,300,true,true,"low, ""battery"""$/);
});

test("a passing server error is reported and tried again", async (t) => {
  const p = await open(t, { role: "admin" }, [507, "write_failed", "server busy"]);
  await p.send(line(1000, true));
  await p.upload();
  await p.upload();
  assert.equal(p.posts.length, 2);
  assert.match(p.status(), /Session not saved: server busy/);
});
