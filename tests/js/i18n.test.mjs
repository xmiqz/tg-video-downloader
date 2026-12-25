import test from "node:test";
import assert from "node:assert/strict";
import {
  applyTranslations, LANGUAGE_KEY, languageOptions, languagePreference,
  resolveLanguage, setLanguage, subscribeLanguage, t, tr,
} from "../../web/js/i18n.js";

test("prefers an explicit supported locale or the first supported browser language", () => {
  assert.equal(resolveLanguage("ja", ["en-US"]), "ja");
  assert.equal(resolveLanguage("system", ["fr-FR", "ja-JP", "en-US"]), "ja");
  assert.equal(resolveLanguage("system", ["zh-TW"]), "zh-CN");
  assert.equal(resolveLanguage("system", ["DE", "EN_gb"]), "en");
  assert.equal(resolveLanguage("system", ["fr-FR"]), "zh-CN");
  assert.deepEqual(languageOptions("ja").map(o => o.value), ["system", "zh-CN", "en", "ja"]);
});

test("applies accessible names without replacing the navigation DOM", () => {
  const data = { "data-i18n": "tasks", "data-i18n-aria": "mainNav", "data-i18n-placeholder": "qaUi2_4" };
  const node = {
    getAttribute: key => data[key],
    setAttribute: (key, value) => data[key] = value,
    textContent: "",
  };
  const root = { querySelectorAll: sel => sel === "[data-i18n-title]" ? [] : [node] };
  applyTranslations(root, "en");
  assert.equal(node.textContent, "Task library");
  assert.equal(data["aria-label"], "Main navigation");
  assert.equal(data.placeholder, "e.g. 12345");
  applyTranslations(root, "ja");
  assert.notEqual(node.textContent, "Task library");
  assert.equal(node.textContent, t("tasks", "ja"));
});

test("remembers explicit preferences and only notifies for supported choices", () => {
  const values = new Map([[LANGUAGE_KEY, "ja"]]);
  const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) };
  assert.equal(languagePreference(storage), "ja");
  let count = 0;
  const off = subscribeLanguage(() => ++count);
  assert.equal(setLanguage("invalid", storage), false);
  assert.equal(setLanguage("en", storage), true);
  assert.equal(values.get(LANGUAGE_KEY), "en");
  assert.equal(languagePreference(storage), "en");
  assert.equal(count, 1);
  off();
  const blocked = { setItem: () => { throw new Error("storage blocked"); } };
  assert.equal(setLanguage("zh-CN", blocked), true);
  assert.equal(languagePreference(blocked), "zh-CN");
  assert.equal(count, 1);
});

test("stage counts and recent task rows stay in the selected language", async () => {
  const { overviewSubText } = await import("../../web/js/views/active.js");
  const { stagePhaseCopy } = await import("../../web/js/motion/stage.js");
  const { mountDrawerRecent } = await import("../../web/js/drawer-recent.js");
  const node = () => ({
    children: [],
    setAttribute() {}, removeAttribute() {}, addEventListener() {},
    append(...children) { this.children.push(...children); },
    appendChild(child) { this.append(child); },
    replaceChildren(...children) { this.children = children; },
  });
  const storage = { getItem: () => null, setItem() {} };
  const list = node(), note = node();
  let rows = [];
  const drawer = mountDrawerRecent({
    doc: { createElement: node }, list, note, read: async () => rows, select() {},
  });
  const model = { counts: { active: 2 }, taskTotal: 5, taskFinished: 1 };
  try {
    setLanguage("en", storage);
    await drawer.open();
    assert.equal(note.textContent, "No download tasks yet");
    assert.equal(stagePhaseCopy("downloading", model).status, "Downloading 2 · 2 queued");
    assert.equal(overviewSubText(1, "en"), "1 active task");
    rows = [{ id: "a", total: 2, finished: 1 }];
    await drawer.open();
    const enDetail = list.children[0].children[0].children[1];
    assert.equal(enDetail.children[0].textContent, "Waiting to download");
    assert.equal(enDetail.children[1], " · 1/2 · 50%");
    setLanguage("ja", storage);
    assert.equal(stagePhaseCopy("downloading", model).status, "2 件をダウンロード中 · 2 件待機");
    await drawer.open();
    const jaDetail = list.children[0].children[0].children[1];
    assert.equal(jaDetail.children[0].textContent, "ダウンロード待ち");
    assert.equal(jaDetail.children[1], " · 1/2 · 50%");
  } finally {
    setLanguage("zh-CN", storage);
  }
});

test("legacy tr and QA keyed translation share explicit preference", () => {
  try {
    setLanguage("ja");
    assert.equal(tr("中", "English", "日本語"), "日本語");
    assert.equal(tr("中", "English", "日本語", "en"), "English");
    assert.equal(t("qaUi2_4", "en"), "e.g. 12345");
  } finally { setLanguage("zh-CN"); }
});
