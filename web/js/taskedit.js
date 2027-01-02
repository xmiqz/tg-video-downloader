/* ============================================================
   独立任务编辑窗口：任务设置 + 全条目专业表格管理
   文件名 / TG 消息原文 / 时长 / 日期 / 大小 / 状态
   ============================================================ */
const edTr = (...args) => typeof window.edTr === "function" ? window.edTr(...args) : args[0].replace(/\{(\d+)\}/g,(m,i)=>String(args[Number(i)+1] ?? m));
const api = () => window.pywebview.api;

// All editor confirmations and notices use the same overlay lifecycle as the
// directory picker. Serialize them so focus and backdrop never fight each other.
let edDialogTail=Promise.resolve();
let edConfirmActive=false;
function edQueueDialog(message, {confirm=false,danger=false}={}) {
  const show=async()=>{
    try {
      const {createOverlay}=await import("./ui/overlay.js");
      return await new Promise(resolve=>{
        let accepted=false;
        const title=edTr(confirm?"确认操作":"提示");
        const ov=createOverlay({
          title, ariaLabel:title, content:String(message),
          actions:confirm?[
            {key:"cancel",label:edTr("取消")},
            {key:"ok",label:edTr("确定"),primary:!danger,danger:!!danger}
          ]:[{key:"ok",label:edTr("确定"),primary:true}],
          onAction(key){accepted=key==="ok";},
          onClose(reason){
            const result=reason==="action" && accepted;
            const delay=window.matchMedia?.("(prefers-reduced-motion: reduce)").matches?0:440;
            setTimeout(()=>{ov.destroy(); resolve(result);},delay);
          }
        });
        ov.el.classList.add("ed-shared-confirm");
        document.body.append(ov.el);
        ov.open();
      });
    } catch (e) {
      // Never authorize a destructive action if the trusted confirmation fails.
      if (!confirm) {
        const note=document.createElement("p");
        note.setAttribute("role","alert");
        note.textContent=String(message);
        document.body.prepend(note);
      }
      return false;
    }
  };
  const task=edDialogTail.then(show);
  edDialogTail=task.catch(()=>false);
  return task;
}
async function edConfirmAction(message,danger=false) {
  if(edConfirmActive)return false;
  edConfirmActive=true;
  try{return await edQueueDialog(message,{confirm:true,danger});}
  finally{edConfirmActive=false;}
}
function edNotice(message){return edQueueDialog(message);}

const serviceRoot = globalThis.location?.pathname?.startsWith("/app/TVD/") ? "/app/TVD" : "";
const TASK_ID = new URLSearchParams(location.search).get("id");

const state = {
  task: null,
  items: [],
  selected: new Set(),   // "src:mid"
  expanded: new Set(),
  tools: new Set(),
  filter: "all",
  q: "",
};

// ---------- 工具 ----------
function keyOf(ti) {
  return (ti.src || "channel") + ":" + ti.msg;
}

function keyObj(k) {
  const i = k.indexOf(":");
  return { src: k.slice(0, i), mid: Number(k.slice(i + 1)) };
}

function humanSize(n) {
  n = Number(n) || 0;
  if (n >= 1073741824) return (n / 1073741824).toFixed(2) + " GB";
  if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
  if (n >= 1024) return (n / 1024).toFixed(0) + " KB";
  return n + " B";
}

function fmtDur(s) {
  s = Number(s) || 0;
  if (!s) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  const pad = (x) => String(x).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(ss)}` : `${m}:${pad(ss)}`;
}

function esc(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function edFolderInput() {
  return document.getElementById("ed2-folder");
}

function edSetFolderPath(path) {
  const input = edFolderInput();
  if (!input) return;
  if (window.TVGPath) window.TVGPath.setPath(input, path);
  else input.value = String(path == null ? "" : path);
  edSyncFolderSummary();
}

function edSyncFolderSummary() {
  const summary = document.getElementById("ed2-folder-summary");
  const toggle = document.getElementById("ed2-settings-toggle");
  if (!summary || !toggle) return;
  const path = edFolderValue();
  summary.textContent = path || "—";
  summary.title = path;
  if (!path) toggle.setAttribute("aria-expanded", "true");
}

function edFolderValue() {
  const input = edFolderInput();
  if (!input) return "";
  return window.TVGPath ? window.TVGPath.fullPath(input) : input.value;
}

async function edCopyFolder() {
  const text = edFolderValue();
  if (!text) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    edNotice(edTr("路径已复制"));
  } catch (e) {
    edNotice(edTr("复制路径失败：") + (e && e.message || e));
  }
}

function edOpenFolder() {
  const path = edFolderValue();
  if (!path) return;
  api().open_folder(path).then((r) => {
    if (!r || !r.ok) edNotice(edTr("打开目录失败：") + ((r && r.error) || edTr("目录不存在或无法打开")));
  }).catch((e) => {
    edNotice(edTr("打开目录失败：") + (e && e.message || e));
  });
}

const STATUS_LABEL = {
  done: [edTr("已完成"), "st-done"],
  pending: [edTr("未下载"), "st-pending"],
  failed: [edTr("失败"), "st-failed"],
  skipped: [edTr("跳过"), "st-skipped"],
  exists: [edTr("已存在"), "st-done"],
};

// ---------- 数据加载 ----------
async function edLoad() {
  let r;
  try {
    r = await api().editor_data(TASK_ID);
  } catch (e) {
    // P1-2：首拉被 reject（桥接断链/服务端异常）与 r.ok=false 同形的
    // 内联可见反馈，不产生 unhandled rejection。
    document.body.innerHTML =
      `<div style="padding:40px">${esc(edTr("加载失败："))}${esc(e && e.message || e)}</div>`;
    return;
  }
  if (!r || !r.ok) {
    document.body.innerHTML =
      `<div style="padding:40px">${esc(edTr("加载失败："))}${esc(r && r.error)}</div>`;
    return;
  }
  state.task = r.task;
  state.items = r.items || [];
  await edApplyHostMode();

  document.getElementById("ed2-title").value = r.task.channel_title || "";
  document.getElementById("ed2-channel").textContent =
    edTr("频道：") + (r.task.channel || "");
  document.getElementById("ed2-created").textContent =
    edTr("创建：") + (r.task.created || "");
  const folderInput = edFolderInput();
  if (folderInput && window.TVGPath) window.TVGPath.bind(folderInput);
  const copy = document.getElementById("ed2-interpolate");
  copy.checked = copy.defaultChecked = r.task.interpolate_downloads === true;
  copy.disabled = r.task.interpolation_local !== true;
  const count = document.getElementById("ed2-copy-count");
  const retryCopy = document.getElementById("ed2-retry-copy");
  import("./copy-retry.js").then(({renderCopies, retryCopies}) => {
    renderCopies(retryCopy, count, r.task, edTr);
    const notify = (_kind, message) => edNotice(message);
    retryCopy.onclick = () => retryCopies(retryCopy, count, TASK_ID, api(), edTr, notify);
    if (r.task.interpolation_job) retryCopies(retryCopy, count, TASK_ID, api(),
      edTr, notify, r.task.interpolation_job);
  }).catch(() => { count.textContent = edTr("无法读取补帧状态"); });
  edSetFolderPath(r.task.folder || "");
  const settingsToggle = document.getElementById("ed2-settings-toggle");
  settingsToggle.setAttribute("aria-expanded", String(!edFolderValue() || document.getElementById("ed2-move").checked));
  settingsToggle.onclick = () => {
    settingsToggle.setAttribute("aria-expanded", String(settingsToggle.getAttribute("aria-expanded") !== "true"));
    edSyncFolderSummary();
  };
  folderInput.oninput = edSyncFolderSummary;
  document.getElementById("ed2-parallel").value = r.task.parallel || 1;
  document.getElementById("ed2-retries").value =
    (r.task && r.task.retries !== undefined && r.task.retries !== null
      && r.task.retries !== "") ? r.task.retries : "";   // 空=默认

  edRender();
  edRenameSync();
  // 2.3：命名上下文档位默认跟随任务建档档位（T64b 改为互斥两档单选）
  edRenameTierSync(String((r.task && r.task.name_wide) || "") === "1" ? "wide" : "rename");

  if (_edNeedEnrich()) _edRefetchStart();
}

// A standalone WebView2 editor shares the in-app picker with browsers.
// Its token alone cannot distinguish a desktop from a remote server.
function edUsesFolderPicker() {
  return !!window.chrome?.webview || edFolderIsHeadless();
}

function edFolderIsHeadless() {
  return String(window.__TVG_HOST_MODE || "") === "headless";
}

async function edApplyHostMode() {
  let mode = window.__TVG_HOST_MODE;
  if (window.chrome?.webview || (mode !== "headless" && mode !== "desktop")) {
    try {
      const st = await api().get_settings();
      mode = st && st.mode;
      if (mode) window.__TVG_HOST_MODE = mode;
    } catch (e) { /* keep the synchronous bridge hint */ }
  }
  const input = edFolderInput();
  const browse = document.getElementById("ed2-folder-browse");
  if (!input) return;
  const headless = mode === "headless";
  input.readOnly = !edUsesFolderPicker();
  if (browse) browse.hidden = false;
  input.title = headless ? edTr("可输入服务器路径，或使用浏览按钮选择目录") : "";
  if (headless) input.placeholder = edTr("输入或浏览服务器目录");
  else if (edUsesFolderPicker()) {
    input.title = input.placeholder = edTr("输入或浏览本机目录");
    const hint = document.querySelector("#ed2-folder-modal .modal-sub");
    if (hint) hint.textContent = edTr("请选择可写的本机目录。");
  } else input.removeAttribute("placeholder");
}

// ---------- 补全回捞（P1-7：单飞收敛式轮询）----------
// 仅当条目确有缺失 text/duration 时启动一条轮询链：间隔递增
// （1.5s→3s→4.5s），editor_data 第二参数传 false 仅取本地、不触发新的
// 网络补全；条目补齐即停，至多 3 拍兜底即停；用户正在搜索框输入的拍
// 跳过（保留旧语义，不打断输入）；新链启动时代际号 +1 使旧链作废，
// 任何时刻至多一条链在飞。替代旧的固定 setTimeout(…, 3500) 一次性回捞。
let _edRefetchGen = 0;
let edWide = false;

function _edNeedEnrich() {
  return (state.items || []).some((it) => !it.text || !it.duration);
}

let edMutation = 0;
function edInvalidateReads() {
  // Discard stale responses, but keep the remaining bounded enrichment ticks.
  ++edMutation;
  // A committed change invalidates a pending tier request too.
  if (typeof document.querySelectorAll === "function") edRenameTierSync(edWide ? "wide" : "rename");
}

function edSameItems(before, after) {
  return before.length === after.length && before.every((item, i) => {
    const next = after[i];
    if (!item || !next) return item === next;
    const fields = Object.keys(item);
    return fields.length === Object.keys(next).length &&
      fields.every(field => Object.prototype.hasOwnProperty.call(next, field) && item[field] === next[field]);
  });
}

function _edRefetchStart() {
  const gen = ++_edRefetchGen;
  const DELAYS = [1500, 3000, 4500];
  const tick = () => {
    if (gen !== _edRefetchGen) return;   // 已被新链作废
    if (!DELAYS.length) return;           // 至多 3 拍兜底即停
    const wait = DELAYS.shift();
    setTimeout(() => {
      if (gen !== _edRefetchGen) return;
      const q = document.getElementById("ed2-q");
      if (document.activeElement === q) { tick(); return; }  // 聚焦跳过本拍
      const revision = edMutation;
      api().editor_data(TASK_ID, false, edWide).then((r) => {
        if (gen !== _edRefetchGen) return;
        if (revision !== edMutation) { if (_edNeedEnrich()) tick(); return; }
        if (r && r.ok) {
          // An unchanged enrichment poll must not replace focused controls or reload thumbnails.
          if (Array.isArray(r.items) && !edSameItems(state.items, r.items)) {
            state.items = r.items;
            edRender();
            edRenameSync();
          }
          if (!_edNeedEnrich()) return;    // 条目补齐即停
        }
        tick();                            // 仍缺失：下一拍
      }).catch(() => {                     // 回捞失败非首屏主路径，静默续拍
        if (gen === _edRefetchGen) tick();
      });
    }, wait);
  };
  tick();
}

// ---------- 筛选 ----------
function filtered() {
  const q = state.q.trim().toLowerCase();
  return state.items.filter((ti) => {
    if (state.filter === "done" && ti.status !== "done" && ti.status !== "exists")
      return false;
    if (state.filter !== "all" && state.filter !== "done" &&
        ti.status !== state.filter)
      return false;
    if (q && !((ti.name || "").toLowerCase().includes(q) ||
               (ti.text || "").toLowerCase().includes(q)))
      return false;
    return true;
  });
}

// ---------- 渲染表格 ----------
let edOrderRows = (rows) => rows;
const ED_PAGE_SIZE = 80;
let edPage=0, edPageScope="", edPageLast=0;
function edMovePage(delta) {
  const next=Math.max(0,Math.min(edPageLast,edPage+delta));
  if(next===edPage)return;
  edPage=next;edRender();
}
function edPaging(total) {
  const box=document.getElementById("ed2-paging");
  if(!box)return;
  box.hidden=total<=ED_PAGE_SIZE;
  const lang=document.documentElement.lang;
  box.setAttribute("aria-label",lang==="ja"?"ページ":lang==="en"?"Pages":"分页");
  const labels=lang==="ja"?["前へ","次へ"]:lang==="en"?["Previous","Next"]:["上一页","下一页"];
  const prev=box.querySelector("[data-ed-page=prev]"),next=box.querySelector("[data-ed-page=next]");
  prev.textContent=labels[0];next.textContent=labels[1];prev.disabled=edPage===0;next.disabled=edPage===edPageLast;
  box.querySelector("[data-ed-page=count]").textContent=(total?edPage*ED_PAGE_SIZE+1:0)+"–"+Math.min(total,(edPage+1)*ED_PAGE_SIZE)+" / "+total;
}


function edRender() {
  state.q = document.getElementById("ed2-q").value;
  const allRows = edOrderRows(filtered());
  const scope=JSON.stringify([state.filter,state.q,document.getElementById("ed2-order")?.value||""]);
  if(scope!==edPageScope){edPageScope=scope;edPage=0;}
  edPageLast=Math.max(0,Math.ceil(allRows.length/ED_PAGE_SIZE)-1);
  edPage=Math.min(edPage,edPageLast);
  const rows=allRows.slice(edPage*ED_PAGE_SIZE,(edPage+1)*ED_PAGE_SIZE);
  edPaging(allRows.length);
  const tbody = document.getElementById("ed2-rows");
  const html = [];

  for (const ti of rows) {
    const k = keyOf(ti);
    const checked = state.selected.has(k);
    const isOpen = state.expanded.has(k);
    const showTools = state.tools.has(k);
    const [stText, stCls] = STATUS_LABEL[ti.status] || [ti.status, ""];
    const restoreSkipped = ti.status === "skipped";
    const text = ti.text || "";
    // T61c：reply/album/fwd 外部命中时正文为空，退用引用文本，避免空列
    const ref = String(ti.ref_text || "");
    const cellText = text || (ref ? edTr("引用：") + ref : "");
    const hasText = !!(text || ref);

    html.push(`
      <tr class="ed-row ${checked ? "checked" : ""}${showTools ? " show-actions" : ""}" data-k="${esc(k)}">
        <td class="c-check">
          <button type="button" class="mini-cbox ${checked ? "on" : ""}"
                  aria-label="${esc(ti.name || k)}" aria-pressed="${checked}">${checked ? "✓" : ""}</button>
        </td>
        <td class="c-name" title="${esc(ti.name)}">${esc(ti.name)}</td>
        <td class="c-msg ${hasText ? "" : "empty"}"
            onclick="edToggleExpand('${esc(k)}')">
          <span class="msg-line">${esc(cellText) || edTr("（无消息文本，点击仍可展开）")}</span>
        </td>
        <td class="c-dur" data-label="${esc(edTr("时长"))}">${fmtDur(ti.duration)}</td>
        <td class="c-date" data-label="${esc(edTr("日期"))}">${esc(ti.date || "—")}</td>
        <td class="c-size" data-label="${esc(edTr("大小"))}">${humanSize(ti.size)}</td>
        <td class="c-st"><span class="st-badge ${stCls}">${esc(ti.history_only === true && (ti.status === "done" || ti.status === "exists") ? edTr("仅记录") : stText)}</span></td>
        <td class="c-act">
          <button type="button" class="ed-more" aria-expanded="${showTools}"
            aria-label="${esc(edTr("更多操作"))} · ${esc(ti.name || k)}">${showTools ? "×" : "•••"}</button>
          <button class="mini-action" title="${esc(edTr("打开本地文件"))}"
            onclick="edOpenFile('${esc(k)}',this)">${esc(edTr("文件"))}</button>
          <button class="mini-action" title="${restoreSkipped ? edTr("恢复为未下载") : edTr("标记跳过")}"
            onclick="edOneStatus('${esc(k)}','${restoreSkipped ? "pending" : "skipped"}')">${restoreSkipped ? edTr("恢复") : (document.documentElement.lang === "en" ? "Skip" : edTr("跳过"))}</button>
          <button class="mini-action danger" title="${esc(edTr("从清单移除"))}"
            onclick="edOneRemove('${esc(k)}')">${esc(edTr("移除"))}</button>
        </td>
      </tr>`);

    if (isOpen) {
      html.push(`
        <tr class="ed-detail-row">
          <td></td>
          <td colspan="7">
            <div class="ed-detail">
              <div class="ed-detail-label">
                ${esc(edTr("TG 消息原文"))} · #${ti.msg}${ti.error ? edTr(" · 失败原因：") + esc(ti.error) : ""}
              </div>
              <pre class="ed-detail-text">${esc(text) || edTr("（该条目没有保存消息文本）")}</pre>
              ${ref ? `<div class="ed-detail-label">${esc(edTr("引用文本"))}</div>
              <pre class="ed-detail-text">${esc(ref)}</pre>` : ""}
            </div>
          </td>
        </tr>`);
    }
  }

  tbody.innerHTML = html.join("");
  // Keep message expansion, media and per-file actions independent of selection.
  tbody.onclick = edPickItem;
  if (window.pywebview?.itemMedia && rows.length) {
    // The editor is a classic script. Keep the same bounded media component
    // as the two module views, and never attach it to a newly sorted page.
    const firstRow = tbody.firstElementChild;
    import("./item-media.js").then(({createItemMedia}) => {
      if (tbody.firstElementChild !== firstRow) return;
      const cells = tbody.querySelectorAll("tr.ed-row > td.c-name");
      cells.forEach((cell, index) => {
        const media = createItemMedia(TASK_ID, rows[index]);
        if (media) cell.prepend(media);
      });
    }).catch(() => { /* Keep the existing editor usable on older hosts. */ });
  }

  const c = state.items.length;
  document.getElementById("ed2-counts").textContent =
    `${edTr("显示 {0} / {1} 条",allRows.length,c)}`;
  edRenderBulk();
}

function edRenderBulk() {
  const bar = document.getElementById("ed2-bulk");
  const n = state.selected.size;
  const clear = document.getElementById("ed2-bulk-count");
  clear.textContent = edTr("已选 {0}", n);
  if (clear.dataset) clear.dataset.count = String(n);
  clear.title = edTr("清空");
  clear.ariaLabel = clear.title + " · " + clear.textContent;
  clear.onclick = () => edSelectAll(false);
  bar.classList.toggle("hidden", n === 0);
}

// ---------- 选择 ----------
function edPickItem(event) {
  const target = event.target;
  const row = target.closest("tr.ed-row");
  if (!row || row.parentElement !== event.currentTarget) return;
  const more = target.closest(".ed-more");
  if (more) {
    const key = row.dataset.k;
    const open = row.classList.toggle("show-actions");
    if (open) state.tools.add(key);
    else {
      state.tools.delete(key);
      if (state.expanded.delete(key) && row.nextElementSibling?.classList.contains("ed-detail-row")) {
        row.nextElementSibling.remove();
      }
    }
    more.setAttribute("aria-expanded", String(open));
    more.textContent = open ? "×" : "•••";
    return;
  }
  const button = row.querySelector(".mini-cbox");
  if (!button) return;
  if (!button.contains(target)) {
    if (!window.matchMedia("(max-width: 767.98px)").matches) return;
    if (target.closest(".c-msg, .c-act, tvd-item-media, button, a, input, select, textarea, label, [contenteditable]")) return;
    if (target !== row && !target.closest(".c-name, .c-dur, .c-size, .c-date, .c-st")) return;
  }
  edToggle(row.dataset.k, row, button);
}

function edToggle(k, row, button) {
  const on = !state.selected.has(k);
  if (on) state.selected.add(k);
  else state.selected.delete(k);
  if (!row || !button) return edRender();
  // Preserve focus, scroll position and loaded media on a single selection.
  row.classList.toggle("checked", on);
  button.classList.toggle("on", on);
  button.setAttribute("aria-pressed", String(on));
  button.textContent = on ? "✓" : "";
  edRenderBulk();
}

function edSelectAll(on) {
  state.selected = new Set(on ? filtered().map(keyOf) : []);
  edRender();
}

function edToggleExpand(k) {
  if (state.expanded.has(k)) state.expanded.delete(k);
  else state.expanded.add(k);
  edRender();
}

// ---------- 单条操作 ----------
// P1-2：失败路径 alert 可见（文案含后端 error / reject 原因）。
// P1-7：成功后不再全量重拉 editor_data（edReload），改为本地 state
// 最小变更 + edRender()——操作本身那 1 次 RPC 之外 0 次 editor_data。
function edOneStatus(k, status) {
  api().editor_set_status(TASK_ID, [keyObj(k)], status)
    .then((r) => {
      if (!r || !r.ok)
        return edNotice(edTr("标记失败：") + ((r && r.error) || ""));
      const ti = state.items.find((it) => keyOf(it) === k);
      edInvalidateReads();
      if (ti) ti.status = status;
      edRender();
    })
    .catch((e) => edNotice(edTr("标记失败：") + (e && e.message || e)));
}

async function edOneRemove(k) {
  if (!await edConfirmAction(edTr("从任务清单移除该条目？不会删除本地视频文件。"), true)) return;
  api().editor_remove(TASK_ID, [keyObj(k)])
    .then((r) => {
      if (!r || !r.ok)
        return edNotice(edTr("移除失败：") + ((r && r.error) || ""));
      edInvalidateReads();
      state.items = state.items.filter((it) => keyOf(it) !== k);
      state.selected.delete(k);
      state.expanded.delete(k);
      state.tools.delete(k);
      edRender();
    })
    .catch((e) => edNotice(edTr("移除失败：") + (e && e.message || e)));
}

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

function edOpenFile(k, trigger) {
  const o = keyObj(k);
  // P1-2（QA 复核：此点为无 .then 的 fire-and-forget 形态）——补返回体
  // 检查 + rejection 兜底：{ok:false, error:"文件不存在"} 不再静默。
  api().open_item_file(TASK_ID, o.src, o.mid)
    .then(async (r) => {
      if (r && r.inline_media === true) {
        const { playInline } = await import("./ui/inline-player.js");
        const item = state.items.find((it) => keyOf(it) === k);
        playInline(r, trigger, item && item.name);
        return;
      }
      // Headless: the server cannot open files locally, but it can serve
      // them. Let the browser play/save the item from a same-origin URL.
      if (r && r.headless && r.url) {
        const w = openExternal(r.url);
        if (!w) edNotice(edTr("播放页被浏览器拦截，请允许本站弹出窗口后重试"));
        return;
      }
      if (!r || !r.ok) edNotice(edTr("打开失败：") + ((r && r.error) || ""));
    })
    .catch((e) => edNotice(edTr("打开失败：") + (e && e.message || e)));
}

// ---------- 批量操作 ----------
function selectedKeys() {
  return [...state.selected].map(keyObj);
}

// P1-2/P1-7 同单条操作：失败可见；成功本地最小变更（含清空选中）。
let edBulkStatusBusy = false;
function edBulkStatus(status) {
  if (edBulkStatusBusy || !state.selected.size) return;
  const keys = new Set(state.selected);
  edBulkStatusBusy = true;
  return Promise.resolve().then(() => api().editor_set_status(TASK_ID, [...keys].map(keyObj), status))
    .then((r) => {
      if (!r || !r.ok)
        return edNotice(edTr("批量标记失败：") + ((r && r.error) || ""));
      edInvalidateReads();
      for (const ti of state.items)
        if (keys.has(keyOf(ti))) ti.status = status;
      for (const key of keys) state.selected.delete(key);
      edRender();
    })
    .catch((e) => edNotice(edTr("批量标记失败：") + (e && e.message || e)))
    .finally(() => { edBulkStatusBusy = false; });
}

async function edBulkRemove() {
  const confirmedKeys=selectedKeys();
  if (!confirmedKeys.length || !await edConfirmAction(edTr("从任务清单移除选中的 {0} 个条目？\n不会删除本地视频文件。",confirmedKeys.length),true)) return;
  api().editor_remove(TASK_ID, confirmedKeys)
    .then((r) => {
      if (!r || !r.ok)
        return edNotice(edTr("批量移除失败：") + ((r && r.error) || ""));
      const keys = new Set(confirmedKeys.map(k=>k.src+":"+k.mid));
      edInvalidateReads();
      state.items = state.items.filter((it) => !keys.has(keyOf(it)));
      for (const removed of keys) { state.selected.delete(removed); state.tools.delete(removed); }
      for (const k of [...state.expanded])
        if (keys.has(k)) state.expanded.delete(k);
      edRender();
    })
    .catch((e) => edNotice(edTr("批量移除失败：") + (e && e.message || e)));
}

// ---------- 任务设置 ----------
// P1-5 修复：后端 choose_folder 返回形为 {"ok": true, "path": p}
// （gui.Api.choose_folder），旧码误读返回体的 folder 键（其值为
// undefined）致勾选目录后回填永不生效——统一以后端实际返参 path 为准。
// P1-3（B 包顺带）：浏览按钮 busy 防重——pending 期间按钮 disabled，
// 连点只发 1 次 choose_folder；成功回填 / 用户取消（path=""）不动 /
// 失败（含 reject）alert 可见，三者后按钮复位。
let _edChoosing = false;

// ============================================================
// 2.3 智能重命名（高级）：命名前后预览可编辑 + 是否重命名勾选 +
// 一键全选/取消全选 + 应用命名 + 还原命名（勾选多选）
// ============================================================
const rnState = { edits: {}, off: new Set() };

function edRenameTogglePanel() {
  const trigger = document.getElementById("ed2-rn-toggle");
  const on = trigger.getAttribute("aria-expanded") !== "true";
  trigger.setAttribute("aria-expanded", String(on));
  document.getElementById("ed2-rn-panel").classList.toggle("hidden", !on);
  if (on) edRenameRender();
}

function edRenameSync() {
  const p = document.getElementById("ed2-rn-panel");
  if (p && !p.classList.contains("hidden")) edRenameRender();
}

// 2.3「改名 / 更宽上下文命名」互斥两档（T64b 与新建页同文案同顺序）：
// 切换档位按新档位重取拟名建议（用户已编辑内容保留）
function edRenameTierSync(mode) {
  edWide = mode === "wide";
  const radios = document.querySelectorAll('input[name="ed2-rn-tier"]');
  for (let i = 0; i < radios.length; i++) {
    radios[i].checked = radios[i].value === mode;
  }
}

async function edRenameTier(mode) {
  const gen = ++_edRefetchGen;
  const revision = edMutation;
  const wide = mode === "wide";
  try {
    const r = await api().editor_data(TASK_ID, false, wide);
    if (gen !== _edRefetchGen || revision !== edMutation) return;
    if (r && r.ok && Array.isArray(r.items)) {
      edWide = wide;
      state.items = r.items;
      edRender();
      edRenameRender();
    }
  } catch (e) { /* Keep the previous mode and suggestions on failure. */ }
  finally {
    if (gen === _edRefetchGen) {
      edRenameTierSync(edWide ? "wide" : "rename");
      if (_edNeedEnrich()) _edRefetchStart();
    }
  }
}

function rnEff(k, ti) {
  return (((k in rnState.edits) ? rnState.edits[k] : (ti && ti.rename) || "")).trim();
}

function edRenameChanged(ti, name) {
  if (!name || name === ti.name) return false;
  // Preview suggestions and persisted download names use the same field.
  const registered = ti.status !== "done" && ti.status !== "exists" && ti.rename_saved === true;
  return !registered || name !== String(ti.rename || "").trim();
}

function edRenameStatus(ti, on, eff) {
  if (on && edRenameChanged(ti, eff)) return edTr("待应用");
  if (ti.status === "done" || ti.status === "exists") {
    return edTr(ti.orig_name && ti.orig_name !== ti.name ? "已改名" : "保留原名");
  }
  return edTr(ti.rename_saved === true ? "已登记" : "保留原名");
}

function edUpdateRenameStatus(row, ti, on, eff) {
  const label = row && row.querySelector(".rn-state");
  if (label && ti) label.textContent = edRenameStatus(ti, on, eff);
}

function edCanRestoreName(ti) {
  return Boolean(ti.orig_name && ti.orig_name !== ti.name);
}

function edRenameRender() {
  const box = document.getElementById("ed2-rn-rows");
  if (!box) return;
  const rows = state.items || [];
  box.innerHTML = rows.length ? rows.map((ti, index) => {
    const k = keyOf(ti);
    const eff = rnEff(k, ti);
    const on = !rnState.off.has(k) && (eff !== "" || edCanRestoreName(ti));
    const stDone = ti.status === "done" || ti.status === "exists";
    const stText = edRenameStatus(ti, on, eff);
    const id = "rn-choice-" + index;
    return `<div class="rn-row">
      <input type="checkbox" class="rn-check" id="${id}" data-index="${index}" data-k="${esc(k)}"${on ? " checked" : ""}
        title="${esc(edTr("是否重命名（取消勾选=使用并展示原文件名）"))}"
        onchange="edRenameRowToggle('${esc(k)}', this)">
      <label for="${id}" class="rn-before" title="${esc(ti.name)}">${esc(ti.name)}</label>
      <span class="rn-arrow">→</span>
      <input class="rn-input" aria-label="${esc(edTr("新文件名"))}" data-k="${esc(k)}"
        value="${esc(on ? (eff || ti.name) : ti.name)}" placeholder="${esc(edTr("留空不改"))}"${on ? "" : " disabled"}
        oninput="edRenameInput('${esc(k)}', this)">
      <label for="${id}" class="rn-state${stDone ? " is-on" : ""}">${esc(stText)}</label>
    </div>`;
  }).join("") : `<div class="rn-empty">${esc(edTr("没有可处理的条目"))}</div>`;
}

function edRenameRowToggle(k, el) {
  const ti = (state.items || []).find((it) => keyOf(it) === k);
  const row = el.closest(".rn-row");
  const inp = row && row.querySelector(".rn-input");
  edUpdateRenameStatus(row, ti, el.checked, rnEff(k, ti));
  if (el.checked) {
    rnState.off.delete(k);
    if (inp) {
      inp.disabled = false;
      inp.value = rnEff(k, ti) || (ti && ti.name) || "";
    }
  } else {
    rnState.off.add(k);
    if (inp) {
      inp.disabled = true;
      inp.value = ti ? ti.name : "";   // 取消勾选=使用并展示原文件名
    }
  }
}

function edRenameInput(k, el) {
  rnState.edits[k] = el.value;
  // 手工输入即视为启用重命名
  const row = el.closest(".rn-row");
  const cb = row && row.querySelector(".rn-check");
  if (cb) {
    const item = state.items[Number(cb.dataset.index)];
    if (item && keyOf(item) === k) edUpdateRenameStatus(row, item, true, el.value.trim());
  }
  if (el.value.trim() && cb && !cb.checked) {
    cb.checked = true;
    rnState.off.delete(k);
  }
}

function edRenameAll(on) {
  for (const ti of state.items || []) {
    const k = keyOf(ti);
    if (on) rnState.off.delete(k); else rnState.off.add(k);
  }
  edRenameRender();
}

// Take this snapshot before dispatch. Unchecked and unchanged names are not sent.
function edSubmittedDrafts(entries) {
  const drafts = new Map();
  for (const {src, mid} of entries) {
    const key = src + ":" + mid;
    if (Object.prototype.hasOwnProperty.call(rnState.edits, key)) drafts.set(key, rnState.edits[key]);
  }
  return drafts;
}

async function _edRnReload(submitted) {
  const gen = ++_edRefetchGen;
  // Read again if a concurrent status change superseded a response.
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      const revision = edMutation;
      const r = await api().editor_data(TASK_ID, false, edWide);
      if (gen !== _edRefetchGen) return;
      if (revision !== edMutation) continue;
      if (!r || !r.ok || !Array.isArray(r.items)) break;
      state.items = r.items;
      for (const [key, value] of submitted) {
        if (!rnState.off.has(key) && rnState.edits[key] === value) delete rnState.edits[key];
      }
      edRender();
      edRenameRender();
      return;
    }
  } catch (e) { /* Preserve the current list and drafts on read failure. */ }
  finally {
    if (gen === _edRefetchGen && _edNeedEnrich()) _edRefetchStart();
  }
  edNotice(edTr("加载失败：") + edTr("请刷新后重试"));
}

// Apply and restore share a single mutation, including confirmation and readback.
let rnMutationBusy = false;
async function edRenameCommit(btn, commit) {
  if (rnMutationBusy) return;
  rnMutationBusy = true;
  const old = btn.textContent;
  btn.disabled = true;
  try {
    await commit();
  } finally {
    btn.disabled = false;
    btn.textContent = old;
    rnMutationBusy = false;
  }
}

function edRenameApply(btn) {
  return edRenameCommit(btn, async () => {

    const renames = [];
    for (const ti of state.items || []) {
      const k = keyOf(ti);
      if (rnState.off.has(k)) continue;          // 取消勾选=保持原名
      const name = rnEff(k, ti);
      if (edRenameChanged(ti, name)) renames.push(Object.assign(keyObj(k), { name: name }));
    }
    if (!renames.length) return edNotice(edTr("没有可应用的命名（勾选行并在「→」后填写新名）"));
    const submitted = edSubmittedDrafts(renames);
    btn.textContent = edTr("改名中…");
    let r;
    try {
      r = await api().edit_task(TASK_ID, { renames: renames });
    } catch (e) {
      return edNotice(edTr("改名失败：") + (e && e.message || e));
    }
    if (!r || !r.ok) return edNotice(edTr("改名失败：") + edTr((r && r.error) || "操作未生效"));
    await edNotice(`${edTr("已改名 {0} 条（文件已重命名，请刷新文件夹查看）；",r.renamed)}` +
      `${edTr("已登记 {0} 条（未下载条目，下载完成即按此命名）",r.recorded)}` +
      ((r.warnings && r.warnings.length) ? "\n" + r.warnings.join("\n") : ""));
    // Aggregate warnings do not identify the failed rows. Keep uncertain drafts for retry.
    const partial = r.skipped || r.errors?.length || r.warnings?.length;
    await _edRnReload(partial ? new Map() : submitted);
  });
}

function edRenameRestore(btn) {
  return edRenameCommit(btn, async () => {

    const keys = [];
    for (const ti of state.items || []) {
      const k = keyOf(ti);
      const eff = rnEff(k, ti);
      if (!rnState.off.has(k) && (eff !== "" || edCanRestoreName(ti))) keys.push(keyObj(k));  // 勾选条目
    }
    if (!keys.length) return edNotice(edTr("请先勾选要还原命名的条目"));
    const submitted = edSubmittedDrafts(keys);
    if (!await edConfirmAction(edTr("还原选中 {0} 条为原始命名？",keys.length))) return;
    btn.textContent = edTr("还原中…");
    let r;
    try {
      r = await api().edit_task(TASK_ID, { restore: keys });
    } catch (e) {
      return edNotice(edTr("还原命名失败：") + (e && e.message || e));
    }
    if (!r || !r.ok) return edNotice(edTr("还原命名失败：") + edTr((r && r.error) || "操作未生效"));
    await edNotice(`${edTr("已还原 {0} 条",r.restored)}` +
      (r.skipped ? `${edTr("，跳过 {0} 条（未改名）",r.skipped)}` : "") +
      ((r.errors && r.errors.length) ? "\n" + r.errors.join("\n") : ""));
    // Aggregate warnings do not identify the failed rows. Keep uncertain drafts for retry.
    const partial = r.skipped || r.errors?.length || r.warnings?.length;
    await _edRnReload(partial ? new Map() : submitted);
  });
}

function edChooseFolder() {
  const btn = document.querySelector(".path-row .glass-btn");
  if (_edChoosing) return;                 // JS 锁兜底（disabled 之外）
  if (edUsesFolderPicker()) {
    edOpenFolderPicker();
    return;
  }
  _edChoosing = true;
  if (btn) btn.disabled = true;
  const settle = () => {
    _edChoosing = false;
    if (btn) btn.disabled = false;
  };
  api().choose_folder().then((r) => {
    settle();
    // Browser / container mode has no server-side folder dialog. Rather than
    // an alert that says edTr("失败"), make the field editable and put the caret in
    // it so the user can type the server path directly.
    if (r && r.unsupported_in_headless) {
      const input = document.getElementById("ed2-folder");
      if (input) {
        input.readOnly = false;
        input.focus();
        input.select();
      }
      return;
    }
    if (!r || !r.ok)
      return edNotice(edTr("选择目录失败：") + ((r && r.error) || ""));
    if (r.path) edSetFolderPath(r.path);
  }).catch((e) => {
    settle();
    edNotice(edTr("选择目录失败：") + (e && e.message || e));
  });
}

// ---------- 浏览器服务端目录选择器 ----------
let _edFolderPath = "";
let _edFolderParent = "";
let _edFolderBusy = false;
let _edFolderWritable = false;
let _edFolderCanConfirm = false;
let _edFolderRequestGen = 0;
let _edFolderReturnFocus = null;

function edFolderModal() {
  return document.getElementById("ed2-folder-modal");
}

function edSetFolderConfirm(enabled, reason) {
  _edFolderCanConfirm = Boolean(enabled);
  const button = document.getElementById("ed2-folder-select");
  if (!button) return;
  button.disabled = !_edFolderCanConfirm;
  button.setAttribute("aria-disabled", String(!_edFolderCanConfirm));
  if (reason) button.title = reason;
  else button.removeAttribute("title");
}

function edOpenFolderPicker() {
  const modal = edFolderModal();
  if (!modal) return;
  _edFolderReturnFocus = document.activeElement;
  modal.classList.remove("hidden");
  modal.setAttribute("aria-hidden", "false");
  edSetFolderConfirm(false, edTr("请先确认目录可读取且可写"));
  const close = document.getElementById("ed2-folder-close");
  if (close && close.focus) close.focus();
  const start = edFolderValue().trim();
  edBrowseFolder(start);
}

function edCloseFolderPicker() {
  const modal = edFolderModal();
  if (!modal || modal.classList.contains("hidden")) return;
  _edFolderRequestGen += 1;
  _edFolderBusy = false;
  _edFolderPath = "";
  _edFolderParent = "";
  _edFolderWritable = false;
  edSetFolderConfirm(false, edTr("请先确认目录可读取且可写"));
  const list = document.getElementById("ed2-folder-list");
  if (list) list.removeAttribute("aria-busy");
  modal.classList.add("hidden");
  modal.setAttribute("aria-hidden", "true");
  const target = _edFolderReturnFocus;
  _edFolderReturnFocus = null;
  if (target && (!("isConnected" in target) || target.isConnected) && target.focus) {
    target.focus();
  }
}

function edFolderUp() {
  if (_edFolderParent && !_edFolderBusy) edBrowseFolder(_edFolderParent);
}

function edUseCurrentFolder() {
  if (!_edFolderCanConfirm || !_edFolderWritable || !_edFolderPath) return;
  edSetFolderPath(_edFolderPath);
  edCloseFolderPicker();
}

function edFolderStatus(text, state) {
  const node = document.getElementById("ed2-folder-status");
  if (!node) return;
  node.textContent = text || "";
  if (state) node.dataset.state = state;
  else delete node.dataset.state;
}

function edShowCurrentFolder(input, path) {
  input.value = input.title = path || "";
  // Keep the selected leaf visible without changing the copyable path.
  input.scrollLeft = input.scrollWidth;
}

function edRenderFolderFailure(message, attemptedPath) {
  const list = document.getElementById("ed2-folder-list");
  const current = document.getElementById("ed2-folder-current");
  const up = document.getElementById("ed2-folder-up");
  _edFolderPath = "";
  _edFolderParent = "";
  _edFolderWritable = false;
  edSetFolderConfirm(false, edTr("目录读取失败，不能选择"));
  edFolderStatus(message, "error");
  if (current) edShowCurrentFolder(current, attemptedPath);
  if (up) up.disabled = true;
  if (!list) return;
  list.textContent = "";
  const empty = document.createElement("div");
  empty.className = "ed-folder-empty is-error";
  empty.textContent = edTr("无法显示此目录");
  list.appendChild(empty);
}

function edRenderFolderRoots(roots, entries) {
  roots.textContent = "";
  entries.forEach(function (root) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn glass-btn sm";
    b.textContent = root.name || root.path;
    b.title = root.path;
    b.addEventListener("click", function () { edBrowseFolder(root.path); });
    roots.appendChild(b);
  });
}

function edRenderFolderBrowser(r) {
  const roots = document.getElementById("ed2-folder-roots");
  const list = document.getElementById("ed2-folder-list");
  const current = document.getElementById("ed2-folder-current");
  const up = document.getElementById("ed2-folder-up");
  if (!roots || !list || !current || !up) return;

  edRenderFolderRoots(roots, r.roots || []);
  edShowCurrentFolder(current, r.path);
  up.disabled = !r.parent || _edFolderBusy;
  list.textContent = "";
  const dirs = Array.isArray(r.dirs) ? r.dirs : [];
  if (!dirs.length) {
    const empty = document.createElement("div");
    empty.className = "ed-folder-empty";
    empty.textContent = edTr("此目录下没有子文件夹");
    list.appendChild(empty);
  } else {
    dirs.forEach(function (dir) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "ed-folder-row";
      row.title = dir.path;
      const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      icon.setAttribute("class", "folder-ico");
      icon.setAttribute("viewBox", "0 0 20 20");
      icon.setAttribute("aria-hidden", "true");
      icon.setAttribute("focusable", "false");
      const iconPath = document.createElementNS("http://www.w3.org/2000/svg", "path");
      iconPath.setAttribute(
        "d",
        "M2 5.25A2.25 2.25 0 0 1 4.25 3h3.1c.6 0 1.17.24 1.59.66l1.15 1.15h5.66A2.25 2.25 0 0 1 18 7.06v7.69A2.25 2.25 0 0 1 15.75 17H4.25A2.25 2.25 0 0 1 2 14.75V5.25Z"
      );
      icon.appendChild(iconPath);
      const name = document.createElement("span");
      name.className = "folder-name";
      name.textContent = dir.name;
      row.append(icon, name);
      row.addEventListener("click", function () { edBrowseFolder(dir.path); });
      list.appendChild(row);
    });
  }
  _edFolderWritable = r.writable === true;
  edSetFolderConfirm(
    _edFolderWritable && Boolean(_edFolderPath),
    _edFolderWritable ? "" : edTr("当前目录不可写，不能选择")
  );
  edFolderStatus(
    _edFolderWritable ? edTr("当前目录可写，可以选择。") : edTr("当前目录不可写，请选择其它目录。"),
    _edFolderWritable ? "ok" : "error"
  );
}

async function edBrowseFolder(path) {
  if (_edFolderBusy) return;
  const requestGen = ++_edFolderRequestGen;
  _edFolderBusy = true;
  _edFolderPath = "";
  _edFolderParent = "";
  _edFolderWritable = false;
  edSetFolderConfirm(false, edTr("正在确认目录"));
  edFolderStatus(edTr("正在读取目录…"), "loading");
  const list = document.getElementById("ed2-folder-list");
  if (list) list.setAttribute("aria-busy", "true");
  try {
    const r = await api().browse_folders(path || "");
    if (requestGen !== _edFolderRequestGen) return;
    if (!r || !r.ok) {
      const roots = document.getElementById("ed2-folder-roots");
      if (roots && Array.isArray(r?.roots)) edRenderFolderRoots(roots, r.roots);
      // The attempted path remains visible in the path field.
      let reason;
      switch (r?.reason) {
        case "missing": reason = edTr("目录不存在"); break;
        case "outside_roots": reason = edTr("目录不在允许范围内"); break;
        case "no_roots": reason = edTr("没有可用的起始目录"); break;
        case "unreadable": reason = edTr("请检查目录权限和设备连接"); break;
        default: reason = r?.error || edTr("未知错误");
      }
      edRenderFolderFailure(
        edTr("读取目录失败：") + reason,
        path
      );
      return;
    }
    _edFolderPath = r.path || "";
    _edFolderParent = r.parent || "";
    edRenderFolderBrowser(r);
  } catch (e) {
    if (requestGen !== _edFolderRequestGen) return;
    edRenderFolderFailure(
      edTr("读取目录失败：") + (e && e.message || e),
      path
    );
  } finally {
    if (requestGen !== _edFolderRequestGen) return;
    _edFolderBusy = false;
    const up = document.getElementById("ed2-folder-up");
    if (up) up.disabled = !_edFolderParent || _edFolderBusy;
    if (list) list.removeAttribute("aria-busy");
  }
}

document.addEventListener("keydown", function (ev) {
  const modal = edFolderModal();
  if (!modal || modal.classList.contains("hidden")) return;
  if (ev.key === "Escape") {
    ev.preventDefault();
    edCloseFolderPicker();
    return;
  }
  if (ev.key !== "Tab") return;
  const focusables = Array.from(modal.querySelectorAll(
    "button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex='-1'])"
  )).filter(function (node) {
    return !node.hidden && node.getAttribute("aria-hidden") !== "true";
  });
  if (!focusables.length) {
    ev.preventDefault();
    if (modal.focus) modal.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (ev.shiftKey && (active === first || !modal.contains(active))) {
    ev.preventDefault();
    last.focus();
  } else if (!ev.shiftKey && (active === last || !modal.contains(active))) {
    ev.preventDefault();
    first.focus();
  }
});
document.addEventListener("DOMContentLoaded", function () {
  const modal = edFolderModal();
  if (modal) {
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) edCloseFolderPicker();
    });
  }
});

// T50：二窗搬运作业弹层（editor.html 零改，DOM 由 JS 动态建；class 与
// 主窗 T50Move 共用 style.css 的 t50-move-* 样式）。运行中无取消/关闭
// X/点遮罩关闭；done → 收层刷新；error → 错误全文 + 固定提示 + edTr("关闭")
// 按钮收层并恢复保存按钮。事件源：原生 tg:job_update 监听（editor.js
// 无 TgBus）+ 串行补读原作业状态；按 updated_ts 去重幂等。
let _edMove = null;   // {jobId, dom, handler, lastTs, ended, onDone, onClose}

function _edMoveBuildDom() {
  const mask = document.createElement("div");
  mask.className = "t50-move-mask";
  const box = document.createElement("div");
  box.className = "t50-move-layer";
  box.innerHTML = `
    <div class="t50-move-title">${esc(edTr("正在移动文件…"))}</div>
    <div class="t50-move-name">${esc(edTr("准备移动…"))}</div>
    <div class="t50-move-count"></div>
    <div class="t50-move-bar"><div class="t50-move-fill"></div></div>
    <div class="t50-move-bytes"></div>
    <div class="t50-move-err hidden">
      <div class="t50-move-err-text"></div>
      <div class="t50-move-err-hint">${esc(edTr("可再次执行，已存在文件自动跳过"))}</div>
      <button class="btn primary t50-move-close" type="button">${esc(edTr("关闭"))}</button>
    </div>`;
  mask.appendChild(box);
  document.body.appendChild(mask);
  return {
    mask, box,
    name: box.querySelector(".t50-move-name"),
    count: box.querySelector(".t50-move-count"),
    fill: box.querySelector(".t50-move-fill"),
    bytes: box.querySelector(".t50-move-bytes"),
    err: box.querySelector(".t50-move-err"),
    errText: box.querySelector(".t50-move-err-text"),
    closeBtn: box.querySelector(".t50-move-close"),
  };
}

function _edMoveTeardown() {
  if (!_edMove) return;
  clearTimeout(_edMove.timer);
  window.removeEventListener("tg:job_update", _edMove.handler);
  if (_edMove.dom && _edMove.dom.mask && _edMove.dom.mask.parentNode)
    _edMove.dom.mask.remove();
  _edMove = null;
}

function _edMoveHandle(job) {
  const st = _edMove;
  if (!st || st.ended || !job || job.job_id !== st.jobId) return;
  const ts = Number(job.updated_ts) || 0;
  const terminal = ["done", "cancelled", "error"].includes(job.state);
  // A fast move can finish in the same clock tick as its progress update.
  if (st.lastTs !== null && (ts < st.lastTs || (ts === st.lastTs && !terminal))) return;
  st.lastTs = ts;
  const d = Number(job.done) || 0, t = Number(job.total) || 0;
  const bd = Number(job.bytes_done) || 0, bt = Number(job.bytes_total) || 0;
  st.dom.name.textContent = job.phase_detail || "";
  st.dom.count.textContent = t > 0 ? `${d}/${t}` : "";
  st.dom.bytes.textContent = bt > 0
    ? `${humanSize(bd)} / ${humanSize(bt)}` : "";
  st.dom.fill.style.width =
    (bt > 0 ? Math.max(0, Math.min(100, bd * 100 / bt)) : 0).toFixed(1) + "%";
  if (job.state === "done" && !st.ended) {
    st.ended = true;
    const cb = st.onDone;
    _edMoveTeardown();
    if (cb) cb();
  } else if ((job.state === "error" || job.state === "cancelled")
             && !st.ended) {
    st.ended = true;
    clearTimeout(st.timer);
    st.dom.err.classList.remove("hidden");
    st.dom.errText.textContent = job.error || edTr("移动失败");
  }
}

function edWatchMove(jobId, onDone, onClose) {
  if (_edMove) _edMoveTeardown();
  const dom = _edMoveBuildDom();
  _edMove = { jobId, dom, lastTs: null, ended: false, onDone, onClose };
  _edMove.handler = (ev) => _edMoveHandle(ev && ev.detail);
  window.addEventListener("tg:job_update", _edMove.handler);
  dom.closeBtn.addEventListener("click", () => {
    _edMoveTeardown();
    if (onClose) onClose();
  });
  // WebSocket delivery can race the first snapshot. Read only this job,
  // serially, and never resubmit the move when an update is lost.
  const watch = _edMove;
  const active = () => _edMove === watch && !watch.ended;
  async function refresh() {
    if (!active()) return;
    let reply;
    try {
      reply = await api().job_state(jobId);
    } catch (_) { /* A reconnect can interrupt a read. */ }
    if (!active()) return;
    if (reply?.ok && reply.job) {
      _edMoveHandle(reply.job);
    } else if (reply?.error === "job_not_found") {
      watch.dom.errText.textContent = edTr("移动记录已失效，请检查任务目录和文件");
      watch.ended = true;
      watch.dom.err.classList.remove("hidden");
      const hint = watch.dom.box?.querySelector(".t50-move-err-hint");
      if (hint) hint.hidden = true;
    }
    if (active()) watch.timer = setTimeout(refresh, 3000);
  }
  refresh();
}

function edSave() {
  // T50：保存按钮状态机——点击即锁；瞬时/失败/need_login 恢复；搬运
  // 作业保持锁定到终态（错误弹层edTr("关闭")后恢复，允许重试）。
  const btn = document.querySelector('.editor-head button.primary');
  const oldText = btn ? btn.textContent : "";
  const unlock = () => {
    if (btn) { btn.disabled = false; btn.textContent = oldText; }
  };
  if (btn) { btn.disabled = true; btn.textContent = edTr("保存中…"); }
  const fields = {
    title: document.getElementById("ed2-title").value,
    folder: edFolderValue(),
    parallel: Number(document.getElementById("ed2-parallel").value),
    move_files: document.getElementById("ed2-move").checked,
    // 2.3 T22：任务级重试次数（空=恢复默认；后端仅收 0..8 整数，转 Number）
    retries: document.getElementById("ed2-retries").value === ""
      ? "" : Number(document.getElementById("ed2-retries").value),
  };
  const copy = document.getElementById("ed2-interpolate");
  if (!copy.disabled && copy.checked !== copy.defaultChecked)
    fields.interpolate_downloads = copy.checked;
  api().editor_save(TASK_ID, fields).then((r) => {
    if (r && r.need_login) {
      unlock();
      return edNotice(edTr("该操作需要 Telegram 登录，请在主窗口登录后重试"));
    }
    if (!r || !r.ok) {
      unlock();
      document.getElementById("ed2-settings-toggle").setAttribute("aria-expanded", "true");
      return edNotice(edTr("保存失败：") + ((r && r.error) || ""));
    }
    if (typeof fields.interpolate_downloads === "boolean")
      copy.defaultChecked = fields.interpolate_downloads;
    if (r.job_id) {
      edWatchMove(r.job_id,
        async () => {
          unlock();
          await edLoad();
          edNotice(edTr("已保存"));
        },
        unlock);
      return;
    }
    unlock();
    edNotice(edTr("已保存"));
  }).catch((e) => {
    unlock();
    document.getElementById("ed2-settings-toggle").setAttribute("aria-expanded", "true");
    edNotice(edTr("保存失败：") + (e && e.message || e));
  });
}

async function edAppendScan(btn) {
  const oldText = btn ? btn.textContent : "";
  const unlock = () => { if (btn) btn.textContent = oldText; };
  if (btn) btn.disabled = true;
  try {
    const r = await api().scan_append(TASK_ID, { incremental: true });
    if (r && r.need_login) {
      unlock();
      return edNotice(edTr("该操作需要 Telegram 登录，请在主窗口登录后重试"));
    }
    if (!r || !r.ok) {
      unlock();
      return edNotice(edTr("追加扫描失败：") + ((r && r.error) || ""));
    }
    unlock();
    edNotice(edTr("已开始后台追加扫描"));
  } catch (e) {
    unlock();
    edNotice(edTr("追加扫描失败：") + (e && e.message || e));
  }
}

// ---------- 过滤 ----------
let _edFilterThumbRaf = 0;
let _edFilterThumbTries = 0;

// The standalone editor keeps its legacy .seg buttons, but the active state
// must use the same measured glass lens as .u-seg-thumb. Wait for real layout
// before revealing it so first paint cannot leave a zero-width sliver.
function edSyncFilterThumb() {
  const seg = document.getElementById("ed2-filter");
  const thumb = seg && seg.querySelector(".seg-thumb");
  const active = seg && seg.querySelector(".seg.active");
  if (!seg || !thumb) return;
  if (!active) {
    thumb.classList.remove("is-on");
    return;
  }
  const w = active.offsetWidth || 0;
  const h = active.offsetHeight || 0;
  if (!w || !h) {
    thumb.classList.remove("is-on");
    if (_edFilterThumbTries < 4) {
      _edFilterThumbTries++;
      if (typeof window.requestAnimationFrame === "function") {
        _edFilterThumbRaf = window.requestAnimationFrame(edSyncFilterThumb);
      } else {
        setTimeout(edSyncFilterThumb, 16);
      }
    }
    return;
  }
  _edFilterThumbTries = 0;
  thumb.style.width = w + "px";
  thumb.style.height = h + "px";
  thumb.style.transform =
    "translate(" + active.offsetLeft + "px," + active.offsetTop + "px)";
  thumb.classList.add("is-on");
}

function edSetFilter(f) {
  state.filter = f;
  document.querySelectorAll("#ed2-filter .seg")
    .forEach((b) => b.classList.toggle("active", b.dataset.f === f));
  edSyncFilterThumb();
  edRender();
}

// P1-7：条目操作后的刷新已改本地 state 最小变更 + edRender()，
// 全量 edReload()/editor_data 重拉路径移除；全量 edLoad 仅保留在
// 首屏与 T50 搬运 done 回调（edSave 内）。

// T19h：外观跟随主程序（2.1 editor.html:9-15 静态脚本读 localStorage 的
// v2.2 适配；独立窗无实时采样，液态玻璃按静态暗处理——同 2.1 原注）。
function edApplyAppearance() {
  try {
    api().get_appearance().then(function (r) {
      const mode = r && r.mode;
      const root = document.documentElement;
      const body = document.body;
      const back = document.getElementById("sh-backdrop");
      const sameWallpaper = (mode === "bing" || mode === "wallpaper") && root.getAttribute("data-theme") === "wallpaper";
      if (!sameWallpaper) {
        root.removeAttribute("data-theme");
        root.removeAttribute("data-lum");
        _edLumUrl = "";
        _edLumResolved = false;
        if (back) {
          back.style.backgroundImage = "";
          back.removeAttribute("title");
        }
      }
      body.classList.remove("liquid");
      if (mode === "light") {
        root.setAttribute("data-theme", "light");
        return;
      }
      // 每日壁纸：与主壳同一套 data-theme="wallpaper" + #sh-backdrop，
      // 图片走后端缓存（Bing 每日一图），独立窗也要跟随，否则编辑页
      // 停在深色而主窗是壁纸。
      if (mode === "bing" || mode === "wallpaper") {
        root.setAttribute("data-theme", "wallpaper");
        edApplyBackdrop();
        return;
      }
      // Static dark and liquid both use the explicit dark token table. Leaving
      // data-theme unset fell back to the light default when the host system
      // was in light mode, so the editor did not follow the main window.
      root.setAttribute("data-theme", "dark");
    }).catch(function () {});
  } catch (e) {}
}

// Token for asset URLs: <img>/CSS cannot send Authorization headers, and the
// desktop shell's only credential is the token in the page URL hash.
function edAssetToken() {
  try {
    const m = String(location.hash || "").match(/[#&]t=([^&]*)/);
    return m ? decodeURIComponent(m[1]) : "";
  } catch (e) {
    return "";
  }
}

function edApplyBackdrop() {
  const back = document.getElementById("sh-backdrop");
  if (!back) return;
  const tok = edAssetToken();
  const q = tok ? "?t=" + encodeURIComponent(tok) : "";
  const paint = function (cur) {
    if (!cur || !cur.file) return;
    const url = serviceRoot + "/wallpaper/" + cur.file + q;
    if (typeof window._setBackdrop === "function") {
      window._setBackdrop(url, cur.lum);
    } else {
      back.style.backgroundImage = 'url("' + url + '")';
      edSetLum(cur.lum);
    }
    if (cur.copyright) back.title = cur.copyright;
  };
  api().wallpaper_status().then(function (st) {
    const cur = st && st.ok ? st.current : null;
    if (cur && cur.file) {
      paint(cur);
      return null;
    }
    return api().wallpaper_refresh([false]).then(function (fresh) {
      const c2 = fresh && fresh.ok ? fresh.current : null;
      if (c2) paint(c2);
    });
  }).catch(function () {});
}

let _edLumUrl = "";
let _edLumResolved = false;
const _edLumCanvas = document.createElement("canvas");
_edLumCanvas.width = 12;
_edLumCanvas.height = 8;

function edSetLum(value) {
  const n = value;
  if (typeof n !== "number" || !Number.isFinite(n) || n < 0 || n > 255) return false;
  if (n >= 140) document.documentElement.setAttribute("data-lum", "bright");
  else document.documentElement.setAttribute("data-lum", "dark");
  return true;
}

function edSampleLum(url) {
  if (!url || url === _edLumUrl) return;
  _edLumUrl = url;
  const ctx = _edLumCanvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return;
  const img = new Image();
  img.onload = function () {
    if (_edLumResolved || _edLumUrl !== url || document.documentElement.getAttribute("data-theme") !== "wallpaper") return;
    try {
      ctx.drawImage(img, 0, 0, _edLumCanvas.width, _edLumCanvas.height);
      const d = ctx.getImageData(0, 0, _edLumCanvas.width,
        _edLumCanvas.height).data;
      let sum = 0;
      for (let i = 0; i < d.length; i += 4) {
        sum += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
      }
      _edLumResolved = edSetLum(sum / (d.length / 4));
    } catch (e) { /* canvas failure: keep the dark fallback */ }
  };
  img.src = url;
}

window._setBackdrop = function (url, lum) {
  const back = document.getElementById("sh-backdrop");
  if (!back) return;
  if (url && document.documentElement.getAttribute("data-theme") !== "wallpaper") return;
  back.style.backgroundImage = url ? 'url("' + url + '")' : "";
  if (!url) {
    document.documentElement.removeAttribute("data-lum");
    _edLumUrl = "";
    _edLumResolved = false;
    return;
  }
  if (url === _edLumUrl && _edLumResolved) return;
  if (url !== _edLumUrl) {
    _edLumResolved = false;
    document.documentElement.removeAttribute("data-lum");
  }
  if (edSetLum(lum)) {
    _edLumUrl = url;
    _edLumResolved = true;
  } else edSampleLum(url);
};

window.addEventListener("storage", function (ev) {
  if (ev.key === "appearance" || ev.key === "wallpaper-rev") {
    edApplyAppearance();
  }
});
window.addEventListener("pywebviewready", function () {
  edApplyAppearance();
  edLoad();
  requestAnimationFrame(edSyncFilterThumb);
});
window.addEventListener("resize", edSyncFilterThumb);
window.addEventListener("load", function () {
  requestAnimationFrame(edSyncFilterThumb);
});

// Keep the classic script and its existing inline handlers. The selector is
// shown only after the shared module is available.
const edOrderControl = document.getElementById("ed2-order");
if (edOrderControl) {
  import("./views/editor-order-control.js").then(({ editorOrder, bindEditorOrder }) => {
    edOrderRows = (rows) => editorOrder(rows, edOrderControl.value, window.edEditorLanguage);
    bindEditorOrder(edOrderControl, document, edRender, window.edEditorLanguage);
  }).catch(() => { /* Original-order editor stays usable. */ });
}
