import { actionToastText } from "./action-toast-locale.js";
// ============================================================
// views/new.js — T12 新建下载视图（手机分步向导 + T48 流式搜索 + 批量勾选）
//
// 归属波次：T12（v2.2 W4-b），替换 T8 占位。所有权恰两文件：
//   web/js/views/new.js（本文件）+ web/css/views/new.css。
//
// 行为基线（对齐不回归，逐条 文件:行 注明出处）：
//   - 分步/折叠/收集参数      app.js:696-739
//   - doPreview/need_login     app.js:741-771
//   - 空态文案 previewEmptyHint app.js:773-784
//   - renderPreview/行内更新   app.js:786-838, 839-850
//   - doStart（alert→toast）   app.js:852-872（T10 契约 §4 映射表承接）
//   - T48 流式全家             app.js:877-1082
//
// 组件消费：T10 桶唯唯一入口 ../ui/index.js（createCard/createSegmented/
//   createProgress/createToaster/el/append），签名见 t10_contract.md。
// RPC 白名单消费：preview / preview_cancel / start_download /
//   account_list（T19a 任务选号承接）
//   + v2.7 扫新：scan_prefill 由 tasks.js 消费，本页消费 scan_release。
// 导航：window.__t8router.navigate（降级 location.hash）。
//
// 5A seam 出口（任务书 §3 授权，与 T11 同款）：collectParams/
//   classifyPreviewAck/mergeItems/reconcileFinal/emptyReason/selectionPatch/
//   selectAllPatch/classifySearchJob/filterRows 九个纯函数额外命名导出，
//   仅供测试消费；本模块顶层零 DOM/window 访问（node import 即证）。
//
// v2.7 扫新纯函数：mergeScanParams（预填字段并入 preview params）、
//   defaultSelection（in_task 默认不选）、countInTask（跳过计数）。
//
// T19a 承接 TgAccounts.applyNewTaskAcct（任务选号策略，app.js:3625-3631）：
//   新建页选号与拟名随 start_download 一次提交，所有分片建任务时即生效。
// ============================================================

import {
  el, append, createCard, createProgress, createSegmented, createToaster, createOverlay,
} from "../ui/index.js";

// T64b 命名区共用模块（与任务编辑页同源文案/档位语义）
import {
  createNamingBar, effectiveName, isRenameOn, nameWideParam,
  normalizeMode, participates, rowNameState, tierChanged,
} from "../naming.js";

// T17 手势增量：边缘返回与输入聚焦保持。
import { attachEdgeBack, attachFocusKeep } from "../gestures.js";
import { activeLanguage, subscribeLanguage, t, tr } from "../i18n.js";
import { newViewText } from "./new-locale.js";
import { previewIdentity, projectDedup, normalizePreviewRow } from "../new-dedup.js";
import { captureChoices, recoverChoices, readTabChoices, writeTabChoices } from "../new-preview-draft.js";
import { PreviewThumbnailState } from "../new-preview-thumbnail.js";
import {createDedupState, buildDedupView, selectionForProjection, groupDisplayRow, selectGroupForDisplay,
  chooseGroupSource, selectVisibleGroups, splitDedupGroup, restoreDedupGroup,
  manualCandidateKeys, addManualDedupGroup, submissionDedupPlan, buildDedupContract} from "../new-dedup-view.js";

export const path = "new";

export const title = "新建下载 - TG 视频下载器";

// ============================================================
// 常量（照搬旧壳语义，出处就近注明）
// ============================================================

// phase 中文映射：与 TUI（tg_video_dl.py SEARCH_PHASE_TEXT）同源同文（app.js:158-163）
const SEARCH_PHASE_TEXT = {
  server_search: ["服务端搜索", "Server search", "サーバー検索"],
  local_scan: ["本地翻页扫描", "Scanning messages", "メッセージをスキャン中"],
  enrich: ["引用内容补全", "Resolving references", "参照テキストを補完中"],
  filter: ["结果整理", "Preparing results", "結果を整理中"],
  flood: ["Telegram 限流等待", "Waiting for Telegram rate limit", "Telegram の制限解除を待機中"],     // N-03：FloodWait 期间显示剩余秒数
};
// 引用来源标签：与 TUI REF_SOURCE_MARKS 同文（app.js:165）
const REF_SOURCE_LABEL = { reply: ["[引用]", "[Reply]", "[返信]"], album: ["[相册]", "[Album]", "[アルバム]"], fwd: ["[转发]", "[Forwarded]", "[転送]"] };

// ============================================================
// S1 collectParams — 表单收集 + 频道空校验（app.js:728-739 / 747）
// 入参 f：{channel, keywords, mode, scope, sort, limit, minMb, maxMb,
//          dateFrom, dateTo, minDuration, maxDuration}（DOM 原始字符串值）
// 出参：{ok:true, params:{channel,query,mode,scope,sort,limit,min_mb,
//        max_mb,date_from,date_to,min_duration,max_duration}}
//        或 {ok:false,error:"请输入频道"}
// 默认值口径照旧壳 `value || x`：空串 limit→30、min/max→0、date→""
// ============================================================
function missingChannelText() {
  return tr("请输入频道", "Enter a channel", "チャンネルを入力してください");
}

export function collectParams(f) {
  const src = f || {};
  const channel = String(src.channel == null ? "" : src.channel).trim();
  if (!channel) return { ok: false, error: missingChannelText() };
  return {
    ok: true,
    params: {
      channel: channel,
      query: String(src.keywords == null ? "" : src.keywords).trim(),
      mode: src.mode,
      scope: src.scope,
      sort: src.sort,
      limit: src.limit || 30,
      min_mb: src.minMb || 0,
      max_mb: src.maxMb || 0,
      date_from: src.dateFrom || "",
      date_to: src.dateTo || "",
      min_duration: src.minDuration || 0,
      max_duration: src.maxDuration || 0,
    },
  };
}

// ============================================================
// S2 classifyPreviewAck — preview 返回三分支（app.js:752-758 判序：
// 先 need_login 后 !ok；错误兜底文案 "搜索失败"）
// 出参：{kind:"ok",jobId} | {kind:"needLogin"} | {kind:"error",error}
// ============================================================
export function classifyPreviewAck(r) {
  if (r && r.need_login) return { kind: "needLogin" };
  if (!r || !r.ok) return { kind: "error", error: (r && r.error) || tr("搜索失败", "Search failed", "検索に失敗しました") };
  if (typeof r.job_id === "string" && r.job_id) return { kind: "ok", jobId: r.job_id };
  return { kind: "error", error: tr("搜索失败", "Search failed", "検索に失敗しました") };
}

// ============================================================
// S3 mergeItems — 增量帧去重合并（app.js:933-951）
// 纯不可变：入参 {items:[],arrivedKeys:[]} 与帧条目数组均零改；
// 出参 {state:{items,arrivedKeys},fresh:[]} 全新结构。
// key 口径（app.js:29）：`${src || "频道"}|${mid}`（SRC_CHANNEL="频道"
// tg_video_dl.py:623）
// ============================================================
function keyOf(src, mid) {
  return (src || "频道") + "|" + mid;
}

export function mergeItems(state, frameItems) {
  const s = state || {};
  const items = Array.isArray(s.items) ? s.items.slice() : [];
  const keys = new Set(Array.isArray(s.arrivedKeys) ? s.arrivedKeys : []);
  const fresh = [];
  const its = Array.isArray(frameItems) ? frameItems : [];
  for (let i = 0; i < its.length; i++) {
    const it = normalizePreviewRow(its[i]) || {};
    const k = keyOf(it.src, it.mid);
    if (keys.has(k)) continue;
    keys.add(k);
    items.push(it);
    fresh.push(it);
  }
  return { state: { items: items, arrivedKeys: Array.from(keys) }, fresh: fresh };
}

// ============================================================
// S3 reconcileFinal — 终帧权威收敛（app.js:958-969）
// final:true 帧按 data.items 顺序/集合重建；meta 透传，meta.title
// 存在时作为频道标题回填（previewData.title）。
// ============================================================
export function reconcileFinal(data) {
  const d = data || {};
  const items = Array.isArray(d.items) ? d.items.map(normalizePreviewRow) : [];
  const meta = d.meta && typeof d.meta === "object" ? d.meta : {};
  return {
    items: items,
    arrivedKeys: items.map(function (it) { return keyOf(it && it.src, it && it.mid); }),
    meta: meta,
    title: meta.title || null,
  };
}

// ============================================================
// S4 emptyReason — 三类空态文案决策（app.js:773-784 previewEmptyHint 逐字）
// ============================================================
export function emptyReason(meta) {
  const m = meta || {};
  if (!m.candidates)
    return tr("没有扫描到任何消息。请确认频道用户名或链接是否正确，以及当前账号是否有权限访问该频道。", "No messages found. Check the channel username or link and ensure your account can access it.", "メッセージが見つかりません。チャンネルのユーザー名またはリンクと、アカウントのアクセス権限を確認してください。");
  if (!m.n_video)
    return tr("扫描到 ", "Scanned ", "スキャン済み：") + m.candidates + tr(" 条消息，但其中没有视频文件。", " messages, but none included video files.", " 件。動画ファイルはありませんでした。");
  const why = [];
  if (m.n_small) why.push(m.n_small + tr(" 个小于体积下限", " below the minimum size", " 件が最小サイズ未満"));
  if (m.n_large) why.push(m.n_large + tr(" 个大于体积上限", " above the maximum size", " 件が最大サイズ超過"));
  return tr("共扫描到 ", "Found ", "検出：") + m.n_video + tr(" 个视频，但都不符合当前筛选条件", " videos, but none match the current filters", " 件。現在の条件に一致する動画はありません") +
    (why.length ? "（" + why.join(tr("，", ", ", "、")) + "）" : "") +
    tr("。可返回上一步放宽体积、日期或关键词条件。", ". Go back to broaden the size, date, or keyword filters.", "。前の画面に戻り、サイズ・日付・キーワードの条件を広げてください。");
}

// ============================================================
// S5 selectionPatch / selectAllPatch — 选择集合纯变更（app.js:827-850）
// toggle：有则删无则加（app.js:828）；selectAll(true)：恰"当前搜索词
// 过滤后可见集"全部 keys（app.js:843-847）；selectAll(false)：清空。
// ============================================================
export function selectionPatch(selected, key) {
  const list = Array.isArray(selected) ? selected.slice() : [];
  const k = String(key);
  const i = list.indexOf(k);
  if (i >= 0) list.splice(i, 1);
  else list.push(k);
  return list;
}

export function selectAllPatch(items, q, v) {
  if (!v) return [];
  return filterRows(items, q).map(function (it) { return keyOf(it.src, it.mid); });
}

// v2.7 扫新：仅扫新流程把水位/令牌并入 preview 参数；普通新建零字段。
export function mergeScanParams(params, scanFlow) {
  const p = Object.assign({}, params || {});
  const s = scanFlow || {};
  if (!s.token) return p;
  p.scan_token = s.token;
  p.scan_task_id = s.taskId;
  p.scan_base_title = s.baseTitle;
  p.scan_date = s.scanDate;
  if (s.minId != null && s.minId !== "") p.min_id = s.minId;
  return p;
}

export function defaultSelection(items) {
  const keys = [];
  const list = Array.isArray(items) ? items : [];
  for (let i = 0; i < list.length; i++) {
    const it = list[i] || {};
    if (it.in_task) continue;
    keys.push(keyOf(it.src, it.mid));
  }
  return keys;
}

export function countInTask(items, meta) {
  if (meta && Number.isFinite(Number(meta.in_task_count)))
    return Math.max(0, Number(meta.in_task_count));
  const list = Array.isArray(items) ? items : [];
  let n = 0;
  for (let i = 0; i < list.length; i++) if (list[i] && list[i].in_task) n++;
  return n;
}

// ============================================================
// S6 classifySearchJob — job_update 六分类（app.js:999-1052）
// 出参：{kind:"running",text} | {kind:"cancelled"} |
//       {kind:"error",error} | {kind:"done"} | {kind:"ignore"}
// running/queued 文案："正在搜索…" + SEARCH_PHASE_TEXT[phase]（未知
// phase 原样回显，app.js:1020 兜底链）+ phase_detail 拼接 " · "
// （app.js:1021-1022）；error 兜底 "搜索失败"（app.js:1043）。
// ============================================================
export function translateSearchDetail(detail) {
  const progress = /^已扫描 (\d+) 条 · 已匹配 (\d+) 条(?: · 最早 (\d{4}-\d{2}-\d{2}))?$/.exec(detail);
  if (progress) {
    const [, scanned, matched, earliest] = progress;
    return tr(detail,
      "Scanned " + scanned + " · Matched " + matched + (earliest ? " · Earliest " + earliest : ""),
      "スキャン " + scanned + " 件・一致 " + matched + " 件" + (earliest ? "・最古の日付 " + earliest : ""));
  }
  const seconds = /^(剩余|已等待) (\d+) 秒$/.exec(detail);
  if (seconds) return seconds[1] === "剩余"
    ? tr(detail, seconds[2] + " s remaining", "残り " + seconds[2] + " 秒")
    : tr(detail, "Waited " + seconds[2] + " s", seconds[2] + " 秒待機済み");
  if (detail === "搜索作业启动") return tr(detail, "Search started", "検索を開始しました");
  return detail;
}

export function classifySearchJob(job, currentJobId) {
  if (!job || typeof job.job_id !== "string") return { kind: "ignore" };
  if (currentJobId == null || job.job_id !== currentJobId) return { kind: "ignore" };
  const st = job.state;
  if (st === "running" || st === "queued") {
    const phase = SEARCH_PHASE_TEXT[job.phase];
    const phaseText = phase ? tr(...phase) : job.phase || "";
    return {
      kind: "running",
      text: tr("正在搜索…", "Searching…", "検索しています…") + (phaseText ? tr("", " ", "") + phaseText : "") + (job.phase_detail ? " · " + translateSearchDetail(job.phase_detail) : ""),
    };
  }
  if (st === "cancelled") return { kind: "cancelled" };
  if (st === "error") return { kind: "error", error: job.error || tr("搜索失败", "Search failed", "検索に失敗しました") };
  if (st === "done") return { kind: "done" };
  return { kind: "ignore" };
}

// ============================================================
// S7 filterRows — 结果内关键词过滤（app.js:812-813/844-846）
// name/text 子串、小写比对；q trim（app.js:788/844）+ toLowerCase。
// ============================================================
export function filterRows(items, q) {
  const list = Array.isArray(items) ? items : [];
  const s = String(q == null ? "" : q).trim().toLowerCase();
  if (!s) return list.slice();
  return list.filter(function (it) {
    const a = it || {};
    return String(a.name || "").toLowerCase().indexOf(s) >= 0 ||
      String(a.text || "").toLowerCase().indexOf(s) >= 0;
  });
}

// Duration filter for result rows. Seconds are inclusive; a missing duration
// is shown only when the user has not requested a duration bound.
export function filterRowsByDuration(items, minSeconds, maxSeconds) {
  const list = Array.isArray(items) ? items : [];
  const rawMin = minSeconds == null || minSeconds === "" ? 0 : Number(minSeconds);
  const rawMax = maxSeconds == null || maxSeconds === "" ? 0 : Number(maxSeconds);
  if (!Number.isFinite(rawMin) || !Number.isFinite(rawMax)) return [];
  const min = Math.max(0, rawMin);
  const max = Math.max(0, rawMax);
  if (min && max && min > max) return [];
  if (!min && !max) return list.slice();
  return list.filter(function (it) {
    const value = it && it.duration;
    if (value == null || value === "") return false;
    const seconds = Number(value);
    if (!Number.isFinite(seconds) || seconds < 0) return false;
    return (!min || seconds >= min) && (!max || seconds <= max);
  });
}

export function customLocalSavePath(raw, scan = false) {
  if (scan || typeof raw !== "string") return null;
  const value = raw.trim();
  if (!value || value.length > 2048 || /^[\/\\]{2}/.test(value) ||
      /[\u0000-\u001f]/.test(value)) return null;
  if (!/^(?:\/|[A-Za-z]:[\/\\])/.test(value)) return null;
  return value;
}

export function normalizeSmbSubdir(raw) {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (trimmed.length > 240 || /[\u0000-\u001f]/.test(trimmed)) return null;
  const value = trimmed
    .replaceAll(String.fromCharCode(92), "/");
  if (!value) return "";
  if (/^\/|\/$|\/\//.test(value) || /^[A-Za-z]:/.test(value)) return null;
  const parts = value.split("/");
  const valid = parts.every(function (part) {
    return part && part === part.trim() && part !== "." && part !== ".." &&
      !/[<>:"|?*\u0000-\u001f]/.test(part) && !/[. ]$/.test(part);
  });
  return valid ? value : null;
}

export function smbDestinationFrom(id, subdir) {
  if (typeof id !== "string" || !/^smb-[a-f0-9]{64}$/.test(id)) return null;
  const normalized = normalizeSmbSubdir(subdir == null ? "" : String(subdir));
  if (normalized === null) return null;
  return { kind: "smb", id: id, subdir: normalized };
}

export function validateCustomSmbSelection(id, subdir, profiles) {
  const rows = Array.isArray(profiles) ? profiles : [];
  if (!rows.length) return { destination: null, error: "newSaveNoProfiles" };
  if (!rows.some(row => row?.id === id && row.status === "verified") ||
      typeof id !== "string" || !/^smb-[a-f0-9]{64}$/.test(id)) {
    return { destination: null, error: "newSaveInvalidDestination" };
  }
  if (normalizeSmbSubdir(subdir == null ? "" : String(subdir)) === null) {
    return { destination: null, error: "newSaveInvalidSubdir" };
  }
  return { destination: smbDestinationFrom(id, subdir), error: "" };
}

export function attachSmbRenamesToKeys(keys, renames, destination) {
  const sourceKeys = Array.isArray(keys) ? keys : [];
  if (!destination || destination.kind !== "smb") return sourceKeys;
  return attachRenamesToKeys(sourceKeys, renames);
}

export function attachRenamesToKeys(sourceKeys, renames) {
  const names = new Map();
  for (const row of Array.isArray(renames) ? renames : []) {
    if (!row || typeof row.name !== "string" || !row.name) continue;
    names.set(String(row.src) + "|" + String(row.mid), row.name);
  }
  return sourceKeys.map(function (key) {
    const row = Object.assign({}, key);
    const name = names.get(String(key && key.src) + "|" + String(key && key.mid));
    if (name) row.rename = name;
    return row;
  });
}

export function buildStartDownloadArguments(fields) {
  const source = fields || {};
  const args = [
    source.channel,
    source.title,
    source.keys,
    source.parallel,
    source.folder == null ? "" : source.folder,
    source.jobId || "",
    source.query || "",
    source.nameWide || "",
  ];
  if (source.scan && (source.destination || source.folderName != null)) {
    throw new TypeError("scan-new cannot override its destination");
  }
  // Keep the first twelve RPC slots stable. Auto is the existing default.
  if (source.dedup != null || source.acctPref != null) {
    args.push(source.scan ?? null, source.destination ?? null,
      source.folderName ?? null, source.dedup ?? null);
    if (source.acctPref != null && source.acctPref !== "auto") args.push(source.acctPref);
    return args;
  }
  if (source.scan) return args.concat([source.scan]);
  args.push(null);
  if (source.folderName != null) args.push(source.destination || null, source.folderName);
  else if (source.destination) args.push(source.destination);
  return args;
}

export function startBatchIsCurrent(snapshot, currentPreview, currentScan) {
  if (!snapshot || snapshot.preview !== currentPreview) return false;
  if (String(snapshot.jobId || "") !== String(currentPreview?.job_id || "")) {
    return false;
  }
  if (snapshot.scan !== currentScan) return false;
  return String(snapshot.scanToken || "") === String(currentScan?.token || "");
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

// 导航：优先新壳 router 探针，降级 hash（任务书 §1.4）
function navigate(path, opts) {
  if (typeof window !== "undefined" && window.__t8router &&
      typeof window.__t8router.navigate === "function") {
    window.__t8router.navigate(path, opts);
  } else if (typeof location !== "undefined") {
    location.hash = "#" + path;
  }
}

// ============================================================
// 视图状态（模块级闭包；keep-alive 下跨进入保留，与旧壳 DOM 常驻同义）
// ============================================================
let cached = null;
let refs = null;
let opts = { mode: "all", scope: "channel", sort: "date" }; // app.js:140
let previewData = { items: [], channel: "", title: "", meta: {}, job_id: "" };
let selected = new Set();
let submittedJob = "";
let submittedKeys = new Set();
let returnAfterStartScroll = null;
let positionObserver = null;
let positionTimeout = null;
let renameEdits = {};        // 2.3 智能重命名：行内编辑的拟用新名（key → 名；空=保持原名）
let renameOff = new Set();   // 2.3：显式取消勾选的 key（使用并展示原文件名）
let nameMode = "off";        // T64b 命名档位：off|rename|wide（默认不改名）
let scannedMode = "off";     // 本次搜索结果所用的档位（档位切换提示判据）
let namingBar = null;        // 命名区组件引用（列表上方常驻）
let expandedKeys = new Set(); // 2.3：高级详情展开的 key
let arrivedKeys = new Set();
const appliedSnapshots = new WeakSet();
const closedScanJobs = new Set();
let searchJob = null;        // {job_id, streaming}（app.js:154）
let previewRequest = null;
let draftEpoch = 0;
let keptDraft = null;
let pendingDraftSave = null;
let cancelBusy = false;      // app.js:156 在途防重
let toaster = null;
let lastCreationNotice = null;
let listBound = false;       // window tg:* 监听挂载标志
let pyReadyHandler = null;   // pywebviewready 待清理引用
let apiReadyP = null;
const rowByKey = new Map();  // 全量重绘重建；行内更新专用索引（免 CSS.escape）
// T52 任务选号随点击时锁定的下载批次提交。
let newTaskAcct = "auto";   // app.js:3120 默认自动
let acctAlts = [];          // 小号清单（app.js:3575 altAccounts；空=只显 主号|自动）
let acctSeg = null;
// v2.7 扫新流程（模块级；onEnter 消费 window 预填后立即清除防重复）
let scanFlow = null;
let languageOff = null;
let renderedLanguage = null;
let customProfiles = [];
let customSaveEpoch = 0;
let nativePickerEpoch = 0;
let customReturnScroll = null;
let startBusy = false;
let customFolderMode = null;
let customFolderOverlay = null;
let dedupState=createDedupState(),currentDedupView=null,dedupRenderScheduled=false;
const previewThumbs=new PreviewThumbnailState({
  request:(body,signal)=>{
    const bridge=window.pywebview;
    if(typeof bridge?.previewThumbnail!=="function"){
      const e=Error("thumbnail_unavailable");e.code="thumbnail_unavailable";throw e;
    }
    return bridge.previewThumbnail(body,signal);
  },
  notify:key=>{
    const button=rowByKey.get(key)?.querySelector(".nw-preview-thumb");
    if(button)paintPreviewThumb(button,key);
  },
});

// ============================================================
// mount / onEnter / onLeave（T8 契约 §1）
// ============================================================
export function mount() {
  if (cached) return cached;
  try {
    cached = buildDom();
    window.addEventListener("tg:account_reset", forgetSearch);
  } catch (e) {
    // mount 自捕获（任务书 §1.2）：失败返回降级元素，rejected Promise
    // 不得进 router mounts 缓存——本路径同步返回元素，且视图语义已"可用"。
    console.error("[T12] new 视图构建失败：", e);
    cached = el("div", { class: "vw-new" }, [
      el("div", { class: "u-empty", role: "status" }, [
        el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "⚠" }),
        el("h3", { class: "u-empty-title", text: t("skydiveUi78"), "data-i18n": "skydiveUi78" }),
        el("p", { class: "u-empty-hint", text: t("skydiveUi79"), "data-i18n": "skydiveUi79" }),
      ]),
    ]);
  }
  return cached;
}

export function onLanguageChange() {
  if (!refs) return;
  const language = activeLanguage();
  if (renderedLanguage === language) return;
  renderedLanguage = language;
  if (refs.errBox.firstChild === refs.channelNotice) {
    refs.channelNotice.data = missingChannelText();
  }
  refs.advHint.textContent = newViewText("advancedHint", language);
  refs.durationLabel.textContent = newViewText("durationLabel", language);
  updateCustomSaveCopy();
  updateDraftCopy();
  if(searchJob&&!searchJob.streaming&&refs.progWrap.dataset.state==="done")finishSearchProgress(previewData.meta||{});
  renderPreview();
}

export function onEnter() {
  consumeScanPrefill();
  if (cached && refs) {
    if (!languageOff) languageOff = subscribeLanguage(onLanguageChange);
    onLanguageChange();
    bindList();
    attachGestures();   // T17 手势增量（幂等）
    loadAcctAlts();     // T52 小号清单补拉（幂等；失败静默=只显 主号|自动）
    updateDraftCopy();
    if (!scanFlow && !searchJob) checkSavedChoices();
    if (window.__TVG_LAST_STATE_SNAPSHOT) {
      restoreSearchSnapshot(window.__TVG_LAST_STATE_SNAPSHOT);
    }
    // Leaving releases thumbnail bytes and cancels in-flight requests. A
    // cached mount may return without renderPreview or a fresh snapshot.
    previewThumbs.setJob(String(previewData.job_id || ""));
    if (returnAfterStartScroll && returnAfterStartScroll.jobId === String(previewData.job_id || "")) {
      // The inline status remains visible. Dismiss only its matching
      // confirmation, leaving warnings and unrelated task notices intact.
      if (lastCreationNotice && refs.startStatus.textContent === lastCreationNotice.text) {
        toaster.dismiss(lastCreationNotice.id, false);
        lastCreationNotice = null;
      }
      const saved = returnAfterStartScroll;
      returnAfterStartScroll = null;
      restoreListPosition(saved.list, saved.page, saved.ancestors);
    }
  }
}

function updateDraftCopy() {
  if (!refs) return;
  refs.keep.textContent = tr("保留选择", "Save choices", "選択を保存");
  refs.keep.title = tr("在此电脑保留 24 小时，不保存视频或登录信息。",
    "Keep on this computer for 24 hours. Videos and sign-in details are excluded.",
    "この端末に24時間保存します。動画やログイン情報は含みません。");
  refs.resume.textContent = tr("恢复上次选择", "Restore choices", "前回の選択を復元");
  refs.resumeHint.textContent = tr("重新搜索，只恢复未变更的条目。不会自动下载。",
    "Search again and restore unchanged items. Downloads stay paused until you start them.",
    "再検索し、変更のない項目のみ復元します。自動ではダウンロードしません。");
  refs.forget.textContent = tr("清除", "Clear", "消去");
}

async function checkSavedChoices() {
  const epoch = ++draftEpoch;
  refs.draftOffer.hidden = true;
  if (!window.pywebview?.previewChoices) return;
  // The desktop session may be reconnecting during the first navigation.
  for (const delay of [0, 1000, 3000, 6000]) {
    if (delay) await new Promise(r => setTimeout(r, delay));
    if (epoch !== draftEpoch || !listBound || scanFlow || refs.wiz1.hidden) return;
    const d = await window.pywebview.previewChoices({action:"read"}).catch(() => null);
    if (epoch !== draftEpoch || !listBound || scanFlow || refs.wiz1.hidden) return;
    if (d?.status === 409) continue;
    refs.draftOffer.hidden = !d?.ok || !d.draft;
    return;
  }
}

async function keepChoices() {
  const job = previewData.job_id;
  const choices = currentChoices();
  if (!choices || !job || refs.keep.disabled || startBusy || !window.pywebview?.previewChoices) return;
  const returnFocus = document.activeElement === refs.keep;
  refs.keep.disabled = true;
  const save = pendingDraftSave = window.pywebview.previewChoices({action:"save", job_id:job, choices})
    .catch(() => null);
  const response = await save;
  if (pendingDraftSave === save) pendingDraftSave = null;
  refs.keep.disabled = false;
  if (job !== previewData.job_id) return;
  if (response?.ok && response.revision) {
    keptDraft = {job, revision:response.revision};
    saveTabChoices();
  }
  if (!listBound) return;
  if (returnFocus && document.activeElement === document.body && !refs.wiz2.hidden && !refs.keep.hidden) {
    refs.keep.focus({preventScroll:true});
  }
  refs.startStatus.textContent = response?.ok
    ? tr("已在本机保留 24 小时。", "Saved on this computer for 24 hours.", "この端末に24時間保存しました。")
    : tr("无法保留选择，请重新搜索后重试。", "Could not save choices. Search again and retry.",
         "保存できませんでした。もう一度検索してお試しください。");
}

async function useSavedChoices(forget) {
  if (previewRequest || scanFlow || refs.resume.disabled || !window.pywebview?.previewChoices) return;
  const epoch = ++draftEpoch;
  const trigger = forget ? refs.forget : refs.resume;
  const returnFocus = document.activeElement === trigger;
  refs.resume.disabled = refs.forget.disabled = true;
  const response = await window.pywebview.previewChoices({action:forget ? "forget" : "read"})
    .catch(() => null);
  refs.resume.disabled = refs.forget.disabled = false;
  if (epoch !== draftEpoch || !listBound || scanFlow || refs.wiz1.hidden) return;
  if (!response?.ok || (!forget && !response.draft)) {
    if (returnFocus && document.activeElement === document.body) trigger.focus({preventScroll:true});
    refs.errBox.textContent = tr("无法读取或更新保留的选择。", "Could not read or update saved choices.",
      "保存した選択の読み込みまたは更新に失敗しました。");
    return;
  }
  if (forget) {
    keptDraft = null;
    refs.draftOffer.hidden = true;
    refs.searchBtn.focus();
    return;
  }
  const {params, choices} = response.draft;
  setSearchForm(params);
  nameMode = normalizeMode(choices.scannedMode);
  await doPreview(response.draft);
}

function currentChoices() {
  if (!refs || !previewData.job_id || scanFlow || previewData.params?.scan_task_id ||
      searchJob?.streaming || (!refs.wiz1.hidden && !returnAfterStartScroll)) return null;
  const pos = returnAfterStartScroll || customReturnScroll;
  return captureChoices(previewData.items, {
    selected, submitted: submittedJob === previewData.job_id ? submittedKeys : [],
    dedup: dedupState, expanded: expandedKeys, renameEdits, renameOff, nameMode, scannedMode,
    namingOpen: refs.dedupNamingToggle.getAttribute("aria-expanded") === "true",
    filter: refs.vsearch.value, scroll: pos?.list ?? refs.list.scrollTop,
    page: pos?.page ?? document.scrollingElement?.scrollTop ?? 0,
  });
}

function saveTabChoices() {
  if (!refs || scanFlow || previewData.params?.scan_task_id) return;
  const job = previewData.job_id;
  writeTabChoices(job, currentChoices(), keptDraft?.job === job ? keptDraft.revision : null);
}

function applyChoices(choices) {
  const restored = recoverChoices(choices, previewData.items);
  if (!restored) return false;
  dedupState = restored.dedup;
  selected = restored.selected;
  submittedJob = previewData.job_id;
  submittedKeys = restored.submitted;
  renameEdits = restored.renameEdits;
  renameOff = restored.renameOff;
  expandedKeys = restored.expanded;
  nameMode = normalizeMode(restored.nameMode);
  scannedMode = normalizeMode(restored.scannedMode);
  refs.dedupNamingShell.classList.toggle("is-open", restored.namingOpen);
  refs.dedupNamingToggle.setAttribute("aria-expanded", String(restored.namingOpen));
  refs.vsearch.value = restored.filter;
  renderPreview();
  restoreListPosition(restored.scroll, restored.page);
  return true;
}

function cancelPositionRestore() {
  positionObserver?.disconnect();
  positionObserver = null;
  clearTimeout(positionTimeout);
  positionTimeout = null;
  for (const event of ["pointerdown", "keydown", "wheel"]) {
    refs?.root.removeEventListener(event, cancelPositionRestore, true);
  }
}

function restoreListPosition(scroll, page, ancestors = []) {
  cancelPositionRestore();
  const job = previewData.job_id;
  function apply(clamp = false) {
    if (!listBound || job !== previewData.job_id || refs.wiz2.hidden) {
      cancelPositionRestore();
      return true;
    }
    // A fresh route can be mounted under a hidden shell until the initial
    // settings and login checks finish. scrollTop is ignored in that state.
    const list = refs.list;
    // Styles can arrive after the first layout. The unstyled list has a
    // height but no scroll range yet. Also handle a shorter refreshed result.
    if (!clamp && (!list.clientHeight || list.scrollHeight - list.clientHeight + 1 < scroll)) return false;
    cancelPositionRestore();
    refs.list.scrollTop = scroll;
    for (const target of ancestors) target.node.scrollTop = target.top;
    document.scrollingElement?.scrollTo?.({top:page});
    return true;
  }
  if (apply()) return;
  for (const event of ["pointerdown", "keydown", "wheel"]) {
    refs.root.addEventListener(event, cancelPositionRestore, {capture:true, passive:true});
  }
  if (typeof ResizeObserver === "function") {
    const observer = positionObserver = new ResizeObserver(() => {
      if (observer === positionObserver) apply();
    });
    observer.observe(refs.list);
  }
  positionTimeout = setTimeout(() => apply(true), 1800);
}

function forgetSearch(clearSnapshot = true) {
  ++draftEpoch;
  keptDraft = null;
  pendingDraftSave = null;
  previewRequest = null;
  if (clearSnapshot) window.__TVG_LAST_STATE_SNAPSHOT = null;
  writeTabChoices(null, null);
  searchJob = null;
  scanFlow = null;
  resetDedupSession();
  selected.clear();
  submittedKeys.clear();
  submittedJob = "";
  arrivedKeys.clear();
  previewData = { items: [], channel: "", title: "", meta: {}, job_id: "" };
  renameEdits = {};
  renameOff.clear();
  expandedKeys.clear();
  if (!refs) return;
  refs.draftOffer.hidden = true;
  refs.channel.value = refs.keywords.value = refs.vsearch.value = "";
  refs.noteBox.textContent = refs.errBox.textContent = "";
  resetCustomSaveSelection();
  clearList();
  gotoStep(1);
}

function consumeScanPrefill() {
  const src = typeof window !== "undefined" ? window.__tvdScanPrefill : null;
  if (typeof window !== "undefined") delete window.__tvdScanPrefill;
  if (!src || !src.ok || !src.token) return;
  resetDedupSession();
  selected = new Set();
  arrivedKeys = new Set();
  previewData = { items: [], channel: "", title: "", meta: {}, job_id: "" };
  searchJob = null;
  nameMode = "off";
  scannedMode = "off";
  renameEdits = {};
  renameOff = new Set();
  expandedKeys = new Set();
  resetCustomSaveSelection();
  if (refs) {
    refs.vsearch.value = "";
    gotoStep(1);
  }
  scanFlow = {
    token: src.token,
    taskId: src.params && src.params.scan_task_id,
    baseTitle: src.params && src.params.scan_base_title,
    scanDate: src.params && src.params.scan_date,
    folder: src.folder || "",
    minId: src.params && src.params.min_id,
  };
  if (!refs) return;
  const p = src.params || {};
  refs.channel.value = String(p.channel || "");
  refs.keywords.value = String(p.query || "");
  refs.limit.value = p.limit == null || p.limit === "" ? "30" : String(p.limit);
  refs.minMb.value = p.min_mb == null || p.min_mb === "" ? "0" : String(p.min_mb);
  refs.maxMb.value = p.max_mb == null || p.max_mb === "" ? "0" : String(p.max_mb);
  // A scan always inherits its own filters, including empty bounds.
  const duration = v => Number.isFinite(Number(v)) && Number(v) > 0 ? String(v) : "";
  refs.minDuration.value = duration(p.min_duration);
  refs.maxDuration.value = duration(p.max_duration);
  refs.dateFrom.value = String(p.date_from || src.date_from || "");
  refs.dateTo.value = "";
  if (refs.deepScan) refs.deepScan.checked = ["1", "true", "yes", "y", "on"]
    .includes(String(p.deep_scan || "").trim().toLowerCase());
  opts.mode = p.mode || "all";
  opts.scope = p.scope || "channel";
  opts.sort = p.sort || "date";
  refs.modeSeg.set(opts.mode);
  refs.scopeSeg.set(opts.scope);
  refs.sortSeg.set(opts.sort);
  if (refs.advPanel.hidden) toggleAdv();
  refs.errBox.textContent = "";
  refs.noteBox.textContent =
    tr("只扫描上次记录之后的新消息，已在任务中的条目会自动跳过。",
       "Search newer messages only and skip items already in the task.",
       "前回以降の新着メッセージだけを検索し、タスク内の項目を除外します。");
}

function releaseScanToken(token) {
  if (!token) return;
  if (typeof window === "undefined" || !window.pywebview || !window.pywebview.api) return;
  try {
    Promise.resolve(window.pywebview.api.scan_release(token)).catch(function (e) {
      console.debug("[v2.7] scan_release 调用失败：", e);
    });
  } catch (e) {
    console.debug("[v2.7] scan_release 调用失败：", e);
  }
}

function rememberClosedScan(id) {
  if (!id) return;
  closedScanJobs.add(id);
  if (closedScanJobs.size > 64) closedScanJobs.delete(closedScanJobs.values().next().value);
}

function releaseScanFlow(showHint = true) {
  if (!scanFlow || !scanFlow.token) return;
  const token = scanFlow.token;
  rememberClosedScan(searchJob?.job_id);
  // Scan results cannot be submitted after their single-use capability is
  // returned. Leave an actionable first step, never an invalid Start button.
  forgetSearch(false);
  if (refs && showHint) refs.noteBox.textContent = tr(
    "本次扫新已结束。请从下载列表重新选择“扫新”。",
    "This scan has ended. Choose Scan for new items again in Downloads.",
    "今回のスキャンは終了しました。ダウンロード一覧から再度「新着」を選んでください。");
  releaseScanToken(token);
}

function releaseLockedScan(batch, showHint = true) {
  if (batch?.scanToken && scanFlow === batch.scan && scanFlow?.token === batch.scanToken) {
    releaseScanFlow(showHint);
  }
}

// T17 手势增量：边缘返回 + 聚焦保持（虚拟键盘遮挡补偿；本视图无列表不挂托盘）
let gsDetach = [];
function attachGestures() {
  if (gsDetach.length) return;
  gsDetach = [attachEdgeBack(), attachFocusKeep(refs.root)];
}

export function onLeave() {
  if (refs && !refs.wiz2.hidden && previewData.job_id && !returnAfterStartScroll) {
    returnAfterStartScroll = {
      jobId: String(previewData.job_id), list: refs.list.scrollTop,
      page: document.scrollingElement?.scrollTop || 0,
      ancestors: saveScrollAncestors(refs.wiz2),
    };
  }
  saveTabChoices();
  cancelPositionRestore();
  ++draftEpoch;
  cancelNativePicker();
  previewRequest = null;
  previewThumbs.clear();
  closeCustomFolderBrowser();
  // ①静默取消在途搜索作业（app.js:1071-1076 尽力调用，防后台空跑）
  cancelSearchJobQuietly();
  if (languageOff) {
    languageOff();
    languageOff = null;
  }
  releaseScanFlow();
  // ②移除 window 事件监听（tg:search_items / tg:job_update / pywebviewready）
  unbindList();
  // ②b T17 手势增量对称回收（attach* 均返回 detach）
  for (let i = 0; i < gsDetach.length; i++) gsDetach[i]();
  gsDetach = [];
  // ③toaster 生命周期：view 常驻不随 onLeave 销毁（TR12-1 G5 揪出的产品
  //   缺陷：need_login 分支 toast 提示后立即 navigate('/login')，若离开
  //   视图即销毁 host，提示被闪杀、用户永远看不到）。卡自动消失后 host
  //   留空无渲染无视觉副作用；自动消失 timer 到点自清无泄漏。
}

// 视图私有 toaster：惰性创建、跨进入常驻（见 onLeave ③）

function bindList() {
  if (listBound) return;
  listBound = true;
  // 監聽首参是 Event 对象：解包 detail 再进视图逻辑
  // （旧壳 app.js 事件总线同款箭头解包：onSearchItems(ev.detail)；
  //   首跑红态：直接绑函数收到 Event 对象致 job_id 恒 undefined、帧全丢弃）
  window.addEventListener("tg:search_items", onItemsEvent);
  window.addEventListener("tg:job_update", onJobEvent);
  window.addEventListener("tg:state_snapshot", onStateSnapshotEvent);
  window.addEventListener("pagehide", saveTabChoices);
}

function unbindList() {
  if (!listBound) return;
  listBound = false;
  window.removeEventListener("tg:search_items", onItemsEvent);
  window.removeEventListener("tg:job_update", onJobEvent);
  window.removeEventListener("tg:state_snapshot", onStateSnapshotEvent);
  window.removeEventListener("pagehide", saveTabChoices);
  if (pyReadyHandler) {
    window.removeEventListener("pywebviewready", pyReadyHandler);
    pyReadyHandler = null;
  }
  apiReadyP = null;
}

function receiveFrame(handler, detail) {
  // A short search can finish while the HTTP acknowledgement is in flight.
  if (previewRequest && detail?.job_id) {
    const queue = previewRequest.events;
    if (queue.length >= 512) queue.shift();
    queue.push([handler, detail]);
  } else handler(detail);
}
function onItemsEvent(ev) { receiveFrame(onSearchItems, ev && ev.detail); }
function onJobEvent(ev) { receiveFrame(onSearchJobUpdate, ev && ev.detail); }
function onStateSnapshotEvent(ev) {
  restoreSearchSnapshot(ev && ev.detail);
}

// A sequence gap can discard append-only search_items frames. Replace the
// current preview from the server's complete in-memory search snapshot.
function restoreSearchSnapshot(snapshot) {
  if (!refs || !snapshot || typeof snapshot !== "object" || appliedSnapshots.has(snapshot) || previewRequest) return;
  const jobs = Array.isArray(snapshot.jobs) ? snapshot.jobs : [];
  const searches = Array.isArray(snapshot.searches) && snapshot.searches.length
    ? snapshot.searches
    : (snapshot.search ? [snapshot.search] : []);
  const saved = !searchJob && !scanFlow ? readTabChoices() : null;
  const resume = saved && searches.find(s => s?.job_id === saved.jobId && s.final &&
      !s.params?.scan_task_id && Array.isArray(s.items));
  let search = null;
  if (resume) {
    search = resume;
  } else if (searchJob) {
    search = searches.find(function (item) {
      return item && item.job_id === searchJob.job_id;
    }) || null;
    if (!search) return;
  } else {
    const activeIds = new Set(jobs.filter(function (item) {
      return item && (
        item.state === "queued" || item.state === "running" ||
        item.state === "cancelling"
      );
    }).map(function (item) { return item.job_id; }));
    const activeSearches = searches.filter(function (item) {
      return item && activeIds.has(item.job_id);
    });
    search = activeSearches.length
      ? activeSearches[activeSearches.length - 1]
      : (snapshot.search || searches[searches.length - 1] || null);
  }
  if (!search || typeof search.job_id !== "string" ||
      !Array.isArray(search.items)) return;
  const job = jobs.find(function (item) {
    return item && item.job_id === search.job_id;
  });
  const isCurrent = !!(searchJob && searchJob.job_id === search.job_id);
  const isActive = !!(job && (
    job.state === "queued" || job.state === "running" ||
    job.state === "cancelling"
  ));
  if (!isCurrent && !isActive && !resume) return;
  if (searchJob && searchJob.job_id !== search.job_id) return;
  // A pending scan prefill owns its one-time capability; do not replace it
  // with a different search snapshot before its preview ACK arrives.
  if (scanFlow && !isCurrent) return;
  if (closedScanJobs.has(search.job_id) || (search.params?.scan_task_id && !scanFlow)) return;
  // Cached full snapshots can be older than the terminal socket frame. Once
  // reconciled, a job must not lose late rows, selection or scroll on return.
  if (isCurrent && (searchJob.final || (!searchJob.streaming && !search.final))) return;
  if (isCurrent && !search.final && search.items.length < previewData.items.length) return;
  appliedSnapshots.add(snapshot);

  const wasNew = !searchJob;
  const keepScroll = !wasNew && !refs.wiz2.hidden ? refs.list.scrollTop : null;
  const selectedBefore = Array.from(selected);
  const items = search.items.filter(function (item) {
    return item && typeof item === "object";
  }).map(normalizePreviewRow);
  if(wasNew)resetDedupSession();
  if (wasNew) {
    resetCustomSaveSelection();
    previewData = {
      items: [],
      channel: String(search.channel || ""),
      title: String(search.title || search.channel || ""),
      meta: {},
      job_id: search.job_id,
      params: search.params && typeof search.params === "object"
        ? search.params : {},
    };
    selected = new Set(projectDedup(items).groups.flatMap(g=>{const keys=new Set(g.memberKeys);return g.memberIndices.map(i=>!items[i]?.in_task&&previewIdentity(items[i])).filter(k=>keys.has(k));}));
    searchJob = { job_id: search.job_id, streaming: !search.final };
    refs.vsearch.value = String(
      (search.params && search.params.query) || "");
    resetSearchProgress();
    gotoStep(2);
  } else {
    previewData.channel = search.channel || previewData.channel;
    previewData.title = search.title || previewData.title;
    previewData.params = Object.assign(
      {}, search.params || {}, previewData.params || {});
  }

  previewData.items = [];
  previewData.meta = {};
  arrivedKeys = new Set();
  clearList();
  const merged = mergeItems({ items: [], arrivedKeys: [] }, items);
  previewData.items = merged.state.items;
  arrivedKeys = new Set(merged.state.arrivedKeys);
  if (!wasNew) {
    const present=new Set(previewData.items.map(previewIdentity));
    selected = new Set(selectedBefore.filter(key=>present.has(key)));
  }

  if (search.final === true) {
    finalizeSearch({ items: items, meta: search.meta || {} });
  } else {
    searchJob.streaming = true;
    renderPreview();
  }
  if (job) onSearchJobUpdate(job);
  if (resume) {
    setSearchForm(previewData.params);
    if (applyChoices(saved.choices)) {
      keptDraft = saved.revision ? {job:search.job_id, revision:saved.revision} : null;
    } else {
      selected.clear();
      renderPreview();
    }
  } else if (keepScroll != null) refs.list.scrollTop = keepScroll;
}

function setSearchForm(p = {}) {
  for (const [field, key, fallback] of [
    ["channel","channel",""], ["keywords","query",""], ["limit","limit",30],
    ["minMb","min_mb",0], ["maxMb","max_mb",0],
    ["minDuration","min_duration",0], ["maxDuration","max_duration",0],
    ["dateFrom","date_from",""], ["dateTo","date_to",""],
  ]) refs[field].value = String(p[key] ?? fallback);
  refs.deepScan.checked = ["true","1"].includes(String(p.deep_scan));
  for (const [key, values] of Object.entries({
    mode: ["all","phrase","any","fuzzy","regex"], scope: ["channel","comments","both"],
    sort: ["date","size"],
  })) {
    opts[key] = values.includes(p[key]) ? p[key] : values[0];
    refs[key+"Seg"].set(opts[key]);
  }
}

// ============================================================
// DOM 构建（仅在 mount 一次执行；顶层与 onEnter 无 DOM 依赖）
// ============================================================
function buildDom() {
  const root = el("div", { class: "vw-new nw-picker-page" });

  // —— 页头（index.html:205-207）——
  root.append(el("header", { class: "nw-head" }, [
    el("h2", { text: t("skydiveUi18"), "data-i18n": "skydiveUi18" }),
    el("p", { class: "nw-sub", text: t("skydiveUi19"), "data-i18n": "skydiveUi19" }),
  ]));

  // —— 步骤条（index.html:209-213，样式对照 style.css:512-522）——
  const step1 = el("div", { class: "nw-step is-active" }, [
    el("i", { text: "1", "aria-hidden": "true" }),
    el("span", { text: t("skydiveUi20"), "data-i18n": "skydiveUi20" }),
  ]);
  const step2 = el("div", { class: "nw-step" }, [
    el("i", { text: "2", "aria-hidden": "true" }),
    el("span", { text: t("skydiveUi21"), "data-i18n": "skydiveUi21" }),
  ]);
  const step3Line = el("span", { class: "nw-step-line", "aria-hidden": "true", hidden: true });
  const step3 = el("div", { class: "nw-step", hidden: true }, [
    el("i", { text: "3", "aria-hidden": "true" }),
    el("span", { text: t("newCustomSave"), "data-i18n": "newCustomSave" }),
  ]);
  root.append(el("div", { class: "nw-steps", role: "group", "aria-label": t("skydiveUi22"), "data-i18n-aria": "skydiveUi22" }, [
    step1, el("span", { class: "nw-step-line", "aria-hidden": "true" }), step2, step3Line, step3,
  ]));
  // 步骤条态切换（app.js:722-725：active=当前、done=已过）

  // ============ 步骤 1：条件页（wizard-1，index.html:215-302） ============
  const wiz1 = el("div", { class: "nw-wiz" });

  const channel = el("input", {
    id: "nw-channel", type: "text", class: "nw-input",
    placeholder: t("skydiveUi23"), "data-i18n-placeholder": "skydiveUi23",
    autocomplete: "off",
  });
  const keywords = el("input", {
    id: "nw-keywords", type: "text", class: "nw-input",
    placeholder: t("skydiveUi24"), "data-i18n-placeholder": "skydiveUi24", autocomplete: "off",
  });
  const minMb = el("input", { id: "nw-minmb", type: "number", min: "0", placeholder: t("skydiveUi25"), "data-i18n-placeholder": "skydiveUi25", class: "nw-input" });
  const maxMb = el("input", { id: "nw-maxmb", type: "number", min: "0", placeholder: t("skydiveUi26"), "data-i18n-placeholder": "skydiveUi26", class: "nw-input" });
  const dateFrom = el("input", {
    id: "nw-datefrom", type: "date", class: "nw-input",
    "aria-label": t("skydiveUi27"), "data-i18n-aria": "skydiveUi27",
  });
  const dateTo = el("input", {
    id: "nw-dateto", type: "date", class: "nw-input",
    "aria-label": t("skydiveUi28"), "data-i18n-aria": "skydiveUi28",
  });
  const minDuration = el("input", {
    id: "nw-minduration", type: "number", min: "0", step: "1",
    placeholder: t("skydiveUi29"), "data-i18n-placeholder": "skydiveUi29", class: "nw-input",
    "aria-label": t("skydiveUi31"), "data-i18n-aria": "skydiveUi31",
  });
  const maxDuration = el("input", {
    id: "nw-maxduration", type: "number", min: "0", step: "1",
    placeholder: t("skydiveUi30"), "data-i18n-placeholder": "skydiveUi30", class: "nw-input",
    "aria-label": t("skydiveUi32"), "data-i18n-aria": "skydiveUi32",
  });
  const limit = el("input", { id: "nw-limit", type: "number", value: "30", min: "1", class: "nw-input" });
  const parallel = el("input", { id: "nw-parallel", type: "number", value: "2", min: "1", max: "8", class: "nw-input" });
  // 2.3 FIX5K P1：深度扫描开关（突破 5000 条本地扫描上限；旧壳 w-deepscan 同义）
  const deepScan = el("input", {
    id: "nw-deepscan", type: "checkbox",
    "aria-label": t("skydiveUi33"), "data-i18n-aria": "skydiveUi33",
  });

  // 三个 segmented（选项/默认值严格对齐 index.html:229-244/269-273）
  const modeSeg = createSegmented([
    { value: "all", label: t("skydiveUi34"), labelKey: "skydiveUi34", title: t("skydiveUi35"), "data-i18n-title": "skydiveUi35" },
    { value: "phrase", label: t("skydiveUi36"), labelKey: "skydiveUi36", title: t("skydiveUi37"), "data-i18n-title": "skydiveUi37" },
    { value: "any", label: t("skydiveUi38"), labelKey: "skydiveUi38", title: t("skydiveUi39"), "data-i18n-title": "skydiveUi39" },
    { value: "fuzzy", label: t("skydiveUi40"), labelKey: "skydiveUi40", title: t("skydiveUi41"), "data-i18n-title": "skydiveUi41" },
    { value: "regex", label: t("skydiveUi42"), labelKey: "skydiveUi42", title: t("skydiveUi43"), "data-i18n-title": "skydiveUi43" },
  ], { value: "all", ariaLabel: t("skydiveUi44"), ariaKey: "skydiveUi44", onChange: function (v) { opts.mode = v; } });
  const scopeSeg = createSegmented([
    { value: "channel", label: t("skydiveUi45"), labelKey: "skydiveUi45" },
    { value: "comments", label: t("skydiveUi46"), labelKey: "skydiveUi46" },
    { value: "both", label: t("skydiveUi47"), labelKey: "skydiveUi47" },
  ], { value: "channel", ariaLabel: t("skydiveUi48"), ariaKey: "skydiveUi48", onChange: function (v) { opts.scope = v; } });
  const sortSeg = createSegmented([
    { value: "date", label: t("skydiveUi49"), labelKey: "skydiveUi49" },
    { value: "size", label: t("skydiveUi50"), labelKey: "skydiveUi50" },
  ], { value: "date", ariaLabel: t("skydiveUi51"), ariaKey: "skydiveUi51", onChange: function (v) { opts.sort = v; } });

  // 高级折叠区（index.html:225-275；默认收起=旧壳 adv-panel.hidden）
  // 折叠区内 segmented/双输入的 label 与控件无一一关联（组容器），
  // 无 for 属性；a11y 由 u-seg 自带 role=tablist/aria-label 承载
  const advBtn = el("button", {
    class: "u-btn nw-adv-toggle", type: "button",
    "aria-expanded": "false", "aria-controls": "nw-adv",
    onclick: toggleAdv,
  }, [
    el("span", { class: "nw-caret", "aria-hidden": "true", text: "⌄" }),
    el("span", { text: t("skydiveUi52"), "data-i18n": "skydiveUi52" }),
    el("span", {
      class: "nw-hint",
      text: newViewText("advancedHint", activeLanguage()),
    }),
  ]);
  // 行序逐行对照 2.1（index.html:226-274）：adv-row[匹配模式|搜索范围] →
  // 关键词全宽 → adv-row[体积|日期|排序]（.adv-row/.adv-field 槽宽
  // style.css:551-553）；parallel 移出并入 form-grid（index.html:277-286）
  const advPanel = el("div", { id: "nw-adv", class: "nw-adv", hidden: true }, [
    el("div", { class: "nw-advrow" }, [
      el("div", { class: "nw-field" }, [
        el("span", { class: "nw-label", text: t("skydiveUi44"), "data-i18n": "skydiveUi44" }),
        modeSeg.el,
      ]),
      el("div", { class: "nw-field" }, [
        el("span", { class: "nw-label", text: t("skydiveUi48"), "data-i18n": "skydiveUi48" }),
        scopeSeg.el,
      ]),
    ]),
    el("div", { class: "nw-field" }, [
      el("label", { for: "nw-keywords", text: t("skydiveUi53"), "data-i18n": "skydiveUi53" }),
      keywords,
    ]),
    el("div", { class: "nw-advrow" }, [
      el("div", { class: "nw-field" }, [
        el("span", { class: "nw-label", text: t("skydiveUi54"), "data-i18n": "skydiveUi54" }),
        el("div", { class: "nw-dual" }, [minMb, el("span", { "aria-hidden": "true", text: "—" }), maxMb]),
      ]),
      el("div", { class: "nw-field nw-field--date" }, [
        el("span", { class: "nw-label", text: t("skydiveUi55"), "data-i18n": "skydiveUi55" }),
        el("div", { class: "nw-dual nw-dual--date" }, [
          dateFrom, el("span", { "aria-hidden": "true", text: "—" }), dateTo,
        ]),
      ]),
      el("div", { class: "nw-field nw-field--duration" }, [
        el("span", {
          class: "nw-label",
          text: newViewText("durationLabel", activeLanguage()),
        }),
        el("div", { class: "nw-dual nw-dual--duration" }, [
          minDuration, el("span", { "aria-hidden": "true", text: "—" }), maxDuration,
        ]),
      ]),
      el("div", { class: "nw-field nw-field--small" }, [
        el("span", { class: "nw-label", text: t("skydiveUi51"), "data-i18n": "skydiveUi51" }),
        sortSeg.el,
      ]),
      el("div", { class: "nw-field nw-field--small" }, [
        el("span", { class: "nw-label", text: t("skydiveUi33"), "data-i18n": "skydiveUi33" }),
        el("label", { class: "nw-check-hit" }, [deepScan]),
      ]),
    ]),
  ]);

  const errBox = el("p", { class: "nw-err", role: "alert" });
  // Own only the local validation notice. A later service error replaces
  // this text node, even when the translated words happen to be identical.
  const channelNotice = document.createTextNode("");
  channel.addEventListener("input", function (event) {
    if (!event.isComposing && errBox.firstChild === channelNotice && channel.value.trim()) {
      errBox.textContent = "";
    }
  });
  const noteBox = el("p", { class: "nw-note" });
  const searchBtn = el("button", {
    class: "u-btn u-btn--primary nw-search-btn", type: "button",
    text: t("skydiveUi56"), "data-i18n": "skydiveUi56", onclick: function () { doPreview(); },
  });

  const keep = el("button", { type:"button", class:"u-btn u-btn--ghost nw-keep", hidden:true,
    onclick: () => void keepChoices() });
  const resume = el("button", { type:"button", class:"u-btn u-btn--ghost nw-resume",
    onclick: () => void useSavedChoices(false) });
  const forget = el("button", { type:"button", class:"u-btn u-btn--ghost nw-forget",
    onclick: () => void useSavedChoices(true) });
  const resumeHint = el("small", {class:"nw-note"});
  const draftOffer = el("div", {class:"nw-draft-offer", hidden:true}, [resume,forget,resumeHint]);
  const card = createCard({ ariaLabel: t("skydiveUi57"), ariaKey: "skydiveUi57" });
  // T52 任务选号行（index.html:288-294 / style.css:1397-1405 task-acct 系）
  const acctSegHost = el("div", { class: "nw-acctseg" });
  const taskAcctRow = el("div", { class: "nw-taskacct" }, [
    el("span", { class: "nw-taskacct-label", text: t("skydiveUi10"), "data-i18n": "skydiveUi10" }),
    acctSegHost,
    el("span", { class: "nw-taskacct-note", text: t("skydiveUi12"), "data-i18n": "skydiveUi12" }),
  ]);
  card.body.append(
    el("div", { class: "nw-field" }, [
      el("label", { for: "nw-channel", text: t("skydiveUi58"), "data-i18n": "skydiveUi58" }),
      channel,
    ]),
    advBtn,
    advPanel,
    // form-grid 二列（index.html:277-286 / style.css:525-526）：limit | parallel
    el("div", { class: "nw-grid2" }, [
      el("div", { class: "nw-field" }, [
        el("label", { for: "nw-limit", text: t("skydiveUi59"), "data-i18n": "skydiveUi59" }),
        limit,
      ]),
      el("div", { class: "nw-field" }, [
        el("label", { for: "nw-parallel", text: t("skydiveUi60"), "data-i18n": "skydiveUi60" }),
        parallel,
      ]),
    ]),
    taskAcctRow,
    el("div", { class: "nw-actions" }, [searchBtn]),
    draftOffer,
    errBox,
    noteBox
  );
  wiz1.append(card.el);

  // ============ 步骤 2：结果页（wizard-2，index.html:304-332） ============
  const wiz2 = el("div", { class: "nw-wiz nw-picker", hidden: true });

  const prog = createProgress({ determinate: false });
  const cancelBtn = el("button", {
    class: "u-btn u-btn--ghost nw-cancel-btn", type: "button",
    text: t("skydiveUi61"), "data-i18n": "skydiveUi61", onclick: function () { cancelSearch(); },
  });
  const phaseBox = el("div", { class: "nw-phase", "aria-live": "polite" });
  const countsBox = el("div", { class: "nw-counts" });
  const pnoteBox = el("div", { class: "nw-pnote" });
  const progWrap = el("div", { class: "nw-prog", hidden: true, "aria-label": t("skydiveUi62"), "data-i18n-aria": "skydiveUi62" }, [
    el("div", { class: "nw-prog-head" }, [prog.el, cancelBtn]),
    phaseBox, countsBox, pnoteBox,
  ]);

  const vsearch = el("input", {
    id: "nw-search", type: "text", class: "nw-input nw-search-input",
    placeholder: t("skydiveUi63"), "data-i18n-placeholder": "skydiveUi63", autocomplete: "off",
    oninput: function () { renderPreview({reuseRows:true}); },
  });
  const selAllBtn = el("button", {
    class: "u-btn u-btn--ghost", type: "button", text: t("skydiveUi64"), "data-i18n": "skydiveUi64",
    onclick: function () { selectAll(true); },
  });
  const clearBtn = el("button", {
    class: "u-btn u-btn--ghost", type: "button", text: t("skydiveUi65"), "data-i18n": "skydiveUi65",
    onclick: function () { selectAll(false); },
  });
  const dedupExactLabel=el("span"),dedupSuspectedLabel=el("span"),dedupSortLabel=el("span");
  const dedupExact=el("input",{type:"checkbox",checked:true,onchange:function(){
    if(startBusy){dedupExact.checked=dedupState.options.mergeExact;return;}
    dedupState.options.mergeExact=dedupExact.checked;rerenderDedup();
  }});
  const dedupSuspected=el("input",{type:"checkbox",checked:true,onchange:function(){
    if(startBusy){dedupSuspected.checked=dedupState.options.mergeSuspected;return;}
    dedupState.options.mergeSuspected=dedupSuspected.checked;rerenderDedup();
  }});
  const dedupSort=el("select",{class:"nw-input",onchange:function(){
    if(startBusy){dedupSort.value=dedupState.sort;return;}
    dedupState.sort=dedupSort.value;
    const top=refs.list.scrollTop;
    renderPreview({reuseRows:true});
    refs.list.scrollTop=top;
  }},["original","date","size","duration","name"].map(value=>el("option",{value,text:value})));
  const dedupCount=el("span",{class:"nw-dedup-count",role:"status","aria-live":"polite"});
  const dedupManualReset=el("button",{type:"button",class:"u-btn u-btn--ghost",hidden:true,onclick:function(){
    if(startBusy)return;
    dedupState.options.manualGroups=[];rerenderDedup();
  }});
  const dedupToolbar=el("div",{class:"nw-dedup-toolbar"},[
    el("label",{class:"nw-dedup-switch"},[dedupExact,el("span",{class:"nw-dedup-track","aria-hidden":"true"}),dedupExactLabel]),
    el("label",{class:"nw-dedup-switch"},[dedupSuspected,el("span",{class:"nw-dedup-track","aria-hidden":"true"}),dedupSuspectedLabel]),
    dedupCount,dedupManualReset
  ]);
  // T64b：命名整块（开关 + 互斥档位 + 命名全选/全不选）迁至结果列表上方，
  // 与任务编辑页共用同一组件与文案（naming.js）。默认不改名。
  const list = el("div", { class: "nw-list", "aria-label": t("skydiveUi66"), "data-i18n-aria": "skydiveUi66" });
  namingBar = createNamingBar(el, {
    mode: nameMode,
    note: t("namingNote"),
    onModeChange: function (mode) {
      nameMode = normalizeMode(mode);
      refreshNamingNote();
      rerenderDedup();          // 保持当前行的滚动位置
    },
    onSelectAll: function (v) { renameAll(v); },
  });

  const dedupNamingToggle=el("button",{class:"u-btn u-btn--ghost nw-dedup-naming-toggle",type:"button",
    "aria-expanded":"false",onclick:function(){
      const opened=dedupNamingShell.classList.toggle("is-open");
      dedupNamingToggle.setAttribute("aria-expanded",String(opened));
      dedupNamingToggle.textContent = namingDisclosureText(opened);
    }});
  let dedupNamingShell;
  const backBtn = el("button", {
    class: "u-btn u-btn--ghost", type: "button", text: t("skydiveUi67"), "data-i18n": "skydiveUi67",
    onclick: function () { backToStep1(); },
  });
  const selCount = el("span", { text: "0" });
  const startBtn = el("button", {
    class: "u-btn u-btn--primary", type: "button",
    onclick: function () { doStart(); },
  }, ["开始下载 (", selCount, ")"]);

  const startStatus = el("p", { class: "nw-save-note nw-start-status", role: "status", "aria-live": "polite" });
  const customPanelTitle = el("h3", {
    class: "u-card-title nw-save-title", tabindex: "-1", text: t("newSaveTitle", activeLanguage()),
  });
  const customSaveSeg = createSegmented([
    { value: "local", label: t("newSaveLocal", activeLanguage()), labelKey: "newSaveLocal" },
    { value: "smb", label: t("newSaveSmb", activeLanguage()), labelKey: "newSaveSmb" },
  ], {
    value: "local", ariaLabel: t("newSaveTitle", activeLanguage()), ariaKey: "newSaveTitle",
    onChange: function (mode) { setCustomSaveMode(mode); },
  });
  customSaveSeg.el.classList.add("nw-save-types");
  const customLocalMode = customSaveSeg.el.querySelector('[data-value="local"]');
  const customSmbMode = customSaveSeg.el.querySelector('[data-value="smb"]');
  const customSavePathLabel = el("label", {
    for: "nw-custom-save-path", text: t("newSaveLocalLabel", activeLanguage()),
  });
  const customSavePath = el("input", {
    id: "nw-custom-save-path", class: "u-input nw-input", type: "text",
    autocomplete: "off", maxlength: "2048",
  });
  const browseSave = el("button", {
    class: "u-btn u-btn--ghost", type: "button", hidden: true,
    text: t("newSaveBrowse", activeLanguage()),
    onclick: async function () {
      if (browseSave.disabled || !refs || startBusy) return;
      if (customFolderMode === "headless") {
        openCustomFolderBrowser(browseSave);
        return;
      }
      const epoch = customSaveEpoch, ticket = ++nativePickerEpoch;
      const initial = customSavePath.value;
      const stillCurrent = () => ticket === nativePickerEpoch && epoch === customSaveEpoch &&
        !customPanel.hidden && !refs.localSave.hidden && !startBusy && initial === customSavePath.value;
      browseSave.disabled = true;
      try {
        const reply = await window.pywebview.api.choose_folder();
        if (!stillCurrent()) return;
        if (reply?.unsupported_in_headless) {
          customFolderMode = "headless";
          browseSave.disabled = false;
          openCustomFolderBrowser(browseSave);
          return;
        }
        if (reply?.ok && reply.path) {
          customSavePath.value = reply.path;
          refs.saveNote.textContent = "";
        }
        if (reply?.ok === false && !reply.cancelled) {
          refs.saveNote.textContent = t("newSavePickerFailed", activeLanguage());
        }
      } catch {
        if (stillCurrent()) refs.saveNote.textContent = t("newSavePickerFailed", activeLanguage());
      } finally {
        if (ticket === nativePickerEpoch && !startBusy) browseSave.disabled = false;
      }
    },
  });
  const localSaveHelp = el("small", {
    text: t("newSaveLocalHelp", activeLanguage()),
  });
  const localSaveConfirm = el("button", {
    class: "u-btn u-btn--primary", type: "button",
    text: t("newSaveStartAction", activeLanguage()),
    onclick: function () {
      const folder = customLocalSavePath(customSavePath.value, !!scanFlow);
      if (!folder) {
        refs.saveNote.textContent = t("newSaveInvalidLocal", activeLanguage());
        customSavePath.focus();
        return;
      }
      const newName = readCustomFolderName();
      if (newName === undefined) return;
      void doStart(folder, null, newName);
    },
  });
  const localSave = el("div", { class: "nw-custom-save-local" }, [
    customSavePathLabel,
    el("div", { class: "nw-save-path-row" }, [customSavePath, browseSave]),
    localSaveHelp,
  ]);
  const smbChoiceLabel = el("label", {
    for: "nw-save-smb-select", text: t("newSaveProfile", activeLanguage()),
  });
  const smbChoice = el("select", {
    id: "nw-save-smb-select", class: "u-input nw-input", disabled: true,
  });
  const smbSubfolderLabel = el("label", {
    for: "nw-save-smb-folder", text: t("newSaveSubdir", activeLanguage()),
  });
  const smbSubfolder = el("input", {
    id: "nw-save-smb-folder", class: "u-input nw-input", maxlength: "240",
    autocomplete: "off", disabled: true,
    placeholder: t("newSaveSubdirPlaceholder", activeLanguage()),
  });
  const browseSmb = el("button", {
    class: "u-btn u-btn--ghost", type: "button", disabled: true,
    text: t("newSaveBrowse", activeLanguage()),
    onclick: function () { openCustomFolderBrowser(browseSmb, "smb"); },
  });
  smbChoice.addEventListener("change", function () {
    closeCustomFolderBrowser();
    smbSubfolder.value = "";
  });
  const smbHelp = el("small", {
    text: t("newSaveSmbHelp", activeLanguage()),
  });
  const smbSaveConfirm = el("button", {
    class: "u-btn u-btn--primary", type: "button", hidden: true,
    text: t("newSaveStartAction", activeLanguage()),
    onclick: function () {
      const selection = validateCustomSmbSelection(smbChoice.value, smbSubfolder.value, customProfiles);
      if (selection.error) {
        refs.saveNote.textContent = t(selection.error, activeLanguage());
        if (selection.error === "newSaveInvalidSubdir") smbSubfolder.focus();
        else if (!smbChoice.disabled) smbChoice.focus();
        return;
      }
      const newName = readCustomFolderName();
      if (newName === undefined) return;
      void doStart("", selection.destination, newName);
    },
  });
  const smbList = el("div", {
    class: "nw-save-smb-list", hidden: true,
  }, [
    smbChoiceLabel, smbChoice,
    smbSubfolderLabel,
    el("div", { class: "nw-save-path-row" }, [smbSubfolder, browseSmb]),
    smbHelp,
  ]);
  const customSaveNameLabel = el("label", { for:"nw-custom-save-name", text:t("newCustomFolderName", activeLanguage()) });
  const customSaveName = el("input", { id:"nw-custom-save-name", class:"u-input nw-input",
    type:"text", autocomplete:"off", maxlength:"80", placeholder:t("newCustomFolderNamePlaceholder",activeLanguage()) });
  const customSaveCreate = el("input", {id:"nw-custom-save-create",type:"checkbox"});
  customSaveCreate.checked = true;
  const customSaveCreateText = el("span", {text:t("newCustomFolderCreate",activeLanguage())});
  const customSaveCreateLabel = el("label", {class:"nw-custom-folder-check",for:"nw-custom-save-create"}, [customSaveCreate,customSaveCreateText]);
  const customSaveNameHelp = el("small", {text:t("newCustomFolderNameHelp",activeLanguage())});
  function readCustomFolderName() {
    if (!customSaveCreate.checked) return "";
    const name = customSaveName.value.trim();
    if (!name) {
      refs.saveNote.textContent = t("newCustomFolderInvalid", activeLanguage());
      customSaveName.focus();
      return undefined;
    }
    return name;
  }
  customSaveCreate.addEventListener("change",()=>{customSaveName.disabled = !customSaveCreate.checked;});
  const customNameGroup = el("div", {class:"nw-custom-save-local"}, [
    customSaveNameLabel,
    el("div",{class:"nw-save-path-row nw-custom-folder-row"},[customSaveName,customSaveCreateLabel]),
    customSaveNameHelp]);
  const saveNote = el("p", {
    class: "nw-save-note", role: "status", "aria-live": "polite",
  });
  const customBack = el("button", {
    class: "u-btn u-btn--ghost", type: "button",
    text: t("newSavePreviousStep", activeLanguage()),
    onclick: function () { closeCustomSaveStep(true); },
  });
  const customPanel = el("section", {
    class: "nw-wiz nw-custom-save", id: "nw-custom-save", hidden: true,
    "aria-label": t("newCustomSave", activeLanguage()),
  }, [
    el("div", { class: "u-card nw-save-card" }, [
      el("div", { class: "u-card-head nw-save-head" }, [customPanelTitle]),
      customSaveSeg.el,
      localSave,
      smbList,
      customNameGroup,
      saveNote,
      el("div", { class: "nw-actions nw-actions--between nw-save-footer" }, [
        customBack, localSaveConfirm, smbSaveConfirm,
      ]),
    ]),
  ]);
  const customSave = el("button", {
    class: "u-btn u-btn--ghost", type: "button",
    text: t("newCustomSave", activeLanguage()), disabled: true,
    "aria-controls": "nw-custom-save", "aria-expanded": "false",
    onclick: async function () {
      if (startBusy) return;
      if (!selected.size || scanFlow) {
        startStatus.textContent=t(scanFlow?"newSaveUseTaskRoot":"newSaveSelectFirst",activeLanguage());
        toast("warn",startStatus.textContent);
        return;
      }
      startStatus.textContent="";
      const openEpoch = ++customSaveEpoch;
      customReturnScroll = {
        page: document.scrollingElement?.scrollTop || 0,
        list: list.scrollTop,
        ancestors: saveScrollAncestors(wiz2),
      };
      customSaveName.value = smbDefaultFolderName(previewData?.title || previewData?.channel);
      customSaveCreate.checked = true;
      customSaveName.disabled = false;
      gotoStep(3);
      customPanelTitle.focus({ preventScroll: true });
      document.scrollingElement?.scrollTo?.({ top: 0 });
      for (const target of customReturnScroll.ancestors) target.node.scrollTop = 0;
      setCustomSaveMode("local");
      try {
        if (!(await ensureApi())) return;
        const settings = await window.pywebview.api.get_settings();
        if (openEpoch !== customSaveEpoch || customPanel.hidden) return;
        customFolderMode = ["desktop", "headless"].includes(settings?.mode) ? settings.mode : null;
        browseSave.hidden = customFolderMode === null;
        if (!customSavePath.value && settings?.download_root) {
          customSavePath.value = String(settings.download_root);
        }
        customProfiles = (Array.isArray(settings?.smb_profiles)
          ? settings.smb_profiles : []).filter(function (row) {
          return row && row.status === "verified" &&
            typeof row.id === "string" && /^smb-[a-f0-9]{64}$/.test(row.id);
        });
        renderCustomProfiles();
      } catch {
        if (openEpoch !== customSaveEpoch || customPanel.hidden) return;
        browseSave.hidden = true;
        customProfiles = [];
        renderCustomProfiles();
        if (!customPanel.hidden)
          saveNote.textContent = t("newSaveLoadFailed", activeLanguage());
      }
    },
  });
  // Keep the selection header and action bar outside the scrollable results.
  dedupSortLabel.className = "nw-sr-only";
  dedupNamingToggle.setAttribute("aria-controls", "nw-picker-naming");
  wiz2.append(
    el("header", {class:"nw-picker-head"}, [
      el("div", {class:"nw-picker-title"}, [
        el("span",{class:"nw-picker-kicker",text:t("skydiveUi18"),"data-i18n":"skydiveUi18"}),
        el("h2",{text:t("skydiveUi21"),"data-i18n":"skydiveUi21"}),
      ]),
      el("div", {class:"nw-picker-nav"}, [keep,backBtn]),
    ]),
    progWrap,
    el("div", {class:"nw-picker-utility"}, [
      el("div", { class: "nw-toolbar" }, [
        el("div", { class: "nw-searchbox" }, [
          el("span", { class: "nw-search-ico", "aria-hidden": "true", text: "⌕" }),
          vsearch,
        ]),
        el("label", { class: "nw-sr-only", for: "nw-search", text: t("skydiveUi68"), "data-i18n": "skydiveUi68" }),
      ]),
      el("label",{class:"nw-dedup-sort"},[dedupSortLabel,dedupSort]),
      dedupNamingToggle,
      (dedupNamingShell=el("div",{class:"nw-dedup-naming-shell",id:"nw-picker-naming"},[
        el("div",{class:"nw-dedup-naming-content"},[namingBar.el])
      ])),
    ]),
    dedupToolbar,
    list,
    el("div", { class: "nw-actions nw-actions--between" }, [
      startStatus,
      el("div", {class:"nw-picker-foot-left"}, [
        el("div", { class: "nw-selact" }, [selAllBtn, clearBtn]),
      ]),
      el("div", { class: "nw-start-box nw-save-actions" }, [customSave, startBtn]),
    ])
  );

  root.append(wiz1, wiz2, customPanel);

  refs = {
    root: root, step1: step1, step2: step2, step3: step3, step3Line: step3Line, wiz1: wiz1, wiz2: wiz2,
    channel: channel, keywords: keywords, limit: limit, parallel: parallel,
    minMb: minMb, maxMb: maxMb, dateFrom: dateFrom, dateTo: dateTo,
    minDuration: minDuration, maxDuration: maxDuration,
    deepScan: deepScan,
    advBtn: advBtn, advPanel: advPanel,
    advHint: advBtn.querySelector(".nw-hint"),
    durationLabel: advPanel.querySelector(".nw-field--duration .nw-label"),
    searchBtn: searchBtn, errBox: errBox, channelNotice, noteBox: noteBox,
    keep, resume, forget, resumeHint, draftOffer,
    modeSeg: modeSeg, scopeSeg: scopeSeg, sortSeg: sortSeg,
    progWrap: progWrap, prog: prog, cancelBtn: cancelBtn,
    phaseBox: phaseBox, countsBox: countsBox, pnoteBox: pnoteBox,
    vsearch: vsearch, selAllBtn: selAllBtn, clearBtn: clearBtn,
    dedupExact,dedupSuspected,dedupExactLabel,dedupSuspectedLabel,dedupSort,dedupSortLabel,dedupCount,dedupNamingToggle,dedupManualReset,dedupNamingShell,
    list: list, backBtn: backBtn, startBtn: startBtn, selCount: selCount, startStatus: startStatus,
    customSave: customSave, customPanel: customPanel, customBack: customBack,
    customPanelTitle: customPanelTitle,
    customLocalMode: customLocalMode, customSmbMode: customSmbMode, customSaveSeg: customSaveSeg,
    customSavePathLabel: customSavePathLabel, customSavePath: customSavePath, browseSave: browseSave,
    customSaveNameLabel, customSaveName, customSaveNameHelp, customSaveCreate, customSaveCreateText,
    localSaveHelp: localSaveHelp, localSaveConfirm: localSaveConfirm,
    smbChoiceLabel: smbChoiceLabel, smbChoice: smbChoice,
    smbSubfolderLabel: smbSubfolderLabel, smbSubfolder: smbSubfolder, browseSmb: browseSmb,
    smbHelp: smbHelp, smbSaveConfirm: smbSaveConfirm,
    localSave: localSave, smbList: smbList, saveNote: saveNote,
    acctSegHost: acctSegHost,
  };
  renderAcctSeg();   // T52 选号 seg 首渲（小号清单随后台异步补拉重建）
  return root;
}

function cancelNativePicker() {
  ++nativePickerEpoch;
  if (refs && !startBusy) refs.browseSave.disabled = false;
}

function setCustomSaveMode(mode) {
  if (!refs) return;
  if (startBusy) {
    const current = refs.smbList.hidden ? "local" : "smb";
    if (refs.customSaveSeg.get() !== current) refs.customSaveSeg.set(current);
    return;
  }
  const smb = mode === "smb";
  if (refs.smbList.hidden === smb) {
    closeCustomFolderBrowser();
    cancelNativePicker();
  }
  refs.localSave.hidden = smb;
  refs.smbList.hidden = !smb;
  refs.localSaveConfirm.hidden = smb;
  refs.smbSaveConfirm.hidden = !smb;
  if (refs.customSaveSeg.get() !== mode) refs.customSaveSeg.set(mode);
  refs.saveNote.textContent = "";
  if (smb) renderCustomProfiles();
}

function renderCustomProfiles() {
  if (!refs) return;
  const previous = refs.smbChoice.value;
  const rows = customProfiles.slice();
  if (!rows.length) {
    refs.smbChoice.replaceChildren(el("option", {
      value: "", text: t("newSaveNoProfiles", activeLanguage()),
    }));
  } else {
    refs.smbChoice.replaceChildren(...rows.map(function (row) {
      return el("option", {
        value: row.id, text: String(row.name || row.id),
      });
    }));
    const nextId = rows.some(function (row) { return row.id === previous; }) ? previous : rows[0].id;
    refs.smbChoice.value = nextId;
  }
  refs.smbChoice.disabled = !rows.length;
  refs.smbSubfolder.disabled = !rows.length;
  refs.browseSmb.disabled = !rows.length || customFolderMode !== "desktop";
  refs.smbSaveConfirm.disabled = !rows.length;
  if (!refs.smbList.hidden && !rows.length) {
    refs.saveNote.textContent = t("newSaveNoProfiles", activeLanguage());
  }
}

function updateCustomSaveCopy() {
  if (!refs) return;
  const language = activeLanguage();
  refs.customSave.textContent = t("newCustomSave", language);
  refs.customPanel.setAttribute("aria-label", t("newCustomSave", language));
  refs.customPanelTitle.textContent = t("newSaveTitle", language);
  refs.customLocalMode.textContent = t("newSaveLocal", language);
  refs.customSmbMode.textContent = t("newSaveSmb", language);
  refs.customSavePathLabel.textContent = t("newSaveLocalLabel", language);
  refs.browseSave.textContent = t("newSaveBrowse", language);
  refs.localSaveHelp.textContent = t("newSaveLocalHelp", language);
  refs.localSaveConfirm.textContent = t("newSaveStartAction", language);
  refs.customBack.textContent = t("newSavePreviousStep", language);
  refs.smbChoiceLabel.textContent = t("newSaveProfile", language);
  refs.smbSubfolderLabel.textContent = t("newSaveSubdir", language);
  refs.smbSubfolder.placeholder = t("newSaveSubdirPlaceholder", language);
  refs.browseSmb.textContent = t("newSaveBrowse", language);
  refs.customSaveNameLabel.textContent = t("newCustomFolderName", language);
  refs.customSaveName.placeholder = t("newCustomFolderNamePlaceholder", language);
  refs.customSaveCreateText.textContent = t("newCustomFolderCreate", language);
  refs.customSaveNameHelp.textContent = t("newCustomFolderNameHelp", language);
  refs.smbHelp.textContent = t("newSaveSmbHelp", language);
  refs.smbSaveConfirm.textContent = t("newSaveStartAction", language);
  renderCustomProfiles();
}

// The editor's server-side picker and this wizard share browse_folders and
// the same strict rules: only returned directories and an explicitly writable path.
export function customFolderChoice(reply) {
  if (!reply || reply.ok !== true || typeof reply.path !== "string" || !reply.path) return null;
  return reply.writable === true ? customLocalSavePath(reply.path) : null;
}

function closeCustomFolderBrowser() {
  if (!customFolderOverlay) return;
  customFolderOverlay.close("cancel");
  customFolderOverlay.destroy();
  customFolderOverlay = null;
}

export function customSmbFolderChoice(reply, id) {
  if (!reply || reply.ok !== true || reply.selectable !== true || reply.id !== id ||
      typeof reply.path !== "string") return null;
  const chosen = smbDestinationFrom(id, reply.path);
  return chosen && chosen.subdir === reply.path ? chosen : null;
}

export function smbDefaultFolderName(title) {
  const cleaned = String(title || "").replace(/[<>:"/|?*]/g, "_")
    .replaceAll(String.fromCharCode(92), "_")
    .replace(/[\u0000-\u001f\u007f]/g, "_").trim().replace(/[. ]+$/, "").slice(0, 80);
  if (!cleaned || cleaned === "." || cleaned === "..") return "Download";
  return /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(cleaned) ? "_" + cleaned : cleaned;
}

export function smbFolderErrorKey(reason) {
  const names = { connection:"newSmbFolderConnection", authentication:"newSmbFolderAuth",
    permission:"newSmbFolderPermission", referral:"newSmbFolderReferral",
    directory:"newFolderReadFailed", exists:"newSmbFolderExists",
    timeout:"newSmbFolderTimeout", unconfirmed:"newSmbFolderUnconfirmed" };
  return Object.hasOwn(names, reason) ? names[reason] : "newFolderReadFailed";
}

function openCustomFolderBrowser(trigger, mode = "local") {
  if (!refs || refs.customPanel.hidden || startBusy || customFolderOverlay?.isOpen()) return;
  const smb = mode === "smb";
  const profile = smb ? customProfiles.find(row => row.id === refs.smbChoice.value && row.status === "verified") : null;
  if (smb && (!profile || customFolderMode !== "desktop")) return;
  closeCustomFolderBrowser();
  const epoch = customSaveEpoch;
  const T = key => t(key, activeLanguage());
  const roots = el("div", { class: "nw-folder-roots" });
  const up = el("button", { class: "u-btn u-btn--ghost", type: "button", text: T("newFolderUp"), disabled: true });
  const pathField = el("input", { class: "u-input nw-input", type: "text", readonly: true, "aria-label": T("newFolderCurrent") });
  const list = el("div", { class: "nw-folder-list" });
  const status = el("p", { class: "nw-save-note", role: "status" });
  const content = el("div", { class: "nw-folder-browser" }, [
    el("p", { class: "u-card-sub", text: T(smb ? "newSmbFolderAllowed" : "newFolderAllowed") }), roots,
    el("div", { class: "nw-save-path-row" }, [up, pathField]), list, status,
  ]);
  let gen = 0, parent = null, choice = null;
  const ov = createOverlay({ title: T("newSaveBrowse"), ariaLabel: T("newSaveBrowse"), content,
    actions: [{ key:"cancel", label:T("newFolderCancel") },{ key:"choose", label:T("newFolderChoose"), primary:true }],
    onAction(key) {
      if (key !== "choose") return;
      if (!choice || epoch !== customSaveEpoch || refs.customPanel.hidden) return false;
      if (smb) {
        if (refs.smbChoice.value !== profile.id || refs.smbList.hidden) return false;
        refs.smbSubfolder.value = choice.subdir;
      } else {
        refs.customSavePath.value = choice;
      }
      refs.saveNote.textContent = "";
    }, onClose() { ++gen; choice = null; },
  });
  customFolderOverlay = ov;
  const choose = ov.el.querySelector('[data-action="choose"]');
  const setChoice = value => {
    choice = value; choose.disabled = !value;
    choose.setAttribute("aria-disabled", String(choose.disabled));
  };
  async function browse(path) {
    const ticket = ++gen; parent = null; up.disabled = true; setChoice(null);
    if (smb) {
      pathField.value = "/" + (path || "");
      roots.replaceChildren(el("button", {class:"u-btn u-btn--ghost",type:"button",text:profile.name || T("newSmbFolderRoot"),onclick:()=>void browse("")}));
    }
    list.replaceChildren(); list.setAttribute("aria-busy", "true"); status.textContent = T("newFolderLoading");
    const stillCurrent = () => ticket === gen && ov.isOpen() && epoch === customSaveEpoch;
    try {
      const reply = smb
        ? await window.pywebview.api.browse_smb_folders(profile.id, path || "")
        : await window.pywebview.api.browse_folders(path || "");
      if (!stillCurrent()) return;
      if (!reply?.ok) { status.textContent = T(smb ? smbFolderErrorKey(reply?.reason) : "newFolderReadFailed"); return; }
      if (smb && (reply.id !== profile.id || refs.smbChoice.value !== profile.id)) {
        status.textContent = T("newFolderReadFailed"); return;
      }
      const rootRows = smb ? [{ name: profile.name || T("newSmbFolderRoot"), path: "" }]
        : (Array.isArray(reply.roots) ? reply.roots : []);
      roots.replaceChildren(...rootRows.filter(row => typeof row?.path === "string").map(row => el("button", {class:"u-btn u-btn--ghost",type:"button",text:String(row.name || row.path),onclick:()=>void browse(row.path)})));
      pathField.value = smb ? "/" + String(reply.path || "") : String(reply.path || "");
      parent = typeof reply.parent === "string" && (smb || reply.parent) ? reply.parent : null;
      up.disabled = parent === null;
      const dirs = (Array.isArray(reply.dirs) ? reply.dirs : []).filter(row => typeof row?.path === "string" && typeof row?.name === "string");
      list.replaceChildren(...dirs.map(row => el("button", {class:"u-btn u-btn--ghost nw-folder-row",type:"button",text:"📁  "+row.name,onclick:()=>void browse(row.path)})));
      if (!dirs.length) list.append(el("p",{ class:"u-card-sub",text:T("newFolderEmpty") }));
      setChoice(smb ? customSmbFolderChoice(reply, profile.id) : customFolderChoice(reply));
      const message = smb ? (choice ? "newSmbFolderSelectable" : "newSmbFolderNotSelectable")
        : (choice ? "newFolderWritable" : "newFolderReadonly");
      status.textContent = (smb && reply.truncated ? T("newSmbFolderTruncated") + " " : "") + T(message);
    } catch { if (stillCurrent()) status.textContent = T("newFolderReadFailed"); }
    finally { if (stillCurrent()) list.removeAttribute("aria-busy"); }
  }
  up.addEventListener("click", () => { if (parent !== null) void browse(parent); });
  document.body.append(ov.el);setChoice(null);ov.open(trigger);
  if (smb) void browse(normalizeSmbSubdir(refs.smbSubfolder.value) ?? "");
  else void browse(refs.customSavePath.value.trim());
}

function saveScrollAncestors(node) {
  const result = [];
  for (let p = node.parentElement; p && p !== document.scrollingElement; p = p.parentElement) {
    if (p.scrollTop) result.push({ node: p, top: p.scrollTop });
  }
  return result;
}

function closeCustomSaveStep(restoreScroll) {
  if (!refs || refs.customPanel.hidden || (restoreScroll && startBusy)) return;
  const saved = customReturnScroll;
  resetCustomSaveSelection();
  gotoStep(2);
  if (restoreScroll) {
    refs.customSave.focus({ preventScroll: true });
    if (saved) {
      refs.list.scrollTop = saved.list;
      for (const target of saved.ancestors) target.node.scrollTop = target.top;
      document.scrollingElement?.scrollTo?.({ top: saved.page });
    }
  }
}

function resetCustomSaveSelection() {
  cancelNativePicker();
  closeCustomFolderBrowser();
  customFolderMode = null;
  ++customSaveEpoch;
  customReturnScroll = null;
  customProfiles = [];
  if (!refs) return;
  refs.customPanel.hidden = true;
  refs.customSavePath.value = "";
  refs.customSaveName.value = "";
  refs.customSaveCreate.checked = true;
  refs.customSaveName.disabled = false;
  refs.smbChoice.replaceChildren();
  refs.smbChoice.disabled = true;
  refs.smbChoice.value = "";
  refs.smbSubfolder.value = "";
  refs.smbSubfolder.disabled = true;
  refs.browseSmb.disabled = true;
  refs.smbSaveConfirm.disabled = true;
  refs.localSave.hidden = false;
  refs.smbList.hidden = true;
  refs.localSaveConfirm.hidden = false;
  refs.smbSaveConfirm.hidden = true;
  refs.customSaveSeg.set("local");
  refs.saveNote.textContent = "";
}

// ============================================================
// 分步与折叠（app.js:698-726）
// ============================================================
function gotoStep(n) {
  if (!refs) return;
  refs.wiz1.hidden = n !== 1;
  refs.wiz2.hidden = n !== 2;
  refs.customPanel.hidden = n !== 3;
  refs.root.dataset.step = String(n);
  refs.step1.classList.toggle("is-active", n === 1);
  refs.step1.classList.toggle("is-done", n > 1);
  refs.step2.classList.toggle("is-active", n === 2);
  refs.step2.classList.toggle("is-done", n === 3);
  refs.step3.hidden = n !== 3;
  refs.step3Line.hidden = n !== 3;
  refs.step3.classList.toggle("is-active", n === 3);
  for (const [i, step] of [refs.step1, refs.step2, refs.step3].entries()) {
    if (i + 1 === n) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  }
  refs.customSave.setAttribute("aria-expanded", String(n === 3));
}

function toggleAdv() {
  if (!refs) return;
  const open = refs.advPanel.hidden === true;
  refs.advPanel.hidden = !open;
  refs.advBtn.classList.toggle("open", open);
  refs.advBtn.setAttribute("aria-expanded", open ? "true" : "false");
}

// ============================================================
// RPC 桥（唯一通道 window.pywebview.api；pywebviewready 等就绪）
// ============================================================
// 不变量（W4 评审 hard 1 修复）：对桥对象只做同步方法直调——任何
// Promise 的 resolve 值 / return 值 / await 对象都不得是桥代理对象本身。
// 根因：bridge.js:69-74 的 Proxy 对任意属性访问（含 then）都返回把属性名
// 当方法名的 RPC 函数，桥对象因此是 thenable；一旦被 Promise 同化
// （Promise.resolve(api)/resolve(api)/await api），机制会调用
// api.then(res,rej)——实际发出名为 "then" 的 RPC，res/rej 永不回调，
// await 永久 pending（修复前 doPreview 等 4 个调用点全部挂死）。
// 守法：就绪 Promise 只 resolve 布尔（同 login.js bridgeReady 范式），
// 调用方拿布尔后同步直读 window.pywebview.api.xxx(...) 直调（同旧壳
// app.js:5 const api = () => window.pywebview.api 的同步消费语义）。
function bridgeReady() {
  return !!(typeof window !== "undefined" &&
    window.pywebview && window.pywebview.api);
}

function ensureApi() {
  if (bridgeReady()) {
    return Promise.resolve(true);   // 布尔；绝不 resolve 桥对象（见上不变量）
  }
  if (!apiReadyP) {
    apiReadyP = new Promise(function (resolve) {
      pyReadyHandler = function () {
        pyReadyHandler = null;
        resolve(bridgeReady());     // 布尔；绝不 resolve 桥对象（见上不变量）
      };
      window.addEventListener("pywebviewready", pyReadyHandler);
    }).then(function (ready) {
      apiReadyP = null; // 消费后复位（onLeave 同步置 null）
      return ready;     // 布尔透传
    });
  }
  return apiReadyP;
}

function toast(type, text) {
  if (!toaster) toaster = createToaster({ max: 5 });
  if (type === "success" && lastCreationNotice?.text === text) {
    toaster.dismiss(lastCreationNotice.id, false);
  }
  const id = toaster.show({ type: type, text: actionToastText(text) });
  if (type === "success") lastCreationNotice = { id, text };
}

// ============================================================
// 开始搜索（app.js:741-771 doPreview）
// ============================================================
async function doPreview(savedChoices = null) {
  if (!refs || previewRequest || startBusy) return;
  resetCustomSaveSelection();
  refs.errBox.textContent = "";              // app.js:744
  refs.noteBox.textContent = "";
  const r0 = collectParams({
    channel: refs.channel.value,
    keywords: refs.keywords.value,
    mode: opts.mode, scope: opts.scope, sort: opts.sort,
    limit: refs.limit.value, minMb: refs.minMb.value, maxMb: refs.maxMb.value,
    dateFrom: refs.dateFrom.value, dateTo: refs.dateTo.value,
    minDuration: refs.minDuration.value, maxDuration: refs.maxDuration.value,
  });
  if (!r0.ok) {
    refs.channelNotice.data = r0.error;
    refs.errBox.replaceChildren(refs.channelNotice);
    return;
  }
  r0.params = mergeScanParams(r0.params, scanFlow);
  // 2.3 FIX5K P1：deep_scan 扩展键——S1 契约 params 恰 10 键冻结面不动
  // （run_seams S1-8），收集后按 T52 扩展键模式并入下发参数
  r0.params.deep_scan = refs.deepScan && refs.deepScan.checked ? 1 : 0;
  // T64b：命名档位并入既有 name_wide 参数（RPC 签名不变）
  r0.params.name_wide = nameWideParam(nameMode);
  scannedMode = normalizeMode(nameMode);
  ++draftEpoch;
  const request = previewRequest = {events: [], scan: !!scanFlow};
  await cancelSearchJobQuietly();
  if (previewRequest !== request) return;
  refs.noteBox.textContent = tr("正在扫描频道历史消息，可能需要几十秒…",
    "Searching the channel history. This can take a little while…",
    "チャンネルの履歴を検索中です。しばらくお待ちください…");
  const btn = refs.searchBtn;
  const oldText = btn.textContent;
  btn.disabled = true;
  btn.textContent = t("qaUi2_46");
  let r = null;
  try {
    const ready = await ensureApi();            // 布尔就绪，非桥对象（见 ensureApi 不变量）
    if (!ready) throw new Error("bridge not ready");
    if (request !== previewRequest) return;
    r = await window.pywebview.api.preview(r0.params); // 同步直调（旧壳 app.js:5）
  } catch (e) {
    if (request === previewRequest) refs.errBox.textContent =
      tr("搜索连接中断，请重试。", "Search was interrupted. Try again.", "検索が中断されました。もう一度お試しください。");
    return;
  } finally {
    if (request === previewRequest || !previewRequest) {
      btn.disabled = false;
      btn.textContent = oldText;
      refs.noteBox.textContent = "";
    }
    if (request === previewRequest) previewRequest = null;
    else request.stale = true;
  }
  if (request.stale) {
    if (request.scan) rememberClosedScan(r?.job_id);
    if (r?.ok && r.job_id) window.pywebview.api.preview_cancel(r.job_id).catch(() => {});
    return;
  }
  const c = classifyPreviewAck(r);
  if (c.kind === "needLogin") {
    // T46：need_login:true（app.js:757）→ 登录弹层 + 卡内受控提示
    //（2.1 showLoginCard(notice) 口径：提示随卡呈现，不另发 toast）
    navigate("/login", { force: true, notice: tr("请登录后继续搜索。", "Sign in to continue searching.", "検索を続けるにはログインしてください。") });
    return;
  }
  if (c.kind === "error") {
    refs.errBox.textContent = c.error;       // app.js:758 内联显错
    return;
  }
  writeTabChoices(null, null);
  // ACK {ok,job_id}：立即进步骤 2，初始化流式等待态（app.js:759-770）
  resetDedupSession();
  resetCustomSaveSelection();
  previewData = {
    items: [], channel: r0.params.channel, title: r0.params.channel,
    meta: {}, job_id: c.jobId, params: r0.params,
  };
  selected = new Set(defaultSelection(previewData.items));
  arrivedKeys = new Set();
  searchJob = { job_id: c.jobId, streaming: true, savedChoices };
  refs.startStatus.textContent = "";
  refs.vsearch.value = "";
  resetSearchProgress();
  gotoStep(2);
  renderPreview();
  for (const [handler, detail] of request.events) {
    if (detail.job_id === c.jobId) handler(detail);
  }
  if (searchJob.streaming && window.__TVG_LAST_STATE_SNAPSHOT) {
    restoreSearchSnapshot(window.__TVG_LAST_STATE_SNAPSHOT);
  }
}

// ============================================================
// 结果渲染（app.js:786-826 renderPreview + 897-926 行构造/追加）
// ============================================================
function clearList() {
  rowByKey.clear();
  while (refs.list.firstChild) refs.list.removeChild(refs.list.firstChild);
}

// 2.3 智能重命名：行内候选名（编辑优先，空=保持原名）
function rnEffective(k, it) {
  return effectiveName(renameEdits, k, it);
}

function submittedForCurrent(key) {
  return submittedJob === String(previewData.job_id || "") && submittedKeys.has(key);
}

// Only acknowledge the dispatched selection after the backend creates a task.
// Do not mark it completed, and never consume a failed or unconfirmed request.
export function settledStartSelection(selectedKeys, dispatchedKeys, result) {
  const remaining = new Set(selectedKeys || []);
  const acknowledged = new Set();
  if (result?.ok === true && typeof result.task_id === "string" && result.task_id) {
    for (const row of dispatchedKeys || []) {
      const key = keyOf(row.src, row.mid);
      remaining.delete(key);
      acknowledged.add(key);
    }
  }
  return { remaining, acknowledged };
}

function paintPreviewThumb(button,key) {
  const entry=previewThumbs.peek(key);
  const label=({
    idle:tr("加载封面","Load cover","カバーを読み込む"),
    loading:tr("加载中…","Loading…","読み込み中…"),
    ready:tr("视频封面","Video cover","動画カバー"),
    unavailable:tr("无可用封面","No cover available","カバーなし"),
    busy:tr("稍后重试","Try again shortly","少し待って再試行"),
    error:tr("加载失败，重试","Could not load. Retry","読込失敗・再試行"),
  })[entry.state]||"";
  button.setAttribute("aria-label",label);
  button.setAttribute("aria-busy",String(entry.state==="loading"));
  button.dataset.thumbState=entry.state;
  button.title=label;
  // Actual image bytes only: no fake generated cover and no background fetch.
  button.replaceChildren(entry.state==="ready"?
    el("img",{class:"nw-preview-thumb-img",src:entry.url,alt:"",draggable:"false"}):
    el("span",{class:entry.state==="idle"?"nw-cover-placeholder":"nw-preview-thumb-label",
      "aria-hidden":"true",text:entry.state==="idle"?"":label}));
}
function createPreviewThumb(it,key){
  const button=el("button",{class:"nw-preview-thumb",type:"button",
    onclick:ev=>{ev.stopPropagation();if(!startBusy)void previewThumbs.load(key,it.src,it.mid);},
    onkeydown:ev=>ev.stopPropagation()});
  paintPreviewThumb(button,key);
  return button;
}

function keepRowSelection(event) { event.stopPropagation(); }

function buildRow(it) {
  const k = previewIdentity(it) || keyOf(it.src, it.mid);
  const grp=currentDedupView?.groupByKey.get(k);
  const on=grp?currentDedupView.statuses.get(grp.id).chosenKey===k:selected.has(k);
  const eff = rnEffective(k, it);
  const useRn = participates(nameMode, renameOff, k, eff);
  // Explicit touch targets keep Chromium from redirecting a metadata tap to a nearby rename control.
  function pickRow(event) {
    event.stopPropagation();
    toggleVideo(k);
  }
  const nameWrap = el("div", { class: "nw-name", onclick: pickRow });
  if (it.in_task || submittedForCurrent(k)) nameWrap.append(el("span", {
    class: "nw-intask", text: t("qaUi2_47"), "data-i18n": "qaUi2_47",
  }));
  if (it.match_in && it.match_in !== "self") {
    nameWrap.append(el("span", {
      class: "nw-reftag",
      text: REF_SOURCE_LABEL[it.match_in] ? tr(...REF_SOURCE_LABEL[it.match_in]) : it.match_in, // app.js:900-901
    }));
  }
  // 名称区展示「将要使用的名字」：勾选=拟用新名（随编辑实时联动），
  // 取消勾选=原文件名（2.3 口径）
  const nameText = document.createTextNode(useRn ? eff : String(it.name || ""));
  nameWrap.append(nameText);
  // 是否重命名勾选（2.3）：取消勾选=使用并展示原文件名
  const rnCheck = el("input", {
    class: "nw-rn-check", type: "checkbox", checked: useRn,
    title: t("qaUi2_48"), "data-i18n-title": "qaUi2_48",
    "aria-label": t("qaUi2_49") + String(it.name || ""),
    onclick: function (ev) { ev.stopPropagation(); },
    onchange: function () {
      if (rnCheck.checked) renameOff.delete(k); else renameOff.add(k);
      rnInput.disabled = !rnCheck.checked;
      nameText.nodeValue = rnCheck.checked
        ? (rnInput.value.trim() || String(it.name || ""))
        : String(it.name || "");
      stateTag.textContent = rnCheck.checked ? previewNameState(it) : t("namingKeep");
      stateTag.classList.toggle("is-on", rnCheck.checked);
    },
  });
  const rnInput = el("input", {
    class: "nw-rn-input", type: "text", value: eff,
    "aria-label": t("namingField"), "data-i18n-aria": "namingField",
    "aria-description": String(it.name || ""),
    placeholder: t("namingPlaceholder"), "data-i18n-placeholder": "namingPlaceholder", disabled: !useRn,
    title: t("qaUi2_50"), "data-i18n-title": "qaUi2_50",
    onclick: function (ev) { ev.stopPropagation(); },
    onkeydown: function (ev) { ev.stopPropagation(); }, // 防空格/回车触发行勾选
    oninput: function () {
      onRenameInput(k, rnInput.value);
      if (rnInput.value.trim() && !rnCheck.checked) {
        rnCheck.checked = true;
        renameOff.delete(k);
        rnInput.disabled = false;
      }
      nameText.nodeValue = rnCheck.checked
        ? (rnInput.value.trim() || String(it.name || ""))
        : String(it.name || "");
      stateTag.textContent = rnCheck.checked ? previewNameState(it) : t("namingKeep");
      stateTag.classList.toggle("is-on", rnCheck.checked);
    },
  });
  // 高级详情展开钮（2.3：完整文件名/正文/引用）
  const exp = expandedKeys.has(k);
  const detBtn = el("button", {
    class: "nw-det-btn", type: "button",
    "aria-expanded": exp ? "true" : "false",
    title: t("qaUi2_51"), "data-i18n-title": "qaUi2_51",
    text: exp ? t("qaUi2_52") : t("qaUi2_53"),
    onclick: function (ev) {
      ev.stopPropagation();
      if (expandedKeys.has(k)) expandedKeys.delete(k); else expandedKeys.add(k);
      const row0 = rowByKey.get(k);
      const fresh = buildRow(it);
      const actions = row0?.querySelector(".nw-dedup-actions");
      if (actions) fresh.querySelector(".nw-side").append(actions);
      if (row0 && row0.parentNode) {
        const host = row0.parentNode;
        host.replaceChild(fresh, row0);
        syncGroupLayout(host);
      }
      rowByKey.set(k, fresh);
      fresh.querySelector(".nw-det-btn")?.focus({preventScroll:true});
    },
  });
  // 名称预览与保留选择的持久化结果分开显示。
  function previewNameState(item) {
    return t(rowNameState(item) === "renamed" ? "namingRenamed" : "namingPreview");
  }
  const stateTag = el("span", {
    class: "nw-rn-state" + (useRn ? " is-on" : ""),
    text: useRn ? previewNameState(it) : t("namingKeep"),
  });
  // T64b：命名档位关闭时不渲染行内命名控件（默认不改名，行只读原名）；
  // 详情钮始终保留（不随命名档位消失）
  const rnWrap = el("div", { class: "nw-rename" });
  if (isRenameOn(nameMode)) {
    const choice = el("label", { class: "nw-rename-choice" }, [rnCheck, stateTag]);
    rnWrap.addEventListener("click", keepRowSelection);
    rnWrap.append(choice, rnInput);
  }
  const sub = el("div", { class: "nw-sub", onclick: pickRow });
  const meta = [
    [it.date || "—", "date"], [formatDuration(it.duration) || "—", "duration"],
    [human(it.size) || "—", "size"], [sourceLabel(it.src), "source"],
  ];
  const snippet = [it.text, it.ref_text].filter(Boolean).join(" · ");
  nameWrap.title = String(it.name || "");
  sub.replaceChildren(...meta.map(([text, cls]) => el("span", {class:"nw-meta-"+cls, text})),
    el("span", {class:"nw-meta-snippet", text:snippet}));
  sub.title = meta.map(x=>x[0]).join(" · ") + (snippet ? " · "+snippet : "");
  // 高级详情块（2.3）：展开展示完整信息
  const detWrap = exp ? el("div", { class: "nw-det", onclick: keepRowSelection }, [
    el("div", {
      class: "nw-det-line",
      text: t("qaUi2_54") + String(it.name || ""),
    }),
    el("div", {
      class: "nw-det-line nw-det-meta",
      text: [it.date || "", human(it.size), formatDuration(it.duration),
        sourceLabel(it.src),
        "id " + it.mid].filter(Boolean).join(" · "),
    }),
    it.text ? el("div", {
      class: "nw-det-line nw-det-text", text: t("qaUi2_55") + String(it.text),
    }) : null,
    it.ref_text ? el("div", {
      class: "nw-det-line nw-det-text", text: t("qaUi2_56") + String(it.ref_text),
    }) : null,
  ]) : null;
  const row = el("div", {
    class: "nw-row" + ((it.in_task || submittedForCurrent(k)) ? " is-in-task" : "") + (on ? " is-sel" : ""),
    dataset: { key: k },
    role: "checkbox",
    "aria-checked": on ? "true" : "false",
    "aria-label": String(it.name || ""),
    tabindex: "0",
    onclick: function () { toggleVideo(k); },
    onkeydown: function (e) {
      if (e.target === e.currentTarget && (e.key === " " || e.key === "Enter")) { e.preventDefault(); toggleVideo(k); }
    },
  }, [
    el("div", { class: "nw-cbox", "aria-hidden": "true", text: on ? "✓" : "" }),
    el("div",{class:"nw-cover-slot", onclick: keepRowSelection},[createPreviewThumb(it,k)]),
    el("div", { class: "nw-info" }, [nameWrap, sub, rnWrap, detWrap]),
    el("div", { class: "nw-side" }, [detBtn]),
  ]);
  return row;
}

function formatDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  if (seconds == null || seconds === "" || !Number.isFinite(Number(seconds))) return "";
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const mmss = String(minutes).padStart(2, "0") + ":" +
    String(secs).padStart(2, "0");
  return hours ? hours + ":" + mmss : mmss;
}

function appendRow(it, host=refs.list) {
  const row = buildRow(it);
  host.append(row);
  rowByKey.set(previewIdentity(it)||keyOf(it.src,it.mid),row);
}

// 2.3 智能重命名：行内拟命名编辑登记（仅记录，随 doStart 统一下发）
function onRenameInput(k, v) {
  renameEdits[k] = v;
}

// Preserve the live region and the existing text node when counts change.
function updateText(node, value) {
  const text=node.firstChild;
  if (text?.nodeType===3 && !text.nextSibling) {
    if (text.data!==value) text.data=value;
  } else if (node.textContent!==value) node.textContent=value;
}

function setSelCount(n) {
  updateText(refs.selCount, String(n));
  refs.customSave.disabled = startBusy;
  if ((!n || scanFlow) && !refs.customPanel.hidden && !startBusy) {
    // A fresh snapshot can invalidate every selected key while the save page
    // is open. Never hide the only visible wizard step; return to results.
    closeCustomSaveStep(true);
  }
}

function renderEmpty(state) {
  refs.list.append(state);
}

// 3.1.1 dedup is a projection of the entire current loaded set. Filtering and
// independent result ordering are presentation only; upstream params stay RC3.
function resetDedupSession() {
  cancelPositionRestore();
  returnAfterStartScroll = null;
  previewThumbs.clear();
  dedupState = createDedupState();
  currentDedupView = null;
}
function effectiveDedupView(filtered = previewData.items) {
  return buildDedupView(previewData.items, dedupState, selected, filtered, activeLanguage(),
    submittedJob === String(previewData.job_id || "") ? submittedKeys : []);
}
function dedupText(zh,en,ja){return tr(zh,en,ja);}
function sourceLabel(src){return src==="频道"||src==="channel"?dedupText("频道","Channel","チャンネル"):src==="评论"||src==="cmt"?dedupText("评论","Comment","コメント"):String(src||"");}
function namingDisclosureText(open) {
  return (open ? "− " : "+ ") + dedupText("命名", "Naming", "命名");
}
function refreshDedupToolbar(view) {
  refs.keep.hidden = !window.pywebview?.previewChoices || !!scanFlow || !!previewData.params?.scan_task_id ||
    !previewData.items.length || previewData.items.length > 10000 || !searchJob ||
    searchJob.streaming || refs.progWrap.dataset.state !== "done";
  refs.dedupExact.checked = dedupState.options.mergeExact;
  refs.dedupSuspected.checked = dedupState.options.mergeSuspected;
  refs.dedupExactLabel.textContent = dedupText("合并相似视频","Merge matching videos","同じ動画をまとめる");
  refs.dedupSuspectedLabel.textContent = dedupText("合并疑似重复","Merge suspected duplicates","重複の可能性がある動画をまとめる");
  refs.dedupSortLabel.textContent = dedupText("结果排序","Result order","結果の並び順");
  refs.dedupNamingToggle.textContent=namingDisclosureText(refs.dedupNamingToggle.getAttribute("aria-expanded")==="true");
  for(const opt of refs.dedupSort.options){
    opt.textContent = ({
      original:dedupText("默认顺序","Original order","元の順序"),
      date:dedupText("最新优先","Newest first","新しい順"),
      size:dedupText("体积最大","Largest first","容量が大きい順"),
      duration:dedupText("时长最长","Longest first","再生時間の長い順"),
      name:dedupText("文件名","File name","ファイル名"),
    })[opt.value];
  }
  refs.dedupSort.value=dedupState.sort;
  if(!startBusy)refs.startBtn.replaceChildren(dedupText("开始下载 (","Start download (","ダウンロード開始 ("),refs.selCount,")");
  refs.dedupManualReset.hidden=!view.projection.issues.length;
  refs.dedupManualReset.textContent=dedupText("清除手动合并","Clear manual groups","手動グループを解除");
  refreshDedupCount(view);
}
function refreshDedupCount(view) {
  const count = view.projection.counts;
  const n = view.plan.chosenKeys.length;
  let summary = dedupText(
    "已加载 "+count.sourceRows+" 个来源 · "+count.visibleRows+" 组 · 已选 "+n+" 个",
    count.sourceRows+" loaded sources · "+count.visibleRows+" groups · "+n+" selected",
    count.sourceRows+" 件読込済み · "+count.visibleRows+" グループ · "+n+" 件選択");
  if(!view.plan.ok)summary+=" · "+dedupText(
    "部分选择已失效，请重新选择","Some selections are no longer valid; select again","無効な選択があります。選び直してください");
  updateText(refs.dedupCount,summary);
}
function rerenderDedup(focusKey = null, action = null) {
  if(!refs)return;
  const top=refs.list.scrollTop;
  renderPreview();
  refs.list.scrollTop=top;
  if(!focusKey)return;
  const group=currentDedupView?.groupByKey.get(focusKey);
  const host=group&&Array.from(refs.list.querySelectorAll(".nw-dedup-group")).find(x=>x.dataset.groupId===group.id);
  const target=action&&host?.querySelector('[data-action="'+action+'"]') ||
    rowByKey.get(focusKey) || host?.querySelector(".nw-row");
  target?.focus({preventScroll:true});
}
function dedupAction(label,action,cb) {
  return el("button",{class:"u-btn u-btn--ghost nw-dedup-action",type:"button",
    dataset:{action},text:label,onclick:function(){if(!startBusy)cb();}});
}
// Keep the size hint local to a plain result. Recheck when a detail row
// is replaced. A selector that inspects descendants during every sort
// makes the browser revisit even the off-screen subtrees.
function syncGroupLayout(host) {
  const plain = !host.classList.contains("is-merged") &&
    !host.querySelector(".is-in-task, .nw-det, .nw-rename:not(:empty), .nw-dedup-actions");
  host.classList.toggle("is-plain", plain);
}

function appendDedupGroup(view,g) {
  const row=groupDisplayRow(previewData.items,view,g);
  const primary=previewIdentity(row);
  const merged=g.memberIndices.length>1;
  const host=el("div",{class:"nw-dedup-group"+(merged?" is-merged":""),
    dataset:{"group-id":g.id,similarity:g.similarity||"none"}});
  if(!g.selectable){
    // Ambiguous or invalid identity is visible, but it cannot become a key
    // or be dispatched; do not reuse an existing valid row's key.
    host.append(el("div",{class:"nw-row",role:"status","aria-disabled":"true"},[
      el("div",{class:"nw-info"},[
        el("div",{class:"nw-name",text:String(row?.name||"")}),
        el("div",{class:"nw-sub",text:dedupText("来源信息无效，无法选择","Invalid source identity; cannot select","ソース情報が無効なため選択できません")})
      ])
    ]));
    refs.list.append(host);
    return;
  }
  const expanded = merged && dedupState.open.has(g.id);
  if(expanded){
    host.classList.add("is-expanded");
    host.setAttribute("role","group");
    host.setAttribute("aria-label",dedupText("可选来源","Available sources","選択可能なソース"));
    for(const idx of g.memberIndices) appendRow(previewData.items[idx],host);
  }else appendRow(row,host);
  const actions=el("div",{class:"nw-dedup-actions"});
  if(merged){
    const open=dedupState.open.has(g.id);
    const label=(g.similarity==="suspected"?
      dedupText("疑似重复","Suspected duplicate","重複の可能性") :
      dedupText("已合并","Merged","まとめ済み"))+" · "+dedupText(
      g.memberKeys.length+" 个来源",g.memberKeys.length+" sources",g.memberKeys.length+" 件のソース");
    const badge=dedupAction(label,"expand",()=>{
      if(open)dedupState.open.delete(g.id);else dedupState.open.add(g.id);
      rerenderDedup(primary,"expand");
    });
    const count=g.memberKeys.length;
    const shortLabel=g.similarity==="suspected"
      ? dedupText("疑似·"+count+"来源","Possible · "+count,"候補 · "+count+"件")
      : dedupText("合并·"+count+"来源","Merged · "+count,"統合 · "+count+"件");
    badge.setAttribute("aria-label",label);
    badge.title=label;
    badge.classList.remove("u-btn","u-btn--ghost");
    badge.replaceChildren(el("span",{class:"nw-long",text:label}),el("span",{class:"nw-short",text:shortLabel}));
    badge.setAttribute("aria-expanded",String(open));
    actions.append(badge);
    if(open)host.append(dedupAction(dedupText("取消合并","Split group","まとめを解除"),"split",()=>{
      splitDedupGroup(dedupState,g);rerenderDedup(primary,"restore");
    }));
  }else{
    if(g.hasSuspected)actions.append(el("span",{class:"nw-dedup-suspect",text:dedupText("疑似重复","Suspected duplicate","重複の可能性")}));
    const split=dedupState.splits.get(primary);
    if(split)actions.append(dedupAction(dedupText("恢复合并","Restore grouping","まとめを復元"),"restore",()=>{
      restoreDedupGroup(dedupState,split);rerenderDedup(primary,"expand");
    }));
    const loose=view.resumeAuto.get(primary);
    if(loose)actions.append(dedupAction(dedupText(
      "恢复自动规则（"+loose.length+"）","Use auto rules ("+loose.length+")","自動判定に戻す（"+loose.length+"）"),"resume-auto",()=>{
      restoreDedupGroup(dedupState,loose);rerenderDedup(primary,"expand");
    }));
  }
  if(!dedupState.options.mergeExact||!dedupState.options.mergeSuspected){
    const keys=manualCandidateKeys(previewData.items,view,g);
    const split=dedupState.splits.get(primary);
    const sameSplit=split&&dedupState.manualSplits.has(split[0])&&split.length===keys.length&&
      keys.every(k=>dedupState.splits.get(k)===split);
    if(keys.length>1&&!sameSplit)actions.append(dedupAction(dedupText(
      "合并此组（"+keys.length+"）","Merge group ("+keys.length+")","このグループをまとめる（"+keys.length+"）"),"manual",()=>{
      if(addManualDedupGroup(dedupState,previewData.items,view,g))rerenderDedup(primary,"expand");
    }));
  }
  if(actions.childElementCount) {
    actions.addEventListener("click", ev => ev.stopPropagation());
    host.querySelector(".nw-side").append(actions);
  }
  syncGroupLayout(host);
  refs.list.append(host);
}
// Coalesce append-only frames to one rendering per frame. Terminal frames are
// immediately reconciled; a new search invalidates the pending callback.
function scheduleDedupRender(){
  if(dedupRenderScheduled)return;
  const owner=previewData;
  dedupRenderScheduled=true;
  const run=()=>{
    dedupRenderScheduled=false;
    if(owner===previewData&&refs&&searchJob?.streaming)rerenderDedup();
  };
  if(typeof requestAnimationFrame==="function")requestAnimationFrame(run);else setTimeout(run,0);
}

// Only a filter or sort can reuse these nodes. A stream, changed grouping,
// invalid identity, hidden alternatives or a manual action needs the full path.
function reconcilePreviewRows(before, view) {
  if (!before || searchJob?.streaming || dedupRenderScheduled ||
      !before.plan.ok || !view.plan.ok || !before.groups.length ||
      !view.groups.length || dedupState.options.separatedKeys.length ||
      !dedupState.options.mergeExact || !dedupState.options.mergeSuspected ||
      refs.list.childElementCount!==before.groups.length) return false;
  const simple=g=>g.kind==="single" && g.selectable;
  if (!before.groups.every(simple) || !view.groups.every(simple)) return false;
  for (const group of before.groups) {
    const key=group.primaryKey;
    const row=rowByKey.get(key);
    if (row?.parentNode?.parentNode!==refs.list ||
        view.groupByKey.get(key)?.id!==group.id ||
        before.statuses.get(group.id).chosenKey!==view.statuses.get(group.id)?.chosenKey) return false;
  }
  for (const group of before.groups) {
    if (!view.visibility.has(previewData.items[group.first])) {
      rowByKey.get(group.primaryKey).parentNode.remove();
      rowByKey.delete(group.primaryKey);
    }
  }
  let cursor=refs.list.firstElementChild;
  for (const group of view.groups) {
    if (!rowByKey.has(group.primaryKey)) appendDedupGroup(view,group);
    const host=rowByKey.get(group.primaryKey).parentNode;
    if (cursor===host) cursor=cursor.nextElementSibling;
    else if (cursor) refs.list.insertBefore(host,cursor);
  }
  return true;
}

function renderPreview({reuseRows=false}={}) {
  if (!refs) return;
  previewThumbs.setJob(String(previewData.job_id||""));
  if (!reuseRows) refreshNamingNote();
  const q = refs.vsearch.value.trim().toLowerCase(); // app.js:788
  const searchParams = previewData.params || {};
  const durationRows = filterRowsByDuration(
    previewData.items, searchParams.min_duration, searchParams.max_duration);
  const filtered = filterRows(durationRows,q);
  const before=currentDedupView;
  currentDedupView=effectiveDedupView(filtered);
  if (reuseRows && reconcilePreviewRows(before,currentDedupView)) {
    refreshDedupCount(currentDedupView);
    setSelCount(currentDedupView.plan.chosenKeys.length);
    return;
  }
  refreshDedupToolbar(currentDedupView);
  const effectiveCount=currentDedupView.plan.chosenKeys.length;
  const streamingEmpty = !previewData.items.length && searchJob && searchJob.streaming;
  if (streamingEmpty) {
    // T48 流式等待空态（app.js:790-799）：⌛ 等待，绝不能显示"没有视频"
    clearList();
    renderEmpty(el("div", { class: "u-empty", role: "status" }, [
      el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "⌛" }),
      el("h3", { class: "u-empty-title", text: t("qaUi2_57"), "data-i18n": "qaUi2_57" }),
      el("p", { class: "u-empty-hint", text: t("qaUi2_58"), "data-i18n": "qaUi2_58" }),
    ]));
    setSelCount(0);
    return;
  }
  if (!previewData.items.length) {
    // 搜索完成零结果：三类具体原因（app.js:800-811）
    clearList();
    const st = el("div", { class: "u-empty", role: "status" }, [
      el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "∅" }),
      el("h3", { class: "u-empty-title", text: t("qaUi2_59"), "data-i18n": "qaUi2_59" }),
      el("p", { class: "u-empty-hint", text: emptyReason(previewData.meta || {}) }),
      el("button", {
        class: "u-btn u-btn--primary", type: "button",
        text: t("qaUi2_60"), "data-i18n": "qaUi2_60",
        onclick: function () { gotoStep(1); },
      }),
    ]);
    renderEmpty(st);
    setSelCount(0);
    return;
  }
  const rows = filtered;
  if (!rows.length) {
    if (previewData.items.length && !durationRows.length) {
      clearList();
      renderEmpty(el("div", { class: "u-empty", role: "status" }, [
        el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "∅" }),
        el("h3", {
          class: "u-empty-title",
          text: newViewText("durationEmpty", activeLanguage()),
        }),
        el("p", {
          class: "u-empty-hint",
          text: newViewText("durationEmptyHint", activeLanguage()),
        }),
        el("button", {
          class: "u-btn u-btn--ghost", type: "button",
          text: newViewText("backToConditions", activeLanguage()),
          onclick: function () { gotoStep(1); },
        }),
      ]));
      setSelCount(effectiveCount);
      return;
    }
    // 有关键词但筛不出（app.js:814-823）
    clearList();
    const st = el("div", { class: "u-empty", role: "status" }, [
      el("div", { class: "u-empty-ico", "aria-hidden": "true", text: "⌕" }),
      el("h3", { class: "u-empty-title", text: dedupText("没有匹配“"+q+"”的视频","No videos match “"+q+"”","「"+q+"」に一致する動画はありません") }),
      el("button", {
        class: "u-btn u-btn--ghost", type: "button",
        text: t("qaUi2_61"), "data-i18n": "qaUi2_61",
        onclick: function () { refs.vsearch.value = ""; renderPreview(); }, // app.js:839-842
      }),
    ]);
    renderEmpty(st);
    setSelCount(effectiveCount);
    return;
  }
  clearList();
  for(const group of currentDedupView.groups)appendDedupGroup(currentDedupView,group);
  setSelCount(effectiveCount);
}

// ============================================================
// 勾选（app.js:827-838 行内更新 / 843-850 selectAll）
// ============================================================
function repaintSelection(view,group,key) {
  if (searchJob?.streaming || dedupRenderScheduled || !view.plan.ok) return false;
  const next=selectionForProjection(view.projection,selected);
  if (!next.plan.ok) return false;
  const before=view.statuses.get(group.id).chosenKey;
  const after=next.statuses.get(group.id).chosenKey;
  const open=dedupState.open.has(group.id);
  if (!open && group.memberIndices.length>1) {
    const row=groupDisplayRow(previewData.items,{...view,...next},group);
    if (previewIdentity(row)!==key) return false;
  }
  const changes=[];
  for (const id of new Set([key,before,after])) {
    if (!id) continue;
    const row=rowByKey.get(id);
    const box=row?.querySelector(".nw-cbox");
    if (!box || !refs.list.contains(row)) return false;
    changes.push({row,box,checked:id===after});
  }
  Object.assign(view,next);
  for (const {row,box,checked} of changes) {
    row.classList.toggle("is-sel",checked);
    row.setAttribute("aria-checked",String(checked));
    updateText(box,checked?"✓":"");
  }
  refreshDedupCount(view);
  setSelCount(next.plan.chosenKeys.length);
  rowByKey.get(key).focus({preventScroll:true});
  return true;
}

function toggleVideo(k) {
  if(startBusy)return;
  const view=currentDedupView;
  const group=view?.groupByKey.get(k);
  if(!group)return; // ambiguous or invalid IDs do not create a selection
  const state=view.statuses.get(group.id);
  if(group.memberIndices.length>1&&dedupState.open.has(group.id)){
    selected=chooseGroupSource(selected,group,k,state.chosenKey);
  }else selected=selectGroupForDisplay(selected,group,k,!state.checked);
  if (!repaintSelection(view,group,k)) rerenderDedup(k);
}

function selectAll(v) {
  if(startBusy)return;
  // Preserve RC's full FILTERED loaded-result replacement/clear semantics,
  // not merely the viewport, and don't select a hidden alternative.
  const view=currentDedupView||effectiveDedupView();
  selected=v?selectVisibleGroups(previewData.items,view,it=>
    !submittedForCurrent(previewIdentity(it))&&!(scanFlow&&it.in_task),submittedForCurrent):new Set();
  rerenderDedup();
}

// 2.3：命名一键全选/取消全选（可见集语义；取消=使用并展示原文件名）
// T64b：档位关闭（默认不改名）时按钮禁用，此函数同时兜底早退。
function renameAll(v) {
  if (!isRenameOn(nameMode)) return;
  const rows = filterRows(previewData.items, refs.vsearch.value.trim().toLowerCase());
  for (let i = 0; i < rows.length; i++) {
    const k = previewIdentity(rows[i]);
    if(!k)continue;
    if (v) renameOff.delete(k); else renameOff.add(k);
  }
  renderPreview();
}

// T64b：命名区提示——档位与本次搜索档位不同（且已有结果）时提示需重新搜索
function refreshNamingNote() {
  if (!namingBar) return;
  namingBar.setMode(nameMode);
  const stale = previewData.items.length > 0 && tierChanged(nameMode, scannedMode);
  namingBar.setNote(t(stale ? "namingStale" : "namingNote"));
}

// ============================================================
// 流式：search_items / job_update（app.js:933-1052）
// ============================================================
function onSearchItems(detail) {
  if (!refs) return;
  if (!detail || typeof detail.job_id !== "string") return;
  if (!searchJob || detail.job_id !== searchJob.job_id) return; // 非当前作业忽略 app.js:940
  if (searchJob.final) return;
  const data = (detail && detail.data) || {};
  if (data.final === true) { finalizeSearch(data); return; }    // app.js:943
  const m = mergeItems(
    { items: previewData.items, arrivedKeys: Array.from(arrivedKeys) },
    data.items);
  previewData.items = m.state.items;
  arrivedKeys = new Set(m.state.arrivedKeys);
  if (m.fresh.length && searchJob.streaming) {
    scheduleDedupRender(); // coalesce current loaded grouping per frame
  }
}

function finalizeSearch(data) {
  searchJob.final = true;
  const rec = reconcileFinal(data);
  previewData.items = rec.items;           // 权威收敛：顺序/集合重建 app.js:960-961
  arrivedKeys = new Set(rec.arrivedKeys);
  previewData.meta = rec.meta;
  if (rec.title) previewData.title = rec.title;
  searchJob.streaming = false;
  finishSearchProgress(rec.meta);
  const draft = searchJob.savedChoices;
  delete searchJob.savedChoices;
  if (draft && applyChoices(draft.choices)) {
    keptDraft = {job:previewData.job_id, revision:draft.revision};
    refs.startStatus.textContent = tr("已恢复未变更的条目，请核对后开始下载。",
      "Unchanged choices restored. Review them before starting.",
      "変更のない項目を復元しました。ダウンロード前に確認してください。");
  } else renderPreview();
}

function scanSkipText(skipped) {
  if (Number(skipped) === 1 && activeLanguage() === "en") return "Skipped 1 item already in the task";
  return t("scanAlreadySkipped").replace("{0}", skipped);
}

function resetSearchProgress() {           // app.js:877-889
  renameEdits = {};                        // 2.3：新一轮搜索清空行内拟命名编辑
  renameOff = new Set();
  expandedKeys = new Set();
  refs.progWrap.hidden = false;
  refs.progWrap.dataset.state = "running";
  refs.prog.setDeterminate(false);
  refs.phaseBox.textContent = t("qaUi2_62");
  refs.countsBox.textContent = t("qaUi2_63");
  const initialSkipped = countInTask(previewData.items, previewData.meta);
  if (initialSkipped) refs.countsBox.textContent +=
    " · " + scanSkipText(initialSkipped);
  refs.pnoteBox.textContent = "";
  refs.pnoteBox.classList.remove("warn", "error");
  refs.cancelBtn.disabled = false;
  refs.cancelBtn.hidden = false;
}

function hideSearchCancelBtn() {           // app.js:891-895
  refs.cancelBtn.disabled = true;
  refs.cancelBtn.hidden = true;
}

// 2.3 FIX5K P3：场景化提示判据（文案分流由调用侧参数计算，内核 meta
// 键集合冻结不变）：use_server 口径 = terms 非空且 mode 属服务端可搜
// （与内核同式）；deepScan 口径同内核布尔解析词表
function searchFlags() {
  const p = previewData.params || {};
  const hasTerms = String(p.query || "").split(",")
    .some(function (w) { const s = w.trim(); return s && !s.startsWith("-"); });
  return {
    useServer: hasTerms && ["phrase", "all", "any"].includes(String(p.mode || "all")),
    deepScan: ["1", "true", "yes", "y", "on"].includes(
      String(p.deep_scan || "").trim().toLowerCase()),
  };
}

function finishSearchProgress(meta) {      // app.js:971-995
  refs.prog.setDeterminate(true);
  refs.prog.set(100);
  refs.progWrap.dataset.state = "done";
  const bits = [];
  if (meta.n_small) bits.push(meta.n_small + tr(" 个小于下限", " below minimum size", " 件が最小サイズ未満"));
  if (meta.n_large) bits.push(meta.n_large + tr(" 个大于上限", " above maximum size", " 件が最大サイズ超過"));
  if (meta.ref_matched) bits.push(tr("外部文本命中 ", "External text matches: ", "外部テキストに一致：") + meta.ref_matched + tr(" 条", " results", " 件"));
  if (meta.capped) bits.push(tr("消息过多，仅扫描了最近 ", "Channel is large; recent messages scanned: ", "メッセージが多いため直近のスキャン件数：") + meta.scan_cap + tr(" 条", " results", " 件"));
  refs.phaseBox.textContent = tr("搜索完成 · 共 ", "Search complete · Results: ", "検索完了・結果：") + previewData.items.length + tr(" 条", " results", " 件");
  refs.countsBox.textContent = bits.join(tr("，", ", ", "、"));
  const skipped = countInTask(previewData.items, meta);
  if (skipped) refs.countsBox.textContent +=
    (refs.countsBox.textContent ? tr("，", ", ", "、") : "") + scanSkipText(skipped);
  refs.pnoteBox.classList.remove("error");
  // truncated/capped 黄行（文案同 TUI 口径，按 use_server/命中类型分流）
  if (meta.truncated) {
    refs.pnoteBox.textContent = tr("外部文本补抓已达批次预算上限，更早消息的引用/相册文本可能未覆盖：可填起始日期缩小扫描窗口后重试", "The reference lookup limit was reached. Replies or albums in older messages may be missing. Set a start date to narrow the scan and try again.", "参照の取得上限に達しました。古い投稿の返信やアルバムが含まれない場合があります。開始日を指定して再検索してください。");
    refs.pnoteBox.classList.add("warn");
  } else if (meta.capped) {
    const flags = searchFlags();
    const head = flags.deepScan
      ? tr("深度扫描已触 ", "Deep scan reached its safety limit of ", "詳細スキャンの上限（") + meta.scan_cap + tr(" 条安全上限，更早的结果未覆盖：", " messages; older results are not included: ", " 件）に達しました。古い結果は含まれません：")
      : tr("本地扫描已达上限，更早的结果未覆盖：", "The local scan limit was reached. Older results are not included: ", "ローカルスキャンの上限に達しました。古い結果は含まれません：");
    if (flags.useServer) {
      refs.pnoteBox.textContent = head + tr("已走服务端搜索，加词已不能扩大覆盖：可填起始日期扩大扫描范围", "Server search already ran. Adding terms will not extend coverage; set a start date to scan further back.", "サーバー検索は実行済みです。語を追加しても範囲は広がりません。開始日を指定して古い投稿を検索できます。");
    } else if (meta.ref_matched && meta.ref_matched >= previewData.items.length
      && previewData.items.length > 0) {
      // 纯外部文本命中：关键词在引用/相册/转发原文里，服务端搜索只索引
      // 消息自身文本，加词走服务端对这类命中无效
      refs.pnoteBox.textContent = head + tr("命中均为外部文本（引用/相册/转发），加词走服务端搜索对这类命中无效：可填起始日期扩大扫描范围", "Matches came from replies, albums, or forwards. Adding terms to server search will not extend coverage; set a start date to scan further back.", "一致したのは返信・アルバム・転送のテキストです。検索語を追加する代わりに、開始日を指定してスキャン範囲を広げてください。");
    } else {
      refs.pnoteBox.textContent = head + tr("加关键词可走服务端搜索", "Add keywords to enable server search", "キーワードを追加するとサーバー検索を利用できます");
    }
    refs.pnoteBox.classList.add("warn");
  } else {
    refs.pnoteBox.textContent = "";
    refs.pnoteBox.classList.remove("warn");
  }
  hideSearchCancelBtn();
}

function onSearchJobUpdate(job) {
  if (!refs) return;
  if (!job || typeof job.job_id !== "string" || closedScanJobs.has(job.job_id)) return;
  // 断线重连恢复（app.js:1004-1014）：无当前作业且收到 running/queued
  // 的 search 作业 → 重建流式态（终帧 items 兜底收敛已到内容）
  if (!searchJob && job.kind === "search" &&
      (job.state === "running" || job.state === "queued")) {
    resetDedupSession();
    previewData = { items: [], channel: "", title: "", meta: {}, job_id: job.job_id };
    selected = new Set();
    arrivedKeys = new Set();
    searchJob = { job_id: job.job_id, streaming: true };
    refs.vsearch.value = "";
    resetSearchProgress();
    gotoStep(2);
    renderPreview();
  }
  const cls = classifySearchJob(job, searchJob ? searchJob.job_id : null);
  if (cls.kind === "ignore") return;
  if (cls.kind === "running") {
    if (!searchJob.streaming) return;      // app.js:1018 终态后到达的 running 帧
    refs.progWrap.hidden = false;
    refs.phaseBox.textContent = cls.text;
    refs.prog.setDeterminate(false);
    refs.progWrap.dataset.state = "running";
    return;
  }
  if (cls.kind === "cancelled") {
    searchJob.streaming = false;
    refs.prog.setDeterminate(true);
    refs.prog.set(100);
    refs.progWrap.dataset.state = "cancelled";
    refs.phaseBox.textContent = t("qaUi2_66");
    refs.countsBox.textContent = t("qaUi2_67") + previewData.items.length + t("qaUi2_68");
    const skipped = countInTask(previewData.items, previewData.meta || {});
    if (skipped) refs.countsBox.textContent += " · " + scanSkipText(skipped);
    refs.pnoteBox.textContent = "";
    refs.pnoteBox.classList.remove("warn", "error");
    hideSearchCancelBtn();
    renderPreview();
    return;
  }
  if (cls.kind === "error") {
    searchJob.streaming = false;
    refs.prog.setDeterminate(true);
    refs.prog.set(100);
    refs.progWrap.dataset.state = "error";
    refs.phaseBox.textContent = t("qaUi2_69");
    refs.countsBox.textContent = "";
    refs.pnoteBox.classList.remove("warn");
    refs.pnoteBox.classList.add("error");
    refs.pnoteBox.textContent = cls.error;
    hideSearchCancelBtn();
    renderPreview();
    return;
  }
  if (cls.kind === "done" && searchJob.streaming) {
    // 终帧丢失的兜底（WS 抖动，app.js:1047-1051）
    searchJob.streaming = false;
    finishSearchProgress(previewData.meta || {});
    renderPreview();
  }
}

// ============================================================
// 取消（app.js:1054-1082）
// ============================================================
async function cancelSearch() {
  if (!refs || !searchJob || !searchJob.job_id || !searchJob.streaming) return;
  if (cancelBusy) return;                  // 在途防重复点 app.js:1056
  cancelBusy = true;
  refs.cancelBtn.disabled = true;
  try {
    const ready = await ensureApi();            // 布尔就绪，非桥对象（见 ensureApi 不变量）
    if (!ready) throw new Error("bridge not ready");
    await window.pywebview.api.preview_cancel(searchJob.job_id); // 同步直调（旧壳 app.js:5）
    // 终态由 cancelled job_update 渲染（app.js:1062）
  } catch (e) {
    console.debug("[T12] preview_cancel 调用失败：", e); // app.js:1064 同义
    refs.cancelBtn.disabled = false;
  } finally {
    cancelBusy = false;
  }
}

async function cancelSearchJobQuietly() {  // app.js:1071-1076
  const leaving = searchJob;
  if (leaving && leaving.job_id && leaving.streaming) {
    try {
      const ready = await ensureApi();
      if (ready) await window.pywebview.api.preview_cancel(leaving.job_id);
    } catch (e) { /* 静默尽力 */ }
    leaving.streaming = false;
  }
}

async function backToStep1() {             // app.js:1078-1082
  await cancelSearchJobQuietly();
  gotoStep(1);
  if (!scanFlow) checkSavedChoices();
}

// ============================================================
// T52 任务选号（app.js:3574-3631 轻承接；行样式 style.css:1397-1405）
// ============================================================
function renderAcctSeg() {
  if (!refs || !refs.acctSegHost) return;
  const items = [{ value: "main", label: t("skydiveUi73"), labelKey: "skydiveUi73" }];           // app.js:3579
  if (acctAlts.length) items.push({ value: acctAlts[0].id, label: t("skydiveUi74"), labelKey: "skydiveUi74" }); // app.js:3580
  items.push({ value: "auto", label: t("qaUi2_31"), labelKey: "qaUi2_31" });               // app.js:3581
  if (acctSeg) acctSeg.destroy();
  acctSeg = createSegmented(items, {
    value: newTaskAcct,
    ariaLabel: t("skydiveUi10"), ariaKey: "skydiveUi10",
    // 仅记录选择，创建任务时统一下发。
    onChange: function (v) { newTaskAcct = v; },
  });
  refs.acctSegHost.textContent = "";
  refs.acctSegHost.append(acctSeg.el);
}

// 小号清单异步补拉（2.1 renderSegs 于账号刷新后重建同义）；
// 失败静默降级=只显 主号|自动（app.js:3170-3174 同款）
async function loadAcctAlts() {
  try {
    const ready = await ensureApi();          // 布尔就绪，非桥对象（见 ensureApi 不变量）
    if (!ready) return;
    const r = await window.pywebview.api.account_list();   // 同步直调（app.js:3162）
    const list = (r && r.ok && Array.isArray(r.accounts)) ? r.accounts : [];
    const alts = list.filter(function (a) {
      return a && a.id && a.id !== "main" && a.state !== "absent";  // active.js:1535 同款
    });
    const changed = alts.length !== acctAlts.length ||
      (alts.length > 0 && acctAlts.length > 0 && alts[0].id !== acctAlts[0].id);
    if (changed) {
      acctAlts = alts;
      renderAcctSeg();
    }
  } catch (e) {
    /* 静默降级：账号清单不可得时不阻断新建流程 */
  }
}

// ============================================================
// 开始下载（app.js:852-872；两处 alert → toast，T10 契约 §4 承接）
// ============================================================
async function doStart(saveFolder = "", destination = null, folderName = null) {
  if (!refs || startBusy) return;
  startBusy = true;
  const usingCustom = !refs.customPanel.hidden;
  const feedback = usingCustom ? refs.saveNote : refs.startStatus;
  const feedbackButton = usingCustom ? (destination ? refs.smbSaveConfirm : refs.localSaveConfirm) : refs.startBtn;
  function rejectStart(message) {
    startBusy = false;
    feedback.textContent = message;
    toast("warn", message);
  }
  if (scanFlow && (saveFolder || destination || folderName !== null)) {
    rejectStart(t("newSaveScanUnavailable", activeLanguage()));
    return;
  }
  if (folderName !== null && (typeof folderName !== "string" || folderName.length > 80 ||
      (folderName && (folderName.includes("/") || folderName.includes(String.fromCharCode(92)) ||
      normalizeSmbSubdir(folderName) !== folderName || /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i.test(folderName))))) {
    rejectStart(t("newCustomFolderInvalid", activeLanguage()));
    return;
  }
  if (saveFolder && customLocalSavePath(saveFolder, !!scanFlow) === null) {
    rejectStart(t("newSaveInvalidLocal", activeLanguage()));
    return;
  }
  if (destination) {
    const normalized = smbDestinationFrom(destination.id, destination.subdir);
    if (!normalized || destination.kind !== "smb") {
      rejectStart(t("newSaveInvalidDestination", activeLanguage()));
      return;
    }
    destination = normalized;
    saveFolder = "";
  }
  const selectedView=effectiveDedupView();
  const dedupPlan=submissionDedupPlan(selectedView);
  if(!dedupPlan.ok){rejectStart(dedupText("部分选择已失效，请重新选择","Some selections are no longer valid; select again","無効な選択があります。選び直してください"));return;}
  if (!dedupPlan.chosenKeys.length) {
    rejectStart(dedupText("请选择至少一个视频","Select at least one video","動画を1件以上選択してください"));
    return;
  }
  const dedupContract=buildDedupContract(previewData.items,dedupState,selectedView,String(previewData.job_id||""));
  if(!dedupContract){
    rejectStart(dedupText("当前来源信息不完整，请重新搜索","Preview identities are incomplete. Search again","ソース情報が不完全です。再検索してください"));
    return;
  }
  const batch = {
    preview: previewData,
    jobId: String(previewData.job_id || ""),
    scan: scanFlow,
    scanToken: String(scanFlow?.token || ""),
  };
  const lockedScan = scanFlow ? {
    token: scanFlow.token,
    task_id: scanFlow.taskId,
    base_title: scanFlow.baseTitle,
    scan_date: scanFlow.scanDate,
    folder: scanFlow.folder,
    params: Object.assign({}, previewData.params || {}),
  } : null;
  const lockedChannel = String(previewData.channel || "");
  const lockedTitle = String(previewData.title || "");
  const lockedQuery = String((previewData.params && previewData.params.query) || "");
  const lockedNameWide = String(
    (previewData.params && previewData.params.name_wide) || "");
  // 只提交"已到达且勾选"的条目（selected 只能从已到达行产生）
  const keys = dedupPlan.chosenKeys.map(function (k) {
    const i = k.indexOf("|");
    return { src: k.slice(0, i), mid: k.slice(i + 1) };
  });
  const parallel = refs.parallel.value || 2; // app.js:860
  const lockedAcct = newTaskAcct;
  // 2.3 智能重命名：拟用新名（行内编辑优先，默认 it.rename 算句结果；
  // 显式取消勾选的行不下发=保持原名；空/与原名相同不下发）
  const renames = [];
  if (isRenameOn(nameMode)) dedupPlan.chosenKeys.forEach(function (k) {
    if (renameOff.has(k)) return;
    const i = k.indexOf("|");
    const it = previewData.items[selectedView.indexByKey.get(k)];
    const name = ((k in renameEdits) ? renameEdits[k] : (it && it.rename) || "").trim();
    if (it && name && name !== it.name) {
      renames.push({ src: k.slice(0, i), mid: Number(k.slice(i + 1)), name: name });
    }
  });
  const btn = refs.startBtn;
  btn.disabled = true;
  refs.customSave.disabled = true;
  refs.customLocalMode.disabled = true;
  refs.customSmbMode.disabled = true;
  refs.customSaveSeg.el.inert = true;
  refs.browseSave.disabled = true;
  refs.localSaveConfirm.disabled = true;
  refs.smbSaveConfirm.disabled = true;
  refs.customSaveName.disabled = true;
  refs.customSaveCreate.disabled = true;
  refs.customBack.disabled = true;
  const creating = t(destination ? "newStartValidating" : "newStartCreating", activeLanguage());
  feedback.textContent = creating;
  feedbackButton.textContent = creating;
  feedbackButton.setAttribute("aria-busy", "true");
  function restoreBtn() {
    startBusy = false;
    btn.disabled = false;
    refs.customSave.disabled = false;
    refs.customLocalMode.disabled = false;
    refs.customSmbMode.disabled = false;
    refs.customSaveSeg.el.inert = false;
    refs.browseSave.disabled = false;
    refs.localSaveConfirm.disabled = false;
    refs.smbSaveConfirm.disabled = !customProfiles.length;
    refs.customSaveCreate.disabled = false;
    refs.customSaveName.disabled = !refs.customSaveCreate.checked;
    refs.customBack.disabled = false;
    feedbackButton.removeAttribute("aria-busy");
    refs.localSaveConfirm.textContent = t("newSaveStartAction", activeLanguage());
    refs.smbSaveConfirm.textContent = t("newSaveStartAction", activeLanguage());
    btn.textContent = "";
    btn.append(dedupText("开始下载 (","Start download (","ダウンロード開始 ("), refs.selCount, ")");
  }
  const isSmbDestination = !!destination && destination.kind === "smb";
  let r = null;
  try {
    const ready = await ensureApi();            // 布尔就绪，非桥对象（见 ensureApi 不变量）
    if (!ready) throw new Error("bridge not ready");
    // If Save was clicked first, wait for its revision before binding Start.
    // A later save in another window must survive this batch's completion.
    if (pendingDraftSave) await pendingDraftSave;
    const nextPlan=submissionDedupPlan(effectiveDedupView());
    if (!startBatchIsCurrent(batch, previewData, scanFlow) || !nextPlan.ok || dedupPlan.signature!==nextPlan.signature) {
      restoreBtn();
      feedback.textContent = t("newSaveBatchChanged", activeLanguage());
      toast("warn", feedback.textContent);
      return;
    }
    let startKeys = attachSmbRenamesToKeys(
      keys, renames, isSmbDestination ? destination : null);
    if (!isSmbDestination && renames.length) {
      // Scan destinations are resolved on the server, including inherited SMB.
      startKeys = attachRenamesToKeys(keys, renames);
    }
    const args = buildStartDownloadArguments({
      channel: lockedChannel,
      title: lockedTitle,
      keys: startKeys,
      parallel: parallel,
      folder: saveFolder,
      jobId: batch.jobId,
      // 2.3：搜索关键词/命名上下文档位随任务落盘
      query: lockedQuery,
      nameWide: lockedNameWide,
      scan: lockedScan,
      destination: lockedScan ? null : destination,
      folderName: lockedScan ? null : folderName,
      dedup: dedupContract,
      acctPref: lockedAcct,
    });
    // Existing server RPC size ceiling is 1 MiB. Don't silently trim loaded
    // identity proof or raw selection on huge deep scans.
    if(new TextEncoder().encode(JSON.stringify({method:"start_download",params:args})).length>1024*1024){
      restoreBtn();
      feedback.textContent=dedupText("本次结果过多，缩小搜索范围后再创建任务","Too many results for one task request. Narrow the search and try again.","結果が多すぎます。検索範囲を絞ってから再試行してください。");
      toast("warn",feedback.textContent);return;
    }
    r = await window.pywebview.api.start_download(...args);
  } catch (e) {
    restoreBtn();
    releaseLockedScan(batch);
    feedback.textContent = t("newStartUnconfirmed", activeLanguage());
    toast("error", feedback.textContent);
    return;
  }
  if (!r || !r.ok) {
    restoreBtn();
    feedback.textContent = actionToastText((r && r.error) || t("newSaveStartFailed", activeLanguage()));
    if(r?.code==="preview_dedup_changed")
      feedback.textContent=dedupText("搜索结果或分组已变化，请重新搜索或核对选择","Preview or grouping changed. Search again or review the selection.","検索結果またはグループが変更されました。再検索するか選択を確認してください。");
    toast("error", feedback.textContent);
    releaseLockedScan(batch);
    return;
  }
  restoreBtn(); // 成功路径同样恢复（TR12-1 G4 揪出：keep-alive 返回视图后按钮需可再点）
  if (!lockedScan && startBatchIsCurrent(batch, previewData, scanFlow)) {
    const saved = customReturnScroll || {page:document.scrollingElement?.scrollTop || 0,list:refs.list.scrollTop,ancestors:saveScrollAncestors(refs.wiz2)};
    returnAfterStartScroll = {...saved, jobId: String(previewData.job_id || "")};
    const applied = settledStartSelection(selected, keys, r);
    if (submittedJob !== returnAfterStartScroll.jobId) {
      submittedJob = returnAfterStartScroll.jobId;
      submittedKeys = new Set();
    }
    for (const key of applied.acknowledged) {
      submittedKeys.delete(key);
      submittedKeys.add(key);
    }
    selected = applied.remaining;
    // Successful group submission clears its raw alternatives without marking
    // them downloaded or in_task. A later explicit split may select them.
    for(const chosen of applied.acknowledged)
      for(const alternative of dedupPlan.acknowledgedCandidates.get(chosen)||[])selected.delete(alternative);
    closeCustomSaveStep(true);
    renderPreview();
    if (keptDraft?.job === previewData.job_id && keptDraft.revision && window.pywebview?.previewChoices) {
      const {revision} = keptDraft;
      keptDraft = null;
      saveTabChoices();
      window.pywebview.previewChoices({action:"forget",revision}).catch(() => {});
    }
    refs.startStatus.textContent = t("newStartCreated", activeLanguage());
    toast("success", refs.startStatus.textContent);
  } else closeCustomSaveStep(false);
  if (lockedScan) {
    const skipped = Number((r && r.skipped_in_task) || 0);
    toast("success", t("scanNewTaskCreated") + (skipped
      ? " · " + scanSkipText(skipped) : ""));
    releaseLockedScan(batch, false);
  }
  navigate("/active");                      // app.js:871 switchView("active")
}
