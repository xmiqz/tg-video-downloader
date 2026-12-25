import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const fixture = [
  {msg: 42, src: "channel", name: "sample-a.mp4", status: "skipped", duration: 5, text: "sample"},
  {msg: 43, src: "channel", name: "sample-b.mp4", status: "pending", duration: 5, text: "sample"},
];
const settle = () => new Promise(resolve => setImmediate(resolve));

test("standalone editor restores only the skipped row and switches its action back", async () => {
  const elements = new Map();
  const calls = [];
  const document = {
    documentElement: {lang: "zh-CN"},
    getElementById(key) {
      if (key === "ed2-paging") return null; // no pagination control in this two-row fixture
      if (!elements.has(key)) elements.set(key, {value: "", classList: {toggle() {}}});
      return elements.get(key);
    },
    addEventListener() {},
    createElement() { return {}; },
  };
  const window = {addEventListener() {}, pywebview: {api: {
    async editor_set_status(id, keys, status) {
      calls.push(JSON.stringify([id, keys, status]));
      return {ok: true, n: 1};
    },
  }}};
  const context = vm.createContext({window, document, location: {search: "?id=sample"}, URLSearchParams});
  vm.runInContext(readFileSync(new URL("../../web/js/taskedit.js", import.meta.url), "utf8"), context);
  context.items = structuredClone(fixture);
  vm.runInContext("state.items = items; edRender();", context);
  const row = mid => document.getElementById("ed2-rows").innerHTML
    .match(new RegExp(`data-k="channel:${mid}">([\\s\\S]*?)</tr>`))[1];
  const click = mid => vm.runInContext(
    row(mid).match(/onclick="(edOneStatus[^"]+)"/)[1], context);
  assert.match(row(42), /title="恢复为未下载"[\s\S]*?>恢复<\/button>/);
  assert.match(row(43), /title="标记跳过"[\s\S]*?>跳过<\/button>/);
  click(42);
  await settle();
  assert.deepEqual(JSON.parse(calls[0]), ["sample", [{src: "channel", mid: 42}], "pending"]);
  assert.match(row(42), /st-badge st-pending">未下载<\/span>/);
  assert.match(row(42), />跳过<\/button>/);
  click(42);
  await settle();
  assert.deepEqual(JSON.parse(calls[1]), ["sample", [{src: "channel", mid: 42}], "skipped"]);
  assert.match(row(42), />恢复<\/button>/);
  assert.match(row(43), /st-badge st-pending">未下载<\/span>/);
});

test("in-app editor restores a skipped row with the existing per-item RPC", async t => {
  function mkNode(tag) {
    return {
      nodeType: 1, tagName: String(tag).toUpperCase(), children: [], style: {}, attrs: {},
      dataset: {}, value: "", textContent: "",
      classList: {add() {}, remove() {}, toggle() {}, contains() { return false; }},
      setAttribute(k, v) { this.attrs[k] = v; },
      getAttribute(k) { return this.attrs[k]; },
      removeAttribute(k) { delete this.attrs[k]; },
      addEventListener(k, handler) { this["on" + k] = handler; },
      removeEventListener() {},
      appendChild(c) { this.children.push(c); return c; },
      append(...nodes) { this.children.push(...nodes); },
      removeChild(c) { this.children.splice(this.children.indexOf(c), 1); },
      querySelector() { return null; },
      querySelectorAll() { return []; },
      focus() {},
      get firstChild() { return this.children[0] || null; },
    };
  }
  const document = {
    createElement: mkNode, createElementNS: (_ns, tag) => mkNode(tag),
    createDocumentFragment: () => mkNode("fragment"), body: mkNode("body"),
    getElementById: () => null, head: mkNode("head"),
    addEventListener() {}, removeEventListener() {},
  };
  const calls = [];
  const window = {
    addEventListener() {}, removeEventListener() {},
    matchMedia: () => ({matches: false, addEventListener() {}, removeEventListener() {}}),
    pywebview: {api: {
      async editor_data() { return {ok: true, task: {}, items: structuredClone(fixture)}; },
      async get_settings() { return {mode: "desktop"}; },
      async editor_set_status(...args) { calls.push(args); return {ok: true, n: 1}; },
    }},
  };
  const origDoc = globalThis.document, origWin = globalThis.window;
  globalThis.document = document;
  globalThis.window = window;
  t.after(() => { globalThis.document = origDoc; globalThis.window = origWin; });
  const editor = await import("../../web/js/views/editor.js");
  const root = editor.mount();
  editor.onEnter({id: "sample"});
  t.after(() => editor.onLeave());
  await settle();
  function find(node, predicate) {
    if (!node || typeof node !== "object") return null;
    if (predicate(node)) return node;
    for (const child of node.children || []) {
      const result = find(child, predicate);
      if (result) return result;
    }
    return null;
  }
  const row = mid => find(root, n => n.attrs?.["data-k"] === "channel:" + mid);
  const button = (mid, title) => find(row(mid), n => n.attrs?.title === title);
  const restore = button(42, "恢复为未下载");
  assert.equal(restore?.textContent, "恢复");
  assert.equal(button(43, "标记跳过")?.textContent, "跳过");
  restore.onclick();
  await settle();
  assert.deepEqual(calls[0], ["sample", [{src: "channel", mid: 42}], "pending"]);
  const badge = find(row(42), n => n.className === "ev-badge ev-badge--pending");
  assert.equal(badge?.textContent, "未下载");
  assert.equal(button(42, "标记跳过")?.textContent, "跳过");
  assert.equal(button(43, "标记跳过")?.textContent, "跳过");
});
