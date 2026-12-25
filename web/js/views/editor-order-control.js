import { activeGroupOrder } from "./active-group-order.js";
import { activeLanguage } from "../i18n.js";

// These six display-only fields never change the task, download queue, or
// user data. A missing value stays at the end in either direction.
const fields = ["name", "message", "duration", "date", "size", "status"];
const modes = ["original", ...fields.flatMap(key => [key + "-asc", key + "-desc"])];
const words = {
  "zh-CN": {
    label: "条目排序", sort: "排序", field: "排序字段", direction: "排序方向", original: "原顺序", asc: "升序", desc: "降序",
    fields: ["文件名", "TG 消息原文", "时长", "日期", "大小", "状态"],
  },
  en: {
    label: "Item order", sort: "Sort", field: "Sort field", direction: "Sort direction", original: "Original order", asc: "ascending", desc: "descending",
    fields: ["Filename", "Telegram message", "Duration", "Date", "Size", "Status"],
  },
  ja: {
    label: "項目の並び順", sort: "並び替え", field: "並び替えの項目", direction: "並び替えの方向", original: "元の順序", asc: "昇順", desc: "降順",
    fields: ["ファイル名", "Telegram メッセージ", "再生時間", "日付", "サイズ", "状態"],
  },
};
// Keep a deterministic semantic status order matching the filter menu:
// completed (including existing files), pending, failed, skipped.
const statusRank = Object.freeze({done: 0, exists: 1, pending: 2, failed: 3, skipped: 4});
function languageWords(language) { return words[language] || words["zh-CN"]; }
function valueFor(row, key) {
  if (key === "message") {
    const text = typeof row?.text === "string" && row.text.trim() ? row.text : row?.ref_text;
    return typeof text === "string" && text.trim() ? text : null;
  }
  if (key === "duration") {
    const duration = row?.duration;
    return typeof duration === "number" && Number.isFinite(duration) && duration > 0 ? duration : null;
  }
  if (key === "status") return Object.hasOwn(statusRank, row?.status) ? statusRank[row.status] : null;
  return null;
}
export function editorOrder(rows, mode, language = activeLanguage()) {
  if (!Array.isArray(rows)) return [];
  if (!modes.includes(mode) || mode === "original") return rows.slice();
  const [key, direction] = mode.split("-");
  if (["name", "date", "size"].includes(key)) return activeGroupOrder(rows, mode, language);
  const sign = direction === "desc" ? -1 : 1;
  const collator = key === "message" ? new Intl.Collator(
    Object.hasOwn(words, language) ? language : "zh-CN", {numeric: true, sensitivity: "base"}) : null;
  return rows.map((row, index) => ({row, index, value: valueFor(row, key)})).sort((a, b) => {
    if (a.value === null || b.value === null) return a.value === b.value ? a.index - b.index : a.value === null ? 1 : -1;
    const order = collator ? collator.compare(a.value, b.value) : a.value < b.value ? -1 : a.value > b.value ? 1 : 0;
    return sign * order || a.index - b.index;
  }).map(entry => entry.row);
}
export function editorOrderLabel(mode, language = activeLanguage()) {
  const copy = languageWords(language);
  if (mode === "original" || !modes.includes(mode)) return copy.original;
  const [key, direction] = mode.split("-");
  return copy.fields[fields.indexOf(key)] + (language === "ja" || language === "zh-CN" ? "" : " ") + copy[direction];
}
export function labelEditorOrder(select, language = activeLanguage()) {
  const copy = languageWords(language);
  const value = modes.includes(select.value) ? select.value : "original";
  select.setAttribute("aria-label", copy.label);
  select.textContent = "";
  for (const mode of modes) {
    const option = (select.ownerDocument || document).createElement("option");
    option.value = mode;
    option.textContent = editorOrderLabel(mode, language);
    select.appendChild(option);
  }
  select.value = value;
}
export function nextEditorOrder(mode, key) {
  if (!fields.includes(key)) return "original";
  return mode === key + "-asc" ? key + "-desc" : mode === key + "-desc" ? "original" : key + "-asc";
}
// The standalone task editor uses this same value for the desktop/tablet
// column headers, mobile selector and reset. No preference or RPC is written.
export function bindEditorOrder(select, root, onChange, language = activeLanguage()) {
  labelEditorOrder(select, language);
  const headers = Array.from(root.querySelectorAll("[data-editor-sort-key]"));
  const reset = root.querySelector("[data-editor-sort-reset]");
  const mobile = root.querySelector("#ed2-order-mobile");
  const fieldSelect = mobile?.querySelector("#ed2-order-field");
  const dirButton = mobile?.querySelector("#ed2-order-direction");
  const fieldLabel = mobile?.querySelector("#ed2-order-label");
  if (fieldSelect && dirButton) {
    const copy = languageWords(language);
    if (fieldLabel) fieldLabel.textContent = copy.sort;
    fieldSelect.setAttribute("aria-label", copy.field);
    fieldSelect.textContent = "";
    for (const [index, key] of ["original", ...fields].entries()) {
      const option = (fieldSelect.ownerDocument || document).createElement("option");
      option.value = key;
      option.textContent = index === 0 ? copy.original : copy.fields[index - 1];
      fieldSelect.appendChild(option);
    }
    mobile.hidden = false;
    fieldSelect.disabled = false;
  }
  function sync() {
    for (const button of headers) {
      const key = button.getAttribute("data-editor-sort-key");
      const [field, direction] = select.value.split("-");
      const column = button.closest("th,[role=columnheader]");
      column?.removeAttribute("aria-sort");
      button.setAttribute("data-order-direction", field === key ? direction : "none");
      if (field === key) column?.setAttribute("aria-sort", direction === "asc" ? "ascending" : "descending");
      const next = nextEditorOrder(select.value, key);
      const caption = editorOrderLabel(next, language);
      const fieldName = languageWords(language).fields[fields.indexOf(key)];
      button.setAttribute("aria-label", next === "original" ? fieldName + " · " + caption : caption);
      button.title = next === "original" ? fieldName + " · " + caption : caption;
    }
    if (reset) reset.disabled = select.value === "original";
    if (fieldSelect && dirButton) {
      const [key, direction] = select.value.split("-");
      fieldSelect.value = fields.includes(key) ? key : "original";
      const copy = languageWords(language);
      dirButton.disabled = fieldSelect.value === "original";
      dirButton.textContent = direction === "asc" ? "↑" : direction === "desc" ? "↓" : "↕";
      dirButton.setAttribute("aria-label", copy.direction + " · " + (copy[direction] || copy.original));
      dirButton.title = copy.direction + " · " + (copy[direction] || copy.original);
    }
  }
  function change(mode) {
    select.value = modes.includes(mode) ? mode : "original";
    sync();
    onChange();
  }
  for (const button of headers) {
    button.disabled = false;
    button.addEventListener("click", () => change(nextEditorOrder(select.value, button.getAttribute("data-editor-sort-key"))));
  }
  if (reset) {
    reset.textContent = editorOrderLabel("original", language);
    reset.hidden = false;
    reset.addEventListener("click", () => change("original"));
  }
  if (fieldSelect && dirButton) {
    fieldSelect.addEventListener("change", () => change(fields.includes(fieldSelect.value) ? fieldSelect.value + "-asc" : "original"));
    dirButton.addEventListener("click", () => {
      const [key, direction] = select.value.split("-");
      if (fields.includes(key)) change(key + (direction === "asc" ? "-desc" : "-asc"));
    });
  }
  select.addEventListener("change", () => change(select.value));
  select.disabled = false;
  select.hidden = true;
  sync();
  return { sync, reset: () => change("original") };
}
