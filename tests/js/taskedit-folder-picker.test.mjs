import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ROOT = new URL("../../", import.meta.url);
const read = (name) => readFileSync(new URL(name, ROOT), "utf8");
const settle = () => new Promise((resolve) => setImmediate(resolve));

function makeClassList(initial = []) {
  const values = new Set(initial);
  return {
    add(...names) { names.forEach((name) => values.add(name)); },
    remove(...names) { names.forEach((name) => values.delete(name)); },
    contains(name) { return values.has(name); },
    toggle(name, force) {
      const next = force === undefined ? !values.has(name) : Boolean(force);
      if (next) values.add(name);
      else values.delete(name);
      return next;
    },
  };
}

function makeNode(tag = "div", document) {
  const attrs = {};
  const node = {
    tagName: String(tag).toUpperCase(),
    children: [],
    classList: makeClassList(),
    dataset: {},
    style: {},
    hidden: false,
    disabled: false,
    isConnected: true,
    value: "",
    title: "",
    _text: "",
    get className() { return attrs.class || ""; },
    set className(value) { attrs.class = String(value); },
    get textContent() {
      return this.children.length
        ? this.children.map((child) => child.textContent).join("")
        : this._text;
    },
    set textContent(value) {
      this._text = String(value);
      if (value === "") this.children.length = 0;
    },
    setAttribute(name, value) { attrs[name] = String(value); },
    getAttribute(name) { return Object.hasOwn(attrs, name) ? attrs[name] : null; },
    removeAttribute(name) { delete attrs[name]; },
    appendChild(child) {
      this.children.push(child);
      child.parentNode = this;
      return child;
    },
    append(...children) { children.forEach((child) => this.appendChild(child)); },
    addEventListener(type, handler) { this["on" + type] = handler; },
    focus() { document.activeElement = this; },
    contains(candidate) {
      if (candidate === this) return true;
      return this.children.some((child) => child.contains && child.contains(candidate));
    },
  };
  node.querySelectorAll = (selector) => {
    const all = [];
    const walk = (current) => {
      current.children.forEach((child) => {
        if (child.querySelectorAll) all.push(child);
        if (child.children) walk(child);
      });
    };
    walk(node);
    return all.filter((candidate) => {
      if (selector.includes("button:not([disabled])") && candidate.tagName !== "BUTTON") return false;
      if (candidate.disabled && selector.includes(":not([disabled])")) return false;
      return true;
    });
  };
  return node;
}

function setupEditor(responses) {
  const elements = {};
  const listeners = {};
  const document = {
    activeElement: null,
    createElement: (tag) => makeNode(tag, document),
    createElementNS: (_namespace, tag) => makeNode(tag, document),
    getElementById: (id) => elements[id] || null,
    addEventListener(type, handler) {
      if (!listeners[type]) listeners[type] = [];
      listeners[type].push(handler);
    },
    querySelectorAll: () => [],
  };

  for (const id of [
    "ed2-folder", "ed2-folder-browse", "ed2-folder-modal", "ed2-folder-close",
    "ed2-folder-roots", "ed2-folder-current", "ed2-folder-up",
    "ed2-folder-list", "ed2-folder-status", "ed2-folder-select",
  ]) elements[id] = makeNode(id === "ed2-folder" ? "input" : "div", document);

  elements["ed2-folder-browse"].tagName = "BUTTON";
  elements["ed2-folder-close"].tagName = "BUTTON";
  elements["ed2-folder-up"].tagName = "BUTTON";
  elements["ed2-folder-select"].tagName = "BUTTON";
  elements["ed2-folder-select"].disabled = true;
  elements["ed2-folder-modal"].classList.add("hidden");
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-close"]);
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-roots"]);
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-up"]);
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-current"]);
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-list"]);
  elements["ed2-folder-modal"].appendChild(elements["ed2-folder-select"]);
  document.activeElement = elements["ed2-folder-browse"];

  const window = {
    addEventListener() {},
    pywebview: {
      api: {
        async browse_folders() {
          if (!responses.length) throw new Error("missing browse response");
          const response = responses.shift();
          if (response instanceof Error) throw response;
          return response;
        },
      },
    },
  };
  const context = vm.createContext({
    window,
    document,
    location: {search: "?id=sample"},
    URLSearchParams,
    console,
    alert() {},
    confirm() { return true; },
  });
  vm.runInContext(read("web/js/taskedit.js"), context);
  return {context, document, elements, listeners};
}

test("folder picker confirms only readable writable directories", async () => {
  const {context, elements} = setupEditor([
    {
      ok: true, path: "/data", parent: "",
      roots: [{name: "data", path: "/data"}],
      dirs: [{name: "video", path: "/data/video"}], writable: true,
    },
    {ok: false, error: "permission denied"},
    {ok: true, path: "/readonly", parent: "", dirs: [], writable: false},
    {ok: true, path: "/data", parent: "", dirs: [], writable: true},
  ]);

  vm.runInContext("edOpenFolderPicker()", context);
  await settle();
  assert.equal(elements["ed2-folder-select"].disabled, false);
  assert.match(elements["ed2-folder-status"].textContent, /可写/);

  const list = elements["ed2-folder-list"];
  const row = list.children.find((child) => child.className === "ed-folder-row");
  assert.equal(row.children[0].tagName, "SVG");
  assert.equal(row.children[0].getAttribute("viewBox"), "0 0 20 20");
  assert.equal(row.children[0].getAttribute("aria-hidden"), "true");

  await vm.runInContext("edBrowseFolder('/denied')", context);
  assert.equal(elements["ed2-folder-select"].disabled, true);
  assert.equal(elements["ed2-folder-select"].getAttribute("aria-disabled"), "true");
  assert.match(elements["ed2-folder-status"].textContent, /读取目录失败/);
  vm.runInContext("edUseCurrentFolder()", context);
  assert.equal(elements["ed2-folder"].value, "");

  await vm.runInContext("edBrowseFolder('/readonly')", context);
  assert.equal(elements["ed2-folder-select"].disabled, true);
  assert.match(elements["ed2-folder-status"].textContent, /不可写/);

  await vm.runInContext("edBrowseFolder('/data')", context);
  assert.equal(elements["ed2-folder-select"].disabled, false);
});

test("folder picker traps keyboard focus and restores the opener", async () => {
  const {context, document, elements, listeners} = setupEditor([{
    ok: true, path: "/data", parent: "", roots: [], dirs: [], writable: true,
  }]);

  vm.runInContext("edOpenFolderPicker()", context);
  await settle();
  assert.equal(document.activeElement, elements["ed2-folder-close"]);

  const keydown = listeners.keydown[0];
  let prevented = false;
  keydown({key: "Tab", shiftKey: true, preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(document.activeElement, elements["ed2-folder-select"]);

  keydown({key: "Escape", preventDefault() {}});
  assert.equal(elements["ed2-folder-modal"].classList.contains("hidden"), true);
  assert.equal(document.activeElement, elements["ed2-folder-browse"]);
});

test("folder picker markup and CSS preserve short-window actions and focus", () => {
  const html = read("web/taskedit.html");
  const css = read("web/css/taskedit.css");
  assert.match(html, /id="ed2-folder-select"[^>]*disabled[^>]*aria-disabled="true"/);
  assert.match(html, /id="ed2-folder-status"[^>]*aria-live="polite"/);
  assert.match(html, /id="ed2-folder-modal"[^>]*aria-hidden="true"/);
  assert.match(css, /\.ed-folder-modal\s*\{[\s\S]*?max-height:\s*calc\(100dvh - 24px\)/);
  assert.match(css, /\.ed-folder-list\s*\{[\s\S]*?flex:\s*1 1 220px[\s\S]*?min-height:\s*clamp\(64px, 18vh, 180px\)/);
  assert.match(css, /@media \(max-height: 520px\)[\s\S]*?\.ed-folder-list\s*\{[\s\S]*?flex-basis:\s*56px/);
  assert.match(css, /\.ed-folder-row:focus-visible\s*\{[\s\S]*?outline:\s*2px solid/);
  assert.match(css, /\.ed-folder-row \.folder-ico\s*\{[\s\S]*?display:\s*block/);
});
