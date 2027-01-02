const orderModes = new Set(["name-asc", "name-desc", "date-asc", "date-desc", "size-asc", "size-desc"]);
const datePattern = /^(\d{4}-\d{2}-\d{2})(?: ([01]\d|2[0-3]):([0-5]\d))?$/;
function rowValue(row, key) {
  if (key === "size") return Number.isSafeInteger(row?.size) && row.size > 0 ? row.size : null;
  if (key === "date") {
    const value = row?.date;
    const match = typeof value === "string" ? datePattern.exec(value) : null;
    if (!match) return null;
    const [, day, hour = "00", minute = "00"] = match;
    const millis = Date.parse(day + "T" + hour + ":" + minute + ":00Z");
    return Number.isFinite(millis) && new Date(millis).toISOString().slice(0, 10) === day ? millis : null;
  }
  return typeof row?.name === "string" && row.name.trim() ? row.name : null;
}
export function activeGroupOrder(rows, mode, language = "zh-CN") {
  if (!Array.isArray(rows)) return [];
  if (!orderModes.has(mode)) return rows.slice();
  const [key, direction] = mode.split("-");
  const sign = direction === "desc" ? -1 : 1;
  const locale = ["zh-CN", "en", "ja"].includes(language) ? language : "zh-CN";
  const collator = key === "name" ? new Intl.Collator(locale, {numeric:true, sensitivity:"base"}) : null;
  return rows.map((row, index) => ({row, index, value:rowValue(row,key)})).sort((a,b) => {
    if (a.value === null || b.value === null) return a.value === b.value ? a.index - b.index : a.value === null ? 1 : -1;
    const order = collator ? collator.compare(a.value,b.value) : a.value < b.value ? -1 : a.value > b.value ? 1 : 0;
    return sign * order || a.index - b.index;
  }).map(entry => entry.row);
}
// The single list-title selector supplies this same mode to each group.
export const activeListOrderModes = Object.freeze(["original", "name-asc", "name-desc", "date-asc", "date-desc", "size-asc", "size-desc"]);
export function activeListOrderCopy(language = "zh-CN") {
  const locale = String(language).split("-")[0];
  const labels = {
    zh: ["组内排序", "原顺序", "文件名（升序）", "文件名（降序）", "消息日期（最早）", "消息日期（最新）", "文件大小（最小）", "文件大小（最大）"],
    en: ["Sort videos within groups", "Original order", "Filename (A–Z)", "Filename (Z–A)", "Message date (oldest)", "Message date (newest)", "File size (smallest)", "File size (largest)"],
    ja: ["グループ内の並べ替え", "元の順序", "ファイル名（昇順）", "ファイル名（降順）", "メッセージ日付（古い順）", "メッセージ日付（新しい順）", "ファイルサイズ（小さい順）", "ファイルサイズ（大きい順）"],
  };
  return labels[locale] || labels.en;
}
