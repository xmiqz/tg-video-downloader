import { taskViewText as routeTitleText } from "./task-view-locale.js";
// ============================================================
// views/active.js — T13 下载中视图（实时进度监控 · 手机卡/桌面紧凑行）
//
// 归属波次：T13（v2.2 W5-a），替换 T8 占位。所有权恰两文件：
//   web/js/views/active.js（本文件）+ web/css/views/active.css。
//
// 行为基线（对齐不回归，逐条 文件:行 注明出处）：
//   - refreshActive 数据流      app.js:1104-1167
//   - 1s 轮询/hidden 停拍/回前台补拉  app.js:1626-1661
//   - 组/卡三层增量同步          app.js:1302-1498（同文不重写）
//   - dl_phase 阶段位/骨架组      app.js:1231-1300（T49）
//   - toggleActiveExpand/get_item_text  app.js:1500-1517
//   - activeItem/item_action     app.js:1530-1552
//   - activeBulk 逐组失败聚合     app.js:1554-1595
//   - abortGroup 确认文案         app.js:1599-1619
//   - PendingOps/reconcile       app.js:71-136 / 1354-1428（T57）
//   - 组头恢复跳过               app.js:1402-1428 / 1748-1787
//   - acct 选号/标记/acct_hint    app.js:3113-3660（T52）/ T57 C1
//
// 组件消费：T10 桶唯一入口 ../ui/index.js（createProgress/createSegmented/
//   createToaster/createOverlay/createSelectionController/
//   createBottomActionBar/el），签名见 t10_contract.md。。
// RPC 消费（白名单 45 全子集）：active_states / is_active / get_item_text /
//   item_action / abort_task / resume_task / account_list / edit_task。
//
// thenable 桥不变量（W4 hard 教训）：bridge.js:69-74 的 api 是 Proxy，
//   任意属性（含 then）访问皆返 RPC 函数——任何 Promise 不得 resolve/
//   await 桥对象本身；就绪等待与 RPC 调用分离（ensureApi 只 resolve
//   布尔；调用一律同步直调 window.pywebview.api.xxx(...)，同 new.js 范式）。
//
// 5A seam 出口（任务书 §5A 授权，T11/T12 同款）：collectParams 式纯决策
//   18 件额外命名导出，仅供测试；本模块顶层零 DOM/window 访问
//   （node import 即证）。
// ============================================================

import {
  el, createProgress, createSegmented, createToaster, createOverlay,
  createSelectionController,
} from "../ui/index.js";
import { t, activeLanguage } from "../i18n.js";
import { activeText as tr, activeCount, activePhaseDetail } from "../active-locale.js";
import { activeGroupOrder, activeListOrderModes, activeListOrderCopy } from "./active-group-order.js";
import { createItemMedia } from "../item-media.js";
import { stageEffectsReduced, stageViewportProfile } from "../stage-preferences.js";
// T17 手势增量：边缘返回、滑动托盘与输入聚焦保持。
import {
  attachEdgeBack, attachSwipeActions, attachFocusKeep, trayFromButtons,
} from "../gestures.js";
// T64 动效节拍（620ms 四段缓出数字滚动；reduced-motion 直跳终值）
import { createRoller } from "../motion/calm.js";
// T66 下载链路舞台（阶段动线 / 队列条 / 分片槽；只消费快照与事件）
import {
  createStage, stageItemState, stagePhaseCopy, parseFloodWaitSeconds,
} from "../motion/stage.js";

export const path = "active";

export const title = "下载中 - TG 视频下载器";
export const localizedTitle = () => routeTitleText(title);

// ============================================================
// 一、seam 纯函数（18 件；逐条注明旧壳出处；零 DOM/零 window）
// ============================================================

// S1 卡片键（app.js:1097 cardKey / 1091-1096 parseCk）
export function cardKeyOf(tid, src, mid) {
  return String(tid) + "|||" + String(src) + "|" + Number(mid);
}

export function parseCardKey(ck) {
  const s = String(ck == null ? "" : ck);
  const ix = s.indexOf("|||");
  if (ix < 0) return null;
  const rest = s.slice(ix + 3);
  const p = rest.lastIndexOf("|");
  if (p < 0) return null;
  return { tid: s.slice(0, ix), src: rest.slice(0, p), mid: Number(rest.slice(p + 1)) };
}

// S1 状态→徽位（app.js:1099-1102 ACTIVE_BADGE_CLS；未知 → "wait"）
export function activeBadgeClass(status) {
  const M = {
    "完成": "done", "已存在": "done", "失败": "fail",
    "已暂停": "paused", "等待中": "wait", "下载中": "run",
  };
  // hasOwnProperty guard: "toString"/"constructor" must fall back to wait
  // instead of returning an Object.prototype member.
  return Object.prototype.hasOwnProperty.call(M, status) ? M[status] : "wait";
}

// S2 跨任务聚合总览（app.js:1124-1153）
// 返回 {totBytes, totSize, speed, remaining, pct, etaSec, cc,
//       fetchDetails}（eta：remaining>0 且 speed>0 才有值，否则 null）
export function overviewAggregate(states) {
  const arr = Array.isArray(states) ? states : [];
  let totBytes = 0, totSize = 0, speed = 0;
  const cc = { done: 0, skip: 0, fail: 0, active: 0, paused: 0 };
  const fetchSet = [];
  const seenFetch = new Set();
  for (let i = 0; i < arr.length; i++) {
    const s = arr[i] || {};
    totBytes += Number(s.total_bytes) || 0;
    totSize += Number(s.total_tot) || 0;
    const c = s.counts || {};
    // N-04：没有活动条目的任务不计速度（“已存在/已跳过”不叠加传输速度）
    const nActive = s.active_count === undefined
      ? (Number(c.active) || 0) : (Number(s.active_count) || 0);
    if (nActive > 0) speed += Number(s.agg_speed) || 0;
    cc.done += Number(c.done) || 0;
    cc.skip += Number(c.skip) || 0;
    cc.fail += Number(c.fail) || 0;
    cc.active += Number(c.active) || 0;
    cc.paused += Number(c.paused) || 0;
    // T49：fetching 阶段同源抓取行文案一律来自后端 phase_detail（app.js:1138-1140）
    if (s.phase === "fetching" && s.phase_detail && !seenFetch.has(s.phase_detail)) {
      seenFetch.add(s.phase_detail);
      fetchSet.push(s.phase_detail);
    }
  }
  const pct = totSize ? Math.round(totBytes * 100 / totSize) : 0;
  const remaining = Math.max(0, totSize - totBytes);
  const etaSec = remaining > 0 && speed > 0 ? remaining / speed : null;
  return {
    totBytes: totBytes, totSize: totSize, speed: speed, remaining: remaining,
    pct: pct, etaSec: etaSec, cc: cc, fetchDetails: fetchSet,
  };
}

// Time-based, once per second. A delayed or hidden view must not invent samples.
export function sampleSpeed(points, now, value) {
  const kept = points.filter(p => p.time > now - 30000 && p.time <= now);
  if (Number.isFinite(value) && value >= 0) {
    const last = kept[kept.length - 1];
    if (last && Math.floor(last.time / 1000) === Math.floor(now / 1000)) kept.pop();
    kept.push({ time:now, value });
  }
  return kept.slice(-30);
}

export function speedGraph(points, now) {
  const peak = Math.max(0, ...points.map(p => p.value));
  const average = rows => rows.length ? rows.reduce((sum,p) => sum + p.value, 0) / rows.length : null;
  const short = points.filter(p => p.time > now - 5000);
  const path = points.map((p,i) => {
    const x = 298 - Math.min(1, Math.max(0, (now - p.time) / 30000)) * 296;
    const y = 60 - p.value / (peak || 1) * 56;
    const op = !i || p.time - points[i-1].time > 3000 ? "M" : "L";
    return op + x.toFixed(1) + " " + y.toFixed(1);
  }).join(" ");
  return {peak, average:average(points), short:average(short), path};
}

function speedPlot(compact) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns,"svg");
  svg.setAttribute("viewBox", "0 0 300 64");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", compact ? "ac-speed-mini" : "ac-speed-plot");
  const line = document.createElementNS(ns,"path");
  line.setAttribute("vector-effect", "non-scaling-stroke");
  svg.append(line);
  return {svg,line};
}

function buildSpeedHistory(reading) {
  let samples = [], latest = null, current = null;
  const mini = speedPlot(true), chart = speedPlot(false);
  const heading = el("strong"), empty = el("span",{class:"ac-speed-empty"});
  const ceiling = el("span");
  const graphArea = el("div", {class:"ac-speed-graph"}, [
    el("div", {class:"ac-speed-scale"}, [ceiling, el("span", {text:"0"})]),
    chart.svg,
    el("div", {class:"ac-speed-times"}, ["−30 s", "−15 s", "0 s"].map(
      text => el("span", {text}))),
  ]);
  const metrics = el("div",{class:"ac-speed-metrics"});
  const panel = el("section",{id:"ac-speed-details",class:"ac-speed-details",hidden:true},
    [heading, empty, graphArea, metrics]);
  const button = el("button",{type:"button",class:"ac-stage-speed ac-speed-toggle",
    "aria-controls":panel.id,"aria-expanded":"false",onclick() {
      panel.hidden = !panel.hidden;
      button.setAttribute("aria-expanded",String(!panel.hidden));
      draw(performance.now());
    }},[mini.svg,reading]);
  function draw(now) {
    samples = sampleSpeed(samples,now,null);
    const graph = speedGraph(samples,now);
    const enough = graph.path.includes("L");
    const noData = tr(samples.length ? "采样中" : "暂无历史速度");
    const label = tr("历史速度");
    button.title = label;
    button.setAttribute("aria-label",label+" · "+(current == null ? noData : humanSpeed(current)));
    mini.line.setAttribute("d",enough ? graph.path : "");
    chart.line.setAttribute("d",enough ? graph.path : "");
    heading.textContent = label+" · "+tr("最近 30 秒");
    empty.hidden = enough;
    empty.textContent = noData;
    if (panel.hidden || !latest) return;
    // The SVG path scales to its rolling peak. Keep the labels in HTML so
    // resizing the chart never stretches the numbers.
    ceiling.textContent = enough && graph.peak > 0 ? humanSpeed(graph.peak) : "—";
    const speed = n => n == null ? "—" : humanSpeed(n);
    const pairs = [
      ["当前速度",speed(current)], ["近 5 秒平均",speed(graph.short)],
      ["峰值",speed(samples.length ? graph.peak : null)], ["平均速度",speed(graph.average)],
      ["完成量 / 总量",human(latest.totBytes)+" / "+human(latest.totSize)],
      ["预计剩余",latest.etaSec == null ? "—" : humanSec(latest.etaSec)],
    ];
    metrics.replaceChildren(...pairs.map(([key,value]) =>
      el("div",{},[el("span",{text:tr(key)}),el("strong",{text:value})])));
  }
  return {button,panel,draw,update(aggregate,states) {
    latest = aggregate;
    const now = performance.now();
    current = states.some(s => (s.active_count ?? s.counts?.active) > 0 &&
      Number.isFinite(s.agg_speed) && s.agg_speed >= 0) ? aggregate.speed : null;
    if (!states.length) {
      samples = [];
      metrics.replaceChildren();
      panel.hidden = true;
      button.setAttribute("aria-expanded","false");
    } else samples = sampleSpeed(samples, now, current);
    draw(now);
  }};
}

// S3 概览详情文案（app.js:1154-1155 逐字）
export function overviewDetailText(states) {
  const a = overviewAggregate(states);
  return "完成 " + a.cc.done + " · 跳过 " + a.cc.skip + " · 失败 " + a.cc.fail +
    " · 进行 " + a.cc.active + " · 暂停 " + a.cc.paused;
}

// S3 标题副文案（app.js:1156-1157 逐字）
export function overviewSubText(n, language = "zh-CN") {
  return activeCount("tasks", n, language);
}

// 账号显示名（与 settings.nameOf 同口径）：@username → first_name/name → 主号/小号。
function accountNameOf(a) {
  if (!a) return "";
  const me = a.me || {};
  if (me.username) return "@" + me.username;
  if (me.first_name || me.name) return me.first_name || me.name;
  if (a.label) return String(a.label);
  return a.id === "main" ? "主号" : "小号";
}

// 舞台上的账号池节点需要具体账号，不再只显示「账号池」三个字。
function stageAccountsOf(list, usedIds, busyById) {
  const arr = Array.isArray(list) ? list : [];
  const out = [];
  const seen = new Set();
  const busy = busyById && typeof busyById === "object" ? busyById : {};
  for (let i = 0; i < arr.length; i++) {
    const a = arr[i];
    if (!a || !a.id) continue;
    if (a.state === "absent") continue;              // 未登录的不上台面
    const id = String(a.id);
    if (seen.has(id)) continue;
    seen.add(id);
    out.push({
      id: id,
      name: accountNameOf(a),
      state: String(a.state || ""),
      busy: Number(busy[id] || 0),
      ...(Number.isSafeInteger(a.session_dc) && a.session_dc > 0 ? { sessionDc: a.session_dc } : {}),
    });
  }
  // account_list can lag behind the task snapshot (or omit an alt session
  // that is still referenced by queued items). Keep the stage honest: show a
  // compact placeholder instead of silently dropping the small account.
  const used = usedIds instanceof Set ? usedIds : new Set();
  used.forEach(function (raw) {
    const id = String(raw || "");
    if (!id || seen.has(id)) return;
    seen.add(id);
    out.push({
      id: id,
      name: id === "main" ? "主号" : "小号",
      state: "referenced",
      busy: Number(busy[id] || 0),
    });
  });
  // Main first, then small accounts; keeps the node label stable.
  out.sort(function (a, b) {
    if (a.id === "main") return -1;
    if (b.id === "main") return 1;
    return a.id.localeCompare(b.id);
  });
  return out;
}

export function collectAccountBusy(states) {
  const busy = {};
  const arr = Array.isArray(states) ? states : [];
  for (let i = 0; i < arr.length; i++) {
    const s = arr[i] || {};
    const items = Array.isArray(s.items) ? s.items : [];
    for (let j = 0; j < items.length; j++) {
      const item = items[j] || {};
      if (item.status !== "下载中") continue;
      let id = String(item.acct || "");
      if (!id || id === "auto") id = "main";
      busy[id] = (Number(busy[id]) || 0) + 1;
    }
  }
  return busy;
}

function collectUsedAccounts(states) {
  const used = new Set();
  const arr = Array.isArray(states) ? states : [];
  for (let i = 0; i < arr.length; i++) {
    const s = arr[i] || {};
    const taskAcct = String(s.acct || s.acct_pref || "");
    if (taskAcct && taskAcct !== "auto") used.add(taskAcct);
    const items = Array.isArray(s.items) ? s.items : [];
    for (let j = 0; j < items.length; j++) {
      const itemAcct = String((items[j] && items[j].acct) || "");
      if (itemAcct && itemAcct !== "auto") used.add(itemAcct);
    }
  }
  return used;
}

// Derive source ownership only from assigned snapshot items, not the
// configured preferred account or an assumed Telegram network location.
export function stageSourceRows(states, accounts) {
  const byId = new Map((accounts || []).map(a => [a.id, {
    ...a, scopes: [], taskCount: 0, liveCount: 0,
  }]));
  const scopeNames = {channel: "频道", comment: "评论", comments: "评论", main: "频道", discuss: "评论", "频道": "频道", "评论": "评论"};
  const observations = new Map();
  for (const task of states || []) {
    for (const item of (task && task.items) || []) {
      if (!item) continue;
      const id = item.acct && item.acct !== "auto" ? String(item.acct) : "";
      if (!byId.has(id)) byId.set(id, {id, name: id ? "小号" : "未分派", scopes: [], taskCount: 0, liveCount: 0});
      if (!observations.has(id)) observations.set(id, {scopes: new Set(), tasks: new Set(), liveCount: 0, fileDcs: new Set(), fileDcUnknown: false});
      const o = observations.get(id);
      if (scopeNames[item.src]) o.scopes.add(scopeNames[item.src]);
      if (task.task_id) o.tasks.add(task.task_id);
      if (item.status === "下载中") {
        o.liveCount++;
        if (Number.isSafeInteger(item.file_dc) && item.file_dc > 0) o.fileDcs.add(item.file_dc);
        else o.fileDcUnknown = true;
      }
    }
  }
  return [...byId].map(([id,a]) => {
    const o = observations.get(id);
    return o ? {...a, scopes: [...o.scopes], taskCount: o.tasks.size, liveCount: o.liveCount,
      fileDcs: [...o.fileDcs].sort((x, y) => x - y), fileDcUnknown: o.fileDcUnknown} : a;
  });
}

// S12 舞台场景（T66）：active_states 快照 + acct_hint → stage.update 单帧输入。
// 纯函数零 DOM；只读快照字段，不查询、不推算后端进度。
const CONNECTION_WARNINGS = Object.freeze({
  network_timeout: "网络连接超时或断开",
  network_stalled: "传输停滞",
  telegram_unstable: "Telegram 服务暂不稳定",
  breaker_exhausted: "自动重试已达上限",
  flood_wait: "Telegram 请求限流",
});

// The absence of a DC or a mismatch between DCs is not an error. Only
// current, explicitly classified network/Telegram failures are shown.
export function stageConnectionWarnings(states) {
  const warnings = new Set();
  const add = code => {
    if (typeof code === "string" && Object.hasOwn(CONNECTION_WARNINGS, code)) warnings.add(CONNECTION_WARNINGS[code]);
  };
  for (const task of Array.isArray(states) ? states : []) {
    if (!task || task.phase === "done" || task.phase === "aborted") continue;
    if (task.health && ["auto_retry", "manual_retry"].includes(task.health.action)) add(task.health.code);
    if (task.phase === "flood_wait") add("flood_wait");
    for (const item of Array.isArray(task.items) ? task.items : []) {
      const state = stageItemState(item?.status);
      if (["retrying", "failed", "floodwait"].includes(state)) add(item?.error_code);
      if (state === "floodwait") add("flood_wait");
    }
  }
  return [...warnings];
}

export function buildStageScene(states, focusId, hint, acctList) {
  const arr = Array.isArray(states) ? states : [];
  const oc = overviewAggregate(arr);
  const tasks = [];
  let focus = null;
  const want = String(focusId || "");
  for (let i = 0; i < arr.length; i++) {
    const s = arr[i] || {};
    const tid = String(s.task_id || "");
    const counts = s.counts || {};
    const items = Array.isArray(s.items) ? s.items : [];
    const t = {
      task_id: tid,
      title: s.title || "",
      phase: String(s.phase || ""),
      parallel: Number(s.parallel) || 0,
      transferSpeed: Math.max(0, Number(s.agg_speed) || 0),
      task_total: Number(s.task_total) || 0,
      task_finished: Number(s.task_finished) || 0,
      counts: {
        active: Number(counts.active) || 0,
        fail: Number(counts.fail) || 0,
        paused: Number(counts.paused) || 0,
        skip: Number(counts.skip) || 0,
        retrying: 0,
      },
      items: items,
      phase_detail: s.phase_detail || "",
      status_text: s.status_text || "",
      countdown: s.countdown,
    };
    // 任务无独立 retrying 字段：按条目真实状态派生，供队列排序使用。
    for (let j = 0; j < items.length; j++) {
      if (stageItemState(items[j] && items[j].status) === "retrying") t.counts.retrying++;
    }
    tasks.push(t);
    if (!focus && tid === want) focus = t;
  }
  if (!focus && tasks.length) {
    // 焦点回落：优先下载中，其次首条；切走的任务消失时舞台不空转。
    let live = -1;
    for (let i = 0; i < tasks.length; i++) {
      if (tasks[i].phase === "downloading") { live = i; break; }
    }
    focus = tasks[live >= 0 ? live : 0];
  }
  let phase = focus ? focus.phase : "";
  let countdown = 0;
  if (focus && phase === "flood_wait") countdown = parseFloodWaitSeconds(focus);
  // acct_hint 先于快照到达时，按限流等待呈现，倒计时取快照 phase_detail 实数。
  if (hint === "flood_wait" && !(focus && focus.transferSpeed > 0) &&
      (phase === "downloading" || phase === "fetching")) {
    phase = "flood_wait";
    countdown = parseFloodWaitSeconds(focus || {});
  }
  const items = focus ? focus.items : [];
  let itemStatus = "";
  if (items.length === 1) {
    const only = stageItemState(items[0] && items[0].status);
    if (only === "exists" || only === "skipped") itemStatus = only;
  }
  const LIVE = ["preparing", "disk_check", "reconciling", "fetching",
    "downloading", "refreshing"];
  const stageAccounts = stageAccountsOf(acctList, collectUsedAccounts(arr), collectAccountBusy(arr));
  return {
    sourceRows: stageSourceRows(arr, stageAccounts),
    connectionWarnings: stageConnectionWarnings(arr),
    phase: phase,
    itemStatus: itemStatus,
    pct: oc.pct,
    counts: {
      done: oc.cc.done, active: oc.cc.active, fail: oc.cc.fail,
      paused: oc.cc.paused, skip: oc.cc.skip,
    },
    taskTotal: focus ? focus.task_total : 0,
    taskFinished: focus ? focus.task_finished : 0,
    speed: oc.speed,
    focusSpeed: focus ? focus.transferSpeed : 0,
    parallel: focus ? focus.parallel : 0,
    busy: LIVE.indexOf(phase) >= 0,
    items: items,
    tasks: tasks,
    focusId: focus ? focus.task_id : "",
    operation: "download",
    countdown: countdown,
    totalBytes: oc.totBytes,
    totalSize: oc.totSize,
    accounts: stageAccounts,
  };
}

// S3 组头计数（app.js:1328-1329 逐字）
export function groupStatText(s, language = "zh-CN") {
  const x = s || {};
  let text = (x.task_finished || 0) + "/" + (x.task_total || 0) + " " + tr("完成", language);
  if (Number(x.total_tot) > 0) {
    text += " · " + human(x.total_bytes) + " / " + human(x.total_tot);
  }
  return text;
}

// S3 批量计数（app.js:1162-1163 逐字）
export function selCountText(n, language = "zh-CN") {
  return activeCount("selected", n, language);
}

// S3 批量移除确认文案（app.js:1556-1557 逐字；弹层正文原样含句号）
export function removeConfirmText(n) {
  return "从任务中移除选中的 " + n + " 个条目？本地文件不会删除。";
}

// S3 中止任务确认文案（app.js:1600 逐字；弹层正文原样含换行）
export function abortConfirmText() {
  return "中止该任务的全部下载？\n未完成视频状态保留，可随时继续。";
}

// S4 状态→单项动作矩阵（app.js:1181-1191 button glyph/title 归一到 action 名）
export function itemButtonsFor(status) {
  if (status === "已暂停" || status === "失败") return ["resume", "remove"];
  if (status === "已跳过") return ["resume", "remove"];         // C9④ 行内恢复
  if (status === "完成" || status === "已存在") return ["remove"];
  if (status === "下载中" || status === "等待中") return ["pause", "skip", "remove"];
  return [];
}

// S5 选择集合按任务组分发（app.js:1565-1571）
export function bulkGroupKeys(selKeys) {
  const list = Array.isArray(selKeys) ? selKeys : [];
  const out = {};
  for (let i = 0; i < list.length; i++) {
    const r = parseCardKey(list[i]);
    if (!r) continue;
    // Own-property guard: a plain "out[tid] ||" read would pick up
    // Object.prototype members for tid="constructor"/"__proto__" and then
    // call .push on a function/object.
    if (!Object.prototype.hasOwnProperty.call(out, r.tid)) out[r.tid] = [];
    out[r.tid].push({ src: r.src, mid: r.mid });
  }
  return out;
}

// S6 PendingOps 单键释放规则（app.js:1388-1399）
// pendKey 形如 "<cardKey>:<action>"；byCk 支持 Map 与 plain object。
export function pendReleaseRule(pendKey, byCk) {
  const ix = String(pendKey).lastIndexOf(":");
  if (ix < 0) return false;
  const action = String(pendKey).slice(ix + 1);
  const ck = String(pendKey).slice(0, ix);
  // Own-property guard: plain-object lookups would otherwise hit
  // Object.prototype ("constructor", "__proto__"), diverging from the Map path.
  const it = typeof byCk.get === "function"
    ? byCk.get(ck)
    : (byCk != null && Object.prototype.hasOwnProperty.call(byCk, ck) ? byCk[ck] : undefined);
  switch (action) {
    case "pause": return it == null || it.status === "已暂停";
    case "skip": return it == null || it.status === "已跳过";
    case "remove": return it == null;
    case "resume": return it == null || ["已暂停", "失败", "已跳过"].indexOf(it.status) < 0;
    default: return false;
  }
}

// S7 对账计划（app.js:1354-1386 纯化）：entries=[{key,ctx}] → 应释放 keys
export function planReconcile(entries, states) {
  const list = Array.isArray(entries) ? entries : [];
  if (!list.length) return [];
  const arr = Array.isArray(states) ? states : [];
  const byTask = new Map();
  const byCk = new Map();
  for (let i = 0; i < arr.length; i++) {
    const s = arr[i] || {};
    byTask.set(s.task_id, s);
    const items = Array.isArray(s.items) ? s.items : [];
    for (let j = 0; j < items.length; j++) {
      const it = items[j] || {};
      byCk.set(cardKeyOf(s.task_id, it.src, it.mid), it);
    }
  }
  const released = [];
  for (let i = 0; i < list.length; i++) {
    const e = list[i] || {};
    const key = e.key || "";
    const ctx = e.ctx || {};
    let hit = false;
    if (key.indexOf("abort:") === 0) {
      const s = byTask.get(ctx.tid);
      hit = !s || s.phase === "aborted";
    } else if (key.indexOf("resumeskip:") === 0) {
      const s = byTask.get(ctx.tid);
      if (!s) hit = false;
      else if (!ctx.existedBefore) hit = true;
      else if (Array.isArray(ctx.resumeCks) && ctx.resumeCks.length) {
        hit = ctx.resumeCks.every(function (ck2) {
          const it = byCk.get(ck2);
          return !it || it.status !== "已跳过";
        });
      }
    } else if (key.indexOf("bulk:") === 0) {
      hit = (ctx.keys || []).length > 0 &&
        ctx.keys.every(function (k2) { return pendReleaseRule(k2, byCk); });
    } else if (ctx.ck) {
      hit = pendReleaseRule(key, byCk);
    }
    if (hit) released.push(key);
  }
  return released;
}

// S8 dl_phase 帧分类（app.js:1266-1300 语义收口）
// 返回 {valid, phase, text, index, total, terminal, buildSkeleton}
export function classifyDlPhase(detail) {
  if (!detail || typeof detail !== "object" || typeof detail.task_id !== "string") {
    return { valid: false, phase: "", text: "", index: null, total: null, terminal: false, buildSkeleton: false };
  }
  const TERMINAL = { done: 1, aborted: 1, error: 1 };
  const phase = detail.phase || "";
  const terminal = TERMINAL[phase] === 1;
  // T49：早期阶段常先于首次轮询建组到达——组未建则先落骨架组；
  // 终态帧不建组（墓碑快照轮询自会建组），app.js:1273-1277。
  return {
    valid: true,
    phase: phase,
    text: detail.phase_detail || "",
    index: num(detail.phase_index),
    total: num(detail.phase_total),
    terminal: terminal,
    buildSkeleton: !!phase && !terminal,
  };
}
function num(v) {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
}

// S9 download 类 job_update 终态分类（app.js:2604-2606 + 2645；终态补拉
// 使 active_states 墓碑快照尽快可见）
export function classifyDownloadJob(job) {
  if (!job || typeof job.job_id !== "string") return { kind: "ignore" };
  if (job.kind !== "download") return { kind: "ignore" };
  if (job.state === "done" || job.state === "error" || job.state === "cancelled") {
    return { kind: "refresh" };
  }
  return { kind: "ignore" };
}

// S10 acct_hint 负载归一（app.js:3521-3529 normHint；T51 嵌套/T52 旧扁平双形状）
export function normAcctHint(raw) {
  if (!raw) return null;
  const d = (raw.data && typeof raw.data === "object") ? raw.data : {};
  const out = {
    account_id: d.from_acct || raw.account_id || "",
    reason: d.reason || raw.reason || "",
    has_alt: typeof d.has_alt === "boolean" ? d.has_alt : null,
  };
  if (!out.account_id) return null;
  return out;
}

// S11 busy 文案（app.js:53-58 T57_LABELS.busy + 兜底）
export function busyLabelFor(action) {
  const M = {
    pause: "暂停中…", skip: "跳过中…", remove: "移除中…", resume: "恢复中…",
    abort: "正在中止…", resumeskip: "恢复跳过中…",
  };
  return M[action] || "处理中…";
}

// S12 任务健康提示：health.message 主文案 + 可选重试秒数/轮次；manual_retry
// 用 danger 语气提示用户介入，其余（含 auto_retry）用 warn。
export function healthText(health) {
  if (!health || typeof health !== "object") return { tone: "warn", text: "" };
  const message = String(health.message || "");
  if (!message) return { tone: "warn", text: "" };
  const parts = [message];
  const retryIn = Number(health.retry_in);
  if (Number.isFinite(retryIn) && retryIn > 0) {
    parts.push("约 " + Math.ceil(retryIn) + " 秒后自动重试");
  }
  const attempt = Number(health.attempt);
  const maxAttempts = Number(health.max_attempts);
  if (Number.isFinite(attempt) && attempt > 0
      && Number.isFinite(maxAttempts) && maxAttempts > 0) {
    parts.push("第 " + Math.trunc(attempt) + "/" + Math.trunc(maxAttempts) + " 轮");
  }
  return {
    tone: health.action === "manual_retry" ? "danger" : "warn",
    text: parts.join(" · "),
  };
}

// ============================================================
// 二、内部工具（非导出；语义与旧壳等价）
// ============================================================

// 体积/速度/时长人性化（app.js:13-28 human/humanSpeed/humanSec 同义）
function human(n) {
  n = Number(n) || 0;
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  const rounded = n >= 100 || i === 0 || Number.isInteger(n) ? 0 : 1;
  return n.toFixed(rounded) + " " + u[i];
}
const humanSpeed = (n) => human(n) + "/s";
// T64 完成闪烁总时长（与 tokens.css --dur-flash 同值；reduced-motion 由
// active.css §12 归零，终态保留）
const FLASH_MS = 1200;

function humanSec(s) {
  if (s == null || !isFinite(s)) return "--";
  s = Math.round(s);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h) return h + ":" + String(m).padStart(2, "0") + ":" + String(sec).padStart(2, "0");
  return m + ":" + String(sec).padStart(2, "0");
}
// 属性选择器值转义（app.js:1090 qAttr）
function qAttr(v) { return String(v).replace(/["\\]/g, "\\$&"); }
// 恢复跳过按钮文案（app.js:63 resumeSkipLabel）
const resumeSkipLabel = (n) => activeCount("skipped", n);
// 导航（T12 同款路由探针优先/降级 hash）
function navigate(p, opts) {
  if (typeof window !== "undefined" && window.__t8router && typeof window.__t8router.navigate === "function") {
    window.__t8router.navigate(p, opts);
  } else if (typeof location !== "undefined") {
    location.hash = "#" + p;
  }
}

// ============================================================
// 三、PendingOps（T57 复刻：ACK 不撤忙、15s TTL 兜底、渲染期 view() 回填）
// 新壳纪律差异：TTL 兜底撤忙不 console.warn，记录 warns（探针可断言）。
// node 支撑数组（底部动作条 + 桌面批量条双宿主同 busy）与单元素。
// ============================================================

const T57_PENDING_TTL_MS = 15000;

function createPendingOps() {
  const map = new Map();   // key -> {ts,label,busyText,nodes:[],ctx,timer}
  const warns = [];

  function pendBusyNode(node, busyText) {
    if (!node || node.dataset.busy === "1") return;
    node.dataset.busy = "1";
    node.dataset.oldText = node.textContent;
    node.disabled = true;
    node.classList.add("is-busy");
    node.textContent = "";
    node.append(el("span", { class: "ac-spin", "aria-hidden": "true" }),
      document.createTextNode(busyText != null ? String(busyText) : ""));
  }
  function unpendBusyNode(node) {
    if (!node || node.dataset.busy !== "1") return;
    node.classList.remove("is-busy");
    node.disabled = false;
    if (node.classList.contains("ac-action") && node.dataset.action) {
      node.replaceChildren(activeActionGlyph(node.dataset.action));
    } else if (node.dataset.oldText !== undefined) node.textContent = node.dataset.oldText;
    delete node.dataset.busy;
    delete node.dataset.oldText;
  }
  function pend(key, opts) {
    if (map.has(key)) return false;
    const o = opts || {};
    const e = {
      ts: Date.now(),
      label: o.label || "",
      busyText: o.busyText != null ? o.busyText : o.label || "",
      nodes: o.node == null ? [] : (Array.isArray(o.node) ? o.node : [o.node]),
      ctx: o.ctx || {},
      timer: 0,
    };
    e.timer = setTimeout(function () {
      if (map.has(key)) {
        map.delete(key);
        e.nodes.forEach(unpendBusyNode);
        warns.push({ key: key, at: Date.now() });
      }
    }, T57_PENDING_TTL_MS);
    map.set(key, e);
    e.nodes.forEach(function (n) { pendBusyNode(n, e.busyText); });
    return true;
  }
  function release(key) {
    const e = map.get(key);
    if (!e) return false;
    clearTimeout(e.timer);
    map.delete(key);
    e.nodes.forEach(unpendBusyNode);
    return true;
  }
  function releaseAll() {
    for (const key of Array.from(map.keys())) release(key);
  }
  return {
    pend: pend,
    release: release,
    releaseAll: releaseAll,
    has: (key) => map.has(key),
    view: (key) => (map.has(key) ? { busy: true, label: map.get(key).label } : null),
    setTtl: () => {}, // 探针兼容占位（测试用 TTL 验证由 CDP 补拍覆盖）
    map: map,
    get warns() { return warns; },
  };
}

// ============================================================
// 四、模块级状态（keep-alive 期间保留；import 期零副作用）
// ============================================================
let cached = null;
let refs = null;
let pendingOps = createPendingOps();
let sel = null;              // createSelectionController 实例（mount 时建）
let desktopBulkBtns = null;  // 桌面批量条按钮 map（key->button）
let toaster = null;
let overlayAbort = null;     // 中止确认弹层（createOverlay）
let overlayRemove = null;    // 批量移除确认弹层
let segs = new Map();        // gid -> segmented 实例（组头选号）
const expandedActive = new Set();  // app.js:1087
const activeTexts = new Map();     // app.js:1089（展开时才按需拉取）
const dlPhaseCache = new Map();    // app.js:1234（task_id -> {phase,text,index,total}）
const taskAcct = new Map();        // app.js:3119（task_id -> "main"|"alt1"|"auto"）
let accounts = [];                // account_list 归一结果（main + alt1…）
let acctTried = false;            // account_list 首拉标志
let lastStates = [];              // 最近一拍快照（探针/断言）
let pollTimer = 0;
let pollBusy = false;             // 防重叠（app.js:1623）
let pollStopped = true;
let streamStates = null;
let lastStreamAt = 0;
let viewEpoch = 0;
let refreshBusy = false;          // refreshActive 防重入
let rollPct = null;               // T64 总览百分比滚动器（mount 建）
let rollSpeed = null;             // T64 总速度滚动器
let rollEta = null;               // T64 剩余时间滚动器
let stageFxResizeTimer = 0;
let stageApi = null;              // T66 舞台实例（onLeave 暂停共享 rAF）
let stageFocusId = "";            // 舞台主任务（点队列条切换，不跳页）
let stageDisk = null;             // 保存位置剩余空间 {free,total}（30s 缓存）
let stageDiskKey = "";
let stageDiskRequest = 0;
let stageDiskAt = 0;              // 上次 disk_space 成功时刻
const STAGE_DISK_TTL_MS = 30000;  // 磁盘读数节流：每次轮询都打 RPC 会白耗一帧
let stageCollapsed = false;       // UI 偏好：localStorage 记忆，不写任务数据
let stageFoldBtn = null;          // 展开/收起入口
const deferTimers = new Set();    // 250/300/400ms 一次性补拉 timer（onLeave 全清）
const collapsedGroups = new Set(); // 组折叠记忆（gid；组消失即清理）
let offline = false;              // 断网 banner 态
let hintText = "";                // acct_hint 限速提示行文案（空=不显示）
let hintReason = "";              // T65 acct_hint 原始 reason（供弦状态映射）
let ptr = { touching: false, startY: 0, top: 0, dy: 0, firing: false };
let ptrX0 = 0; // T17 轴锁起点（横向占优让位滑动托盘）
let winListeners = 0;             // window 监听计数（onLeave 归零探针）
let pyReadyHandler = null;
let apiReadyP = null;

// ============================================================
// 五、RPC 桥（thenable 不变量：就绪 Promise 只 resolve 布尔）
// ============================================================
function bridgeReady() {
  return !!(typeof window !== "undefined" && window.pywebview && window.pywebview.api);
}
function ensureApi() {
  if (bridgeReady()) return Promise.resolve(true);       // 布尔；绝不 resolve 桥对象
  if (!apiReadyP) {
    apiReadyP = new Promise(function (resolve) {
      pyReadyHandler = function () {
        pyReadyHandler = null;
        resolve(bridgeReady());                          // 布尔；绝不 resolve 桥对象
      };
      window.addEventListener("pywebviewready", pyReadyHandler);
      winListeners++;
    }).then(function (ready) {
      apiReadyP = null;
      return ready;                                      // 布尔透传
    });
  }
  return apiReadyP;
}

function toast(type, text, detail) {
  if (!toaster) toaster = createToaster({ max: 5 });
  const spec = { type: type, text: text };
  if (detail != null && detail !== "") spec.detail = String(detail);
  return toaster.show(spec);
}
// 统一错误反馈（对齐旧壳 showErr：摘要+详情展开、不自动消失=T10 error 语义）
function showErr(summary, e) {
  const d = e && e.message ? e.message : (typeof e === "string" ? e : JSON.stringify(e));
  toast("error", summary, d);
}
// 通用 need_login 兜底（app.js:352-358 同义）：开登录弹层，受控提示进卡内
//（2.1 showLoginCard(notice) 口径：提示随卡呈现，不另发 toast）
function needLoginToasted(r) {
  if (r && r.need_login) {
    navigate("/login", { force: true, notice: "该功能需要登录，登录后将自动继续刚才的操作" });
    return true;
  }
  return false;
}

// ============================================================
// 六、mount / onEnter / onLeave（T8 契约 §1）
// ============================================================
export function mount() {
  if (cached) return cached;
  try {
    cached = buildDom();
  } catch (e) {
    // mount 自捕获：失败返回降级元素（同步返回，rejected Promise 不入 mounts 缓存）
    if (typeof console !== "undefined" && console.error) console.error("[T13] active 视图构建失败：", e);
    cached = el("div", { class: "vw-active" }, [
      el("div", { class: "u-empty", role: "status" }, [
        el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "⚠" }),
        el("h3", { class: "u-empty-title", text: tr("下载中视图暂不可用") }),
        el("p", { class: "u-empty-hint", text: tr("视图初始化失败，可刷新页面重试。") }),
      ]),
    ]);
  }
  if (typeof window !== "undefined" && !window.__t13probe) {
    // 只读断言探针（TR13-1 onLeave 全清理/轮询停拍断言用；无敏感信息）
    window.__t13probe = {
      pending: pendingOps,
      dlPhase: dlPhaseCache,
      get winBound() { return winListeners; },
      timersArmed: function () {
        return pollTimer !== 0 || deferTimers.size > 0 || pendingOps.map.size > 0 ||
          ptr.firing === true;
      },
      selState: function () { return sel ? sel.state : null; },
      get offline() { return offline; },
      get lastStates() { return lastStates; },
      lastCallCount: function () {
        return (typeof window !== "undefined" && Array.isArray(window.__t13_calls)) ? window.__t13_calls.length : -1;
      },
    };
  }
  return cached;
}

export function onEnter() {
  if (!cached || !refs) return;
  if (stageApi) {
    stageApi.setLayout(stageLayoutFor());
    applyStageFx(false);
  }
  syncActiveOrderControl();
  bindEvents();
  startPoll();
  watchActive(!document.hidden);
  if (!acctTried) loadAccounts();
}

export function onLanguageChange() {
  if (!refs) return;
  syncActiveOrderControl();
  refs.history.draw(performance.now());
  reorderActiveList();
}

export function onLeave() {
  pendingRecentJump = null;
  // ①停轮询（clearTimeout + 停拍标志；在途 pollOnce 由 stopped 门自行收敛）
  pollStopped = true;
  watchActive(false);
  if (stageFxResizeTimer) { clearTimeout(stageFxResizeTimer); stageFxResizeTimer = 0; }
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = 0; }
  // ②清一次性补拉 timer 全集
  for (const t of Array.from(deferTimers)) { clearTimeout(t); deferTimers.delete(t); }
  // ③PendingOps 全释放（TTL timers 一并清零；选择 busy/组头 busy 复位）
  pendingOps.releaseAll();
  // ④解绑全部 window 监听（计数归零是 TR13-1 的 onLeave 探针断言面）
  unbindEvents();
  // ⑤pywebviewready 待定承诺复位
  if (pyReadyHandler) {
    window.removeEventListener("pywebviewready", pyReadyHandler);
    pyReadyHandler = null;
    winListeners--;
  }
  apiReadyP = null;
  // ⑥选择模式退出（卡片勾选态/动作条全收；同步 UI 归位）
  if (sel) sel.exit();
  syncSelUI(sel ? sel.state : null);
  // ⑦未决确认弹层收起 + 底部条隐藏（常驻实例不销毁，重进即用）
  if (overlayAbort && overlayAbort.isOpen()) overlayAbort.close("leave");
  if (overlayRemove && overlayRemove.isOpen()) overlayRemove.close("leave");
  // ⑧PTR 态复位
  ptr = { touching: false, startY: 0, top: 0, dy: 0, firing: false };
  setPtrUI(null);
  // ⑨T64：停掉总览读数滚动（离页不留在途 rAF）
  if (rollPct) rollPct.stop();
  if (rollSpeed) rollSpeed.stop();
  if (rollEta) rollEta.stop();
  if (stageApi) stageApi.pause();              // ⑨舞台停共享 rAF，保留宿主与已渲染 DOM
}

// ---- window 事件绑定/解绑（计数对称；onLeave 归零）----
function addWin(name, fn) {
  window.addEventListener(name, fn);
  winListeners++;
  return fn;
}
function delWin(name, fn) {
  window.removeEventListener(name, fn);
  winListeners--;
}
let bound = null; // {dlPhase, jobUpd, acctHint, snapshot, online, offline, vis, touchStart, touchMove, touchEnd, resize}
function bindEvents() {
  if (bound) return;
  bound = {
    delta: addWin("tg:active_delta", onActiveDelta),
    dlPhase: addWin("tg:dl_phase", onDlPhaseEvent),
    jobUpd: addWin("tg:job_update", onJobUpdateEvent),
    acctHint: addWin("tg:acct_hint", onAcctHintEvent),
    snapshot: addWin("tg:state_snapshot", onStateSnapshotEvent),
    online: addWin("online", function () { setOffline(false); refreshActive(); }),
    offline: addWin("offline", function () { setOffline(true); }),
    vis: addWin("visibilitychange", function () {
      watchActive(!document.hidden);
      if (document.hidden && stageApi) stageApi.pause();
      if (!document.hidden) {
        clearTimeout(pollTimer);
        pollTimer = setTimeout(pollTick, 400);
      }
    }),
    // T66：视口跨档时切舞台结构（不重建实例、不重放跃迁）
    resize: addWin("resize", function () {
      if (!stageApi) return;
      stageApi.setLayout(stageLayoutFor());
      // Avoid tearing down/recreating the route overlay repeatedly as the
      // window hovers just around a layout breakpoint.
      clearTimeout(stageFxResizeTimer);
      stageFxResizeTimer = setTimeout(() => {
        stageFxResizeTimer = 0;
        applyStageFx(true);
      }, 180);
    }),
  };
  // PTR（手机）：监听挂视图根节点（不污染 window；随 keep-alive 存续）
  bound.touchStart = function (e) { ptrStart(e); };
  bound.touchMove = function (e) { ptrMove(e); };
  bound.touchEnd = function () { ptrEnd(); };
  bound.touchCancel = function () { ptr.touching = false; ptr.dy = 0; setPtrUI(null); };
  refs.root.addEventListener("touchstart", bound.touchStart, { passive: true });
  refs.root.addEventListener("touchmove", bound.touchMove, { passive: true });
  refs.root.addEventListener("touchend", bound.touchEnd, { passive: true });
  refs.root.addEventListener("touchcancel", bound.touchCancel, { passive: true });
  // T17 手势增量：边缘返回 + 卡片滑动托盘（透传 .ac-action 既有按钮）+ 聚焦保持
  bound.gs = [
    attachEdgeBack(),
    attachSwipeActions(refs.root, {
      itemSel: ".ac-card",
      actions: function (card) {
        return trayFromButtons(card, ".ac-cactions .ac-action", ACTION_TITLE);
      },
    }),
    attachFocusKeep(refs.root),
  ];
}
function unbindEvents() {
  if (!bound) return;
  delWin("tg:active_delta", bound.delta);
  delWin("tg:dl_phase", bound.dlPhase);
  delWin("tg:job_update", bound.jobUpd);
  delWin("tg:acct_hint", bound.acctHint);
  delWin("tg:state_snapshot", bound.snapshot);
  delWin("online", bound.online);
  delWin("offline", bound.offline);
  delWin("visibilitychange", bound.vis);
  delWin("resize", bound.resize);
  if (refs && refs.root) {
    refs.root.removeEventListener("touchstart", bound.touchStart);
    refs.root.removeEventListener("touchmove", bound.touchMove);
    refs.root.removeEventListener("touchend", bound.touchEnd);
    refs.root.removeEventListener("touchcancel", bound.touchCancel);
  }
  // T17 手势增量对称回收（attach* 均返回 detach）
  if (bound.gs) {
    for (let i = 0; i < bound.gs.length; i++) bound.gs[i]();
    bound.gs = null;
  }
  bound = null;
}

// ============================================================
// 七、DOM 构建（仅 mount 一次执行；顶层与 onEnter 无 DOM 依赖）
// ============================================================
function buildDom() {
  const root = el("div", { class: "vw-active" });

  // —— 页头（index.html:132-140 承接；标题+副标题+选择/全选入口）——
  const sub = el("p", { class: "ac-sub", text: tr("实时监控所有下载进度，点击任意任务查看消息详情") }); // index.html:135
  // 2.1 空态页头口径（index.html head-actions 静态提示）：无任务只显提示，
  // 选择/全选隐藏（hidden 初始即藏，refreshActive 按数据翻显）。
  const bulkHint = el("span", { class: "ac-sub", role: "status" });
  const selectBtn = el("button", {
    class: "u-btn u-btn--ghost ac-select-btn", type: "button",
    text: tr("选择"), "aria-pressed": "false", hidden: true, onclick: toggleSelectMode,
  });
  const selAllBtn = el("button", {
    class: "u-btn u-btn--ghost", type: "button",
    text: tr("全选"), disabled: true, hidden: true, onclick: function () { selectAllToggle(); },
  });
  root.append(el("header", { class: "ac-head" }, [
    el("div", { class: "ac-head-main" }, [
      el("h2", { text: tr("下载中") }),
      sub,
    ]),
  ]));

  // —— 断网 banner（行为需求 §6：navigator.onLine + RPC 异常可见）——
  const offlineBar = el("div", { class: "ac-offline", role: "status", hidden: true },
    [el("span", { class: "ac-offline-dot", "aria-hidden": "true" }),
     el("span", { text: tr("网络连接不可用，正在等待恢复…恢复后将自动刷新") })]);

  // —— acct_hint 限速提示行（app.js:3544-3561 同源文案；可关闭）——
  const hintTextEl = el("span", { class: "ac-hint-text", text: "" });
  const hintBar = el("div", { class: "ac-hint", role: "status", hidden: true }, [
    hintTextEl,
    el("button", {
      class: "ac-hint-x", type: "button", "aria-label": "关闭", text: "✕",
      onclick: function () { hintText = ""; hintReason = ""; syncHintUI(); },
    }),
  ]);

  // —— T66 舞台 + 状态带（三张统计卡取消，读数并入一行）——
  // 默认展开、参与正常布局；手动收起后只留状态带，选择记在 localStorage。
  const stageHost = el("div", { class: "ac-stage-host", "aria-label": "下载链路舞台" });
  const stagePanel = el("div", { class: "ac-stage-panel" }, [stageHost]);
  const prog = createProgress({ determinate: true, value: 0 });
  const bandPct = el("span", { class: "ac-stage-pct", text: "0%" });
  const bandPhase = el("span", { class: "ac-stage-phase", text: tr("暂无进行中任务") });
  const bandCountdown = el("span", { class: "ac-stage-countdown", text: "" });
  const bandCounts = el("span", { class: "ac-stage-counts", text: "" });
  const bandSize = el("span", { class: "ac-stage-size", text: "", hidden: true });
  const bandSpeed = el("span", { class: "ac-current-speed", text: "—" });
  const history = buildSpeedHistory(bandSpeed);
  const bandEta = el("span", { class: "ac-stage-eta", text: "--" });
  // 折叠舞台后多任务只剩一条聚合读数，看不出是哪几个任务：
  // 折叠态在状态带内嵌一行「每任务一条」的读数（≤4 条 + 「另有 N 个」），
  // 与底栏同一容器，不再另起一排胶囊。
  const bandTasks = el("div", { class: "ac-band-tasks", hidden: true });
  stageFoldBtn = el("button", {
    class: "ac-stage-fold", type: "button", "aria-expanded": "true",
    text: tr("收起舞台"), onclick: toggleStageFold,
  });
  const overview = el("div", { class: "ac-overview", hidden: true }, [
    stagePanel,
    el("div", { class: "ac-stage-band" }, [
      el("span", { class: "ac-stage-prog" }, [prog.el]),
      el("span", { class: "ac-stage-pct-wrap" }, [
        el("span", { class: "ac-stage-pct-label", text: tr("总体进度") }), bandPct,
      ]),
      bandPhase,
      bandCountdown,
      bandCounts,
      bandSize,
      history.button,
      bandEta,
      stageFoldBtn,
      bandTasks,
    ]),
    history.panel,
  ]);

  // —— T64 总览读数滚动（620ms 四段缓出）——
  // 事件帧（1s 轮询 / 状态事件）只改目标值，不重启计时、不重建 DOM；
  // reduced-motion 直跳终值（终态一致，仅无运动）。
  const rmMedia = (typeof window !== "undefined" && typeof window.matchMedia === "function")
    ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  rollPct = createRoller({
    from: 0, media: rmMedia,
    update: function (v) { bandPct.textContent = Math.round(v) + "%"; },
  });
  rollSpeed = createRoller({
    from: 0, media: rmMedia,
    update: function (v) { bandSpeed.textContent = humanSpeed(Math.max(0, v)); },
  });
  rollEta = createRoller({
    from: 0, media: rmMedia,
    update: function (v) { bandEta.textContent = humanSec(v); },
  });

  // —— fetching 阶段同源抓取行（app.js:1138-1146 fetch-banner）——
  const fetchText = el("span", { class: "ac-fetch-text", text: "" });
  const fetchBar = el("div", { class: "ac-fetch", role: "status", hidden: true }, [
    el("span", { class: "ac-fetch-dot", "aria-hidden": "true" }), fetchText,
  ]);

  // —— PTR 下拉刷新指示（行为需求 §5 本波基本实现）——
  const ptrText = el("span", { text: tr("下拉刷新") });
  const ptrBar = el("div", { class: "ac-ptr", "aria-live": "polite", hidden: true }, [ptrText]);

  // —— 桌面批量条（index.html:142-149 承接；手机由 bottom bar 接管）——
  const bulkCount = el("span", { class: "ac-bulk-count", text: selCountText(0, activeLanguage()) });
  const mkBulkBtn = (key, cls, labelText) => el("button", {
    class: "u-btn u-btn--" + cls + " u-btn--md", type: "button",
    dataset: { bulk: key }, text: tr(labelText),
    onclick: function () { onBulkAction(key); },
  });
  const bulkBtnEls = {
    resume: mkBulkBtn("resume", "primary", "开始"),
    pause: mkBulkBtn("pause", "ghost", "暂停"),
    skip: mkBulkBtn("skip", "ghost", "跳过"),
    remove: mkBulkBtn("remove", "danger", "移除"),
  };
  const bulkClearBtn = el("button", {
    class: "u-btn u-btn--ghost u-btn--md ac-bulk-clear", type: "button", text: tr("取消选择"),
    onclick: function () { if (sel) { sel.exit(); } },
  });
  desktopBulkBtns = bulkBtnEls;
  const bulkBar = el("div", { class: "ac-bulk", role: "toolbar", "aria-label": tr("批量操作"), hidden: true }, [
    bulkCount, bulkBtnEls.resume, bulkBtnEls.pause, bulkBtnEls.skip, bulkBtnEls.remove, bulkClearBtn,
  ]);

  // —— 组列表 / 空态（index.html:171-177）——
  const list = el("div", { class: "ac-list ac-stream", "aria-label": tr("下载任务分组") });
  const empty = el("div", { class: "u-empty", role: "status", hidden: true }, [
    el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "🫧" }),       // index.html:173
    el("h3", { class: "u-empty-title", text: tr("当前没有进行中的下载") }),          // index.html:174
    el("p", { class: "u-empty-hint", text: tr("到「新建下载」选择频道与视频开始") }), // index.html:175
    el("button", {
      class: "u-btn u-btn--primary", type: "button", text: tr("去新建"),
      onclick: function () { navigate("/new"); },                                  // index.html:176 switchView("new")
    }),
  ]);

  // One presentation-only order for the download list, applied independently inside each group.
  const listOrder = el("select", { class: "u-btn u-btn--ghost u-btn--md ac-list-order", id: "ac-list-order" },
    activeListOrderModes.map(mode => el("option", { value: mode })));
  syncActiveOrderControl(listOrder);
  listOrder.addEventListener("change", () => {
    activeOrderMode = activeListOrderModes.includes(listOrder.value) ? listOrder.value : "original";
    listOrder.value = activeOrderMode;
    reorderActiveList();
  });
  const listSelect = el("div", { class: "ac-list-select", hidden: true }, [
    bulkHint, el("div", { class: "ac-list-select-tools" }, [listOrder, selAllBtn, selectBtn]),
  ]);
  root.append(offlineBar, hintBar, overview, fetchBar, ptrBar, listSelect, bulkBar, list, empty);

  // —— 选择控制器 + 底部动作条（手机悬浮；与桌面条解耦联动）——
  sel = createSelectionController({
    actions: [
      { key: "resume", enabledWhen: (s) => s.count > 0 },
      { key: "pause", enabledWhen: (s) => s.count > 0 },
      { key: "skip", enabledWhen: (s) => s.count > 0 },
      { key: "remove", enabledWhen: (s) => s.count > 0 },
    ],
    onChange: syncSelUI,
  });

  // —— 确认弹层（createOverlay 承接旧 confirm；文案逐字）——
  overlayAbort = createOverlay({
    title: tr("中止任务"),
    ariaLabel: "确认中止任务",
    content: abortConfirmText(),
    actions: [
      { key: "cancel", label: tr("取消") },
      { key: "ok", label: tr("中止任务"), danger: true },
    ],
    onAction: function (key) {
      if (key !== "ok") return;
      const tid = overlayAbortConfirmed();
      if (tid) doAbort(tid);
    },
  });
  document.body.append(overlayAbort.el);
  overlayRemove = createOverlay({
    title: tr("移除条目"),
    ariaLabel: tr("确认移除条目"),
    content: removeConfirmText(0),
    actions: [
      { key: "cancel", label: tr("取消") },
      { key: "ok", label: tr("移除"), danger: true },
    ],
    onAction: function (key) {
      if (key !== "ok") return;
      const keys = pendingRemoveKeys;
      pendingRemoveKeys = [];
      if (keys.length) doBulk("remove", keys);
    },
  });
  document.body.append(overlayRemove.el);
  // 弹层正文按 confirm 原文换行渲染（white-space:pre-line 承接 \n）
  pendingAbortTid = "";
  pendingRemoveKeys = [];

  refs = {
    root: root, sub: sub, bulkHint: bulkHint, listSelect,
    selectBtn: selectBtn, selAllBtn: selAllBtn, listOrder: listOrder,
    offlineBar: offlineBar, hintBar: hintBar, hintTextEl: hintTextEl,
    overview: overview, prog: prog, stagePanel: stagePanel, stageHost: stageHost,
    bandPhase: bandPhase, bandCountdown: bandCountdown, bandCounts: bandCounts,
    history, bandSize: bandSize, bandSpeed: bandSpeed, bandEta: bandEta, bandTasks: bandTasks,
    fetchBar: fetchBar, fetchText: fetchText,
    ptrBar: ptrBar, ptrText: ptrText,
    bulkBar: bulkBar, bulkCount: bulkCount, bulkBtns: bulkBtnEls,
    list: list, empty: empty,
  };
  // T66 舞台实例：只由 refreshStage 喂帧；onTaskSelect 切主任务（不跳页）
  try {
    stageApi = createStage(stageHost, Object.assign(stageLayoutFor(), {
      doc: document, win: window, onTaskSelect: selectStageTask, onTaskListJump: jumpToActiveGroup, routeMap: true, relay: true,
      relayEffects: !stageEffectsReduced(stageViewportProfile(window.innerWidth)),
    }));
  } catch (e) {
    stageApi = null;                          // 构造失败只是不显示舞台
  }
  applyStageFold(readStageFold(), false);
  return root;
}

// ============================================================
// 七之二、T66 舞台：布局分档 / 折叠记忆 / 场景推送
// ============================================================
const STAGE_FOLD_KEY = "tgdl.active.stage.folded";

function applyStageFx(refresh) {
  const profile = stageViewportProfile(window.innerWidth);
  if (stageApi && stageApi.setRelayEffects(!stageEffectsReduced(profile)) && refresh) refreshStage();
}

// 分档只按视口宽度（结构档位），并发数交给场景里的 parallel 驱动槽位。
// 640–1023 用 tablet：桌面三列几何 + 队列换行到舱内下方（舞台高落 260–320）。
function stageLayoutFor() {
  const w = (typeof window !== "undefined" && Number(window.innerWidth)) || 1024;
  const profile = stageViewportProfile(w);
  return { mobile: profile === "mobile", compact: false, tablet: profile === "tablet", concurrency: 4 };
}

function readStageFold() {
  try {
    return typeof localStorage !== "undefined" && localStorage.getItem(STAGE_FOLD_KEY) === "1";
  } catch (e) {
    return false;                             // 隐私模式/禁用存储：默认展开
  }
}

function writeStageFold(on) {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(STAGE_FOLD_KEY, on ? "1" : "0");
  } catch (e) { /* 仅 UI 偏好，写不进不影响使用 */ }
}

function applyStageFold(on, persist) {
  stageCollapsed = !!on;
  if (refs && refs.overview) {
    refs.overview.setAttribute("data-folded", stageCollapsed ? "on" : "off");
  }
  if (refs && refs.stagePanel) refs.stagePanel.hidden = stageCollapsed;
  if (stageFoldBtn) {
    stageFoldBtn.textContent = tr(stageCollapsed ? "展开舞台" : "收起舞台");
    stageFoldBtn.setAttribute("aria-expanded", stageCollapsed ? "false" : "true");
  }
  if (stageCollapsed) {
    if (stageApi) stageApi.pause();           // 收起即停共享 rAF，不空转
    // 收起后仍要立刻刷新状态带（含「每任务胶囊」），但不重新驱舞台（避免 rAF 复启）
    const scene = buildStageScene(lastStates, stageFocusId, hintReason, accounts);
    if (scene.focusId) stageFocusId = scene.focusId;
    if (scene.focusId && stageDiskKey === scene.focusId && stageDisk) scene.disk = stageDisk;
    syncStageBand(scene);
  } else {
    refreshStage();
  }
  if (persist) writeStageFold(stageCollapsed);
}

function toggleStageFold() {
  applyStageFold(!stageCollapsed, true);
}

function selectStageTask(tid) {
  stageFocusId = String(tid || "");
  refreshStage();                             // 只切焦点，不跳页、不重排舞台
}

// 把当前快照推给舞台并同步状态带（事件帧/轮询帧都只经这一条路）。
function refreshStage() {
  if (!refs || !stageApi) return;
  const scene = buildStageScene(lastStates, stageFocusId, hintReason, accounts);
  if (scene.focusId) stageFocusId = scene.focusId;
  if (scene.focusId && stageDiskKey === scene.focusId && stageDisk) scene.disk = stageDisk;
  stageApi.update(scene);
  syncStageBand(scene);
  refreshDiskSpace(scene.focusId);
}

// 保存位置剩余空间：30s 节流；读不到就不显示（不阻塞刷新主链、不弹错）。
export function normalizeStageDiskInfo(info) {
  const a = info?.ok === true && info.scope === "task";
  const unknown = info?.scope === "task" && info.capacity_unknown === true;
  const metric = k => a && typeof info[k] === "number" && Number.isFinite(info[k]) && info[k] >= 0 ? info[k] : null;
  return {
    scope: "task", available: unknown ? null : a, free: metric("free"), total: metric("total"), used: metric("used"),
    writable: a && typeof info.writable === "boolean" ? info.writable : null,
    writeBps: metric("write_bps"), simulated: a && info.simulated === true,
    ...(unknown && info.storage_kind === "smb" ? {
      storageKind: "smb", profileState: info.profile_state === "verified" ? "verified" : "unavailable",
      label: typeof info.label === "string" ? info.label.slice(0, 40) : "",
      subdir: typeof info.subdir === "string" ? info.subdir.slice(0, 240) : "",
    } : {}),
  };
}

async function refreshDiskSpace(taskId) {
  const key = String(taskId || "");
  if (key !== stageDiskKey) {
    stageDiskKey = key;
    stageDiskAt = 0;
    stageDisk = null;
    ++stageDiskRequest;
  }
  const now = Date.now();
  if (!key || now - stageDiskAt < STAGE_DISK_TTL_MS) return;
  stageDiskAt = now;
  const request = ++stageDiskRequest;
  let value;
  try {
    const info = await window.pywebview.api.disk_space(key);
    value = normalizeStageDiskInfo(info);
  } catch (e) {
    value = { scope: "task", available: null };
  }
  if (request !== stageDiskRequest || key !== stageFocusId) return;
  stageDisk = value;
  refreshStage();
}

function syncStageBand(scene) {
  if (!refs) return;
  const s = scene || {};
  const c = s.counts || {};
  const copy = stagePhaseCopy(s.phase, s);
  const countdown = Math.max(0, Number(s.countdown) || 0);
  if (refs.bandCounts) {
    refs.bandCounts.textContent = tr("完成") + " " + Math.max(0, Number(c.done) || 0) +
      " · " + tr("跳过") + " " + Math.max(0, Number(c.skip) || 0) +
      " · " + tr("失败") + " " + Math.max(0, Number(c.fail) || 0) +
      " · " + tr("进行") + " " + Math.max(0, Number(c.active) || 0) +
      " · " + tr("暂停") + " " + Math.max(0, Number(c.paused) || 0);
  }
  if (refs.bandSize) {
    const totalSize = Math.max(0, Number(s.totalSize) || 0);
    const text = totalSize > 0
      ? human(Math.max(0, Number(s.totalBytes) || 0)) + " / " + human(totalSize)
      : "";
    setTextSafely(refs.bandSize, text);
    refs.bandSize.hidden = totalSize <= 0;
  }
  if (refs.bandPhase) {
    refs.bandPhase.textContent = s.tasks && s.tasks.length
      ? copy.label + " · " + copy.status
      : "暂无进行中任务";
  }
  if (refs.bandCountdown) {
    refs.bandCountdown.textContent = countdown > 0 ? "限流 " + countdown + "s" : "";
    refs.bandCountdown.hidden = countdown <= 0;
  }
  // 折叠态：多任务时给「每任务一条」的胶囊，避免只剩一条聚合读数看不出是谁
  if (refs.bandTasks) {
    const tasks = Array.isArray(s.tasks) ? s.tasks : [];
    const folded = stageCollapsed && tasks.length > 1;
    refs.bandTasks.hidden = !folded;
    if (folded) {
      const pctOf = function (t) {
        const total = Math.max(0, Number(t && t.task_total) || 0);
        const done = Math.max(0, Number(t && t.task_finished) || 0);
        return total > 0 ? Math.round(done * 100 / total) : 0;
      };
      // 窄屏一行只放得下两条：4 条会把任务名挤成「5…」；桌面留 4 条。
      const limit = (typeof window !== "undefined" && Number(window.innerWidth) < 640) ? 2 : 4;
      const key = limit + "|" + tasks.map(function (t) {
        return String(t && t.task_id || "") + ":" + String(t && t.phase || "") + ":" + pctOf(t);
      }).join("|");
      if (refs.bandTasks.dataset.key !== key) {
        refs.bandTasks.dataset.key = key;
        refs.bandTasks.textContent = "";
        const shown = tasks.slice(0, limit);
        for (let i = 0; i < shown.length; i++) {
          (function (t) {
            const tid = String(t && t.task_id || "");
            const label = stagePhaseCopy(t && t.phase, t);
            const chip = el("button", {
              class: "ac-band-task", type: "button",
              dataset: { phase: String(t && t.phase || ""), tone: label.tone },
              title: String(t && t.title || "") + " · " + label.label,
            }, [
              el("span", { class: "ac-band-task-name", text: String(t && t.title || "任务") }),
              el("span", { class: "ac-band-task-pct", text: pctOf(t) + "%" }),
              el("span", { class: "ac-band-task-ph", text: label.label }),
            ]);
            chip.addEventListener("click", function () { selectStageTask(tid); });
            refs.bandTasks.appendChild(chip);
          })(shown[i]);
        }
        if (tasks.length > shown.length) {
          refs.bandTasks.appendChild(el("span", {
            class: "ac-band-task-more",
            text: activeCount("hiddenTasks", tasks.length - shown.length),
          }));
        }
      }
    } else {
      refs.bandTasks.dataset.key = "";
    }
  }
}

// ============================================================
// 八、状态刷新主链（refreshActive app.js:1104-1167）
// ============================================================
export function applyActiveDelta(previous, packet) {
  if (!packet || !Array.isArray(packet.order) || !Array.isArray(packet.tasks) ||
      (!packet.reset && !Array.isArray(previous))) return null;
  const next = new Map((packet.reset ? [] : previous).map(s => [s.task_id, s]));
  const seen = new Set();
  for (const change of packet.tasks) {
    const state = change?.full || change?.meta;
    const id = state?.task_id;
    if (typeof id !== "string" || !id || seen.has(id)) return null;
    seen.add(id);
    if (change.full) {
      if (!Array.isArray(state.items)) return null;
      next.set(id, state);
      continue;
    }
    const prior = next.get(id);
    if (!prior || !Array.isArray(change.edits) || prior.items.length !== change.length) return null;
    const items = change.edits.length ? prior.items.slice() : prior.items;
    for (const edit of change.edits) {
      if (!Array.isArray(edit)) return null;
      const [i, item] = edit;
      if (!Number.isSafeInteger(i) || !items[i] || !item ||
          items[i].src !== item.src || items[i].mid !== item.mid) return null;
      items[i] = item;
    }
    next.set(id, { ...state, items });
  }
  if (new Set(packet.order).size !== packet.order.length || packet.order.some(id => !next.has(id))) return null;
  return packet.order.map(id => next.get(id));
}

function watchActive(enabled) {
  streamStates = null;
  lastStreamAt = 0;
  ++viewEpoch;
  window.dispatchEvent(new CustomEvent("tg:watch_active", { detail: enabled }));
}

function onActiveDelta(ev) {
  if (pollStopped || document.hidden) return;
  const next = applyActiveDelta(streamStates, ev.detail);
  if (!next) {
    watchActive(true);
    void refreshActive();
    return;
  }
  const heartbeat = streamStates && !next.length && !streamStates.length && !lastStates.length;
  streamStates = next;
  lastStreamAt = performance.now();
  ++viewEpoch;
  if (!heartbeat || offline) void refreshActive(next);
}

function streamCurrent() {
  return streamStates !== null &&
    performance.now() - lastStreamAt < (streamStates.length ? 3600 : 12500);
}

async function refreshActive(snapshotStates) {
  if (!refs || pollStopped || document.hidden) return;
  let states = Array.isArray(snapshotStates) ? snapshotStates : null;
  if (!states) {
    if (refreshBusy) return;
    const epoch = viewEpoch;
    refreshBusy = true;
    try {
      if (!(await ensureApi()) || epoch !== viewEpoch) return;
      states = await window.pywebview.api.active_states();
      if (epoch !== viewEpoch || document.hidden || pollStopped) return;
    } catch (e) {
      if (epoch === viewEpoch) setOffline(true, e);
      return;
    } finally {
      refreshBusy = false;
    }
  }
  setOffline(false);
  if (!Array.isArray(states)) states = [];
  lastStates = states;

  // T57 C7：对账前置（空态早退之前；abort 键释放必须覆盖空 states 路径）
  reconcileAll(states);

  const running = states.length > 0;
  if (!running) {
    refs.history.update(null, []);
    stageFocusId = "";
    refreshStage();                         // 清舞台/状态带（无任务不产帧）
    // 空态收口（app.js:1112-1119）：清选择/隐藏概览与批量/清列表/显示空态
    selectionSetKeys([]);
    wrapSelClear(true);
    refs.empty.hidden = false;
    refs.overview.hidden = true;
    refs.fetchBar.hidden = true;
    // 2.1 空态页头口径：选择/全选隐藏，只显静态提示
    refs.selectBtn.hidden = true;
    refs.selAllBtn.hidden = true;
    refs.listSelect.hidden = true;
    refs.sub.textContent = tr("实时监控所有下载进度，点击任意任务查看消息详情");
    clearGroups();
    syncSelUI(sel.state);
    pendingRecentJump = null;
    return;
  }
  refs.empty.hidden = true;
  refs.overview.hidden = false;
  // 全选入口仅由 syncSelUI 按当前选择状态显示。
  refs.selectBtn.hidden = false;
  refs.listSelect.hidden = false;

  // 总览（app.js:1123-1157）；T64 读数走 620ms 四段缓出滚动
  const a = overviewAggregate(states);
  refs.history.update(a,states);
  refs.prog.set(a.pct);
  rollPct.set(a.pct);
  if (a.speed > 0) rollSpeed.set(a.speed);
  else {
    rollSpeed.stop();
    refs.bandSpeed.textContent = "—";
  }
  if (a.etaSec != null) {
    rollEta.set(a.etaSec);
  } else {
    rollEta.stop();                       // speed 0 → "--"（app.js:1152-1153）
    refs.bandEta.textContent = "--";
  }
  refs.sub.textContent = overviewSubText(states.length, activeLanguage());
  // T66：三张统计卡的读数并入状态带，舞台只由同一快照喂帧
  refreshStage();

  // fetching 同源抓取行（app.js:1138-1146）
  refs.fetchBar.hidden = a.fetchDetails.length === 0;
  if (a.fetchDetails.length) setTextSafely(refs.fetchText, a.fetchDetails.join("；"));

  // 组/卡增量（app.js:1165-1166 syncActiveList）
  syncGroups(states);
  syncSelUI(sel.state);
  resolveRecentJump();
}

// 对账（app.js:1354-1386 reconcilePendingOps + 空态路径覆盖）
function reconcileAll(states) {
  if (pendingOps.map.size === 0) return;
  const entries = [];
  for (const [key, e] of pendingOps.map) entries.push({ key: key, ctx: e.ctx });
  const released = planReconcile(entries, states);
  for (let i = 0; i < released.length; i++) pendingOps.release(released[i]);
}

// ============================================================
// 九、组/卡渲染（syncActiveList/syncCards/updateCard app.js:1302-1498）
// ============================================================
function clearGroups() {
  for (const gid of Array.from(segs.keys())) destroySeg(gid);
  while (refs.list.firstChild) refs.list.removeChild(refs.list.firstChild);
}

function syncGroups(states) {
  const live = new Set();
  for (let i = 0; i < states.length; i++) {
    const s = states[i] || {};
    const gid = String(s.task_id || "");
    if (!gid) continue;
    live.add(gid);
    let g = groupByGid(gid);
    let isNew = false;
    if (!g) {
      isNew = true;                     // 仅新组需填选号控件（1s 轮询不重建，app.js:1305）
      g = buildGroup(gid);
      refs.list.append(g);
    }
    // 组头（app.js:1327-1331；title/计数字段每拍同文不重写）
    const groupName = g.querySelector(".ac-gname");
    const groupTitle = s.title || "任务";
    setTextSafely(groupName, groupTitle);
    if (groupName.title !== groupTitle) groupName.title = groupTitle;
    setTextSafely(g.querySelector(".ac-gstat"), groupStatText(s, activeLanguage()));
    // 「任务 N」只随条目数刷新；展开态由 aria-expanded 保留（不重建组头）
    setTextSafely(g.querySelector(".ac-gfold"),
      "任务 " + (Array.isArray(s.items) ? s.items.length : 0));
    // 轮询侧阶段位（无 index；事件侧 index 不被轮询覆盖）
    updateGroupPhaseEl(g, s.phase || "", s.phase_detail || "", null, null);
    // 任务级健康提示条：无 health 隐藏，同文不重写（纯 DOM 文本写入）
    const health = healthText(s.health);
    const healthBar = g.querySelector(".ac-health");
    if (healthBar) {
      healthBar.hidden = !health.text;
      if (health.text) {
        if (healthBar.getAttribute("data-tone") !== health.tone) {
          healthBar.setAttribute("data-tone", health.tone);
        }
        setTextSafely(healthBar, health.text);
      }
    }
    // 恢复跳过按钮三态（app.js:1402-1428）
    updateGroupResumeSkip(g, s);
    // 组级暂停/继续文案（全暂停 → 继续；有进行中 → 暂停）
    syncGroupPause(g, s);
    // 卡片（app.js:1335）
    syncCards(g.querySelector(".ac-gbody"), s);
    if (isNew) {
      applyGroupFold(g);                 // 折叠记忆只在新建组时套用
      renderSegFor(gid, g);              // T52：新建组一次填入（含骨架组语义承接）
    }
  }
  // 掉组清理（app.js:1337-1339）
  for (const node of Array.from(refs.list.children)) {
    const gid2 = node.getAttribute("data-gid") || "";
    if (!live.has(gid2)) {
      destroySeg(gid2);
      collapsedGroups.delete(gid2);      // 折叠记忆跟随组生命周期
      node.remove();
    }
  }
  const { groups, actions } = buildActiveSelectionIndex(states);
  selectionSetKeys(Array.from(actions.keys()), groups, actions);
}

function groupByGid(gid) {
  return refs.list.querySelector('.ac-group[data-gid="' + qAttr(gid) + '"]');
}

export function groupSelectionState(keys, selected) {
  let count = 0;
  for (const key of keys) if (selected.has(key)) count++;
  return count === 0 ? "false" : count === keys.length ? "true" : "mixed";
}

function groupKeys(group) {
  return Array.from(selGroupKeys.get(String(group.dataset.gid)) || []);
}

let activeOrderMode = "original";
function syncActiveOrderControl(control = refs?.listOrder) {
  if (!control) return;
  const locale = activeLanguage();
  if (control.dataset.locale !== locale) {
    const [label, ...options] = activeListOrderCopy(locale);
    control.setAttribute("aria-label", label);
    control.title = label;
    Array.from(control.options).forEach((option, index) => { option.textContent = options[index]; });
    control.dataset.locale = locale;
  }
  control.value = activeOrderMode;
}
function reorderActiveList() {
  if (!refs) return;
  // Use the same snapshot and keyed cards; no RPC, job reordering or selection reset.
  for (const state of lastStates) {
    if (!state) continue;
    const body = groupByGid(String(state.task_id))?.querySelector(".ac-gbody");
    if (body) syncCards(body, state);
  }
  syncSelUI(sel?.state);
}
let pendingRecentJump = null;
function resolveRecentJump() {
  const pending = pendingRecentJump;
  pendingRecentJump = null;
  if (pending?.isCurrent()) jumpToActiveGroup(pending.gid, true);
}
export function requestRecentTaskJump(gid, isCurrent) {
  if (!isCurrent()) return;
  if (refs?.list && groupByGid(gid) && !refreshBusy) {
    jumpToActiveGroup(gid, true);
    return;
  }
  pendingRecentJump = { gid, isCurrent };
  if (!refreshBusy) void refreshActive();
}
function jumpToActiveGroup(gid, explicitRecent = false) {
  const group = refs?.list && groupByGid(gid);
  if (!group) return;
  collapsedGroups.delete(gid);
  applyGroupFold(group);
  const head = group.querySelector(".ac-group-head");
  if (!head) return;
  head.setAttribute("tabindex","-1");
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
    || document.querySelector("#sh-root")?.getAttribute("data-v22-rm") === "on";
  // This direct user navigation is intentional; the scroll guard must not undo it.
  if (explicitRecent === true) window.__t8ScrollGuard?.guard.noteReader(window.performance.now());
  head.scrollIntoView({block:"start",inline:"nearest",behavior:explicitRecent === true || reduced?"instant":"smooth"});
  head.focus({preventScroll:true});
}

function buildGroup(gid) {
  const groupCheck = el("button", {
    class: "ac-group-check", type: "button", role: "checkbox",
    "aria-checked": "false", "aria-label": t("activeGroup"), hidden: true,
    onclick(ev) {
      ev.stopPropagation();
      if (!sel?.state.active) return;
      const keys = groupKeys(g);
      const clear = groupSelectionState(keys, selSelected) === "true";
      for (const key of keys) {
        if (clear) selSelected.delete(key);
        else selSelected.add(key);
      }
      sel.replaceSelected(selSelected);
    },
  });
  const gAbort = el("button", {
    class: "u-btn u-btn--danger u-btn--md ac-gabort", type: "button",
    text: tr("中止任务"), "aria-label": tr("中止任务"), "data-short-label": tr("中止"),     // app.js:1322
    onclick: function (ev) { ev.stopPropagation(); askAbort(gid, [gAbort]); },
  });
  // 组折叠（桌面 + 手机通用）：头部 chevron，收起的组隐藏卡片列表。
  const gToggle = el("button", {
    class: "ac-gtoggle", type: "button", "aria-expanded": "true",
    "aria-label": tr("收起或展开该任务"), title: tr("收起/展开该任务"),
    onclick: function (ev) { ev.stopPropagation(); toggleGroupFold(gid); },
  });
  // 任务级暂停/继续：整组按条目批量 item_action，不打断其它任务。
  const gPause = el("button", {
    class: "u-btn u-btn--ghost u-btn--md ac-gpause", type: "button",
    text: tr("暂停"), disabled: true,
    onclick: function (ev) { ev.stopPropagation(); groupPauseToggle(gid, gPause); },
  });
  const gBody = el("div", { class: "ac-gbody" });
  // 「任务 N」只作计数标签（组折叠入口在 gToggle；旧按钮的开关目标并不在 DOM 里）。
  const gFold = el("span", { class: "ac-gfold", text: "任务 0" });
  const g = el("div", { class: "ac-group", dataset: { gid: gid } }, [
    el("div", { class: "ac-group-head" }, [
      el("div", { class: "ac-gtitle" }, [
        el("span", { class: "ac-gname", text: "" }),
        el("div", { class: "ac-group-summary" }, [
          groupCheck,
          el("span", { class: "ac-gstat", text: "" }),
          el("span", { class: "ac-phase", dataset: { phase: "" } }, [
            el("span", { class: "ac-phase-dot", "aria-hidden": "true" }),
            el("span", { class: "ac-phase-text", text: "" }),
            el("span", { class: "ac-phase-idx", text: "", hidden: true }),
          ]),
          gFold,
        ]),
      ]),
      gToggle,
      el("div", { class: "ac-stream-toolbar" }, [
        el("div", { class: "ac-stream-controls", role: "group", "aria-label": tr("任务操作") }, [
          el("div", { class: "ac-acct", dataset: { acctTid: gid } }), gPause, gAbort,
        ]),
      ]),
    ]),
    el("div", {
      class: "ac-health", role: "status", hidden: true, "data-tone": "warn",
    }),
    gBody,
  ]);
  return g;
}

// ---- 组折叠 / 任务级暂停继续 ----
function applyGroupFold(g) {
  if (!g) return;
  const gid = g.getAttribute("data-gid") || "";
  const on = collapsedGroups.has(gid);
  g.classList.toggle("is-collapsed", on);
  const t = g.querySelector(".ac-gtoggle");
  if (t) {
    t.setAttribute("aria-expanded", on ? "false" : "true");
  }
}

function toggleGroupFold(gid) {
  const g = groupByGid(gid);
  if (!g) return;
  if (collapsedGroups.has(gid)) collapsedGroups.delete(gid);
  else collapsedGroups.add(gid);
  applyGroupFold(g);
}

// 组级暂停/继续文案随快照切换：全暂停 → 「继续」；有进行中 → 「暂停」。
function groupPauseState(s) {
  const c = (s && s.counts) || {};
  const paused = Number(c.paused) || 0;
  const active = Number(c.active) || 0;
  return {
    mode: paused > 0 && active === 0 ? "resume" : "pause",
    enabled: paused > 0 || active > 0,
  };
}

function syncGroupPause(g, s) {
  const btn = g && g.querySelector(".ac-gpause");
  if (!btn || btn.dataset.busy === "1") return;      // 忙态由 PendingOps 接管
  const st = groupPauseState(s);
  const label = tr(st.mode === "resume" ? "继续" : "暂停");
  btn.dataset.mode = st.mode;
  if (btn.textContent !== label) btn.textContent = label;
  btn.disabled = !st.enabled;
}

function findGroupState(gid) {
  for (let i = 0; i < lastStates.length; i++) {
    if (String((lastStates[i] && lastStates[i].task_id) || "") === gid) return lastStates[i];
  }
  return null;
}

async function groupPauseToggle(gid, btn) {
  const s = findGroupState(gid);
  if (!s || !btn) return;
  const st = groupPauseState(s);
  const keys = [];
  const items = Array.isArray(s.items) ? s.items : [];
  for (let i = 0; i < items.length; i++) {
    const it = items[i] || {};
    if (st.mode === "pause" && (it.status === "下载中" || it.status === "等待中")) {
      keys.push({ src: it.src, mid: it.mid });
    } else if (st.mode === "resume" && it.status === "已暂停") {
      keys.push({ src: it.src, mid: it.mid });
    }
  }
  if (!keys.length) return;
  const key = "group:" + gid + ":" + st.mode;
  if (pendingOps.has(key)) return;
  pendingOps.pend(key, {
    label: busyLabelFor(st.mode), busyText: busyLabelFor(st.mode), node: btn,
    ctx: { tid: gid },
  });
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    const r = await window.pywebview.api.item_action(gid, st.mode, keys); // 同步直调
    if (needLoginToasted(r)) { pendingOps.release(key); return; }
    if (!r || !r.ok) {
      pendingOps.release(key);
      return showErr("任务操作失败", (r && r.error) || "操作未生效");
    }
    pendingOps.release(key);          // 组级操作不在卡片键的 reconcile 范围内
    deferRefresh(250);
  } catch (e) {
    pendingOps.release(key);
    return showErr("任务操作失败", e);
  }
}

// 阶段位双更新（app.js:1238-1244 updateGroupPhase；text 全源、index 仅事件源）
function updateGroupPhaseEl(g, phase, text, index, total) {
  const pe = g.querySelector(".ac-phase");
  if (!pe) return;
  if (pe.getAttribute("data-phase") !== phase) pe.setAttribute("data-phase", phase);
  text = activePhaseDetail(phase, text);
  const txt = pe.querySelector(".ac-phase-text");
  if (txt && txt.textContent !== text) txt.textContent = text;
  const idx = pe.querySelector(".ac-phase-idx");
  if (idx) {
    // phase_index/phase_total 进度显示（行为需求 §2；终态/空相位收起）
    if (!phase) idx.hidden = true;
    else if (index != null && total != null) {
      const s = index + "/" + total;
      if (idx.textContent !== s) idx.textContent = s;
      idx.hidden = false;
    }
  }
}

function syncCards(body, s) {
  const backend = Array.isArray(s.items) ? s.items : [];
  const items = activeGroupOrder(backend, activeOrderMode, activeLanguage());
  const prior = new Map(Array.from(body.querySelectorAll(".ac-card"), card => [card.dataset.ck, card]));
  const live = new Set();
  const ordered = [];
  const previousFocus = document.activeElement;
  for (const it of items) {
    if (!it) continue;
    const ck = cardKeyOf(s.task_id, it.src, it.mid);
    if (live.has(ck)) continue;
    live.add(ck);
    const card = prior.get(ck) || buildCard(s.task_id, it, ck);
    if (card._acItem !== it || card._acLang !== activeLanguage()) {
      updateCard(card, s.task_id, it, ck);
      card._acItem = it;
      card._acLang = activeLanguage();
    }
    ordered.push(card);
  }
  for (const [key, node] of prior) {
    if (!live.has(key)) node.remove();
  }
  let cursor = body.firstElementChild;
  for (const card of ordered) {
    if (card === cursor) cursor = cursor.nextElementSibling;
    else body.insertBefore(card, cursor);
  }
  if (previousFocus && document.activeElement !== previousFocus && body.contains(previousFocus)) {
    previousFocus.focus({ preventScroll: true });
  }
}

function buildCard(tid, it, ck) {
  const cbox = el("button", {
    class: "ac-cbox", type: "button", role: "checkbox", "aria-checked": "false",
    "aria-label": tr("选择") + " " + String(it.name || ""), tabindex: "-1",
    onclick: function (ev) { ev.stopPropagation(); toggleSelOne(ck); },
  }, [el("span", { class: "ac-cbox-mark", "aria-hidden": "true", text: "" })]);
  const cname = el("button", {
    class: "ac-cname", type: "button", "aria-expanded": "false",
    text: String(it.name || ""),
    onclick: function (ev) { ev.stopPropagation(); toggleExpand(ck); },
  });
  const cmeta = el("div", { class: "ac-cmeta" }, [
    el("span", { class: "ac-sp", text: "" }),
    el("span", { class: "ac-prog", text: "" }),
    el("span", { class: "ac-cpercent", text: "" }),
    el("span", { class: "ac-phone-eta", text: "" }),
    el("span", { class: "ac-src", text: tr(String(it.src || "")) }),
    el("span", { class: "ac-acct-badge", text: tr("小号"), hidden: true }),  // app.js:1211/1456-1462
  ]);
  const badge = el("span", { class: "ac-badge", text: "" });
  const actionsBox = el("div", { class: "ac-cactions" });
  const card = el("div", { class: "ac-card", dataset: { ck: ck, st: "" } }, [
    el("div", {
      class: "ac-ctop",
      onclick: function () { toggleExpand(ck); },
    }, [
      cbox,
      el("div", { class: "ac-cmain" }, [cname, cmeta]),
      badge,
      actionsBox,
    ]),
    el("div", { class: "ac-cbar" }, [el("div", { class: "ac-cfill", dataset: { state: "" } })]),
    el("div", { class: "ac-cfoot" }, [
      el("span", { class: "ac-foot-main", text: "" }),
    ]),
    el("span", { class: "ac-cerr", role: "alert", hidden: true, text: "" }),
    el("div", { class: "ac-cdetail", inert: "" }, [
      el("div", { class: "ac-cdetail-body" }, [
        el("div", { class: "ac-phone-detail" }, [
          el("strong", { class: "ac-full-name", text: "" }),
          el("span", { class: "ac-full-meta", text: "" }),
        ]),
        el("p", { class: "ac-full-error", text: "" }),
        el("p", { class: "ac-cdetail-text", text: "" }),
        el("details", { class: "ac-cerr-tech", hidden: true }, [
          el("summary", { text: tr("技术详情") }),
          el("pre", { class: "ac-cerr-tech-text", text: "" }),
        ]),
      ]),
    ]),
  ]);
  card._acTid = tid;
  card._acCbox = cbox;
  return card;
}

function setFileExpanded(card, expanded) {
  card.classList.toggle("is-expanded", expanded);
  card.querySelector(".ac-cname")?.setAttribute("aria-expanded", String(expanded));
  card.querySelector(".ac-cdetail")?.toggleAttribute("inert", !expanded);
}

function updateCard(card, tid, it, ck) {
  // 类切换（app.js:1450-1451；expanded/checked）
  const isExpanded = expandedActive.has(ck);
  setFileExpanded(card, isExpanded);
  card.classList.toggle("is-sel", sel && sel.state.active && selSelected.has(ck));
  const cbox = card._acCbox;
  if (cbox) {
    const on = sel && sel.state.active && selSelected.has(ck);
    cbox.setAttribute("aria-checked", on ? "true" : "false");
    const mark = cbox.querySelector(".ac-cbox-mark");
    if (mark && mark.textContent !== (on ? "✓" : "")) mark.textContent = on ? "✓" : "";
    cbox.tabIndex = sel && sel.state.active ? "0" : "-1";
  }
  // 同文不重写（app.js:1452-1455）；N-04：已存在/已跳过不展示速度
  setTextSafely(card.querySelector(".ac-cname"), String(it.name || ""));
  setTextSafely(card.querySelector(".ac-full-name"), String(it.name || ""));
  const noTransfer = it.status === "已存在" || it.status === "已跳过";
  setTextSafely(card.querySelector(".ac-sp"), noTransfer ? "—" : humanSpeed(it.speed));
  setTextSafely(card.querySelector(".ac-prog"), human(it.done) + " / " + human(it.size));
  const percent = Math.min(100, Math.max(0, Number(it.pct) || 0));
  const percentLabel = Math.round(percent) + "%";
  setTextSafely(card.querySelector(".ac-cpercent"), percentLabel);
  card.style.setProperty("--ac-row-progress", percent.toFixed(1) + "%");
  setTextSafely(card.querySelector(".ac-src"), tr(String(it.src || "")));
  // 徽位（app.js:1463-1466）
  const bc = activeBadgeClass(it.status);
  // Retain the decoded frame across progress updates, sorting and folding.
  // A completed item switches to a local frame even if the preview expired.
  if (!card._acItem || activeBadgeClass(card._acItem.status) !== bc ||
      card._acItem.name !== it.name || card._acLang !== activeLanguage()) {
    const main = card.querySelector(".ac-cmain");
    main?.querySelector("tvd-item-media")?.remove();
    const media = createItemMedia(tid, it);
    if (media) main?.prepend(media);
  }
  if (card.dataset.rowTone !== bc) card.dataset.rowTone = bc;
  const badge = card.querySelector(".ac-badge");
  if (badge) {
    setTextSafely(badge, tr(it.status));
    const cls = "ac-badge " + bc;
    if (badge.className !== cls) badge.className = cls;
  }
  // 进度条（app.js:1467-1471）
  const fill = card.querySelector(".ac-cfill");
  if (fill) {
    fill.style.width = (Number(it.pct) || 0) + "%";
    const fs = bc === "done" ? "done" : bc === "fail" ? "fail" : bc === "paused" ? "paused" : "";
    if (fill.getAttribute("data-state") !== fs) fill.setAttribute("data-state", fs);
  }
  // 剩余时间（app.js:1472-1473）
  const etaSingle = it.speed ? (it.size - it.done) / it.speed : null;
  const etaText = humanSec(etaSingle);
  const remaining = tr("剩余") + " " + etaText;
  setTextSafely(card.querySelector(".ac-foot-main"), String(it.date || "") + " · " + remaining);
  const phoneEta = card.querySelector(".ac-phone-eta");
  setTextSafely(phoneEta, etaSingle > 0 ? etaText : "");
  phoneEta.title = remaining;
  setTextSafely(card.querySelector(".ac-full-meta"),
    [it.date, tr(it.src), it.acct === "alt1" ? tr("小号") : "", human(it.done) + " / " + human(it.size),
      (noTransfer ? "—" : humanSpeed(it.speed)), remaining].filter(Boolean).join(" · "));
  setTextSafely(card.querySelector(".ac-full-error"), String(it.error || ""));
  // 错误位（app.js:1474-1486：有值更新/无值隐藏）
  const errEl = card.querySelector(".ac-cerr");
  if (errEl) {
    if (it.error) {
      if (errEl.textContent !== it.error) errEl.textContent = it.error;
      errEl.hidden = false;
    } else {
      errEl.textContent = "";
      errEl.hidden = true;
    }
  }
  // 技术细节折叠展示：有 error_technical 才出现，默认收起（无 open 属性）。
  const techEl = card.querySelector(".ac-cerr-tech");
  if (techEl) {
    const tech = String(it.error_technical || "");
    if (tech) {
      techEl.hidden = false;
      setTextSafely(techEl.querySelector(".ac-cerr-tech-text"), tech);
    } else {
      techEl.hidden = true;
      if (techEl.hasAttribute("open")) techEl.removeAttribute("open");
    }
  }
  // 账号标记（app.js:1456-1462：acct==="alt1" 显示「小号」）
  const ab = card.querySelector(".ac-acct-badge");
  if (ab) ab.hidden = it.acct !== "alt1";
  // 动作按钮只在状态变化时重建（app.js:1488-1492），busy 回填同渲染
  const st = String(it.status || "");
  // T64 完成闪烁：仅状态跃迁到 done 的那一拍触发（首帧已 done 不闪）；
  // 播完摘类，动画对象随释放（document.getAnimations() 不留残留）。
  const prevSt = card.getAttribute("data-st");
  if (st === "done" && prevSt && prevSt !== "done" && fill) {
    fill.classList.remove("is-flash");
    void fill.offsetWidth;                  // 强制重排，允许同卡再次播放
    fill.classList.add("is-flash");
    setTimeout(function () { fill.classList.remove("is-flash"); }, FLASH_MS);
  }
  if (card.getAttribute("data-st") !== st) {
    card.setAttribute("data-st", st);
    rebuildItemActions(card, tid, it, ck);
  } else {
    syncActionBusy(card, ck, it);
  }
  // 已缓存消息原文回填（app.js:1493-1497；未拉取留空）
  if (activeTexts.has(ck)) {
    setTextSafely(card.querySelector(".ac-cdetail-text"),
      activeTexts.get(ck) || tr("（该消息无文字内容）"));
  }
}

// 单项动作按钮（app.js:1169-1192 activeItemButtons；glyph/title 对齐旧壳）
const ACTION_GLYPH = {
  resume: "m8 5 11 7-11 7z", remove: "m6 6 12 12M18 6 6 18",
  pause: "M9 5v14M15 5v14", skip: "M4 18h5a4 4 0 0 0 4-4V9m-4 0 4-4 4 4m2-4v14",
};
function activeActionGlyph(action) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "ac-glyph");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ACTION_GLYPH[action] || "");
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", "currentColor");
  path.setAttribute("stroke-width", "1.8");
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.append(path);
  return svg;
}
const ACTION_TITLE = { resume: "继续", remove: "移除", pause: "暂停", skip: "跳过" };
function rebuildItemActions(card, tid, it, ck) {
  const box = card.querySelector(".ac-cactions");
  if (!box) return;
  box.textContent = "";
  const acts = itemButtonsFor(it.status);
  for (let i = 0; i < acts.length; i++) {
    (function (action) {
      const b = el("button", {
        class: "ac-action" + (action === "remove" ? " ac-action--danger" : ""),
        type: "button", title: tr(ACTION_TITLE[action] || action),
        "aria-label": tr(ACTION_TITLE[action] || action),
        onclick: function (ev) { ev.stopPropagation(); activeItem(tid, it, action, b, ck); },
      }, [activeActionGlyph(action)]);
      b.dataset.action = action;
      box.append(b);
    })(acts[i]);
  }
  syncActionBusy(card, ck, it);
}
// 渲染期读 PendingOps 回填忙态（app.js:1172-1179）
function syncActionBusy(card, ck, it) {
  const box = card.querySelector(".ac-cactions");
  if (!box) return;
  const btns = box.querySelectorAll(".ac-action");
  for (let i = 0; i < btns.length; i++) {
    const b = btns[i];
    const pv = pendingOps.view(ck + ":" + b.dataset.action);
    const busy = !!pv;
    if (b.disabled !== busy) b.disabled = busy;
    b.classList.toggle("is-busy", busy);
    const title = tr(pv ? (pv.label || ACTION_TITLE[b.dataset.action]) : (ACTION_TITLE[b.dataset.action] || ""));
    if (b.getAttribute("title") !== title) b.setAttribute("title", title);
    b.setAttribute("aria-busy", busy ? "true" : "false");
  }
}

// 恢复跳过按钮（app.js:1402-1428 updateGroupResumeSkip）
function updateGroupResumeSkip(g, s) {
  const n = (s.counts && Number(s.counts.skip)) || 0;
  let btn = g.querySelector(".ac-gresume");
  if (n <= 0) {
    if (btn) btn.remove();
    return;
  }
  const pv = pendingOps.view("resumeskip:" + s.task_id);
  if (!btn) {
    if (pv) return; // busy 重建窗口：下一拍补建（不闪烁）
    btn = el("button", {
      class: "u-btn u-btn--ghost u-btn--md ac-gresume", type: "button",
      text: resumeSkipLabel(n),
      onclick: function (ev) { ev.stopPropagation(); resumeSkipped(s.task_id, btn, g); },
    });
    g.querySelector(".ac-stream-controls").append(btn);
  }
  const shortLabel = activeCount("restore", n);
  if (btn.dataset.shortLabel !== shortLabel) {
    btn.dataset.shortLabel = shortLabel;
    btn.setAttribute("aria-label", resumeSkipLabel(n));
  }
  // busy 回填只在态切换时写文本（spinner 动画不重启，app.js:1415-1427 同口径）
  if (pv) {
    if (!btn.classList.contains("is-busy")) {
      btn.disabled = true;
      btn.classList.add("is-busy");
      btn.textContent = "";
      btn.append(el("span", { class: "ac-spin", "aria-hidden": "true" }),
        document.createTextNode("↻ " + busyLabelFor("resumeskip")));
    }
  } else {
    const labelText = resumeSkipLabel(n);
    if (btn.classList.contains("is-busy")) {
      btn.classList.remove("is-busy");
      btn.disabled = false;
      btn.textContent = labelText;
    } else if (btn.textContent !== labelText) {
      btn.textContent = labelText;
    }
  }
}

// 文本安全写（同文不重写：app.js:1225-1229 setText 语义）
function setTextSafely(node, txt) {
  if (!node) return;
  const v = txt == null ? "" : String(txt);
  if (node.textContent !== v) node.textContent = v;
}

// ============================================================
// 十、tg 事件消费（app.js:1266-1300 onDlPhase / job_update / acct_hint）
// ============================================================
function onDlPhaseEvent(ev) {
  if (document.hidden || pollStopped) return;
  const detail = ev && ev.detail ? ev.detail : ev;
  const c = classifyDlPhase(detail);
  if (!c.valid || !refs) return;
  dlPhaseCache.set(detail.task_id, { phase: c.phase, text: c.text, index: c.index, total: c.total });
  let g = groupByGid(detail.task_id);
  // T49 骨架组：早期阶段先于首次轮询建组（app.js:1273-1295）；终态帧不建组
  if (!g && c.buildSkeleton) {
    g = buildGroup(detail.task_id);
    g.classList.add("is-skeleton");
    refs.list.append(g);
    renderSegFor(detail.task_id, g);
  }
  if (g) {
    g.classList.toggle("is-skeleton", false); // 轮询/后续事件补全后即非骨架
    updateGroupPhaseEl(g, c.phase, c.text, c.index, c.total);
  }
  // 阶段事件先于下一拍轮询到达：直接用事件阶段推进舞台（不查询、不补播）
  if (refs && stageApi && Array.isArray(lastStates)) {
    const i = lastStates.findIndex(function (s) { return s && String(s.task_id) === String(detail.task_id); });
    if (i >= 0 && c.phase) {
      const copy = Object.assign({}, lastStates[i]);
      copy.phase = c.phase;
      copy.phase_detail = c.text || copy.phase_detail;
      refreshStageFrom(copy);
    }
  }
}

// 用事件帧的临时快照替换同 task_id 后重推舞台，不写回 lastStates（轮询仍为准）。
function refreshStageFrom(patch) {
  if (!refs || !stageApi) return;
  const base = Array.isArray(lastStates) ? lastStates.slice() : [];
  for (let i = 0; i < base.length; i++) {
    if (base[i] && String(base[i].task_id) === String(patch.task_id)) base[i] = patch;
  }
  const scene = buildStageScene(base, stageFocusId, hintReason, accounts);
  if (scene.focusId && stageDiskKey === scene.focusId && stageDisk) scene.disk = stageDisk;
  if (scene.focusId) stageFocusId = scene.focusId;
  stageApi.update(scene);
  syncStageBand(scene);
}

function onJobUpdateEvent(ev) {
  const job = ev && ev.detail ? ev.detail : ev;
  const c = classifyDownloadJob(job);
  if (c.kind === "refresh" && refs && !streamCurrent()) refreshActive();
}

function onStateSnapshotEvent(ev) {
  const snapshot = ev && ev.detail ? ev.detail : null;
  if (!document.hidden && !pollStopped && snapshot && Array.isArray(snapshot.active)) {
    ++viewEpoch;
    streamStates = null;
    refreshActive(snapshot.active);
  }
}

function onAcctHintEvent(ev) {
  if (document.hidden || pollStopped) return;
  const raw = ev && ev.detail ? ev.detail : ev;
  const h = normAcctHint(raw);
  if (!h || (h.reason !== "flood_wait" && h.reason !== "slow")) return; // app.js:3536-3538
  const hasAlt = altAccounts().length >= 1;
  hintReason = h.reason;
  // 已有小号降级小字（app.js:3553-3558）；无小号大条文案（index.html:123）
  hintText = hasAlt
    ? "主号下载较慢（服务器限速）：任务可切换小号或保持自动分流"
    : "当前账号下载较慢（服务器限速），登录小号可自动分流提速";
  syncHintUI();
  refreshStage();                             // 限流提示先到：舞台按 flood_wait 呈现
}
function syncHintUI() {
  if (!refs) return;
  refs.hintBar.hidden = !hintText;
  setTextSafely(refs.hintTextEl, hintText);
}

// ============================================================
// 十一、选择模式（ui 桶 createSelectionController + 双动作条联动）
// ============================================================
// 选择镜像：createSelectionController 的 selected 集合不导出，但 toggle/
// selectAll/enter（clear）/exit 的全部入口均经本组包装——镜像与真集合
// 同步维护，渲染层读镜像（selSelected）零额外快照开销。
let selSelected = new Set();
let selAllKeys = [];
let selGroupKeys = new Map();
let activeSelectionActions = new Map();

export function buildActiveSelectionIndex(states) {
  const groups = new Map(), actions = new Map();
  for (const state of states || []) {
    if (state?.task_id == null) continue;
    const gid = String(state.task_id);
    if (!groups.has(gid)) groups.set(gid, new Set());
    for (const item of Array.isArray(state.items) ? state.items : []) {
      if (!item || item.mid == null) continue;
      const available = itemButtonsFor(item.status);
      if (!available.length) continue;
      const key = cardKeyOf(gid, item.src, item.mid);
      groups.get(gid).add(key);
      actions.set(key, available);
    }
  }
  return { groups, actions };
}

// Confirmation can only submit the original keys that remain selected and actionable.
export function eligibleBulkKeys(candidates, selected, actions, action) {
  return Array.from(new Set(candidates)).filter(key => selected.has(key) && actions.get(key)?.includes(action));
}

function selectionSetKeys(keys, groups = new Map(), actions = new Map()) {
  if (!sel) return;
  selGroupKeys = groups;
  activeSelectionActions = actions;
  sel.setKeys(keys);
  selAllKeys = keys.slice();
  if (sel.state.active && selSelected.size) {
    const live = new Set(keys);
    const previous = selSelected.size;
    for (const key of selSelected) if (!live.has(key)) selSelected.delete(key);
    if (selSelected.size !== previous) sel.replaceSelected(selSelected);
  }
}

function wrapSelToggle(ck) {
  if (!sel) return;
  if (selSelected.has(ck)) selSelected.delete(ck); else selSelected.add(ck);
  sel.toggle(ck);
}
function wrapSelClear(exit) {
  selSelected.clear();
  if (exit && sel) sel.exit(); else if (sel) sel.clear();
}
function wrapSelectAll(on) {
  selSelected.clear();
  if (on && sel) {
    for (const k of selAllKeys) selSelected.add(k);
    sel.selectAll();
  } else if (sel) {
    sel.clear();
  }
}

function toggleSelectMode() {
  if (!sel) return;
  const active = !sel.state.active;
  if (active) sel.enter(); else sel.exit();
  if (!active) selSelected.clear();

}
function selectAllToggle() {
  if (!sel?.state.active || sel.state.total === 0) return;
  const s = sel.state;
  wrapSelectAll(!s.all);
}
function toggleSelOne(ck) {
  if (!sel?.state.active || !activeSelectionActions.has(ck)) return;
  wrapSelToggle(ck);
}

// change 订阅回调：计数/动作可用门/条显隐/半全选文案/卡片勾选态
function syncSelUI(s) {
  if (!refs || !sel) return;
  const st = s || sel.state;
  const active = st.active === true;
  if (!active) selSelected.clear();   // exit/非选择态归零（防下次 enter 残留旧勾选）
  const count = active ? selSelected.size : 0;
  const anySel = active && count > 0;
  const groups = new Set(Array.from(selSelected, key => parseCardKey(key)?.tid).filter(Boolean));
  const lang = activeLanguage();
  const summary = active
    ? lang === "en" ? `${groups.size} tasks · ${count} videos selected`
      : lang === "ja" ? `${groups.size} 件のタスク・${count} 本を選択中`
      : `已选 ${groups.size} 个任务 · ${count} 条视频`
    : lang === "en" ? "Download list" : lang === "ja" ? "ダウンロード一覧" : "下载列表";
  setTextSafely(refs.bulkHint, summary);
  // 桌面条（app.js:1160-1163 hidden=size===0）
  refs.bulkBar.hidden = !anySel;
  setTextSafely(refs.bulkCount, selCountText(count, activeLanguage()));
  // 底部条（u-actionbar <768 fixed 悬浮；桌面形态仅桌面条，双形态互斥）

  // 动作可用门（消费 selection.can()；exit 恒禁）
  for (const key of ["resume", "pause", "skip", "remove"]) {
    const ok = sel.can(key) && Array.from(selSelected).some(ck => activeSelectionActions.get(ck)?.includes(key));
    const b = refs.bulkBtns[key];
    if (b) b.disabled = !ok;
  }
  // 全选按钮（半选/全选两态文案；非选择模式禁用）
  setTextSafely(refs.selectBtn, t(active ? "activeExit" : "activeSelect"));
  refs.selectBtn.setAttribute("aria-pressed", String(active));
  const bAll = refs.selAllBtn;
  if (bAll) {
    bAll.hidden = !active || st.total === 0;
    bAll.disabled = bAll.hidden;
    const lbl = t(st.all ? "activeNone" : "activeAll");
    if (bAll.textContent !== lbl) bAll.textContent = lbl;
  }
  // 根节点的选择模式态类（cbox 可见性/命中区 CSS 消费）
  refs.root.classList.toggle("is-selecting", active);
  for (const group of refs.list.querySelectorAll(".ac-group")) {
    const box = group.querySelector(".ac-group-check");
    if (!box) continue;
    const keys = active ? groupKeys(group) : [];
    box.hidden = !keys.length;
    if (box.hidden) continue;
    const state = groupSelectionState(keys, selSelected);
    box.setAttribute("aria-checked", state);
    box.setAttribute("aria-label", t("activeGroup") + " " + group.querySelector(".ac-gname").textContent);
    setTextSafely(box, state === "mixed" ? "−" : state === "true" ? "✓" : "□");
  }
  // 卡片勾选态镜像刷新（is-sel/aria-checked；O(活卡数)）
  const cards = refs.list.querySelectorAll(".ac-card");
  for (let i = 0; i < cards.length; i++) {
    const c = cards[i];
    const on = active && selSelected.has(c.getAttribute("data-ck"));
    c.classList.toggle("is-sel", on);
    const cb = c._acCbox;
    if (cb) {
      cb.setAttribute("aria-checked", on ? "true" : "false");
      const mark = cb.querySelector(".ac-cbox-mark");
      if (mark && mark.textContent !== (on ? "✓" : "")) mark.textContent = on ? "✓" : "";
      cb.disabled = !activeSelectionActions.has(c.getAttribute("data-ck"));
      cb.tabIndex = active && !cb.disabled ? 0 : -1;
    }
  }
}

// ============================================================
// 十二、展开与消息原文（app.js:1500-1517 toggleActiveExpand）
// ============================================================
function toggleExpand(ck) {
  const opening = !expandedActive.has(ck);
  if (opening) expandedActive.add(ck); else expandedActive.delete(ck);
  const card = refs.list.querySelector('.ac-card[data-ck="' + qAttr(ck) + '"]');
  if (card) setFileExpanded(card, opening);
  if (opening && !activeTexts.has(ck)) {
    const r = parseCardKey(ck);
    (async function () {
      try {
        const ready = await ensureApi();                     // 布尔（thenable 不变量）
        if (!ready || !r) return;
        const res = await window.pywebview.api.get_item_text(r.tid, r.src, r.mid); // 同步直调
        if (res && res.ok) {
          activeTexts.set(ck, res.text || "");
          const dt = refs.list.querySelector('.ac-card[data-ck="' + qAttr(ck) + '"] .ac-cdetail-text');
          if (dt) dt.textContent = res.text || tr("（该消息无文字内容）");
        }
      } catch (e) { /* 取原文尽力（app.js:1515 静默） */ }
    })();
  }
}

// ============================================================
// 十三、单项/批量/中止/恢复（app.js:1530-1619 / 1748-1787）
// ============================================================
async function activeItem(tid, it, action, btn, ck) {
  const key = ck + ":" + action;
  if (pendingOps.has(key)) return;                      // 防重零 RPC（app.js:1532）
  const nodes = itemButtonNodes(ck, action);
  pendingOps.pend(key, { label: busyLabelFor(action), node: nodes.length ? nodes : btn, ctx: { ck: ck } });
  let r;
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    r = await window.pywebview.api.item_action(tid, action, [{ src: it.src, mid: it.mid }]); // 同步直调
  } catch (e) {
    pendingOps.release(key);
    return showErr("条目操作失败", e);                    // app.js:1541
  }
  if (needLoginToasted(r)) { pendingOps.release(key); return; }
  if (!r || !r.ok) {
    pendingOps.release(key);
    return showErr("条目操作失败", (r && r.error) || "操作未生效"); // app.js:1545
  }
  deferRefresh(250);                                     // ACK 不撤忙，观测翻转（app.js:1548）
}
// 同 ck 同 action 的全部按钮节点（桌面/手机同卡仅一份；镜像双条批量按钮用 bulk 键）
function itemButtonNodes(ck, action) {
  const out = [];
  const card = refs.list.querySelector('.ac-card[data-ck="' + qAttr(ck) + '"] .ac-action[data-action="' + action + '"]');
  if (card) out.push(card);
  return out;
}

// 批量入口（桌面条/底部条共用；remove 走确认弹层）
let pendingRemoveKeys = [];
function onBulkAction(action) {
  if (!sel?.state.active || sel.state.count === 0) return;
  if (action === "remove") {
    pendingRemoveKeys = eligibleBulkKeys(selSelected, selSelected, activeSelectionActions, action);
    if (!pendingRemoveKeys.length) return;
    const body = overlayRemove.el.querySelector(".u-overlay-body");
    if (body) body.textContent = removeConfirmText(pendingRemoveKeys.length);
    overlayRemove.open();
    return;
  }
  doBulk(action);
}

function doBulk(action, candidates = selSelected) {
  if (!sel?.state.active || sel.state.count === 0) return;
  const key = "bulk:" + action;
  if (pendingOps.has(key)) return;
  const selKeys = eligibleBulkKeys(candidates, selSelected, activeSelectionActions, action);
  if (!selKeys.length) return;
  const nodes = refs.bulkBtns[action] ? [refs.bulkBtns[action]] : [];
  pendingOps.pend(key, {
    label: busyLabelFor(action), node: nodes,
    ctx: { keys: selKeys.map(function (k) { return k + ":" + action; }) }, // app.js:1563
  });
  (async function () {
    const byTask = bulkGroupKeys(selKeys);               // app.js:1565-1571
    const fails = [];                                    // 逐组失败聚合（app.js:1572-1583）
    for (const tid of Object.keys(byTask)) {
      let r;
      try {
        const ready = await ensureApi();
        if (!ready) throw new Error("bridge not ready");
        r = await window.pywebview.api.item_action(tid, action, byTask[tid]); // 同步直调
      } catch (e) {
        fails.push(tid + ": " + (e && e.message ? e.message : e));
        continue;
      }
      if (needLoginToasted(r)) { fails.length = 0; break; }
      if (!r || !r.ok) fails.push(tid + ": " + ((r && r.error) || "操作未生效"));
    }
    if (fails.length) {
      pendingOps.release(key);                           // 部分失败立即撤忙（app.js:1585）
      wrapSelClear(false);                               // 失败轮同样清选择（app.js:1588）
      deferRefresh(250);                                 // +250ms 补拉（app.js:1589）
      return showErr("批量操作部分失败", fails.join("\n")); // app.js:1590
    }
    wrapSelClear(false);                                 // app.js:1593（成功撤选择；不撤忙由 reconcile 观测）
    deferRefresh(250);
  })();
}

// 中止任务（app.js:1599-1619 abortGroup；confirm→弹层逐字承接）
let pendingAbortTid = "";
let pendingAbortNodes = [];
function askAbort(tid, nodes) {
  pendingAbortTid = tid;
  pendingAbortNodes = nodes || [];
  const body = overlayAbort.el.querySelector(".u-overlay-body");
  if (body) body.textContent = abortConfirmText();       // 逐字（含换行）
  overlayAbort.open();
}
function overlayAbortConfirmed() {
  const tid = pendingAbortTid;
  pendingAbortTid = "";
  return tid;
}
function doAbort(tid) {
  const key = "abort:" + tid;
  if (pendingOps.has(key)) return;
  // 双宿主（组头按钮 + 无别的入口；nodes 记录自 askAbort）
  const groupBtn = groupByGid(tid);
  const nodes = pendingAbortNodes.length ? pendingAbortNodes
    : (groupBtn ? [groupBtn.querySelector(".ac-gabort")] : null);
  pendingAbortNodes = [];
  pendingOps.pend(key, { label: busyLabelFor("abort"), node: nodes, ctx: { tid: tid } }); // app.js:1605
  (async function () {
    let r;
    try {
      const ready = await ensureApi();
      if (!ready) throw new Error("bridge not ready");
      r = await window.pywebview.api.abort_task(tid);   // 同步直调
    } catch (e) {
      // N-06：ECONNRESET/超时等传输层失败时先重查活动状态——该任务已
      // 无活动会话说明中止实际已生效，按成功处理，避免误报“中止失败”。
      let stillLive = true;
      try {
        const live = await window.pywebview.api.active_states();
        const arr = Array.isArray(live) ? live : [];
        stillLive = arr.some(function (s) {
          return String((s && s.task_id) || "") === String(tid);
        });
      } catch (e2) { /* 重查失败：按原错误处理 */ }
      pendingOps.release(key);
      if (!stillLive) { deferRefresh(400); return; }
      return showErr("中止任务失败", e);                  // app.js:1611
    }
    if (needLoginToasted(r)) { pendingOps.release(key); return; }
    if (!r || !r.ok) {
      pendingOps.release(key);
      return showErr("中止任务失败", (r && r.error) || "操作未生效"); // app.js:1615
    }
    deferRefresh(400);                                   // app.js:1618（墓碑观测）
  })();
}

// 恢复跳过（app.js:1748-1787 resumeSkipped；组头入口）
function resumeSkipped(tid, btn, groupNode) {
  const key = "resumeskip:" + tid;
  if (pendingOps.has(key)) return;
  const existedBefore = true;                              // 组头线上入口
  const resumeCks = [];
  const cards = groupNode.querySelectorAll(".ac-card");
  for (let i = 0; i < cards.length; i++) {
    const bd = cards[i].querySelector(".ac-badge");
    if (bd && cards[i].dataset.st === "已跳过") resumeCks.push(cards[i].getAttribute("data-ck"));
  }
  pendingOps.pend(key, {
    label: busyLabelFor("resumeskip"), busyText: "恢复中…",
    node: btn, ctx: { tid: tid, existedBefore: existedBefore, resumeCks: resumeCks },
  });
  (async function () {
    let r;
    try {
      const ready = await ensureApi();
      if (!ready) throw new Error("bridge not ready");
      r = await window.pywebview.api.resume_task(tid, false, true);  // 同步直调（app.js:1772）
    } catch (e) {
      pendingOps.release(key);
      return showErr("恢复跳过失败", e);                   // app.js:1775
    }
    const softErr = String((r && r.error) || "").includes("已在下载"); // app.js:1777
    if (!r || !r.ok) {
      if (!softErr) {
        pendingOps.release(key);
        return showErr("恢复跳过失败", (r && r.error) || "操作未生效");
      }
      // 「已在下载」：会话本就活跃，保持宽松口径（app.js:1783）
    }
    deferRefresh(300);                                     // app.js:1786
  })();
}

// ============================================================
// 十四、账号（T52 组头选号 + 标记；app.js:3113-3660 轻承接）
// ============================================================
function altAccounts() {
  return accounts.filter(function (a) { return a && a.id && a.id !== "main" && a.state !== "absent"; });
}
async function loadAccounts() {
  acctTried = true;
  try {
    const ready = await ensureApi();
    if (!ready) return;
    const r = await window.pywebview.api.account_list();  // 同步直调（app.js:3162）
    if (r && r.ok && Array.isArray(r.accounts)) accounts = r.accounts;
    else accounts = [];
  } catch (e) {
    accounts = [];                                          // 安静降级（app.js:3170-3174）
  }
  // 组头选号控件（含在线骨架组）重建
  for (const node of refs.list.querySelectorAll(".ac-group")) {
    renderSegFor(node.getAttribute("data-gid") || "", node);
  }
  // 账号列表通常晚于任务快照到达：补推一帧，舞台账号池节点立刻显示真实账号名。
  if (stageApi) refreshStage();
}

function renderSegFor(gid, g) {
  if (!gid || !g) return;
  const host = g.querySelector(".ac-acct");
  if (!host) return;
  destroySeg(gid);
  const alts = altAccounts();
  const items = [{ value: "main", label: tr("主号") }];        // app.js:3579
  if (alts.length) items.push({ value: alts[0].id, label: tr("小号") }); // app.js:3580
  items.push({ value: "auto", label: tr("自动") });            // app.js:3581
  const cur = taskAcct.get(gid) || "auto";
  const seg = createSegmented(items, {
    value: cur,
    ariaLabel: "本任务下载账号",
    // 仅用户点击下发 edit_task；编程式 set（本函数初始化 / pickSeg 回退
    // refreshSegValue）flags.byUser 缺省，不下发 RPC（T12 消费同款门；
    // 旧壳 renderSegs 为 innerHTML 直插无 change 事件，行为等价零误发）
    onChange: function (v, flags) {
      if (!flags || flags.byUser !== true) return;
      pickSeg(gid, v);
    },
  });
  host.textContent = "";
  host.append(seg.el);
  segs.set(gid, seg);
}
function destroySeg(gid) {
  const seg = segs.get(gid);
  if (seg) { seg.destroy(); segs.delete(gid); }
}
async function pickSeg(tid, value) {
  const prev = taskAcct.get(tid) || "auto";
  taskAcct.set(tid, value);                                // app.js:3599（乐观 UI）
  try {
    const ready = await ensureApi();
    if (!ready) throw new Error("bridge not ready");
    const r = await window.pywebview.api.edit_task(tid, { acct_pref: value }); // T51 真实字段（app.js:3613）
    if (r && r.ok === false) {
      taskAcct.set(tid, prev);                             // 拒绝回退（app.js:3615-3616）
      refreshSegValue(tid);
    }
  } catch (e) {
    taskAcct.set(tid, prev);                               // 异常回退（app.js:3619-3620）
    refreshSegValue(tid);
  }
}
function refreshSegValue(tid) {
  const seg = segs.get(tid);
  if (seg) seg.set(taskAcct.get(tid) || "auto");
}

// ============================================================
// 十五、轮询（app.js:1626-1661：1s/4s 退避、hidden 停拍、回前台补拉）
// ============================================================
function startPoll() {
  if (!pollStopped && pollTimer) return;
  pollStopped = false;
  pollTimer = setTimeout(pollTick, 450);
}
async function pollTick() {
  if (pollStopped) return;
  let delay = 1000;
  if (!pollBusy) {
    pollBusy = true;
    try {
      if (document.hidden) {
        delay = 30000;
        if (await ensureApi()) await window.pywebview.api.is_active();
      } else if (!streamCurrent()) {
        await refreshActive();
        if (!lastStates.length) delay = 4000;
      }
    } catch (e) {
      if (!document.hidden) setOffline(true, e);
    } finally {
      pollBusy = false;
    }
  }
  if (pollStopped) return;
  clearTimeout(pollTimer);
  pollTimer = setTimeout(pollTick, document.hidden ? 30000 : Math.min(delay, lastStates.length ? 1000 : 4000));
}

// 一次性补拉（250/300/400ms；注册 deferTimers，onLeave 全清零残留）
function deferRefresh(ms) {
  const t = setTimeout(function () {
    deferTimers.delete(t);
    refreshActive();
  }, ms);
  deferTimers.add(t);
}

// ============================================================
// 十六、断网 banner（行为需求 §6；恢复由 online 事件/下一拍成功自动收起）
// ============================================================
function setOffline(b, err) {
  offline = !!b;
  if (refs && refs.offlineBar) refs.offlineBar.hidden = !offline;
}

// ============================================================
// 十七、PTR 下拉刷新（行为需求 §5 本波基本实现；T17 手势波强化）
// ============================================================
function scrollViewTop() {
  const sc = document.querySelector("#sh-scroll");
  return sc ? sc.scrollTop : 0;
}
function isMobileViewport() {
  return typeof window !== "undefined" && window.innerWidth < 768;
}
function ptrStart(e) {
  if (!isMobileViewport()) return;
  const t = e.touches && e.touches[0];
  if (!t) return;
  ptr.touching = true;
  ptr.startY = t.clientY;
  ptrX0 = t.clientX;
  ptr.top = scrollViewTop();
  ptr.dy = 0;
}
function ptrMove(e) {
  if (!ptr.touching || !isMobileViewport()) return;
  const t = e.touches && e.touches[0];
  if (!t) return;
  ptr.dy = Math.round(t.clientY - ptr.startY);
  // T17 轴锁：横向占优让位滑动托盘（dy 熄火防本拍误触发刷新）
  if (Math.abs(t.clientX - ptrX0) > Math.abs(ptr.dy)) { ptr.dy = 0; setPtrUI(null); return; }
  if (ptr.top > 0 || ptr.dy <= 0 || ptr.firing) { setPtrUI(null); return; }
  setPtrUI(ptr.dy >= 64 ? "armed" : "pulling");
}
function ptrEnd() {
  if (!ptr.touching) return;
  ptr.touching = false;
  const dy = ptr.dy;
  ptr.dy = 0;
  if (ptr.firing) return;
  if (dy >= 64 && ptr.top <= 0) {
    ptr.firing = true;
    setPtrUI("firing");
    const done = () => { ptr.firing = false; setPtrUI(null); };
    Promise.resolve(refreshActive()).then(done, done);
  } else {
    setPtrUI(null);
  }
}
function setPtrUI(mode) {
  if (!refs) return;
  const t = refs.ptrText;
  if (!mode) {
    refs.ptrBar.hidden = true;
    return;
  }
  refs.ptrBar.hidden = false;
  const label = mode === "firing" ? "正在刷新…" : (mode === "armed" ? "释放刷新" : "下拉刷新");
  if (t.textContent !== label) t.textContent = label;
  refs.ptrBar.classList.toggle("is-armed", mode === "armed");
  refs.ptrBar.classList.toggle("is-firing", mode === "firing");
}
