// View choices only. The server owns the search, grouping proof and dispatch.
// Reapply choices to fresh rows by unambiguous identity and unchanged metadata.
import { previewIdentity, projectDedup } from "./new-dedup.js";
import { createDedupState } from "./new-dedup-view.js";

const TAB_KEY = "tvd.preview.choices.v1";
const MAX_ROWS = 10000;
const LIMIT = 1024 * 1024;
const stamp = row => [previewIdentity(row), row.size ?? null, row.duration ?? null,
  row.date ?? null, row.in_task === true];

export function captureChoices(rows, view) {
  if (!rows.length || rows.length > MAX_ROWS) return null;
  const { options, open, sort, splits } = view.dedup;
  // Split members share the same set. Save each set once, including sets whose
  // members are currently collapsed. Never store thumbnails or a scan token.
  const groups = new Map();
  for (const members of splits.values()) {
    if (members.length && !groups.has(members[0])) groups.set(members[0], members);
  }
  return {
    rows: rows.map(stamp), selected: [...view.selected], submitted: [...view.submitted],
    renameEdits: Object.entries(view.renameEdits), renameOff: [...view.renameOff],
    nameMode: view.nameMode, scannedMode: view.scannedMode, expanded: [...view.expanded],
    sort, options, open: [...open], splits: [...groups.values()], manualSplits: [...view.dedup.manualSplits],
    filter: view.filter, scroll: Math.max(0, Math.round(view.scroll || 0)),
    page: Math.max(0, Math.round(view.page || 0)), namingOpen: view.namingOpen === true,
  };
}

export function recoverChoices(saved, rows) {
  if (!saved || !Array.isArray(saved.rows) || !saved.rows.length ||
      saved.rows.length > MAX_ROWS || !Array.isArray(rows)) return null;
  try {
    const old = new Map(), matched = new Set(), seen = new Set();
    for (const item of saved.rows) {
      if (!Array.isArray(item) || item.length !== 5) return null;
      const key = item[0];
      if (key) old.set(key, old.has(key) ? null : JSON.stringify(item));
    }
    for (const row of rows) {
      const key = previewIdentity(row);
      if (!key) continue;
      if (seen.has(key)) matched.delete(key);
      else if (old.get(key) === JSON.stringify(stamp(row))) matched.add(key);
      seen.add(key);
    }
    const keys = values => new Set(values.filter(k => matched.has(k)));
    const validGroup = group => Array.isArray(group) && group.length > 1 &&
      group.every(k => matched.has(k)) && new Set(group).size === group.length;
    const state = createDedupState(), opts = saved.options;
    if (typeof opts.mergeExact !== "boolean" || typeof opts.mergeSuspected !== "boolean") return null;
    state.options = {
      mergeExact: opts.mergeExact, mergeSuspected: opts.mergeSuspected,
      separatedKeys: [...keys(opts.separatedKeys)],
      manualGroups: opts.manualGroups.filter(validGroup),
    };
    const projection = projectDedup(rows, state.options);
    // Never apply only part of a stale or malformed manual group.
    if (projection.groups.filter(g => g.kind === "manual").length !== state.options.manualGroups.length) {
      state.options.manualGroups = [];
    }
    const groupIds = new Set(projection.groups.map(g => g.id));
    state.open = new Set(saved.open.filter(id => groupIds.has(id)));
    if (["original", "date", "size", "duration", "name"].includes(saved.sort)) state.sort = saved.sort;
    const separated = new Set(state.options.separatedKeys);
    for (const group of saved.splits.filter(validGroup)) {
      if (group.every(key => separated.has(key) && !state.splits.has(key))) {
        for (const k of group) state.splits.set(k, group);
        if (saved.manualSplits.includes(group[0])) state.manualSplits.add(group[0]);
      }
    }
    const submitted = keys(saved.submitted), selected = keys(saved.selected);
    for (const key of submitted) selected.delete(key);
    const position = x => Number.isSafeInteger(x) && x >= 0 && x <= 10000000 ? x : 0;
    const edits = saved.renameEdits.filter(([key, value]) =>
      matched.has(key) && typeof value === "string" && value.length <= 1024);
    return {
      selected, submitted, dedup: state, expanded: keys(saved.expanded),
      renameEdits: Object.fromEntries(edits), renameOff: keys(saved.renameOff),
      nameMode: saved.nameMode, scannedMode: saved.scannedMode,
      namingOpen: saved.namingOpen === true,
      filter: typeof saved.filter === "string" ? saved.filter.slice(0, 1024) : "",
      scroll: position(saved.scroll), page: position(saved.page),
      missing: old.size - matched.size,
    };
  } catch { return null; }
}

export function writeTabChoices(jobId, choices, revision = null) {
  try {
    sessionStorage.removeItem(TAB_KEY);
    if (!jobId || !choices) return;
    const saved = { jobId, choices, savedAt: Date.now() };
    if (typeof revision === "string" && /^[a-f0-9]{32}$/.test(revision)) saved.revision = revision;
    const text = JSON.stringify(saved);
    if (text.length <= LIMIT) sessionStorage.setItem(TAB_KEY, text);
  } catch { /* storage is optional in a private browser */ }
}

export function readTabChoices() {
  try {
    const raw = sessionStorage.getItem(TAB_KEY);
    if (raw && raw.length <= LIMIT) {
      const d = JSON.parse(raw);
      if (typeof d?.jobId === "string" && d.jobId && typeof d.savedAt === "number" &&
          d.savedAt <= Date.now() && Date.now() - d.savedAt < 86400000) {
        if (typeof d.revision !== "string" || !/^[a-f0-9]{32}$/.test(d.revision)) delete d.revision;
        return d;
      }
    }
  } catch { /* corrupted or unavailable */ }
  return null;
}
