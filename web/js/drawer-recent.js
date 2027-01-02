import { t } from "./i18n.js";

const STATUS_LOCALE = Object.freeze({
  "下载中": "recentDownloading", "有失败项": "recentFailed",
  "暂无条目": "recentNoItems", "已完成": "recentComplete",
  "含跳过项": "recentSkipped", "待下载": "recentPending",
});

// Recent-task summaries are already ordered newest-first by the task library.
const MAX_RECENT = 24;
export function recentDrawerTasks(rows, limit = 3) {
  if (!Array.isArray(rows)) return [];
  const count = v => Number.isFinite(Number(v)) ? Math.max(0, Math.trunc(Number(v))) : 0;
  const seen = new Set();
  const tasks = [];
  for (const row of rows) {
    if (!row || typeof row.id !== "string" || !row.id.trim() || seen.has(row.id)) continue;
    seen.add(row.id);
    const total = count(row.total);
    const finished = Math.min(total, count(row.finished));
    const failed = count(row.failed);
    const skipped = count(row.skipped);
    const progress = total ? Math.round(finished * 100 / total) : null;
    // A rounded 100% must not imply completion while a last item is unfinished.
    const percent = finished < total ? Math.min(99, progress) : progress;
    const status = row.active === true ? "下载中" :
      failed ? "有失败项" : !total ? "暂无条目" :
      finished === total ? "已完成" :
      finished + skipped >= total ? "含跳过项" : "待下载";
    tasks.push({
      id: row.id,
      title: String(row.channel_title || row.channel || "").trim() || "未命名任务",
      total, finished, percent, status,
    });
    if (tasks.length >= limit) break;
  }
  return tasks;
}

export function mountDrawerRecent({ doc, list, note, read, select }) {
  let generation = 0;
  let renderedSignature = null;
  const body = list.closest?.(".sh-side-body");
  const account = body?.querySelector(".sh-side-foot");
  const win = doc.defaultView;
  let raf = null;

  function fit() {
    raf = null;
    const rows = Array.from(list.children);
    if (!account || !body.clientHeight || !rows.length || !rows[0].offsetHeight) return;
    const afterTop = list.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop;
    const pb = Number.parseFloat(win.getComputedStyle(body).paddingBottom) || 0;
    const fixed = account.offsetHeight + pb;
    const first = rows[0].offsetHeight;
    const separator = rows[1] ? Number.parseFloat(win.getComputedStyle(rows[1]).borderTopWidth) || 0 : 0;
    const visible = Math.min(rows.length, Math.max(1,
      1 + Math.floor((body.clientHeight - afterTop - fixed - first) / (first + separator))));
    const currentFocus = doc.activeElement;
    const focusHidden = rows.slice(visible).some(row => row.contains(currentFocus));
    rows.forEach((row, i) => { row.hidden = i >= visible; });
    if (focusHidden) rows[visible - 1].firstElementChild.focus({ preventScroll: true });
  }

  function scheduleFit() {
    if (raf === null && win?.requestAnimationFrame) raf = win.requestAnimationFrame(fit);
  }

  if (body && account && win?.ResizeObserver) {
    const observer = new win.ResizeObserver(scheduleFit);
    observer.observe(body);
    observer.observe(account);
  }

  function setNote(key) {
    note.hidden = key === null;
    if (key === null) {
      note.removeAttribute("data-i18n");
      note.textContent = "";
    } else {
      note.setAttribute("data-i18n", key);
      note.textContent = t(key);
    }
  }

  function render(tasks, unnamedIds) {
    const signature = JSON.stringify([tasks, Array.from(unnamedIds)]);
    if (signature === renderedSignature) { scheduleFit(); return; }
    renderedSignature = signature;
    const rows = tasks.map(task => {
      const li = doc.createElement("li");
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "sh-drawer-task";
      const title = doc.createElement("span");
      title.className = "sh-drawer-task-title";
      if (task.title === "未命名任务" && unnamedIds.has(task.id)) {
        title.setAttribute("data-i18n", "recentUnnamed");
        title.textContent = t("recentUnnamed");
      } else title.textContent = task.title;
      const detail = doc.createElement("span");
      detail.className = "sh-drawer-task-detail";
      const label = doc.createElement("span");
      const statusKey = STATUS_LOCALE[task.status];
      label.setAttribute("data-i18n", statusKey);
      label.textContent = t(statusKey);
      detail.append(label);
      if (task.percent !== null) {
        detail.append(" · " + task.finished + "/" + task.total + " · " + task.percent + "%");
      }
      const chevron = doc.createElement("span");
      chevron.className = "sh-drawer-task-chevron";
      chevron.textContent = "›";
      chevron.setAttribute("aria-hidden", "true");
      button.append(title, detail, chevron);
      button.addEventListener("click", () => select(task.id, task.status === "下载中"));
      li.appendChild(button);
      return li;
    });
    list.replaceChildren(...rows);
    scheduleFit();
  }

  function applySummaries(summaries) {
    const tasks = recentDrawerTasks(summaries, MAX_RECENT);
    const ids = new Set(tasks.map(task => task.id));
    const unnamed = new Set();
    for (const row of Array.isArray(summaries) ? summaries : []) {
      if (!row || !ids.delete(row.id)) continue;
      if (!String(row.channel_title || row.channel || "").trim()) unnamed.add(row.id);
      if (!ids.size) break;
    }
    render(tasks, unnamed);
    setNote(tasks.length ? null : "recentEmpty");
  }

  return {
    acceptSummaries: applySummaries,
    async open({ preserve = false } = {}) {
      const current = ++generation;
      const hasRows = Boolean(list.children.length);
      list.setAttribute("aria-busy", "true");
      if (!preserve || !hasRows) {
        list.replaceChildren();
        renderedSignature = null;
        setNote("recentLoading");
      }
      try {
        const summaries = await read({ afterPending: preserve });
        if (current !== generation) return;
        applySummaries(summaries);
      } catch {
        if (current !== generation) return;
        setNote("recentError");
      } finally {
        if (current === generation) list.removeAttribute("aria-busy");
      }
    },
    close() { generation++; },
  };
}
