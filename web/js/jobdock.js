import { subscribeLanguage, tr } from "./i18n.js";
// Right-hand activity dock. The job registry is authoritative; snapshots and
// events share the same timestamp gate. Collapsing never sends an RPC.
const LABELS = {
  queued: ["排队中", "Queued", "待機中"], running: ["进行中", "In progress", "進行中"], done: ["已完成", "Completed", "完了"],
  error: ["失败", "Failed", "失敗"], cancelled: ["已取消", "Cancelled", "キャンセル済み"], cancelling: ["取消中…", "Cancelling…", "キャンセル中…"],
};
const KIND = { download: ["下载", "Download", "ダウンロード"], scan_append: ["追加扫描", "Append scan", "追加スキャン"], t45_demo: ["演示作业", "Demo job", "デモジョブ"] };
const DOWNLOAD_PHASE = {
  preparing: ["准备下载", "Preparing download", "ダウンロード準備中"], fetching: ["识别中", "Resolving messages", "メッセージを取得中"], downloading: ["下载中", "Downloading", "ダウンロード中"],
  disk_check: ["磁盘检查", "Checking disk", "ディスクを確認中"],
  reconciling: ["对账", "Checking existing files", "既存ファイルを確認中"],
  refreshing: ["刷新引用中", "Refreshing references", "参照を更新中"], flood_wait: ["限流等待", "Rate-limit wait", "制限解除を待機中"],
};
const SCAN_PHASE = {
  server_search: ["服务端搜索", "Server search", "サーバー検索"],
  local_scan: ["本地分页扫描", "Scanning messages", "メッセージをスキャン中"],
  enrich: ["引用内容补全", "Resolving references", "参照を取得中"],
  filter: ["结果整理", "Preparing results", "結果を整理中"],
};

const DETAIL = {
  "追加扫描启动": ["Scan started", "追加スキャンを開始しました"],
  "下载中 · 引用已刷新": ["Downloading · Reference refreshed", "ダウンロード中・参照を更新しました"],
  "引用已刷新": ["Reference refreshed", "参照を更新しました"],
  "已扫描频道消息": ["Channel messages scanned", "チャンネルのメッセージをスキャン済み"],
  "演示作业运行中": ["Demo job running", "デモジョブを実行中"],
};

export function jobDetailLabel(detail) {
  if (Object.hasOwn(DETAIL, detail)) return tr(detail, ...DETAIL[detail]);
  const scan = /^已扫描 (\d+) 条 · 已匹配 (\d+) 条 · 已追加 (\d+) 条$/.exec(detail);
  if (scan) {
    const [, read, matches, added] = scan;
    return tr(detail, "Scanned " + read + " · Matched " + matches + " · Added " + added,
      "スキャン " + read + " 件・一致 " + matches + " 件・追加 " + added + " 件");
  }
  const phase = /^(准备|磁盘检查|读取清单|刷新引用|下载中|限速等待|对账)( · .*)?$/.exec(detail);
  if (!phase) return detail;
  const term = {"准备": "preparing", "磁盘检查": "disk_check", "读取清单": "fetching",
    "刷新引用": "refreshing", "下载中": "downloading", "限速等待": "flood_wait", "对账": "reconciling"}[phase[1]];
  return tr(phase[1], DOWNLOAD_PHASE[term][1], DOWNLOAD_PHASE[term][2]) + (phase[2] || "");
}

const TERMINAL = new Set(["done", "error", "cancelled"]);
const WATCH = new Set(["queued", "running"]);
const jobs = new Map();
const seen = new Map();
let host, mini, panel, list, collapse, summary;
let expanded = false;
let menu = "";
let confirm = false;
let syncBusy = false;

function human(n) {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return n.toFixed(n >= 100 || i === 0 ? 0 : 1) + " " + units[i];
}

function count(v) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

export function describeJob(job) {
  const state = Object.hasOwn(LABELS, job.state) ? job.state : "queued";
  const phase = job.kind === "download" &&
    Object.hasOwn(DOWNLOAD_PHASE, job.phase) ? DOWNLOAD_PHASE[job.phase] : "";
  const scanPhase = job.kind === "scan_append" && Object.hasOwn(SCAN_PHASE, job.phase) && SCAN_PHASE[job.phase];
  const label = tr(...(state === "running" && (phase || scanPhase) ? phase || scanPhase : LABELS[state]));
  const kind = Object.hasOwn(KIND, job.kind) ? tr(...KIND[job.kind]) : job.kind || tr("作业", "Job", "ジョブ");
  const total = count(job.total), done = count(job.done);
  const byteTotal = count(job.bytes_total), byteDone = count(job.bytes_done);
  const itemCount = total ? done + "/" + total : "";
  const bytes = byteTotal ? human(byteDone) + " / " + human(byteTotal) : "";
  const pct = total ? done / total : byteTotal ? byteDone / byteTotal : null;
  return {
    label, kind, state, itemCount, bytes,
    selfLabelled: job.kind === "download" && state === "running" &&
      (job.phase === "preparing" || job.phase === "downloading"),
    pct: pct === null ? null : Math.min(100, pct * 100),
    wait: state === "queued" || state === "cancelling" ||
      (state === "running" && job.kind === "download" && job.phase === "flood_wait"),
    detail: TERMINAL.has(state) ? "" : jobDetailLabel(job.phase_detail || ""),
  };
}

export function summarizeJobs(items) {
  const current = items.filter((item) => !TERMINAL.has(item.state));
  const recent = items.length - current.length;
  if (items.length === 1) {
    const one = items[0];
    return {
      title: one.selfLabelled
        ? one.label : one.kind + " · " + one.label,
      metric: one.itemCount || one.bytes,
      compact: one.itemCount || one.label,
      pct: one.pct, moving: one.state === "running" && !one.wait,
      tone: one.wait ? "waiting" : one.state,
    };
  }
  const running = current.filter((item) => !item.wait).length;
  const waiting = current.length - running;
  return {
    title: running ? running + tr(" 项进行中", " in progress", " 件進行中") : waiting ? waiting + tr(" 项等待处理", " waiting", " 件待機中") : recent + tr(" 项已结束", " ended", " 件終了"),
    metric: running && waiting ? waiting + tr(" 项等待", " waiting", " 件待機中") : current.length && recent ? recent + tr(" 项已结束", " ended", " 件終了") : "",
    // Jobs have different units and scopes. No aggregate progress percentage.
    compact: items.length + tr(" 项作业", " jobs", " 件"),
    pct: null, moving: false, tone: running ? "running" : waiting ? "waiting" : items[0]?.state,
  };
}

const DOWN = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M6 9l6 6 6-6" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const MORE = '<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/></svg>';

function setText(el, value) {
  if (el.textContent !== value) el.textContent = value;
}

function setBar(el, pct, moving, tone) {
  el.hidden = pct === null && !moving;
  el.dataset.tone = tone;
  el.classList.toggle("indet", pct === null && moving);
  el.firstElementChild.style.width = pct === null ? "" : pct.toFixed(1) + "%";
  if (el.getAttribute("role") === "progressbar") {
    if (pct === null) el.removeAttribute("aria-valuenow");
    else el.setAttribute("aria-valuenow", pct.toFixed(1));
  }
}

function refresh() {
  const items = [...jobs.values()].map((r) => r.ui);
  mini.hidden = expanded || !items.length;
  mini.setAttribute("aria-expanded", String(expanded));
  panel.hidden = !expanded || !items.length;
  if (!items.length) return;
  const info = summarizeJobs(items);
  mini.dataset.tone = info.tone;
  setText(mini.querySelector(".jd-mini-label"), info.title);
  setText(mini.querySelector(".jd-mini-value"), info.metric);
  setText(mini.querySelector(".jd-mini-mobile"), info.compact);
  mini.setAttribute("aria-label", [tr("展开作业进度", "Expand job progress", "ジョブの進捗を展開"), info.title, info.metric].filter(Boolean).join(tr("，", ", ", "、")));
  setBar(mini.querySelector(".jd-bar"), info.pct, info.moving, info.tone);
  setText(summary, items.length + tr(" 项", " jobs", " 件"));
}

function collapseHost(on, focus = false) {
  closeMenu();
  expanded = on;
  refresh();
  if (focus) (expanded ? collapse : mini).focus();
}

function closeMenu(restore = false) {
  const record = jobs.get(menu);
  menu = "";
  confirm = false;
  if (!record) return;
  refreshActions(record);
  if (restore && !record.more.hidden) record.more.focus();
}

function actionLabel(record) {
  return record.data.kind === "download" ? tr("取消下载", "Cancel download", "ダウンロードをキャンセル") : tr("取消作业", "Cancel job", "ジョブをキャンセル");
}

function canCancel(record) {
  return WATCH.has(record.ui.state) && !record.unsupported &&
    record.data.cancelable !== false && !record.pending && !record.requested;
}

function refreshActions(record) {
  const open = menu === record.data.job_id && canCancel(record);
  record.more.hidden = !canCancel(record);
  record.more.setAttribute("aria-expanded", String(open));
  record.actions.hidden = !open;
  record.ask.hidden = !open || confirm;
  record.confirmBox.hidden = !open || !confirm;
}

function buildRecord(job) {
  const card = document.createElement("article");
  card.className = "jd-card";
  card.dataset.jobId = job.job_id;
  if (job.task_id) card.dataset.taskId = job.task_id;
  card.innerHTML = '<div class="jd-head"><div class="jd-title">' +
    '<span class="jd-kind"></span><span class="jd-state"></span></div>' +
    tr('<button class="jd-icon jd-more" type="button" aria-label="更多作业操作" aria-expanded="false">', "<button class=\"jd-icon jd-more\" type=\"button\" aria-label=\"More job actions\" aria-expanded=\"false\">", "<button class=\"jd-icon jd-more\" type=\"button\" aria-label=\"ジョブのその他の操作\" aria-expanded=\"false\">") + MORE + '</button></div>' +
    tr('<div class="jd-progress"><div class="jd-bar" role="progressbar" aria-label="作业进度"><span></span></div>', "<div class=\"jd-progress\"><div class=\"jd-bar\" role=\"progressbar\" aria-label=\"Job progress\"><span></span></div>", "<div class=\"jd-progress\"><div class=\"jd-bar\" role=\"progressbar\" aria-label=\"ジョブの進捗\"><span></span></div>") +
    '<div class="jd-count"><span class="c-items"></span><span class="c-bytes"></span></div></div>' +
    '<p class="jd-phase"></p><p class="jd-err"></p><p class="jd-action-message" role="status" hidden></p>' +
    '<div class="jd-actions" hidden><button class="jd-ask" type="button"></button>' +
    '<div class="jd-confirm" hidden><p class="jd-confirm-label"></p>' +
    tr('<div class="jd-confirm-buttons"><button class="jd-back" type="button">返回</button>', "<div class=\"jd-confirm-buttons\"><button class=\"jd-back\" type=\"button\">Back</button>", "<div class=\"jd-confirm-buttons\"><button class=\"jd-back\" type=\"button\">戻る</button>") +
    '<button class="jd-do-cancel" type="button"></button></div></div></div>';
  const pick = (sel) => card.querySelector(sel);
  const r = {
    card, data: job, ui: describeJob(job),
    more: pick(".jd-more"), actions: pick(".jd-actions"), ask: pick(".jd-ask"),
    confirmBox: pick(".jd-confirm"), proceed: pick(".jd-do-cancel"), back: pick(".jd-back"),
    feedback: pick(".jd-action-message"),
  };
  r.actions.id = "sh-job-actions-" + seen.size;
  r.more.setAttribute("aria-controls", r.actions.id);
  r.more.addEventListener("click", () => {
    if (menu === r.data.job_id) closeMenu(true);
    else {
      closeMenu();
      if (!canCancel(r)) return;
      menu = r.data.job_id;
      refreshActions(r);
      r.ask.focus();
    }
  });
  r.ask.addEventListener("click", () => {
    if (menu !== r.data.job_id || !canCancel(r)) return;
    confirm = true;
    refreshActions(r);
    r.back.focus();
  });
  r.back.addEventListener("click", () => {
    confirm = false;
    refreshActions(r);
    r.ask.focus();
  });
  r.proceed.addEventListener("click", () => {
    if (menu !== r.data.job_id || !confirm || !canCancel(r)) return;
    onCancel(r);
  });
  list.appendChild(card);
  return r;
}

function renderRecord(r) {
  const { card, data, ui } = r;
  function update(sel, value, hide = false) {
    const el = card.querySelector(sel);
    setText(el, value);
    if (hide) el.hidden = !value;
  }
  card.dataset.tone = ui.wait ? "waiting" : ui.state;
  update(".jd-kind", ui.kind);
  update(".jd-back", tr("返回", "Back", "戻る"));
  card.querySelector(".jd-bar").setAttribute("aria-label", tr("作业进度", "Job progress", "ジョブの進捗"));
  update(".jd-state", ui.label);
  update(".c-items", ui.itemCount, true);
  update(".c-bytes", ui.bytes, true);
  card.querySelector(".jd-count").hidden = !ui.itemCount && !ui.bytes;
  const bar = card.querySelector(".jd-bar");
  setBar(bar, ui.pct, ui.state === "running" && !ui.wait, card.dataset.tone);
  // Expose the same unit and count as the visual rail to assistive technology.
  const units = ui.itemCount ? ui.itemCount : ui.bytes;
  if (units) bar.setAttribute("aria-valuetext", units);
  else bar.removeAttribute("aria-valuetext");
  card.querySelector(".jd-progress").hidden = bar.hidden && !units;
  update(".jd-phase", ui.detail, true);
  update(".jd-err", data.error || "", true);
  update(".jd-ask", actionLabel(r));
  update(".jd-confirm-label", tr("确定", "Confirm ", "確認：") + actionLabel(r) + "？");
  update(".jd-do-cancel", tr("确认", "Confirm: ", "確認：") + actionLabel(r));
  r.more.setAttribute("aria-label", ui.kind + tr("：更多操作", ": more actions", "：その他の操作"));
  if (menu === data.job_id && !canCancel(r)) {
    const moveFocus = card.contains(document.activeElement);
    closeMenu();
    if (moveFocus) collapse.focus();
  }
  refreshActions(r);
}

function removeRecord(id) {
  const r = jobs.get(id);
  if (!r) return;
  const focused = r.card.contains(document.activeElement);
  if (menu === id) closeMenu();
  jobs.delete(id);
  r.card.remove();
  if (!jobs.size) expanded = false;
  refresh();
  if (focused && expanded) collapse.focus();
}

function renderJob(job) {
  if (!job || typeof job.job_id !== "string" || !job.job_id ||
      job.kind === "search" || job.kind === "move_folder") return;
  const id = job.job_id, timestamp = Number(job.updated_ts) || 0;
  if (seen.has(id) && timestamp <= seen.get(id)) return;
  seen.set(id, timestamp);
  // Resume may produce a new job for the same task. Retire its older terminal
  // copy after creating the new record so the open panel never flickers shut.
  const r = jobs.get(id) || buildRecord(job);
  jobs.set(id, r);
  r.data = job;
  r.ui = describeJob(job);
  if (job.task_id) r.card.dataset.taskId = job.task_id;
  if (r.ui.state === "cancelling" || TERMINAL.has(r.ui.state)) r.feedback.hidden = true;
  renderRecord(r);
  if (job.task_id) {
    for (const [oldId, old] of jobs) {
      if (oldId !== id && old.data.task_id === job.task_id &&
          TERMINAL.has(old.ui.state)) removeRecord(oldId);
    }
  }
  if (TERMINAL.has(r.ui.state) && !r.timer) {
    r.timer = setTimeout(() => {
      r.card.classList.add("out");
      setTimeout(() => removeRecord(id), 250);
    }, 4000);
  }
  refresh();
}

async function onCancel(r) {
  // Close the disclosure and protect against duplicate confirmation while the
  // network request is pending. Don't render a terminal state from the RPC.
  r.pending = true;
  closeMenu();
  collapse.focus();
  r.feedback.hidden = false;
  setText(r.feedback, tr("正在提交取消请求…", "Sending cancellation request…", "キャンセルをリクエスト中…"));
  try {
    const result = await window.pywebview.api.job_cancel(r.data.job_id);
    if (result?.ok) r.requested = true;
    else if (result?.unsupported) r.unsupported = true;
    if (WATCH.has(r.ui.state)) {
      setText(r.feedback, result?.ok ? tr("已请求取消，等待作业更新", "Cancellation requested. Waiting for a job update.", "キャンセルをリクエストしました。ジョブの更新を待っています。") :
        result?.unsupported ? tr("当前作业不可取消", "This job cannot be cancelled.", "このジョブはキャンセルできません。") : tr("取消请求未成功，请重试", "Cancellation failed. Please try again.", "キャンセルに失敗しました。再試行してください。"));
    }
  } catch (e) {
    if (WATCH.has(r.ui.state)) setText(r.feedback, tr("取消请求未成功，请重试", "Cancellation failed. Please try again.", "キャンセルに失敗しました。再試行してください。"));
    console.debug("[jobdock] job_cancel", e);
  } finally {
    r.pending = false;
    if (!WATCH.has(r.ui.state)) r.feedback.hidden = true;
    refreshActions(r);
  }
}

async function sync() {
  if (syncBusy || !window.pywebview?.api) return;
  syncBusy = true;
  try {
    const result = await window.pywebview.api.jobs_state();
    if (result?.ok && Array.isArray(result.jobs)) result.jobs.forEach(renderJob);
  } catch (e) {
    console.debug("[jobdock] jobs_state", e);
  } finally {
    syncBusy = false;
  }
}

export function mountJobDock() {
  if (host) return;
  host = document.getElementById("sh-jobdock");
  if (!host) return;
  host.innerHTML = '<button class="jd-dock-mini" type="button" aria-controls="sh-job-panel" aria-expanded="false" hidden>' +
    '<span class="jd-mini-surface" aria-hidden="true"><span class="jd-mini-row"><span class="jd-dot"></span><span class="jd-mini-label"></span><span class="jd-mini-value"></span><span class="jd-mini-mobile"></span>' + DOWN + '</span>' +
    '<span class="jd-bar" hidden><span></span></span></span></button>' +
    '<section id="sh-job-panel" class="jd-panel" aria-labelledby="sh-job-title" hidden>' +
    tr('<header class="jd-panel-head"><h2 id="sh-job-title">作业进度</h2><span class="jd-summary"></span>', "<header class=\"jd-panel-head\"><h2 id=\"sh-job-title\">Job progress</h2><span class=\"jd-summary\"></span>", "<header class=\"jd-panel-head\"><h2 id=\"sh-job-title\">ジョブの進捗</h2><span class=\"jd-summary\"></span>") +
    tr('<button type="button" class="jd-collapse-btn jd-icon" aria-label="收起作业进度">', "<button type=\"button\" class=\"jd-collapse-btn jd-icon\" aria-label=\"Collapse job progress\">", "<button type=\"button\" class=\"jd-collapse-btn jd-icon\" aria-label=\"ジョブの進捗を折りたたむ\">") + DOWN + '</button></header>' +
    '<div class="jd-list"></div></section>';
  mini = host.querySelector(".jd-dock-mini");
  panel = host.querySelector(".jd-panel");
  list = host.querySelector(".jd-list");
  summary = host.querySelector(".jd-summary");
  collapse = host.querySelector(".jd-collapse-btn");
  mini.addEventListener("click", () => collapseHost(true, true));
  collapse.addEventListener("click", () => collapseHost(false, true));
  host.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape" || !expanded) return;
    ev.stopPropagation();
    if (menu) closeMenu(true);
    else collapseHost(false, true);
  });
  document.addEventListener("pointerdown", (ev) => {
    if (menu && !jobs.get(menu)?.card.contains(ev.target)) closeMenu();
  });
  function refreshLanguage() {
    setText(host.querySelector("#sh-job-title"), tr("作业进度", "Job progress", "ジョブの進捗"));
    collapse.setAttribute("aria-label", tr("收起作业进度", "Collapse job progress", "ジョブの進捗をたたむ"));
    for (const record of jobs.values()) {
      record.ui = describeJob(record.data);
      renderRecord(record);
    }
    refresh();
  }
  subscribeLanguage(refreshLanguage);
  window.addEventListener("languagechange", refreshLanguage);
  window.addEventListener("tg:job_update", (ev) => renderJob(ev.detail));
  window.addEventListener("tg:state_snapshot", (ev) => {
    if (Array.isArray(ev.detail?.jobs)) ev.detail.jobs.forEach(renderJob);
  });
  function updateHeight() {
    document.documentElement.style.setProperty("--job-dock-h", Math.round(host.getBoundingClientRect().height) + "px");
  }
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(updateHeight).observe(host);
  updateHeight();
  sync();
  setInterval(sync, 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) sync(); });
  window.addEventListener("pywebviewready", sync);
}
