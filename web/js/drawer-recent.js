import { tr } from "./i18n.js";

const DRAWER_STATUS = Object.freeze({
  "下载中": ["Downloading", "ダウンロード中"],
  "有失败项": ["Has failures", "失敗した項目あり"],
  "暂无条目": ["No items", "項目なし"],
  "已完成": ["Completed", "完了済み"],
  "含跳过项": ["Includes skipped items", "スキップ済みの項目あり"],
  "待下载": ["Pending", "ダウンロード待ち"],
});

// Recent-task summaries are already ordered newest-first by the task library.
export function recentDrawerTasks(rows) {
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
    if (tasks.length === 3) break;
  }
  return tasks;
}

export function mountDrawerRecent({ doc, list, note, read, select }) {
  let generation = 0;

  function render(tasks) {
    const rows = tasks.map(task => {
      const li = doc.createElement("li");
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "sh-drawer-task";
      const title = doc.createElement("span");
      title.className = "sh-drawer-task-title";
      title.textContent = task.title === "未命名任务"
        ? tr("未命名任务", "Untitled task", "無題のタスク") : task.title;
      const detail = doc.createElement("span");
      detail.className = "sh-drawer-task-detail";
      detail.textContent = tr(task.status, ...DRAWER_STATUS[task.status]) + (task.percent === null ? "" :
        " · " + task.finished + "/" + task.total + " · " + task.percent + "%");
      const chevron = doc.createElement("span");
      chevron.className = "sh-drawer-task-chevron";
      chevron.textContent = "›";
      chevron.setAttribute("aria-hidden", "true");
      button.append(title, detail, chevron);
      button.addEventListener("click", () => select(task.id));
      li.appendChild(button);
      return li;
    });
    list.replaceChildren(...rows);
  }

  return {
    async open() {
      const current = ++generation;
      list.setAttribute("aria-busy", "true");
      list.replaceChildren();
      note.hidden = false;
      note.textContent = tr("正在读取任务…", "Loading recent tasks…", "最近のタスクを取得中…");
      try {
        const tasks = recentDrawerTasks(await read());
        if (current !== generation) return;
        render(tasks);
        note.hidden = tasks.length > 0;
        note.textContent = tasks.length ? "" : tr("还没有下载任务", "No download tasks yet", "ダウンロードタスクはまだありません");
      } catch {
        if (current !== generation) return;
        note.hidden = false;
        note.textContent = tr("暂时无法读取最近任务", "Recent tasks are unavailable", "最近のタスクを取得できません");
      } finally {
        if (current === generation) list.removeAttribute("aria-busy");
      }
    },
    close() { generation++; },
  };
}
