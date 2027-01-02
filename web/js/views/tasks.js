import { serviceRoot } from "../browser-session.js";
import { actionToastText } from "./action-toast-locale.js";
import { playInline } from "../ui/inline-player.js";
import { activeLanguage as editorLanguage } from "../i18n.js";
import { t } from "../i18n.js";
// ============================================================
// views/tasks.js — T14 任务库视图（响应式网格↔单列 + 筛选/搜索 +
//                   快捷操作 + 详情弹层 bottom sheet/模态同构）
//
// 归属波次：T14（v2.2 W5 双包 B），替换 T8 占位。所有权恰两文件：
//   web/js/views/tasks.js（本文件）+ web/css/views/tasks.css。
//
// 行为基线（对齐不回归，逐条 文件:行 注明出处；基准只读）：
//   - showTaskListError      app.js:1669-1677（错误可见 + 重试）
//   - renderTasks 列表/过滤   app.js:1679-1735（含 T49 相位恢复 1729-1735）
//   - setTaskFilter          app.js:1737-1746（取值 all/unfinished/done/failed）
//   - resumeSkipped          app.js:1748-1786（resume_task(id,false,true)）
//   - quickResume            app.js:1788-1798（failed 参数语义）
//   - quickDelete            app.js:1800-1811（confirm 逐字）
//   - openSheet/closeSheet   app.js:1825-1862/1863-1869
//   - 2s 轮询                app.js:1873-1896（输入中不重绘）
//   - openSheetEditor        app.js:1898-1900（统一独立编辑器入口）
//   - renderSheet            app.js:1902-1946（状态/计数）
//   - setDetailFilter/条目列表 app.js:1948-2029
//   - 条目动作 dPlay/dStatus/dRemove app.js:2035-2091（confirm 逐字）
//   - 阶段位族               app.js:1246-1261/1729-1735（终态 3s 重渲染）
//
// 组件消费：T10 桶唯一入口 ../ui/index.js（createSegmented/createOverlay/
//   createToaster/createEmptyState/el/append），签名见 t10_contract.md。
// RPC 白名单消费 11 个（45 集合内）：list_tasks / get_task /
//   items_file_info / resume_task / delete_task / open_item_file /
//   set_item / remove_items / edit_task / account_list（T52 选号）/
//   open_editor（T19h 恢复 2.1 独立编辑窗）。
//
// thenable 桥不变量（W4 hard 教训）：bridge.js:69-74 的
//   window.pywebview.api 是 Proxy，任意属性（含 then）访问皆返回 RPC
//   函数——任何 Promise 不得 await/resolve/return 桥对象本身；就绪
//   Promise 只 resolve 布尔（同 new.js ensureApi 现行写法），调用一律
//   同步直调 window.pywebview.api.xxx(...)。
//
// 5A seam 出口（任务书 §5A 授权，与 T11/T12 同款）：filterTasks/
//   taskPct/cardTags/statusLabel/statusClass/detailItemText/
//   filterDetailItems/segCount/resumeButton/classifyResumeAck/
//   isTerminalPhase/restorablePhase 十二个纯函数 + STATUS_LABEL 常量
//   额外命名导出，仅供测试消费；本模块顶层零 DOM/window 访问。
//
// 范围外（本波不实现不预埋，报告 deviations 登记）：
//   - T52 任务级选号分段（task-acct/acct-seg-host，app.js:1713-1717）
//     ——新壳账号区后续波次承接；
//   - guardRestricted 受限拦截（app.js:1749/1759 登录墙语义）——新壳
//     登录态视图级联后续波次；
//   - sheet 编辑态表单/批量条目管理/目录按钮/删除任务按钮（T16 编辑器
//     波次，本波仅"编辑任务"入口按钮深链跳转）。
// ============================================================

import {
  el, append, createSegmented, createOverlay, createToaster, createEmptyState,
} from "../ui/index.js";
import { t as translateUi } from "../i18n.js";
import { taskViewText as local, taskStatusText } from "./task-view-locale.js";
import { createItemMedia } from "../item-media.js";
// T17 手势增量：边缘返回、滑动托盘与输入聚焦保持。
import {
  attachEdgeBack, attachSwipeActions, attachFocusKeep, trayFromButtons,
} from "../gestures.js";

export const path = "tasks";

export const title = "任务库 - TG 视频下载器";
export const localizedTitle = () => local(title);

const DETAIL_PAGE_SIZE = 80;

export function detailPageWindow(total, page = 0, pageSize = DETAIL_PAGE_SIZE) {
  const size = Math.max(1, Math.floor(Number(pageSize) || DETAIL_PAGE_SIZE));
  const count = Math.max(0, Math.floor(Number(total) || 0));
  const lastPage = Math.max(0, Math.ceil(count / size) - 1);
  const currentPage = Math.max(0, Math.min(lastPage, Math.floor(Number(page) || 0)));
  const offset = currentPage * size;
  return {
    page: currentPage,
    lastPage,
    offset,
    end: Math.min(offset + size, count),
    caption: count ? `${offset + 1}–${Math.min(offset + size, count)} / ${count}` : "",
  };
}

export function detailRowSignature(item, fileInfo, expanded, headless) {
  const row = item && typeof item === "object"
    ? Object.keys(item).sort().reduce(function (out, key) {
        out[key] = item[key];
        return out;
      }, {})
    : item;
  return JSON.stringify([row, !!fileInfo?.exists, !!fileInfo?.partial, !!expanded, !!headless]);
}

export function rowsToReplace(previousRows, nextRows) {
  const nextKeys = new Set(nextRows.map(row => row.key));
  const replacements = [];
  for (let i = 0; i < nextRows.length; i++) {
    const was = previousRows[i];
    if (!was || was.key !== nextRows[i].key || was.signature !== nextRows[i].signature) {
      replacements.push(i);
    }
  }
  const removals = [];
  for (let i = 0; i < previousRows.length; i++) {
    if (i >= nextRows.length || !nextKeys.has(previousRows[i].key)) removals.push(i);
  }
  return { replacements, removals };
}

export function detailPageKeys(items, filter, q, page = 0) {
  const rows = filterDetailItems(items, filter, q);
  const window = detailPageWindow(rows.length, page);
  return rows.slice(window.offset, window.end)
    .map(item => keyOf(item.src || "频道", item.msg));
}

export async function readDetailFileInfo(api, taskId, keys) {
  const selected = Array.from(new Set((Array.isArray(keys) ? keys : []).filter(Boolean)))
    .slice(0, DETAIL_PAGE_SIZE);
  if (!selected.length) return { ok: true, items: {} };
  return api.items_file_info(taskId, selected);
}

export function acceptFileInfoResponse(queryId, latestQueryId, taskCurrent, scopeCurrent) {
  return queryId === latestQueryId && !!taskCurrent && !!scopeCurrent;
}

// ============================================================
// 常量（照搬旧壳语义，出处就近注明）
// ============================================================

// 状态中文映射（app.js:1954-1957 逐字）
export const STATUS_LABEL = {
  done: "完成", exists: "完成", pending: "未下载",
  failed: "失败", skipped: "跳过",
};

// 详情状态分段标签（index.html:436-440 data-label 同文）
const SEG_LABELS = { all: "全部", done: "已完成", pending: "未下载", failed: "失败", skipped: "跳过" };

// ============================================================
// S1 filterTasks — 列表搜索 + 筛选纯函数（app.js:1687-1692）
// q 匹配体 = (channel_title + channel).toLowerCase()（拼接体，无 @）；
// filter：unfinished → pending+failed>0；done → pending+failed===0；
//         failed → failed>0；all → 不筛。零改输入，返回新数组。
// ============================================================
export function filterTasks(tasks, q, filter) {
  const list = Array.isArray(tasks) ? tasks : [];
  const s = String(q == null ? "" : q).trim().toLowerCase();
  let rows = list;
  if (s) {
    rows = rows.filter(function (t) {
      const a = t || {};
      return String(String(a.channel_title == null ? "" : a.channel_title) +
        String(a.channel == null ? "" : a.channel)).toLowerCase().indexOf(s) >= 0;
    });
  }
  const f = String(filter || "all");
  if (f === "unfinished") {
    rows = rows.filter(function (t) { const a = t || {}; return (a.pending || 0) + (a.failed || 0) > 0; });
  } else if (f === "done") {
    rows = rows.filter(function (t) { const a = t || {}; return (a.pending || 0) + (a.failed || 0) === 0; });
  } else if (f === "failed") {
    rows = rows.filter(function (t) { return (t && t.failed ? t.failed : 0) > 0; });
  }
  return rows.slice();
}

// ============================================================
// S2 taskPct / cardTags — 进度百分比与卡片标签（app.js:1700-1710）
// pct = total ? Math.round(finished*100/total) : 0；
// tags：待下 N → 失败 N(fail) → 跳过 N，全零 → [{全部完成}]。
// ============================================================
export function taskPct(finished, total) {
  const t = Number(total) || 0;
  const f = Number(finished) || 0;
  return t ? Math.round(f * 100 / t) : 0;
}

export function cardTags(t) {
  const a = t || {};
  const out = [];
  if (a.pending) out.push({ text: translateUi("qaUi2_33") + a.pending, fail: false });
  if (a.failed) out.push({ text: translateUi("qaUi2_34") + a.failed, fail: true });
  if (a.skipped) out.push({ text: translateUi("qaUi2_35") + a.skipped, fail: false });
  if (!out.length) out.push({ text: translateUi("qaUi2_32"), "data-i18n": "qaUi2_32", fail: false });
  return out;
}

// ============================================================
// S3 statusLabel / statusClass / detailItemText（app.js:1954-1984/2018-2020）
// ============================================================
export function statusLabel(status) {
  return taskStatusText(STATUS_LABEL[status]) || String(status || "");
}

export function statusClass(status) {
  if (status === "done" || status === "exists") return "done";
  if (status === "failed") return "fail";
  if (status === "skipped") return "wait";
  return "run";
}

export function detailItemText(ti) {
  const a = ti || {};
  if (a.error) return local("错误：") + a.error;
  // T19f-F：有消息文字展示原文（2.1 恒显占位「该消息无文字内容」，用户
  // 下载后打开任务详情看不到消息文字）；无文字/旧任务缺字段保留占位逐字
  return String(a.text || "").trim() || local("该消息无文字内容");
}

// ============================================================
// S4 filterDetailItems — 详情条目状态筛选 + 搜索（app.js:1960-1972）
// filter done → done+exists；精确过滤其余；q 匹配 (name + (error||""))
// 小写子串。零改输入。
// ============================================================
export function filterDetailItems(items, filter, q) {
  const list = Array.isArray(items) ? items : [];
  const f = String(filter || "all");
  let rows = list;
  if (f === "done") {
    rows = rows.filter(function (x) { return x && (x.status === "done" || x.status === "exists"); });
  } else if (f !== "all") {
    rows = rows.filter(function (x) { return x && x.status === f; });
  }
  const s = String(q == null ? "" : q).trim().toLowerCase();
  if (s) {
    rows = rows.filter(function (x) {
      const a = x || {};
      return String(String(a.name || "") + String(a.error || "")).toLowerCase().indexOf(s) >= 0;
    });
  }
  return rows.slice();
}

// ============================================================
// S5 segCount / resumeButton — 详情分段计数与继续按钮（app.js:1917-1930）
// ============================================================
export function segCount(filter, counts) {
  const c = counts || {};
  const f = String(filter || "all");
  if (f === "done") return c.finished || 0;
  if (f === "pending") return c.pending || 0;
  if (f === "failed") return c.failed || 0;
  if (f === "skipped") return c.skipped || 0;
  return c.total || 0;
}

export function resumeButton(counts) {
  const c = counts || {};
  const pending = c.pending || 0;
  const failed = c.failed || 0;
  return {
    text: pending > 0 ? local("继续下载") : local("重试失败"),   // app.js:1928
    disabled: !(pending + failed > 0),             // app.js:1929
  };
}

// ============================================================
// S6 classifyResumeAck — resume_task 返回三分支
// （app.js:1777/1781、1795、2317：ok；error 含"已在下载"= 宽松成功；
//   其余 error，兜底文案对齐 resumeSkipped 的"操作未生效"）
// ============================================================
export function classifyResumeAck(r) {
  if (r && r.ok) return { kind: "ok" };
  if (r && typeof r.error === "string" && r.error.indexOf("已在下载") >= 0) return { kind: "already" };
  return { kind: "error", error: (r && r.error) || local("操作未生效") };
}

export function resumeRequestError(error) {
  if (error?.code === "timeout") {
    return "\u672a\u6536\u5230\u670d\u52a1\u5668\u786e\u8ba4\uff0c\u8bf7\u5148\u5230\u300c\u4e0b\u8f7d\u4e2d\u300d\u67e5\u770b\u4efb\u52a1\u662f\u5426\u5df2\u542f\u52a8\u3002";
  }
  if (error?.code === "network_error") {
    return "\u7f51\u7edc\u8fde\u63a5\u4e2d\u65ad\uff0c\u8bf7\u5148\u786e\u8ba4\u4efb\u52a1\u662f\u5426\u5df2\u542f\u52a8\u3002";
  }
  return "\u8bf7\u68c0\u67e5\u670d\u52a1\u8fde\u63a5\u540e\u518d\u8bd5\u3002";
}

// ============================================================
// S7 阶段位族（app.js:1254 终态集；1729-1732 恢复口径）
// ============================================================
export function isTerminalPhase(phase) {
  const p = String(phase || "");
  return p === "done" || p === "aborted" || p === "error";
}

export function restorablePhase(p) {
  if (!p || !p.phase) return false;
  return !isTerminalPhase(p.phase);
}

// ============================================================
// 内部工具（非导出；语义与旧壳等价）
// ============================================================

// 体积人性化（app.js:13-19 human 逐行同义）
function human(n) {
  n = Number(n) || 0;
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toFixed(n >= 100 || i === 0 ? 0 : 1) + " " + u[i];
}

export function formatTaskSize(doneBytes, totalBytes) {
  const total = Number(totalBytes) || 0;
  if (total <= 0) return "";
  const done = Math.max(0, Number(doneBytes) || 0);
  return human(done) + " / " + human(total);
}

// 条目键（app.js:29 keyOf 同义；SRC_CHANNEL="频道" tg_video_dl.py:623）
function keyOf(src, mid) {
  return (src || "频道") + "|" + mid;
}

// 导航：优先新壳 router 探针，降级 hash（同 new.js 范式）
function navigate(p) {
  if (typeof window !== "undefined" && window.__t8router &&
      typeof window.__t8router.navigate === "function") {
    window.__t8router.navigate(p);
  } else if (typeof location !== "undefined") {
    location.hash = "#" + p;
  }
}

// 按钮忙态（app.js:33-50 withBusy 同义：disabled + 文案换 + is-busy 类，
// finally 恢复；消费方 catch 决定反馈）。返回恢复函数。
function busyOn(btn, busyText) {
  if (!btn) return function () {};
  const old = btn.textContent;
  btn.dataset.busy = "1";
  btn.disabled = true;
  btn.classList.add("is-busy");
  if (busyText != null) btn.textContent = busyText;
  return function () {
    delete btn.dataset.busy;
    btn.disabled = false;
    btn.classList.remove("is-busy");
    btn.textContent = old;
  };
}

// ============================================================
// RPC 桥（唯一通道 window.pywebview.api；pywebviewready 等就绪）
// 就绪 Promise 只 resolve 布尔；调用点同步直调——绝不
// await/resolve/return 桥对象本身（thenable 桥不变量，见文件头）。
// ============================================================
function bridgeReady() {
  return !!(typeof window !== "undefined" &&
    window.pywebview && window.pywebview.api);
}

let apiReadyP = null;

function ensureApi() {
  if (bridgeReady()) {
    return Promise.resolve(true);   // 布尔；绝不 resolve 桥对象
  }
  if (!apiReadyP) {
    // The sidebar shares this read even after the task view unmounts.
    // Keep one listener until the bridge responds, then allow a fresh wait.
    apiReadyP = new Promise(function (resolve) {
      window.addEventListener("pywebviewready", function () {
        apiReadyP = null;
        resolve(bridgeReady());     // 布尔；绝不 resolve 桥对象
      }, { once: true });
    });
  }
  return apiReadyP;
}

let toaster = null;
function toast(type, text, detail, textKey, detailKey) {
  if (!toaster) toaster = createToaster({ max: 5 });
  toaster.show({ type: type, text: actionToastText(text), detail: actionToastText(detail), textKey, detailKey });
}

// ============================================================
// 视图状态（模块级闭包；keep-alive 下跨进入保留）
// ============================================================
let cached = null;
let refs = null;
let taskFilter = "all";               // app.js 任务库筛选（index.html:191 默认 all）
let tasksCache = [];                  // 最近一次 list_tasks 结果（阶段位恢复不依赖）
let dlPhaseByTask = new Map();        // task_id -> {phase, detail}（app.js:1234）
let taskPhaseTimers = new Map();      // task_id -> timeout id（app.js:1236 防重入）
let listBound = false;                // window tg:dl_phase 监听挂载标志
let dlPhaseHandler = null;            // 解包包装后的监听引用（解绑用）
let sheetOv = null;                   // 详情弹层实例（懒建档复用）
let confirmOv = null;                 // 确认弹层（一次一档）
let sheet = {                         // 详情面板状态（app.js:1816-1820）
  taskId: null, task: null, counts: null,
  filter: "all", q: "", expanded: new Set(), files: {},
  detailPage: 0, detailLastPage: 0, detailScope: null, detailWindow: null, visibleKeys: [],
};
let detailSeg = null;                 // 详情状态分段组件实例
let sheetPollId = null;               // 2s 轮询句柄（app.js:1872）
let detailExplicitRead = 0;
let detailReadSerial = 0;
let detailReadTimer = null;
let fileInfoRequestId = 0;            // 当前页文件状态查询代次
const resumeBusy = new Set();         // resumeSkipped 防重键（resumeskip:<tid>）
let skipNextCloseRefresh = false;     // 下次关闭跳过刷新（sheetResume 成功路径 = closeSheetNoRefresh 语义）

function cancelDetailRead() {
  detailReadSerial++;
  detailExplicitRead = 0;
  if (detailReadTimer != null) clearTimeout(detailReadTimer);
  detailReadTimer = null;
}

function cancelDetailFileRefresh() {
  fileInfoRequestId++;
}

// 详情分段 五项（创建一次；renderSheet 只更新 label 计数与 active）
function detailSegItems() {
  return [
    { value: "all", label: local("全部 0") },
    { value: "done", label: local("已完成 0") },
    { value: "pending", label: local("未下载 0") },
    { value: "failed", label: local("失败 0") },
    { value: "skipped", label: local("跳过 0") },
  ];
}

// ============================================================
// mount / onEnter / onLeave（T8 契约 §1）
// ============================================================
export function mount() {
  if (cached) return cached;
  try {
    cached = buildDom();
  } catch (e) {
    // mount 自捕获（任务书 §1.5）：失败返回降级元素，rejected Promise
    // 不得进 router mounts 缓存——本路径同步返回可用空态元素。
    console.error("[T14] tasks 视图构建失败：", e);
    cached = el("div", { class: "vw-tasks" }, [
      createEmptyState({
        icon: "⚠", title: local("任务库暂不可用"), hint: local("视图初始化失败，可刷新页面重试。"),
      }).el,
    ]);
  }
  return cached;
}

export function onEnter(params) {
  if (cached && refs) {
    bindList();
    attachGestures();   // T17 手势增量（幂等）
    loadTasks();   // 旧壳 switchView("tasks") → renderTasks()（app.js:174）
    const legacyEditorId = params && params.legacyEditorId;
    if (legacyEditorId) void openEditorEntry(legacyEditorId);
  }
}

// T17 手势增量：边缘返回 + 卡片滑动托盘（透传 .tk-act 既有按钮）+ 聚焦保持
let gsDetach = [];
function attachGestures() {
  if (gsDetach.length) return;
  gsDetach = [
    attachEdgeBack(),
    attachSwipeActions(refs.root, {
      itemSel: ".tk-card",
      actions: function (card) { return trayFromButtons(card, ".tk-act"); },
    }),
    attachFocusKeep(refs.root),
  ];
}

export function onLeave() {
  taskRead++;
  sheetRequest++;
  activeSheetRequest = 0;
  cancelDetailRead();
  cancelDetailFileRefresh();
  // 全清理（任务书铁律 5）：详情轮询/弹层/事件/计时器
  if (sheetPollId != null) { clearInterval(sheetPollId); sheetPollId = null; }
  if (sheetOv && sheetOv.isOpen()) {
    // 路由跳转（如编辑入口）时弹层随视图离开销毁（新版 keep-alive 语义）
    sheetOv.destroy();
    sheetOv = null;
    detailSeg = null;
  }
  sheet.taskId = null; sheet.task = null; sheet.counts = null;
  sheet.filter = "all"; sheet.q = "";
  sheet.expanded = new Set(); sheet.files = {};
  sheet.detailPage = 0; sheet.detailLastPage = 0; sheet.detailScope = null; sheet.detailWindow = null; sheet.visibleKeys = [];
  renderedDetailSnapshot = undefined;
  skipNextCloseRefresh = false;
  destroyConfirm();
  resetPhaseTimers();
  unbindList();
  // T17 手势增量对称回收（attach* 均返回 detach）
  for (let i = 0; i < gsDetach.length; i++) gsDetach[i]();
  gsDetach = [];
}

function bindList() {
  if (listBound) return;
  listBound = true;
  // 监听首参是 Event 对象：解包 detail 再进视图逻辑（tg:dl_phase 的
  // detail = params[0]，payload 钉死 {task_id, phase, phase_detail,…}）
  dlPhaseHandler = function (ev) { onDlPhase(ev && ev.detail); };
  window.addEventListener("tg:dl_phase", dlPhaseHandler);
}

function unbindList() {
  if (!listBound) return;
  listBound = false;
  if (dlPhaseHandler) {
    window.removeEventListener("tg:dl_phase", dlPhaseHandler);
    dlPhaseHandler = null;
  }
}

function resetPhaseTimers() {
  taskPhaseTimers.forEach(function (tid) { clearTimeout(tid); });
  taskPhaseTimers.clear();
}

// ============================================================
// DOM 构建（仅 mount 一次执行；顶层与 onEnter 无 DOM 依赖）
// ============================================================
function buildDom() {
  const root = el("div", { class: "vw-tasks" });

  // —— 页头（index.html:182-184）——
  root.append(el("header", { class: "tk-head" }, [
    el("h2", { text: translateUi("skydiveUi0"), "data-i18n": "skydiveUi0" }),
    el("p", { class: "tk-sub", text: translateUi("skydiveUi1"), "data-i18n": "skydiveUi1" }),
  ]));

  // —— 工具条：搜索 + 筛选分段（index.html:185-196）——
  const search = el("input", {
    id: "tk-search", type: "text", class: "tk-input",
    placeholder: translateUi("skydiveUi2"), "data-i18n-placeholder": "skydiveUi2", autocomplete: "off",
    oninput: function () { loadTasks({filterOnly:true}); },
  });
  const filterSeg = createSegmented([
    { value: "all", label: translateUi("qaUi2_27"), labelKey: "qaUi2_27" },
    { value: "unfinished", label: translateUi("qaUi2_28"), labelKey: "qaUi2_28" },
    { value: "done", label: translateUi("qaUi2_29"), labelKey: "qaUi2_29" },
    { value: "failed", label: translateUi("qaUi2_30"), labelKey: "qaUi2_30" },
  ], {
    value: "all", ariaLabel: "任务筛选",
    onChange: function (v) { setTaskFilter(v); },  // app.js:1737-1742
  });
  root.append(el("div", { class: "tk-toolbar" }, [
    el("div", { class: "tk-search" }, [
      el("span", { class: "tk-search-ico", "aria-hidden": "true", text: "⌕" }),
      search,
    ]),
    filterSeg.el,
    el("label", { class: "tk-sr-only", for: "tk-search", text: translateUi("skydiveUi3"), "data-i18n": "skydiveUi3" }),
  ]));

  // —— 列表区（网格容器，空态/错误态就地换装）——
  const grid = el("div", { class: "tk-grid", role: "list", "aria-label": translateUi("skydiveUi4"), "data-i18n-aria": "skydiveUi4" });
  root.append(grid);

  refs = { root: root, search: search, filterSeg: filterSeg, grid: grid };
  return root;
}

// ============================================================
// 列表加载与渲染（app.js:1679-1735 renderTasks 等价）
// ============================================================
let taskSummaryRequest = null;
let queuedTaskSummary = null;
let taskRead = 0;
let gridLanguage = null;

export function readTaskSummaries({ afterPending = false } = {}) {
  // A mutation or re-entry must not consume a pre-mutation result. Until
  // the next read starts, filters and the drawer share that one pending read.
  if (queuedTaskSummary) return queuedTaskSummary;
  if (taskSummaryRequest) {
    if (!afterPending) return taskSummaryRequest;
    const refresh = () => {
      queuedTaskSummary = null;
      return readTaskSummaries();
    };
    queuedTaskSummary = taskSummaryRequest.then(refresh, refresh);
    return queuedTaskSummary;
  }
  taskSummaryRequest = ensureApi().then(async function (ready) {
    if (!ready) throw new Error("bridge not ready");
    const tasks = await window.pywebview.api.list_tasks();
    if (!Array.isArray(tasks) || tasks.some(row => typeof row?.id !== "string" || !row.id.trim())) {
      throw Object.assign(new Error(t("taskListInvalid")), { localizedInvalidTaskList: true });
    }
    return tasks;
  }).finally(function () { taskSummaryRequest = null; });
  return taskSummaryRequest;
}

async function loadTasks({filterOnly=false}={}) {
  if (!refs) return;
  const request=++taskRead;
  let tasks;
  try {
    tasks = await readTaskSummaries({ afterPending: !filterOnly });
  } catch (e) {
    if (request===taskRead) showTaskListError(e);
    return;
  }
  if (request!==taskRead) return;
  const previous=filterOnly && gridLanguage===editorLanguage() ? tasksCache : null;
  tasksCache = tasks;
  renderTasks(previous);
  // A single actual task-list read also supplies the visible recent sidebar.
  window.dispatchEvent(new CustomEvent("tg:task_summaries", { detail: tasks }));
}

// Reuse only cards whose entire server summary is unchanged. The grid owns
// the visible cards. Filtered-out cards have no second cache or listeners here.
function reconcileCards(previous,rows) {
  const grid=refs.grid;
  if (!previous || !grid.firstElementChild?.classList.contains("tk-card")) return false;
  const old=new Map(previous.map(t=>[t.id,t]));
  const next=new Map(rows.map(t=>[t.id,t]));
  if (old.size!==previous.length || next.size!==rows.length ||
      rows.some(t=>typeof t.id!=="string" || !t.id)) return false;
  const kept=new Map();
  for (const card of Array.from(grid.children)) {
    const id=card.dataset.tid;
    const was=old.get(id), now=next.get(id);
    if (was && now && JSON.stringify(was)===JSON.stringify(now)) kept.set(id,card);
    else card.remove();
  }
  let cursor=grid.firstElementChild;
  for (const task of rows) {
    const card=kept.get(task.id) || buildCard(task);
    if (card===cursor) cursor=cursor.nextElementSibling;
    else grid.insertBefore(card,cursor);
  }
  return true;
}

function renderTasks(previous=null) {
  if (!refs) return;
  const rows = filterTasks(tasksCache, refs.search.value, taskFilter);
  // T52：t.acct 种子（app.js:1694-1696；会话内手动值优先不被覆盖）
  for (let i = 0; i < tasksCache.length; i++) {
    const t = tasksCache[i];
    if (t.acct && !taskAcct.has(t.id)) taskAcct.set(t.id, t.acct);
  }
  ensureAcctAlts();
  gridLanguage=editorLanguage();
  if (!rows.length) {
    clearGrid();
    // 空态（index.html:198-200：🗂 没有符合条件的任务）
    refs.grid.append(createEmptyState({
      icon: "🗂", title: translateUi("skydiveUi5"), "data-i18n-title": "skydiveUi5", hint: null,
    }).el);
    return;
  }
  const reused=reconcileCards(previous,rows);
  if (!reused) {
    clearGrid();
    for (let i = 0; i < rows.length; i++) appendCard(rows[i]);
  }
  // T49：重建后恢复仍在进行中的阶段位（app.js:1729-1735；终态不复活）
  refs.grid.querySelectorAll(".tk-card").forEach(function (card) {
    const ph = dlPhaseByTask.get(card.dataset.tid);
    if (ph && restorablePhase(ph)) updateTaskPhaseCard(card, ph.phase, ph.detail);
    else if (reused) {
      const phase=card.querySelector(".tk-phase");
      if (phase && !phase.hidden) phase.hidden=true;
    }
  });
}

function clearGrid() {
  while (refs.grid.firstChild) refs.grid.removeChild(refs.grid.firstChild);
}

function appendCard(t) {
  refs.grid.append(buildCard(t));
}

// 任务卡（app.js:1699-1724 结构等价）
// T52 任务级选号（app.js:1713-1717 + TgAccounts app.js:3584-3637）：
// acct_pref 会话映射（t.acct 种子，手动值优先）；换值下发 edit_task(tid,{acct_pref})，
// 被拒/异常静默回退（2.1 console.debug 口径，不弹错误）
const taskAcct = new Map();     // tid -> "main"|altId|"auto"
let acctAlts = null;            // 小号清单（account_list 懒拉；null=未知，[]=无）
let acctAltsLoading = false;

function acctSegItems() {
  const items = [{ value: "main", label: translateUi("skydiveUi73"), labelKey: "skydiveUi73" }];                 // app.js:3579
  if (acctAlts && acctAlts.length) {
    items.push({ value: String(acctAlts[0].id), label: translateUi("skydiveUi74"), labelKey: "skydiveUi74" });   // app.js:3580
  }
  items.push({ value: "auto", label: translateUi("qaUi2_31"), labelKey: "qaUi2_31" });                     // app.js:3581
  return items;
}
const pendingTaskAccounts = new Set();
function accountSavePending(id) {
  if (!pendingTaskAccounts.has(id)) return false;
  toast("info", local("保存中…"), translateUi("skydiveUi11"));
  return true;
}
function renderAcctSeg(host) {
  if (!host) return;
  const tid = host.getAttribute("data-acct-tid") || "";
  const cur = taskAcct.get(tid) || "auto";                          // app.js:3587
  if (host.accountToggle) {
    const choice = acctSegItems().find(item => item.value === cur);
    const label = choice ? choice.label : translateUi("skydiveUi11");
    const saving = pendingTaskAccounts.has(tid);
    host.accountToggle.setAttribute("aria-busy", String(saving));
    host.accountToggle.textContent = saving ? local("保存中…") : label;
    host.accountToggle.setAttribute("aria-label", translateUi("skydiveUi10") + " · " + host.accountToggle.textContent);
  }
  const scroll = el("div", { class: "u-seg-scroll" });
  acctSegItems().forEach(function (it) {
    const on = it.value === cur;
    scroll.append(el("button", {
      class: "u-seg-item" + (on ? " is-active" : ""),
      type: "button", role: "radio", "aria-checked": on ? "true" : "false",
      text: it.label,
      onclick: function (ev) { ev.stopPropagation(); pickAcctSeg(host, tid, it.value); },
    }));
  });
  host.textContent = "";
  host.append(scroll);
}
async function pickAcctSeg(host, tid, value) {
  if (pendingTaskAccounts.has(tid)) return;
  const prev = taskAcct.get(tid) || "auto";
  if (prev === value) return;                                       // app.js:3598
  pendingTaskAccounts.add(tid);
  taskAcct.set(tid, value);
  renderAcctSeg(host);
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    const r = await window.pywebview.api.edit_task(tid, { acct_pref: value });  // app.js:3613
    if (!r || r.ok === false) throw new Error("account preference rejected");
  } catch (e) {
    taskAcct.set(tid, prev);
    toast("error", local("操作未生效"), translateUi("skydiveUi11"));
  } finally {
    pendingTaskAccounts.delete(tid);
    for (const current of document.querySelectorAll(".tk-acct-seg")) {
      if (current.getAttribute("data-acct-tid") === tid) renderAcctSeg(current);
    }
  }
}
function ensureAcctAlts() {
  if (acctAlts !== null || acctAltsLoading) return;
  acctAltsLoading = true;
  ensureApi().then(function (ready) {
    if (!ready) throw new Error("bridge not ready");
    return window.pywebview.api.account_list();
  }).then(function (r) {
    acctAltsLoading = false;
    const list = (r && r.ok && Array.isArray(r.accounts)) ? r.accounts : [];
    acctAlts = list.filter(function (a) {   // settings.js:764-765 小号同口径
      return a && a.id && a.id !== "main" && a.state !== "absent";
    });
    refreshAcctSegs();
  }).catch(function () { acctAltsLoading = false; acctAlts = []; });
}
function refreshAcctSegs() {
  const hosts = document.querySelectorAll(".tk-acct-seg");
  for (let i = 0; i < hosts.length; i++) renderAcctSeg(hosts[i]);
}

function buildCard(t) {
  const pct = taskPct(t.finished, t.total);
  const tags = cardTags(t);
  const tagEls = tags.map(function (g) {
    return el("span", { class: "tk-tag" + (g.fail ? " tk-tag--fail" : "") }, [g.text]);
  });
  // 快捷操作按钮（app.js:1719-1723 条件同款）
  const actions = [];
  if (!t.active && (t.pending || 0) + (t.failed || 0) > 0) {
    actions.push(el("button", {
      class: "u-btn u-btn--primary tk-act", type: "button", text: translateUi("skydiveUi6"), "data-i18n": "skydiveUi6",   // 2.1 .btn.primary.sm（app.js:1719）
      onclick: function (ev) { ev.stopPropagation(); quickResume(t.id, false, ev.currentTarget); },
    }));
  }
  if (!t.active && t.failed) {
    actions.push(el("button", {
      class: "u-btn u-btn--ghost tk-act", type: "button", text: translateUi("skydiveUi7"), "data-i18n": "skydiveUi7",
      onclick: function (ev) { ev.stopPropagation(); quickResume(t.id, true, ev.currentTarget); },
    }));
  }
  if (!t.active && t.skipped) {
    actions.push(el("button", {
      class: "u-btn u-btn--ghost tk-act", type: "button",
      text: translateUi("qaUi2_36") + t.skipped + translateUi("qaUi2_37"),   // app.js:63 resumeSkipLabel(n)
      onclick: function (ev) { ev.stopPropagation(); resumeSkipped(t.id, ev.currentTarget); },
    }));
  }
  actions.push(el("button", {
    class: "u-btn u-btn--ghost tk-act", type: "button", text: translateUi("skydiveUi8"), "data-i18n": "skydiveUi8",
    onclick: function (ev) { ev.stopPropagation(); scanNewTask(t.id, ev.currentTarget); },
  }));
  actions.push(el("button", {
    class: "u-btn u-btn--danger tk-act", type: "button", text: translateUi("skydiveUi9"), "data-i18n": "skydiveUi9",
    onclick: function (ev) { ev.stopPropagation(); quickDelete(t.id, ev.currentTarget); },
  }));

  const accountToggle = el("button", {
    type: "button", class: "tk-acct-toggle", "aria-expanded": "false",
    onclick: function (event) {
      event.stopPropagation();
      const open = event.currentTarget.getAttribute("aria-expanded") !== "true";
      event.currentTarget.setAttribute("aria-expanded", String(open));
    },
  });
  const card = el("div", {
    class: "tk-card",
    dataset: { tid: t.id },
    role: "listitem",
    tabindex: "0",
    "aria-label": String(t.channel_title || "") + translateUi("qaUi2_38"),
    onclick: function () { openSheet(t.id); },     // app.js:1706
    onkeydown: function (e) {
      if (e.target !== e.currentTarget) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openSheet(t.id); }
    },
  }, [
    // 阶段位（app.js:1707 默认 hidden）
    el("div", { class: "tk-phase", "data-phase": "", hidden: true, "aria-live": "polite" }),
    el("h3", { class: "tk-title", text: String(t.channel_title || "") }),
    el("div", { class: "tk-channel", text: "@" + String(t.channel || "") }),
    el("div", { class: "tk-tags" }, tagEls),   // app.js:1701-1704
    el("div", { class: "tk-bar" }, [
      el("div", { class: "tk-fill" + (t.finished === t.total ? " tk-fill--full" : ""), style: { width: pct + "%" } }),
    ]),
    el("div", { class: "tk-stat" }, [
      el("span", {
        text: (t.finished || 0) + "/" + (t.total || 0) + translateUi("qaUi2_39") +
          (formatTaskSize(t.done_bytes, t.total_bytes)
            ? " · " + formatTaskSize(t.done_bytes, t.total_bytes)
            : ""),
      }),
      el("span", { text: String(t.created || "") }),
    ]),
    // T52 任务选号行（app.js:1713-1717：label + 选号段 + note，事件不透传卡片）
    accountToggle,
    el("div", { class: "tk-acct", onclick: function (ev) { ev.stopPropagation(); } }, [
      el("span", { class: "tk-acct-label", text: translateUi("skydiveUi10"), "data-i18n": "skydiveUi10" }),
      (function () {
        const host = el("div", {
          class: "tk-acct-seg u-seg", dataset: { "acct-tid": t.id, "selection-lens": "inline" },
          role: "radiogroup", "aria-label": translateUi("skydiveUi11"), "data-i18n-aria": "skydiveUi11",
        });
        host.accountToggle = accountToggle;
        renderAcctSeg(host);
        return host;
      })(),
      el("span", { class: "tk-acct-note", text: translateUi("skydiveUi12"), "data-i18n": "skydiveUi12" }),
    ]),
    el("div", { class: "tk-actions" }, actions),
  ]);
  return card;
}

// 错误态（app.js:1669-1677 showTaskListError 等价：toast + 内联错误 + 重试）
function showTaskListError(v) {
  toast("error", "", (v && v.message) ? v.message : String(v || ""), "taskListError", v?.localizedInvalidTaskList ? "taskListInvalid" : undefined);
  clearGrid();
  refs.grid.append(el("div", { class: "tk-errblock", role: "alert" }, [
    el("h3", { class: "tk-errtitle", text: t("taskListError"), "data-i18n": "taskListError" }),   // 旧壳 h3 内联文案
    el("p", { class: "tk-errhint", text: t("taskListRetryHint"), "data-i18n": "taskListRetryHint" }),
    el("button", {
      class: "u-btn u-btn--ghost", type: "button", text: t("taskListRetry"), "data-i18n": "taskListRetry",
      onclick: function () { loadTasks(); },   // 旧壳 onclick=renderTasks()
    }),
  ]));
}

// 筛选切换（app.js:1737-1742：置键 + 分段高亮 + renderTasks 重拉；
// 分段高亮由 createSegmented 组件自持，视图侧无需 DOM 对账）
function setTaskFilter(f) {
  taskFilter = f;
  loadTasks({filterOnly:true});
}

// ============================================================
// 阶段位（app.js:1246-1261 updateTaskPhase + 1266-1300 onDlPhase 等价；
// 组头/活跃列表归 T13，本波只做任务库卡片面）
// ============================================================
function updateTaskPhaseCard(card, phase, detail) {
  if (!card) return;
  const elPhase = card.querySelector(".tk-phase");
  if (!elPhase) return;                          // 模板缺位静默跳过（app.js:1248）
  if (!phase) { elPhase.hidden = true; return; }
  elPhase.hidden = false;
  if (elPhase.dataset.phase !== phase) elPhase.dataset.phase = phase;
  if (elPhase.textContent !== detail) elPhase.textContent = detail;
  const tid = card.dataset.tid;
  const term = isTerminalPhase(phase);
  if (term && tid && !taskPhaseTimers.has(tid)) {
    // 终态 3s 后重拉列表（app.js:1255-1259；防重入）
    taskPhaseTimers.set(tid, setTimeout(function () {
      taskPhaseTimers.delete(tid);
      try { loadTasks(); } catch (e) { /* 重拉失败由 showTaskListError 兜底 */ }
    }, 3000));
  }
}

function onDlPhase(detail) {
  if (!detail || typeof detail.task_id !== "string") return;   // app.js:1267
  const p = detail.phase || "";
  const d = detail.phase_detail || "";
  dlPhaseByTask.set(detail.task_id, { phase: p, detail: d });  // app.js:1270
  if (!refs) return;
  const card = refs.grid.querySelector('.tk-card[data-tid="' + String(detail.task_id).replace(/"/g, '\\"') + '"]');
  if (card) updateTaskPhaseCard(card, p, d);                   // app.js:1297-1299
}

// ============================================================
// 快捷操作：quickResume / quickDelete / resumeSkipped
// ============================================================

// app.js:1788-1798 quickResume（failed 参数语义：resume_task(id, failed)）
async function quickResume(id, failed, btn) {
  if (accountSavePending(id)) return;
  const restore = busyOn(btn, failed ? "重试中…" : "继续中…");   // app.js:1792
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.resume_task(id, failed);      // 同步直调
  } catch (e) {
    restore();
    toast("error", "\u65e0\u6cd5\u786e\u8ba4\u4e0b\u8f7d\u662f\u5426\u542f\u52a8", resumeRequestError(e));
    return;
  }
  restore();
  const c = classifyResumeAck(r);
  if (c.kind === "ok" || c.kind === "already") navigate("/active"); // app.js:1795
  else toast("error", c.error);
}

async function scanNewTask(id, btn) {
  if (accountSavePending(id)) return;
  const restore = busyOn(btn, "准备扫新…");
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.scan_prefill(id);
  } catch (e) {
    restore();
    toast("error", "扫新准备失败");
    return;
  }
  if (!r || !r.ok) {
    restore();
    if (r && r.need_login) toast("error", "请先登录 Telegram 账号");
    else if (r && r.busy) toast("error", (r && r.error) || "该频道已有扫新流程正在进行");
    else toast("error", (r && r.error) || "扫新准备失败");
    return;
  }
  window.__tvdScanPrefill = r;
  restore();
  navigate("/new");
}

// app.js:1800-1811 quickDelete（confirm 逐字 → T10 确认弹层承接）
function quickDelete(id, btn) {
  confirmAsk({
    text: translateUi("qaUi2_40"), "data-i18n": "qaUi2_40",   // app.js:1801 逐字
    confirmLabel: "删除", danger: true,
    onConfirm: async function () {
      const restore = busyOn(btn, "删除中…");      // app.js:1804 withBusy
      let r = null;
      try {
        const ready = await ensureApi();
        if (!ready) throw new Error("bridge not ready");
        r = await window.pywebview.api.delete_task(id);          // 同步直调
      } catch (e) {
        restore();
        toast("error", "删除任务失败", (e && e.message) || String(e)); // app.js:1807
        return;
      }
      restore();
      if (!r || !r.ok) {
        toast("error", "删除任务失败", (r && r.error) || "删除未生效"); // app.js:1809
        return;
      }
      loadTasks();                                 // app.js:1810 renderTasks
    },
  });
}

// app.js:1748-1786 resumeSkipped（只拉 skipped：resume_task(id,false,true)；
// 组在线观测/选号等旧壳全局态本波不实现——新壳账号区后续波次）
async function resumeSkipped(id, btn) {
  if (accountSavePending(id)) return;
  if (!id) return;
  const key = "resumeskip:" + id;
  if (resumeBusy.has(key)) return;                 // PendingOps 防重（app.js:1752）
  resumeBusy.add(key);
  const restore = busyOn(btn, "恢复中…");          // app.js:1768 busyText
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.resume_task(id, false, true); // 同步直调 app.js:1772
  } catch (e) {
    resumeBusy.delete(key);
    restore();
    toast("error", "恢复跳过失败", (e && e.message) || String(e)); // app.js:1775
    return;
  }
  resumeBusy.delete(key);
  restore();
  const c = classifyResumeAck(r);
  if (c.kind === "error") {
    toast("error", "恢复跳过失败", c.error);        // app.js:1781
    return;
  }
  navigate("/active");                             // app.js:1785 switchView("active")
}

// ============================================================
// 确认弹层（T10 契约 §4 映射表：confirm → overlay 确认型；
// 遮罩/ESC/✕/取消 = 不执行。danger 主键建议）
// ============================================================
function confirmAsk(spec) {
  const s = spec || {};
  destroyConfirm();
  confirmOv = createOverlay({
    title: s.title || translateUi("qaUi2_41"),
    content: s.text || "",
    form: "modal",
    actions: [
      { key: "ok", label: s.confirmLabel || translateUi("qaUi2_42"), primary: !s.danger, danger: !!s.danger },
      { key: "cancel", label: translateUi("qaUi2_43"), labelKey: "qaUi2_43" },
    ],
    onAction: function (k) {
      if (k === "ok" && typeof s.onConfirm === "function") s.onConfirm();
      // 返回 undefined（非 false）→ 组件自动 close("action")（T10 契约
      // §2.3：onAction 返回 false 才是"阻止自动关闭"）
    },
    ariaLabel: s.title || translateUi("qaUi2_41"),
  });
  document.body.appendChild(confirmOv.el);
  confirmOv.open();
}

function destroyConfirm() {
  if (confirmOv) {
    confirmOv.destroy();
    confirmOv = null;
  }
}

// ============================================================
// 详情弹层（openSheet/closeSheet/轮询/renderSheet/条目全家）
// 桌面 ≥768 居中模态 / 手机 <768 贴底 sheet（createOverlay form:"auto"
// 实时切换，FR-25 新形态；旧壳为右侧滑层 index.html:420，形态差异为
// v2.2 响应式规格授权）
// ============================================================

// app.js:1825-1862 openSheet（get_task → files → 渲染 → 轮询）
let sheetRequest = 0;
let activeSheetRequest = 0;
function panelCurrent(taskId, request) {
  return activeSheetRequest === request && sheet.taskId === taskId && !!sheetOv?.isOpen();
}
export async function openSheet(taskId, isCurrent = () => true) {
  const request = ++sheetRequest;
  cancelDetailRead();
  cancelDetailFileRefresh();
  const current = () => request === sheetRequest && isCurrent();
  const closeCurrentSheet = () => {
    if (activeSheetRequest === request && sheetOv?.isOpen()) sheetOv.close();
  };
  let r;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    const api = window.pywebview.api;
    const setup = Promise.resolve().then(() => api.get_settings()).catch(() => null);
    let settings;
    [r, settings] = await Promise.all([api.get_task(taskId, { page: 0, filter: "all", q: "" }), setup]);
    if (!current()) return;
    sheet.headless = settings?.mode === "headless";
    sheet.inlineMedia = settings?.inline_media === true;
  } catch (e) {
    closeCurrentSheet();
    if (current()) toast("error", local("打开任务详情失败"), (e && e.message) || String(e)); // app.js:1830
    return;
  }
  if (!current()) return;
  if (!r || !r.ok) {
    closeCurrentSheet();
    return toast("error", local("打开任务详情失败"), (r && r.error) || local("任务读取失败")); // app.js:1833
  }
  stopSheetPoll();
  activeSheetRequest = request;
  sheet.taskId = taskId;
  sheet.task = r.task;
  sheet.counts = r.counts;
  sheet.filter = "all"; sheet.q = "";               // app.js:1837
  sheet.detailPage = 0; sheet.detailLastPage = 0; sheet.detailScope = null; sheet.detailWindow = null; sheet.visibleKeys = [];
  sheet.detailWindow = r.detail || null;
  sheet.expanded = new Set();                       // app.js:1838（编辑 sel 不适用本波）
  sheet.files = {};                                 // app.js:1839 切任务清旧文件状态
  ensureSheet();
  resetSheetBody();
  renderSheet();
  sheetOv.open();
  // Render the first page before probing only its file states.
  renderDetailItems();
  startSheetPoll();
  await loadVisibleItemFiles(taskId, request);
}

// 惰性建详情弹层容器（标题/sub 随任务重建，body 内容每次 reset）
function ensureSheet() {
  if (sheetOv) return;
  sheetOv = createOverlay({
    title: "",
    sub: "",
    form: "auto",
    ariaLabel: local("任务详情"),
    onClose: function () { onSheetClosed(); },   // ✕/mask/ESC/action 全路径归一（app.js:1863-1869 closeSheet）
  });
  sheetOv.el.classList.add("tk-sheet-ov");   // T19i：桌面右置滑层/底部常驻样式锚点
  document.body.appendChild(sheetOv.el);
}

// sheet body 内容构建（一次；renderSheet/renderDetailItems 更新数据位）
function resetSheetBody() {
  const body = sheetOv.body;
  while (body.firstChild) body.removeChild(body.firstChild);
  detailSeg = createSegmented(detailSegItems(), {
    value: "all", ariaLabel: local("条目状态筛选"),
    onChange: function (v) { setDetailFilter(v); },   // app.js:1948-1952
  });
  const searchInput = el("input", {
    id: "tk-detail-q", type: "text", class: "tk-input",
    placeholder: local("筛选本任务视频名/消息…"), autocomplete: "off",   // index.html:444
    maxlength: "512",
    oninput: function () { requestDetailScope(120); },  // app.js:444 oninput
  });
  body.append(
    el("div", { class: "tk-sheet" }, [
      el("div", { class: "tk-sprog" }, [
        el("div", { class: "tk-sbar" }, [el("div", { class: "tk-sfill" })]),
        el("div", { class: "tk-scounters" }),
      ]),
      detailSeg.el,
      el("label", { class: "tk-sr-only", for: "tk-detail-q", text: local("筛选本任务视频名") }),
    ]),
    el("div", { class: "tk-ssearch" }, [
      el("span", { class: "tk-search-ico", "aria-hidden": "true", text: "⌕" }),
      searchInput,
    ]),
    el("div", { class: "tk-dpages", role: "navigation", "aria-label": local("任务条目分页"), hidden: true }, [
      ...[["first", "第一页", "«"], ["prev", "上一页", "‹"], ["range", "", ""], ["next", "下一页", "›"], ["last", "最后一页", "»"]]
        .map(([key, label, icon]) => key === "range"
          ? el("span", { class: "tk-drange", role: "status", "aria-live": "polite" })
          : el("button", { class: "u-btn u-btn--ghost tk-page-btn", type: "button", "data-detail-page": key,
              "aria-label": local(label), text: icon,
              onclick: () => moveDetailPage(key) })),
    ]),
    el("div", { class: "tk-dlist", role: "list", "aria-label": local("任务条目") }),
    el("div", { class: "tk-sfoot" }, [
      // 编辑入口（T19h）：open_editor 独立编辑窗（2.1 双窗恢复），
      // 失败回落 router 深链 task/:id/edit
      el("button", {
        class: "u-btn u-btn--ghost", type: "button", text: translateUi("skydiveUi13"), "data-i18n": "skydiveUi13",
        onclick: function () {
          void openEditorEntry(sheet.taskId, { headless: sheet.headless === true });
        },
      }),
      el("button", {
        class: "u-btn u-btn--ghost", type: "button", text: translateUi("skydiveUi8"), "data-i18n": "skydiveUi8",
        onclick: function (ev) {
          if (sheet.taskId) scanNewTask(sheet.taskId, ev.currentTarget);
        },
      }),
      // T19f 补齐 2.1 底栏选项（index.html:474-481 逐序：编辑/目录/继续/
      // 恢复跳过/删除；「完成编辑」钮随 v2.2 路由编辑页形态取消）
      el("button", { class: "u-btn u-btn--ghost", type: "button", text: translateUi("skydiveUi14"), "data-i18n": "skydiveUi14",
        hidden: !!sheet.headless, id: "tk-sheet-folder",
        onclick: function () { sheetOpenFolder(this); } }),   // app.js:2284 sheetOpenFolder
      el("button", { class: "u-btn u-btn--primary", type: "button", id: "tk-sheet-resume", text: translateUi("skydiveUi15"), "data-i18n": "skydiveUi15",
        onclick: function () { sheetResume(this); } }),   // app.js:2299 sheetResume
      el("button", { class: "u-btn u-btn--ghost", type: "button", id: "tk-sheet-skip", text: translateUi("skydiveUi16"), "data-i18n": "skydiveUi16",
        hidden: true,
        onclick: function () { resumeSkipped(sheet.taskId, this); } }),
      el("button", { class: "u-btn u-btn--danger", type: "button", text: translateUi("skydiveUi17"), "data-i18n": "skydiveUi17",
        onclick: function () { sheetDelete(this); } }),   // app.js:2331 sheetDelete
    ])
  );
}

// app.js:1863-1869 closeSheet：停轮询 + 复位 + 刷新列表
// （overlay 全关闭路径经 onClose 归一到此；sheetResume 成功路径置
//   skipNextCloseRefresh 走 closeSheetNoRefresh 不刷语义）
function onSheetClosed() {
  sheetRequest++;
  activeSheetRequest = 0;
  cancelDetailRead();
  cancelDetailFileRefresh();
  stopSheetPoll();
  const skip = skipNextCloseRefresh;
  skipNextCloseRefresh = false;
  sheet.taskId = null;
  if (!skip) loadTasks();               // app.js:1868 renderTasks()
}

// app.js:2299-2321 sheetResume（详情 footer 继续下载；failedOnly 口径）
async function sheetResume(btn) {
  if (accountSavePending(sheet.taskId)) return;
  const c = sheet.counts || {};
  const failedOnly = !(c.pending > 0) && (c.failed || 0) > 0;   // app.js:2301
  const taskId = sheet.taskId;
  if (!taskId || btn?.dataset.busy) return;
  const restore = busyOn(btn, failedOnly ? "重试中…" : "继续中…");
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.resume_task(taskId, failedOnly);  // 直调
  } catch (e) {
    restore();
    toast("error", "\u65e0\u6cd5\u786e\u8ba4\u4e0b\u8f7d\u662f\u5426\u542f\u52a8", resumeRequestError(e));
    return;
  }
  restore();
  const cls = classifyResumeAck(r);
  if (cls.kind === "ok" || cls.kind === "already") {
    skipNextCloseRefresh = true;        // app.js:2318 closeSheetNoRefresh（不刷）
    stopSheetPoll();
    if (sheetOv) sheetOv.close();      // 触发 onClose → onSheetClosed（跳刷新）
    navigate("/active");               // app.js:2319 switchView("active")
  } else {
    toast("error", cls.error);         // app.js:2320 alert 承接
  }
}

// T19f：底栏「目录」（app.js:2281-2298 sheetOpenFolder：等待返回+失败可见
// +函数级锁防重；open_folder(task.folder) 白名单在位）
let sheetFolderBusy = false;
async function sheetOpenFolder(btn) {
  if (sheetFolderBusy) return;
  sheetFolderBusy = true;
  const restore = busyOn(btn, "打开中…");
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.open_folder(sheet.task && sheet.task.folder);
  } catch (e) {
    restore(); sheetFolderBusy = false;
    return toast("error", "打开目录失败", (e && e.message) || String(e));
  }
  restore(); sheetFolderBusy = false;
  if (!r || !r.ok) {
    toast("error", "打开目录失败", (r && r.error) || "目录不存在或无法打开");
  }
}

// T19f：底栏「删除任务」（app.js:2328-2349 sheetDelete：confirm 流程+失败
// 可见+锁防重；成功才关滑层回任务库——close 触发 onSheetClosed 刷列表）
let sheetDeleteBusy = false;
function sheetDelete(btn) {
  confirmAsk({
    title: translateUi("skydiveUi17"), "data-i18n-title": "skydiveUi17",
    text: translateUi("qaUi2_44"), "data-i18n": "qaUi2_44",   // app.js:2332 逐字
    confirmLabel: "删除",
    danger: true,
    onConfirm: async function () {
      if (sheetDeleteBusy) return;
      sheetDeleteBusy = true;
      const restore = busyOn(btn, "删除中…");
      let r = null;
      try {
        const ready = await ensureApi();
        if (!ready) throw new Error("bridge not ready");
        r = await window.pywebview.api.delete_task(sheet.taskId);
      } catch (e) {
        restore(); sheetDeleteBusy = false;
        return toast("error", "删除任务失败", (e && e.message) || String(e));
      }
      restore(); sheetDeleteBusy = false;
      if (!r || !r.ok) {
        return toast("error", "删除任务失败", (r && r.error) || "删除未生效");
      }
      if (sheetOv) sheetOv.close();    // onClose → onSheetClosed → loadTasks
    },
  });
}

// app.js:1873-1896 2s 轮询：下载中的条目状态即时一致；输入中不重绘
function startSheetPoll() {
  stopSheetPoll();
  const taskId = sheet.taskId, request = activeSheetRequest;
  let inFlight = false;
  sheetPollId = setInterval(async function () {
    if (inFlight || !panelCurrent(taskId, request)) return;
    inFlight = true;
    try {
      if (detailReadTimer != null || document.activeElement === document.getElementById("tk-detail-q")) return;
      await readPanelPage(taskId, request, { quiet: true });
    } catch (e) { /* A future tick will recover a transient error. */ }
    finally { inFlight = false; }
  }, 2000);
}

function stopSheetPoll() {
  if (sheetPollId != null) {
    clearInterval(sheetPollId);
    sheetPollId = null;
  }
}

// app.js:1902-1946 renderSheet（状态/计数/footer 按钮面）
function renderSheet() {
  if (!sheetOv || !sheet.task || !sheet.counts) return;
  const t = sheet.task;
  const c = sheet.counts;
  // 标题/sub（app.js:1904-1906）
  const titleEl = sheetOv.el.querySelector(".u-overlay-title");
  const subEl = sheetOv.el.querySelector(".u-overlay-sub");
  if (titleEl) titleEl.textContent = t.channel_title;
  if (subEl) { subEl.textContent = "@" + t.channel + local(" · 创建 ") + t.created; subEl.hidden = false; }
  // 进度（app.js:1907-1908）
  const pct = c.total ? Math.round(c.finished * 100 / c.total) : 0;
  const fill = sheetOv.body.querySelector(".tk-sfill");
  if (fill) fill.style.width = pct + "%";
  // 计数（app.js:1909-1914：`<b>N</b> 完成 …共 <b>N</b>`——数字粗体）
  const cntBox = sheetOv.body.querySelector(".tk-scounters");
  if (cntBox) {
    while (cntBox.firstChild) cntBox.removeChild(cntBox.firstChild);
    const bits = [
      [c.finished, local(" 完成")], [c.pending, local(" 未下")], [c.failed, local(" 失败")],
      [c.skipped, local(" 跳过")],
    ];
    for (let i = 0; i < bits.length; i++) {
      const b = bits[i];
      cntBox.append(el("span", {}, [
        el("b", { text: String(b[0] == null ? 0 : b[0]) }), b[1],
      ]));
    }
    cntBox.append(el("span", {}, [local("共 "), el("b", { text: String(c.total == null ? 0 : c.total) })]));
    const sizeText = formatTaskSize(c.done_bytes, c.total_bytes);
    if (sizeText) {
      cntBox.append(el("span", { class: "tk-scounters-size" }, [el("b", { text: sizeText })]));
    }
  }
  // 状态分段计数（app.js:1915-1923：label + N，active 随 filter）
  if (detailSeg) {
    const segEl = detailSeg.el;
    segEl.querySelectorAll(".u-seg-item").forEach(function (b) {
      const v = b.dataset.value;
      b.textContent = (taskStatusText(SEG_LABELS[v]) || v) + " " + segCount(v, c);
    });
    detailSeg.set(sheet.filter, {});
  }
  // footer 按钮（app.js:1926-1946）
  const rb = resumeButton(c);
  const resumeBtn = sheetOv.body.querySelector("#tk-sheet-resume");
  if (resumeBtn) resumeBtn.hidden = t.active === true;
  if (resumeBtn && !resumeBtn.dataset.busy) {
    // Polling may refresh counts, but must not unlock an outstanding RPC.
    resumeBtn.textContent = rb.text;
    resumeBtn.disabled = rb.disabled;
    resumeBtn.classList.toggle("is-dim", rb.disabled);   // 旧壳 opacity:.4 语义
  }
  const skipBtn = sheetOv.body.querySelector("#tk-sheet-skip");
  if (skipBtn) {
    skipBtn.hidden = t.active === true || !(c.skipped > 0);                  // app.js:1936（编辑态本波无）
    skipBtn.textContent = local("恢复跳过 ") + (c.skipped || 0) + local(" 个");  // app.js:1945
  }
}

// app.js:1948-1952 setDetailFilter
function setDetailFilter(st) {
  if (sheet.filter === st) return;
  sheet.filter = st;
  requestDetailScope(0);
}

// app.js:1959-2025 renderDetailItems（状态/搜索过滤 + 行构建 + 展开）
let renderedDetailSnapshot;

function moveDetailPage(direction) {
  const list = sheetOv?.body.querySelector(".tk-dlist");
  if (!list || !panelCurrent(sheet.taskId, activeSheetRequest)) return;
  const last = sheet.detailLastPage;
  const target = direction === "first" ? 0 : direction === "last" ? last
    : Math.max(0, Math.min(last, sheet.detailPage + (direction === "next" ? 1 : -1)));
  if (target === sheet.detailPage) return;
  if (list.inert) return;
  cancelDetailFileRefresh();
  list.inert = true;
  list.setAttribute("aria-busy", "true");
  void readPanelPage(sheet.taskId, activeSheetRequest, { page: target, resetScroll: true });
}

async function loadVisibleItemFiles(taskId, request) {
  const queryId = ++fileInfoRequestId;
  const keys = sheet.visibleKeys.slice(0, DETAIL_PAGE_SIZE);
  if (!keys.length) return;
  const scope = JSON.stringify(keys);
  let fr = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    if (!panelCurrent(taskId, request)) return;
    fr = await readDetailFileInfo(window.pywebview.api, taskId, keys);
  } catch (e) {
    const scopeCurrent = JSON.stringify(sheet.visibleKeys.slice(0, DETAIL_PAGE_SIZE)) === scope;
    if (!acceptFileInfoResponse(queryId, fileInfoRequestId, panelCurrent(taskId, request), scopeCurrent)) return;
    toast("error", local("读取条目文件状态失败"), (e && e.message) || String(e));   // app.js:1855
    return;
  }
  const scopeCurrent = JSON.stringify(sheet.visibleKeys.slice(0, DETAIL_PAGE_SIZE)) === scope;
  if (!acceptFileInfoResponse(queryId, fileInfoRequestId, panelCurrent(taskId, request), scopeCurrent)) return;
  if (fr && fr.ok) {
    const incoming = fr.items || {};
    const next = Object.assign({}, sheet.files);
    for (const key of keys) {
      const info = incoming[key];
      if (info && typeof info.exists === "boolean") {
        next[key] = { exists: info.exists, partial: !!info.partial };
      } else {
        delete next[key];
      }
    }
    sheet.files = next;
    renderDetailItems();
  } else if (fr) {
    toast("error", local("读取条目文件状态失败"), fr.error || local("读取失败"));   // app.js:1858
  }
}

function renderDetailItems() {
  if (!sheetOv || !sheet.task) return;
  const list = sheetOv.body.querySelector(".tk-dlist");
  if (!list) return;
  const items = Array.isArray(sheet.task.items) ? sheet.task.items : [];
  const rows = sheet.detailWindow ? items : filterDetailItems(items, sheet.filter, sheet.q);
  const scope = JSON.stringify([sheet.filter, sheet.q]);
  if (sheet.detailScope !== scope) {
    sheet.detailScope = scope;
    sheet.detailPage = 0;
    list.scrollTop = 0;
  }
  renderedDetailSnapshot = JSON.stringify([sheet.task, sheet.counts, sheet.detailWindow || undefined]);
  const total = sheet.detailWindow?.total ?? rows.length;
  const page = detailPageWindow(total, sheet.detailWindow?.page ?? sheet.detailPage);
  sheet.detailPage = page.page;
  sheet.detailLastPage = page.lastPage;
  const offset = page.offset;
  const end = page.end;
  const bar = sheetOv.body.querySelector(".tk-dpages");
  if (bar) {
    bar.hidden = total <= DETAIL_PAGE_SIZE;
    const range = bar.querySelector(".tk-drange");
    const caption = page.caption;
    if (range.textContent !== caption) range.textContent = caption;
    for (const btn of bar.querySelectorAll("button")) {
      const left = ["first", "prev"].includes(btn.dataset.detailPage);
      btn.setAttribute("aria-disabled", String(left ? sheet.detailPage === 0 : sheet.detailPage === sheet.detailLastPage));
      btn.tabIndex = (left ? sheet.detailPage === 0 : sheet.detailPage === sheet.detailLastPage) ? -1 : 0;
    }
  }
  const old = Array.from(list.children).filter(row => row.classList.contains("tk-ditem"));
  const selected = sheet.detailWindow ? rows : rows.slice(offset, end);
  sheet.visibleKeys = selected.map(item => keyOf(item.src || "频道", item.msg));
  if (!selected.length) {
    if (!list.firstElementChild || list.firstElementChild.classList.contains("tk-ditem"))
      list.replaceChildren(createEmptyState({ icon: "⌕", title: local("没有符合条件的条目"), hint: null }).el);
    return;
  }
  const scrollTop = list.scrollTop;
  const nextRows = selected.map(function (ti) {
    const key = keyOf(ti.src || "频道", ti.msg);
    return {
      key,
      signature: detailRowSignature(ti, sheet.files[key], sheet.expanded.has(key), sheet.headless),
    };
  });
  const previousRows = old.map(row => ({ key: row.dataset.rowKey, signature: row.dataset.renderKey }));
  const changes = rowsToReplace(previousRows, nextRows);
  const changedAt = new Set(changes.replacements);
  for (let i = 0; i < selected.length; i++) {
    const ti = selected[i];
    const k = keyOf(ti.src || "频道", ti.msg);
    const signature = nextRows[i].signature;
    const was = old[i];
    if (!changedAt.has(i) && was?.dataset.renderKey === signature) continue;
    const row = buildDetailItem(ti);
    row.dataset.renderKey = signature;
    if (was) {
      const buttons = [...was.querySelectorAll("button, [tabindex]")];
      const active = buttons.indexOf(document.activeElement);
      was.replaceWith(row);
      if (active >= 0 && was.dataset.rowKey === k) {
        const current = [...row.querySelectorAll("button, [tabindex]")];
        const same = current.find(btn => btn.getAttribute("title") === buttons[active].getAttribute("title")
          && btn.getAttribute("role") === buttons[active].getAttribute("role"));
        (same || current[0])?.focus({preventScroll:true});
      }
    } else list.append(row);
    row.dataset.rowKey = k;
  }
  for (const index of changes.removals) old[index]?.remove();
  list.scrollTop = scrollTop;
}

// 单条目（app.js:1975-2022 结构等价；编辑复选框本波无 → 浏览态）
function buildDetailItem(ti) {
  const src = ti.src || "频道";
  const k = keyOf(src, ti.msg);
  const f = sheet.files[k] || {};
  const ex = sheet.expanded.has(k);
  const stCls = statusClass(ti.status);
  // 操作面（app.js:1991-2001 浏览态条件）
  const acts = el("div", { class: "tk-dacts" });
  if (f.exists && (!sheet.headless || sheet.inlineMedia)) {
    acts.append(el("button", {
      class: "tk-mact", type: "button", title: local("播放/打开文件"), "aria-label": local("播放/打开文件"),
      text: "▶",
      onclick: function (ev) { ev.stopPropagation(); dPlay(src, ti.msg, ev.currentTarget, ti.name); },
    }));
  }
  if (ti.status === "pending" || ti.status === "failed" || ti.status === "skipped") {
    acts.append(el("button", {
      class: "tk-mact", type: "button", title: local("标记重新下载"), "aria-label": local("标记重新下载"),
      text: "↻",
      onclick: function (ev) { ev.stopPropagation(); dStatus(src, ti.msg, "pending", ev.currentTarget); },
    }));
  }
  if (ti.status !== "skipped") {
    acts.append(el("button", {
      class: "tk-mact", type: "button", title: local("标记跳过"), "aria-label": local("标记跳过"),
      text: "⤼",
      onclick: function (ev) { ev.stopPropagation(); dStatus(src, ti.msg, "skipped", ev.currentTarget); },
    }));
  }
  acts.append(el("button", {
    class: "tk-mact tk-mact--danger", type: "button", title: local("从任务移除"), "aria-label": local("从任务移除"),
    text: "✕",
    onclick: function (ev) { ev.stopPropagation(); dRemove(src, ti.msg, ev.currentTarget); },
  }));

  const ditem = el("div", { class: "tk-ditem" + (ex ? " is-open" : ""), role: "listitem" }, [
    el("div", { class: "tk-dmain" }, [
      createItemMedia(sheet.taskId, ti, !!f.exists && !f.partial),
      el("div", {
        class: "tk-dinfo", role: "button", tabindex: "0",
        "aria-expanded": ex ? "true" : "false",
        "aria-label": local("展开条目详情 ") + String(ti.name || ""),
        onclick: function () { toggleDetailExpand(k); },   // app.js:2026-2029
        onkeydown: function (e) {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggleDetailExpand(k); }
        },
      }, [
        el("div", { class: "tk-dname", text: String(ti.name || "") }),
        el("div", { class: "tk-dsub" }, [
          el("span", { class: "tk-badge tk-badge--" + stCls, text: ti.history_only === true && (ti.status === "done" || ti.status === "exists") ? local("仅记录") : statusLabel(ti.status) }),
          el("span", { text: String(ti.date || "") }),
          el("span", { text: human(ti.size) }),
          el("span", { class: "tk-srctag", text: taskStatusText(src) }),
          f.partial ? el("span", { class: "tk-half", text: local("半成") }) : null,   // app.js:2013
        ]),
      ]),
      acts,
    ]),
    el("div", { class: "tk-dtext", text: detailItemText(ti) }),   // app.js:2018-2020
  ]);
  return ditem;
}

// app.js:2026-2029 toggleDetailExpand
function toggleDetailExpand(k) {
  if (sheet.expanded.has(k)) sheet.expanded.delete(k);
  else sheet.expanded.add(k);
  renderDetailItems();
}

// ============================================================
// 条目动作（app.js:2035-2091：忙态 + 失败可见；confirm 逐字承接）
// ============================================================

// window.open(url, "_blank", "noopener") returns null BY SPEC, so using its
// return value to detect a blocked popup reports "被浏览器拦截" even when the
// tab opened fine. Open without the noopener feature (which keeps the returned
// WindowProxy) and sever opener manually instead - same isolation, but the
// return value is usable.
function openExternal(url) {
  let w = null;
  try {
    w = window.open(url, "_blank");
  } catch (e) {
    return null;
  }
  if (w) {
    try { w.opener = null; } catch (e) {}
  }
  return w;
}

// app.js:2035-2050 dPlay（open_item_file；失败 toast）
async function dPlay(src, mid, btn, filename) {
  const restore = busyOn(btn, null);
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.open_item_file(sheet.taskId, src, mid);   // 直调
  } catch (e) {
    restore();
    toast("error", "打开文件失败", (e && e.message) || String(e));   // app.js:2043
    return;
  }
  restore();
  try {
    if (playInline(r, btn, filename)) return;
  } catch (e) {
    toast("error", "打开文件失败", e.message);
    return;
  }
  // Headless: no server-side desktop to open on, but the file is reachable
  // over HTTP. Hand the URL to the browser so it streams/plays natively.
  if (r && r.headless && r.url) {
    const w = openExternal(r.url);
    if (!w) toast("error", "播放页被浏览器拦截", "请允许本站弹出窗口后重试");
    return;
  }
  if (!r || !r.ok) toast("error", "打开文件失败", (r && r.error) || "文件不存在或无法打开");
}

// app.js:2052-2070 dStatus（set_item → 成功 reloadSheet）
async function dStatus(src, mid, status, btn) {
  const restore = busyOn(btn, null);
  let r = null;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.set_item(sheet.taskId, src, mid, status);   // 直调
  } catch (e) {
    restore();
    toast("error", "标记条目状态失败", (e && e.message) || String(e));   // app.js:2060
    return;
  }
  restore();
  if (!r || !r.ok) {
    toast("error", "标记条目状态失败", (r && r.error) || "操作未生效");   // app.js:2066
    return;
  }
  await reloadSheet();
}

// app.js:2072-2091 dRemove（confirm 逐字 → remove_items → reloadSheet）
function dRemove(src, mid, btn) {
  confirmAsk({
    text: translateUi("qaUi2_45"), "data-i18n": "qaUi2_45",   // app.js:2073 逐字
    confirmLabel: "移除", danger: true,
    onConfirm: async function () {
      const restore = busyOn(btn, null);
      let r = null;
      try {
        const ready = await ensureApi();
        if (!ready) throw new Error("bridge not ready");
        r = await window.pywebview.api.remove_items(sheet.taskId, [{ src: src, mid: mid }]);   // 直调
      } catch (e) {
        restore();
        toast("error", "移除条目失败", (e && e.message) || String(e));   // app.js:2081
        return;
      }
      restore();
      if (!r || !r.ok) {
        toast("error", "移除条目失败", (r && r.error) || "操作未生效");   // app.js:2087
        return;
      }
      await reloadSheet();
    },
  });
}

// app.js:2096-2125 reloadSheet（get_task + files fallback + 双渲染；
// 失败可见但渲染继续，不白屏）
function requestDetailScope(delay) {
  cancelDetailRead();
  cancelDetailFileRefresh();
  const list = sheetOv?.body.querySelector(".tk-dlist");
  if (!list || !panelCurrent(sheet.taskId, activeSheetRequest)) return;
  sheet.q = (document.getElementById("tk-detail-q")?.value || "").trim().toLowerCase().slice(0, 512);
  list.inert = true;
  list.setAttribute("aria-busy", "true");
  const taskId = sheet.taskId, request = activeSheetRequest;
  const fetch = () => {
    detailReadTimer = null;
    void readPanelPage(taskId, request, { page: 0, resetScroll: true });
  };
  if (delay) detailReadTimer = setTimeout(fetch, delay);
  else fetch();
}

async function readPanelPage(taskId, request, options = {}) {
  const { page = sheet.detailPage, quiet = false, resetScroll = false } = options;
  const list = sheetOv?.body.querySelector(".tk-dlist");
  if (!list || !panelCurrent(taskId, request) || (quiet && (list.inert || detailExplicitRead))) return;
  if (!quiet && detailReadTimer != null) return; // User's pending search owns the next read.
  const serial = ++detailReadSerial;
  if (!quiet) detailExplicitRead = serial;
  const query = { page, filter: sheet.filter, q: sheet.q };
  const current = () => serial === detailReadSerial && panelCurrent(taskId, request);
  let applied = false;
  try {
    if (!await ensureApi()) throw new Error(local("任务读取失败"));
    if (!current()) return;
    const r = await window.pywebview.api.get_task(taskId, query);
    if (!current()) return;
    if (!r?.ok) throw new Error(r?.error || local("任务读取失败"));
    if (r.detail && (r.detail.filter !== query.filter || r.detail.q !== query.q ||
        !Array.isArray(r.task?.items) || r.task.items.length > DETAIL_PAGE_SIZE)) {
      throw new Error(local("任务读取失败"));
    }
    const snapshot = JSON.stringify([r.task, r.counts, r.detail]);
    if (quiet && renderedDetailSnapshot === snapshot) return;
    const keysBefore = JSON.stringify(sheet.visibleKeys);
    sheet.task = r.task;
    sheet.counts = r.counts;
    sheet.detailWindow = r.detail || null;
    sheet.detailPage = r.detail?.page ?? query.page;
    if (resetScroll) list.scrollTop = 0;
    renderSheet();
    renderDetailItems();
    applied = true;
    if (!quiet || JSON.stringify(sheet.visibleKeys) !== keysBefore) void loadVisibleItemFiles(taskId, request);
  } catch (e) {
    if (current() && !quiet) toast("error", local("刷新任务详情失败"), e?.message || String(e));
  } finally {
    if (detailExplicitRead === serial) detailExplicitRead = 0;
    if (current() && !quiet) {
      const scopeMismatch = !applied && sheet.detailWindow &&
        (sheet.detailWindow.filter !== query.filter || sheet.detailWindow.q !== query.q);
      if (scopeMismatch) {
        // Failed user-initiated scope changes never expose the old rows as matching.
        sheet.filter = sheet.detailWindow.filter;
        sheet.q = sheet.detailWindow.q;
        const box = document.getElementById("tk-detail-q");
        if (box) box.value = sheet.q;
        renderSheet();
      }
      list.inert = false;
      list.removeAttribute("aria-busy");
    }
  }
}

async function reloadSheet() {
  await readPanelPage(sheet.taskId, activeSheetRequest);
}

// app.js:1898-1900 openSheetEditor —— T19h 用户裁决恢复 2.1 双窗。
// This is the one editor-entry implementation for both the visible task
// action and the legacy /task/:id/edit link. Desktop opens the native aux
// window. Browser/container mode navigates the current tab to the standalone
// editor: a same-tab navigation is never popup-blocked, and the editor itself
// is responsive at browser widths.
const editorEntryPending = new Set();

export async function openEditorEntry(taskId, options = {}) {
  options = options || {};
  const id = String(taskId == null ? "" : taskId);
  if (!id || editorEntryPending.has(id)) return false;
  editorEntryPending.add(id);
  try {
    const api = window.pywebview && window.pywebview.api;
    let headless = options.headless;
    if (typeof headless !== "boolean" && api && typeof api.get_settings === "function") {
      try {
        const settings = await api.get_settings();
        headless = settings && settings.mode === "headless";
      } catch (e) {
        headless = false;
      }
    }
    const notify = typeof options.notify === "function" ? options.notify : toast;
    return await openSheetEditor(id, {
      headless: headless === true,
      notify,
      tokenHash: options.tokenHash,
    });
  } finally {
    editorEntryPending.delete(id);
  }
}

function openSheetEditor(taskId, options) {
  options = options || {};
  const id = String(taskId == null ? "" : taskId);
  if (!id) return Promise.resolve(false);
  let tokenHash = "";
  if (typeof options.tokenHash === "string") {
    tokenHash = options.tokenHash;
  } else {
    try {
      const m = String(location.hash || "").match(/[#&]t=([^&]*)/);
      if (m) tokenHash = "#t=" + m[1];
    } catch (e) {}
  }
  const directUrl = serviceRoot + "/taskedit.html?id=" + encodeURIComponent(id) + tokenHash;
  const hostMode = options.headless === true ? "headless" : "desktop";
  const notify = typeof options.notify === "function" ? options.notify : toast;

  if (hostMode === "headless") {
    location.assign(directUrl);
    return Promise.resolve(true);
  }

  try {
    const p = window.pywebview && window.pywebview.api
      ? window.pywebview.api.open_editor(id, editorLanguage()) : null;
    if (!p || typeof p.then !== "function") {
      notify("error", "无法打开编辑页", "桥接未就绪，请刷新页面");
      return Promise.resolve(false);
    }
    return p.then(function (r) {
      if (r && r.ok) return true;
      // Defensive fallback if the host hint was stale.
      if (r && r.headless && r.url) {
        try {
          const target = new URL(r.url, location.origin);
          if (target.origin !== location.origin) {
            notify("error", "无法打开编辑页", "返回地址不在本站");
            return false;
          }
          location.assign(serviceRoot + target.pathname + target.search + target.hash);
          return true;
        } catch (e) {
          notify("error", "无法打开编辑页", "返回地址无效");
          return false;
        }
      }
      if (r && r.error) {
        notify("error", "无法打开编辑页", r.error);
        return false;
      }
      notify("error", "无法打开编辑页", "操作未生效");
      return false;
    }).catch(function () {
      notify("error", "无法打开编辑页", "服务连接失败");
      return false;
    });
  } catch (e) {
    notify("error", "无法打开编辑页", "服务连接失败");
    return Promise.resolve(false);
  }
}
