import test from "node:test";
import assert from "node:assert/strict";
import {
  applyTranslations, LANGUAGE_KEY, languageOptions, languagePreference,
  resolveLanguage, setLanguage, subscribeLanguage, t,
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
