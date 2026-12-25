// Panels must be wired into the DOM, not left detached.
//
// Caught a real break: buildTaskPortPanel() created `list` (the .tp-items
// container) but never appended it to `listWrap`, so toggling the picker
// revealed an empty box while every row rendered into a detached node.
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

function mkNode(tag) {
  const node = {
    nodeType: 1,
    tagName: String(tag || "div").toUpperCase(),
    children: [],
    style: {},
    dataset: {},
    _attrs: {},
    textContent: "",
    innerHTML: "",
    hidden: false,
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    setAttribute(k, v) { this._attrs[k] = v; if (k === "hidden") this.hidden = true; },
    getAttribute(k) { return this._attrs[k]; },
    removeAttribute(k) { delete this._attrs[k]; if (k === "hidden") this.hidden = false; },
    _listeners: {},
    addEventListener(type, fn) {
      (this._listeners[type] = this._listeners[type] || []).push(fn);
    },
    removeEventListener(type, fn) {
      const list = this._listeners[type] || [];
      const i = list.indexOf(fn);
      if (i >= 0) list.splice(i, 1);
    },
    appendChild(c) { c.parentNode = this; this.children.push(c); return c; },
    removeChild(c) {
      const i = this.children.indexOf(c);
      if (i >= 0) this.children.splice(i, 1);
      c.parentNode = null;
      return c;
    },
    append(...cs) { cs.forEach((c) => this.children.push(c)); },
    insertBefore(c) { this.children.push(c); return c; },
    remove() {},
    replaceChild() {},
    querySelector() { return null; },
    querySelectorAll(selector) { const out=[];const m=/^\[([^\]]+)\]$/.exec(selector);if(!m)return out;for(const child of this.children){if(child&&child.nodeType===1){if(Object.hasOwn(child._attrs,m[1]))out.push(child);out.push(...child.querySelectorAll(selector));}}return out; },
    closest() { return null; },
    focus() {},
    click() {},
    scrollIntoView() {},
    get firstChild() { return this.children[0] || null; },
  };
  return node;
}

function installDom() {
  const doc = {
    createElement: mkNode,
    createTextNode: (t) => ({ nodeType: 3, textContent: t }),
    documentElement: mkNode("html"),
    body: mkNode("body"),
    getElementById: () => null,
    addEventListener() {},
    removeEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  globalThis.document = doc;
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    localStorage: { getItem: () => null, setItem() {} },
    pywebview: { api: {} },
    innerWidth:390,
    document: doc,
  };
  globalThis.localStorage = globalThis.window.localStorage;
  globalThis.CustomEvent = class { constructor(t, i) { this.type = t; this.detail = i && i.detail; } };
  globalThis.Event = class { constructor(t) { this.type = t; } };
}


function find(root,fn){if(fn(root))return root;for(const x of root.children||[]){if(x?.nodeType===1){const r=find(x,fn);if(r)return r;}}return null;}
test("active settings cards and controls mount in English and change live to Japanese/Chinese", async()=>{
  installDom();const {t,setLanguage}=await import("../../web/js/i18n.js");setLanguage("en");const mod=await import("../../web/js/views/settings.js");const root=mod.mount();assert.equal(root.className,"vw-settings");
  const keys=["stTpChoose","stTpExport","stTpImport","stWpUpload","stWpSync","stWpKeep","stAltPhoneLabel","stAltVerifyLogin","stAltQrHint","qaUi2_10","qaUi2_7","qaUi2_8","qaUi2_43","qaUi2_1","qaUi2_12","qaUi2_2","qaUi2_14","qaUi2_9","stAccountCard","stAddAlt","stAppearanceCard","stAppearanceDark","stAppearanceLight","stAppearanceBing","stStageMobile","stStageTablet","stStageDesktop","stStageReduce","stStageNote","stTaskPortCard","stTaskPortNote","stRootCard","stBrowse","stOpen","stCopy","stSave","stRootNote","stWebCard","stWebNote","stAppearanceNoteHeadless"];
  function check(lang){for(const key of keys){const nodes=root.querySelectorAll("[data-i18n]").filter(n=>n.getAttribute("data-i18n")===key);assert.ok(nodes.length,key);for(const n of nodes)assert.equal(n.textContent,t(key,lang),key+lang);}for(const key of ["qaUi2_4","qaUi2_6"]){const n=root.querySelectorAll("[data-i18n-placeholder]").find(n=>n.getAttribute("data-i18n-placeholder")===key);assert.ok(n,key);assert.equal(n.getAttribute("placeholder"),t(key,lang));}const hist=find(root,n=>n._stPanelLocale?.key==="stWpSaved");assert.ok(hist);assert.equal(hist.textContent,t("stWpSaved",lang));const toggle=find(root,n=>n._attrs?.role==="switch");assert.equal(toggle.getAttribute("aria-label"),t("stStageReduce",lang)+": "+t("stStageMobile",lang));}
  check("en");
  window.pywebview.api.tasks_exportable=async()=>({ok:true,tasks:[{id:"abc",title:"Sample",count:4,done:2,created:"2026-12-24"}]});
  const choose=find(root,n=>n.getAttribute?.("data-i18n")==="stTpChoose");assert.ok(choose);choose._listeners.click[0]({currentTarget:choose});await new Promise(resolve=>setTimeout(resolve,35));
  const meta=find(root,n=>n._stPanelLocale?.key==="stTpMeta");assert.ok(meta);const status=find(root,n=>n._stPanelLocale?.key==="stTpSelectHint");assert.ok(status);
  assert.equal(meta.textContent,"4 items · 2 completed · 2026-12-24");assert.equal(status.textContent,t("stTpSelectHint","en"));
  const sel=find(root,n=>n._attrs?.id==="st-interface-language");assert.ok(sel);for(const lang of ["ja","zh-CN"]){sel.value=lang;sel._listeners.change[0]();check(lang);assert.equal(status.textContent,t("stTpSelectHint",lang));assert.equal(meta.textContent,t("stTpMeta",lang).replace("{0}","4").replace("{1}","2").replace("{2}","2026-12-24"));}
});
