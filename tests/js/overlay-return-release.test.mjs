import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import { createOverlay } from "../../web/js/ui/overlay.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

function node(tag) {
  const item = {
    tagName: tag,
    attrs: {},
    children: [],
    parent: null,
    hidden: false,
    focused: false,
    offsetLeft: 40,
    offsetTop: 100,
    offsetWidth: 320,
    offsetHeight: 240,
    isConnected: true,
    style: {
      values: {},
      setProperty(name, value) { this.values[name] = String(value); },
      removeProperty(name) { delete this.values[name]; },
    },
    classList: {
      values: new Set(),
      add(name) { this.values.add(name); },
      remove(name) { this.values.delete(name); },
      contains(name) { return this.values.has(name); },
    },
    dataset: {},
    append(...children) {
      children.forEach((child) => { if (child) child.parent = this; });
      this.children.push(...children);
    },
    remove() {
      this.isConnected = false;
      if (!this.parent) return;
      const index = this.parent.children.indexOf(this);
      if (index >= 0) this.parent.children.splice(index, 1);
      this.parent = null;
    },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    removeAttribute(name) { delete this.attrs[name]; },
    getAttribute(name) { return this.attrs[name] ?? null; },
    addEventListener() {},
    removeEventListener() {},
    contains(candidate) {
      for (let current = candidate; current; current = current.parent) {
        if (current === this) return true;
      }
      return false;
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus(options) { this.focused = true; this.focusOptions = options; },
    getBoundingClientRect() {
      return { left: this.offsetLeft, top: this.offsetTop, width: this.offsetWidth, height: this.offsetHeight };
    },
  };
  Object.defineProperty(item, "textContent", {
    get() { return this._text || ""; },
    set(value) { this._text = String(value); },
  });
  return item;
}

function fixture({ reduced = false, width = 1024 } = {}) {
  const doc = {
    body: null,
    documentElement: node("html"),
    activeElement: null,
    createElement(tag) { return node(tag); },
    addEventListener() {},
    removeEventListener() {},
  };
  doc.body = node("body");
  const trigger = node("button");
  trigger.offsetLeft = 120;
  trigger.offsetTop = 220;
  trigger.offsetWidth = 44;
  trigger.offsetHeight = 24;
  trigger.focus = function (options) {
    this.focused = true;
    this.focusOptions = options;
    doc.activeElement = this;
  };
  doc.activeElement = trigger;
  const frames = [];
  const win = {
    innerWidth: width,
    requestAnimationFrame(fn) { frames.push(fn); return frames.length; },
    cancelAnimationFrame(id) { if (frames[id - 1]) frames[id - 1] = null; },
    matchMedia(query) {
      return { matches: query === "(prefers-reduced-motion: reduce)" && reduced, addEventListener() {}, removeEventListener() {} };
    },
    addEventListener() {},
    removeEventListener() {},
  };
  return { doc, win, trigger, frames };
}

test("confirmation panel expands from and returns to the triggering control", () => {
  const { doc, win, trigger, frames } = fixture();
  const overlay = createOverlay({ doc, win, form: "modal", title: "Confirm" });
  overlay.open();

  assert.equal(overlay.el.getAttribute("data-origin"), "trigger");
  assert.equal(overlay.panel.style.values["--u-overlay-origin-x"], "102px");
  assert.equal(overlay.panel.style.values["--u-overlay-origin-y"], "132px");
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"), true);
  assert.equal(frames.length, 1);
  frames[0]();
  assert.equal(overlay.el.classList.contains("is-open"), true);

  doc.activeElement = overlay.el;
  overlay.close("cancel");
  assert.equal(overlay.el.classList.contains("is-open"), false);
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"), false);
  assert.equal(trigger.focused, true);
  assert.equal(trigger.focusOptions.preventScroll, true);
});

test("closing before the opening frame cannot reveal a hidden overlay", () => {
  const { doc, win, frames } = fixture();
  const overlay = createOverlay({ doc, win, form: "modal", title: "Confirm" });
  overlay.open();
  const staleFrame = frames[0];
  overlay.close("cancel");
  staleFrame();
  assert.equal(overlay.isOpen(), false);
  assert.equal(overlay.el.classList.contains("is-open"), false);
});

test("reduced motion skips the delayed exit and hides immediately", () => {
  const { doc, win } = fixture({ reduced: true });
  const overlay = createOverlay({ doc, win, form: "modal", title: "Confirm" });
  overlay.open();
  assert.equal(overlay.el.classList.contains("is-open"), true);
  overlay.close("cancel");
  assert.equal(overlay.el.hidden, true);
  assert.equal(overlay.el.classList.contains("is-open"), false);
});

test("task detail keeps its right-side state and returns focus at both widths", () => {
  for (const [width, form] of [[1024, "modal"], [390, "sheet"]]) {
    const { doc, win, trigger, frames } = fixture({ width });
    const overlay = createOverlay({ doc, win, form: "auto", title: "Task detail" });
    overlay.el.classList.add("tk-sheet-ov");
    overlay.open();
    assert.equal(overlay.form, form);
    assert.equal(overlay.el.getAttribute("data-origin"), null);
    assert.equal(overlay.panel.style.values["--u-overlay-origin-x"], undefined);
    assert.equal(overlay.panel.style.values["--u-overlay-origin-y"], undefined);
    frames[0]();
    doc.activeElement = overlay.el;
    overlay.close("x");
    assert.equal(overlay.el.classList.contains("is-open"), false);
    assert.equal(trigger.focused, true);
    overlay.destroy();
  }
});

test("shared CSS preserves task-detail right entry and reduced motion", async () => {
  const [ui, tasks] = await Promise.all([
    readFile(path.join(ROOT, "web/css/ui.css"), "utf8"),
    readFile(path.join(ROOT, "web/css/views/tasks.css"), "utf8"),
  ]);
  assert.match(ui, /\.u-overlay\[data-origin="trigger"\]\[data-form="modal"\] \.u-overlay-panel[\s\S]*transform-origin:\s*var\(--u-overlay-origin-x/);
  assert.match(ui, /prefers-reduced-motion: reduce\)[\s\S]*\.u-overlay-panel\s*\{\s*transition:\s*none/);
  assert.match(tasks, /\.u-overlay\.tk-sheet-ov \.u-overlay-panel[\s\S]*transform:\s*translateX\(calc\(100% \+ 30px\)\)/);
  assert.match(tasks, /@media \(max-width: 767\.98px\)[\s\S]*\.u-overlay\.tk-sheet-ov \.u-overlay-panel[\s\S]*transform:\s*translateX\(calc\(100% \+ 16px\)\)[\s\S]*\.u-overlay\.tk-sheet-ov\.is-open \.u-overlay-panel\s*\{\s*transform:\s*none/);
});

test("nested overlays keep background locked until the final live panel closes", () => {
  const {doc,win}=fixture({reduced:true});
  const lower=createOverlay({doc,win,form:"modal",title:"Account overview"});
  const upper=createOverlay({doc,win,form:"modal",title:"Confirm"});
  lower.open();upper.open();
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"),true);
  upper.close("mask");upper.destroy();
  assert.equal(lower.isOpen(),true);
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"),true);
  lower.close("mask");lower.destroy();
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"),false);
});
test("destroying a closing lower layer does not unlock a newer overlay",()=>{
  const {doc,win}=fixture({reduced:true});
  const old=createOverlay({doc,win,title:"Old"});
  const current=createOverlay({doc,win,title:"Current"});
  old.open();old.close("cancel");current.open();old.destroy();
  assert.equal(current.isOpen(),true);
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"),true);
  current.close("x");
  assert.equal(doc.documentElement.classList.contains("u-scroll-lock"),false);
});
