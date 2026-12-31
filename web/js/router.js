import { installWallpaperMaterial, createWallpaperTone, wallpaperTone } from "./wallpaper-material.js";
import { createOverlay } from "./ui/overlay.js";
// ============================================================
// router.js — T8 v2.2 新壳路由与响应式应用外壳（全版地基）
//
// 设计契约：hash 路由与 View Transition 在本模块集中处理；业务状态仍由各视图持有。
// fix1（2026-10-15，spec 评审 hard 闭环）：产品默认路由模式恒 hash，
// history 模式实现仅保留为注入面（seam 兼容）；v22history/v22hashmode/
// v22shell/v22theme 测试钩子已随 T18 翻版清理。模式解析收在纯函数
// resolveMode（seam 可离线测）。
//
// 结构分三层（tdd-seams：纯逻辑可离线测，视觉归 TR-8.2 浏览器级）：
//   ① 契约纯函数：ROUTES / DEFAULT_ROUTE / parseHash / buildUrl / matchRoute
//   ② createRouter(deps)：依赖注入（history/location/doc/scroll/views），
//      History API 优先、hash 降级；两种模式深链/后退均可用。
//   ③ boot()：浏览器外壳挂载（侧栏/窄栏/底栏/抽屉/SVG 液态玻璃滤镜）。
//
// 折射技术路线（自写实现，风格借鉴 archisvaze/liquid-glass 的公开思路
// —MIT © Archis Vaze—；未拷贝其任何代码，全部为本文件原创）：
//   Chromium 的 backdrop-filter 不支持 SVG filter url()，故折射采用
//   「内容快照 + filter:url(feDisplacementMap)」方案——对滚动内容快照做
//   边缘位移，叠加在 backdrop 模糊材质之上，仅底栏胶囊一个滤镜面。
// 零构建、零依赖、零 CDN、零外部网络请求（滤镜贴图为 data: URI 内联）。
// ============================================================

import * as loginView from "./views/login.js";
import * as newView from "./views/new.js";
import * as activeView from "./views/active.js";
import * as tasksView from "./views/tasks.js";
import * as settingsView from "./views/settings.js";
import * as editorView from "./views/editor.js";
import { mountJobDock } from "./jobdock.js";
import { mountDrawerRecent } from "./drawer-recent.js";
import { createScrollGuard } from "./motion/scroll-guard.js";
import { markStill } from "./motion/calm.js";
import { mountXian } from "./motion/xian.js";

import { activeLanguage, applyTranslations, subscribeLanguage, t } from "./i18n.js";

const views = {
  login: loginView,
  new: newView,
  active: activeView,
  tasks: tasksView,
  settings: settingsView,
  editor: editorView,
};

// ============ ① 契约纯函数（node 可直接测） ============

export const DEFAULT_ROUTE = "/tasks";
const DEFAULT_VIEW = "tasks";

// 路由表（冻结：恰六条，不增不减；参数路由 :id 只匹配非空段）
export const ROUTES = [
  { name: "login", pattern: "/login" },
  { name: "new", pattern: "/new" },
  { name: "active", pattern: "/active" },
  { name: "tasks", pattern: "/tasks" },
  { name: "settings", pattern: "/settings" },
  { name: "editor", pattern: "/task/:id/edit" },
];

// parseHash：'#/task/1/edit&t=x' → { path, extra:[[k,v],…] }
// 约定：hash 首段以 / 开头为路由 path；k=v 段（如 bridge 的 #t=token，
// 见 js/bridge.js readToken）原样保留，由 router 在读写时传递、不吞掉。
export function parseHash(hash) {
  const extra = [];
  let path = "/";
  if (typeof hash === "string" && hash.length > 1) {
    const body = hash.charAt(0) === "#" ? hash.slice(1) : hash;
    const segs = body.split("&");
    if (segs.length && segs[0].charAt(0) === "/") path = segs[0];
    for (let i = 0; i < segs.length; i++) {
      const eq = segs[i].indexOf("=");
      if (eq > 0) extra.push([segs[i].slice(0, eq), segs[i].slice(eq + 1)]);
    }
  }
  return { path: path, extra: extra };
}

// buildUrl：两种模式的统一 URL 构造。
// 参数段（t= 等）按序原样保留——保证 bridge token 在两种模式下存活。
export function buildUrl(opts) {
  const kv = opts.extra || [];
  const q = kv.map(function (p) { return p[0] + "=" + p[1]; }).join("&");
  if (opts.mode === "history") {
    return { pushUrl: opts.path + (q ? "#" + q : ""), has: q ? "#" + q : "" };
  }
  return "#" + opts.path + (q ? "&" + q : "");
}

// resolveMode：路由模式解析纯函数（fix1 R1，seam 离线可测）。
// 入参 spec = { mode, protocol, url, pushStateOk }：
//   mode        — "hash"|"history" 显式注入直返（seam S4/S5 注入面兼容）；
//   protocol    — location.protocol（"file:" 恒 hash，钩子不可覆盖）；
//   url / protocol / pushStateOk — 保留入参位（seam 兼容），钩子清理后不再参与判定。
// 组长裁决（2026-10-15，spec hard 闭环）：产品默认模式恒 hash——loopback、
// file:、普通 http 静态托管、任意 host 均默认 hash。依据：FR-4 规范入口
// 本就是 `http://127.0.0.1:<port>/#t=<token>`；FR-26 要求无 SPA 回退的普通
// http 静态托管可运行（pathname 路由刷新即 404 白页）；FR-27 禁止白屏；
// FR-3 原文允许 "History API / hash 兼容"。history 模式全套实现仅保留为
// 注入面（seam S4/S5）；v22history/v22hashmode 钩子已随 T18 翻版清理。
export function resolveMode(spec) {
  const s = spec || {};
  if (s.mode === "hash" || s.mode === "history") return s.mode;
  return "hash";
}

function safeDecode(s) {
  try { return decodeURIComponent(s); } catch (e) { return s; }
}

// matchRoute：路径段精确匹配；:param 只匹配非空段；返回 {name,params}|null。
export function matchRoute(routes, path) {
  if (typeof path !== "string" || path.charAt(0) !== "/") return null;
  const segs = path.split("/").slice(1);
  if (segs.length && segs[segs.length - 1] === "") return null; // 尾斜杠不匹配
  for (let ri = 0; ri < routes.length; ri++) {
    const pSegs = routes[ri].pattern.split("/").slice(1);
    if (pSegs.length !== segs.length) continue;
    const params = {};
    let hit = true;
    for (let i = 0; i < pSegs.length; i++) {
      const ps = pSegs[i];
      if (ps.charAt(0) === ":") {
        if (!segs[i]) { hit = false; break; }
        params[ps.slice(1)] = safeDecode(segs[i]);
      } else if (ps !== segs[i]) { hit = false; break; }
    }
    if (hit) return { name: routes[ri].name, params: params };
  }
  return null;
}

function resolve(routes, path) {
  const m = matchRoute(routes, path);
  // Keep accepting the in-shell editor URL shipped in earlier releases, but
  // send it to the task library. Its onEnter calls the one supported editor
  // entry and the address is normalized back to /tasks.
  if (m && m.name === "editor") {
    return { name: "tasks", params: { legacyEditorId: m.params.id }, path: DEFAULT_ROUTE };
  }
  if (m) return { name: m.name, params: m.params, path: path };
  // 根路径与未匹配（404）一律回默认路由；由调用方以 replace 语义写入，
  // 不产生垃圾历史条目。
  return { name: DEFAULT_VIEW, params: {}, path: DEFAULT_ROUTE };
}

// T64：布局变形能力探测（无 startViewTransition 的引擎直接切换）
export function canViewTransition(doc) {
  return !!(doc && typeof doc.startViewTransition === "function");
}

// View Transition snapshots the element tree without re-compositing
// backdrop-filter. On a photographed wallpaper/liquid surface that reads as a
// transparent-glass flash before the live DOM repaints. Keep the direct fade
// for those materials; static dark/light still get the layout morph.
export function allowsViewTransition(root) {
  if (!root || typeof root.getAttribute !== "function") return true;
  const theme = root.getAttribute("data-theme");
  const liquid = root.classList && root.classList.contains("liquid");
  return theme !== "wallpaper" && !liquid;
}

// T64：在视图切换点包一层 startViewTransition。update 内只做 DOM 替换，
// 引擎缺席/抛错时同步执行 update 再返回 null（终态一致，不白屏）。
export function runViewTransition(doc, update) {
  const fn = typeof update === "function" ? update : function () {};
  if (!canViewTransition(doc)) { fn(); return null; }
  try {
    return doc.startViewTransition(function () { fn(); });
  } catch (e) {
    console.debug("[router] startViewTransition 不可用，直切：", e);
    fn();
    return null;
  }
}

// T64：无 VT 引擎时的直切淡入。动画播完摘类释放动画对象（红线：
// 进场动画 fill: backwards，播完不得留动画对象）；离线桩无事件面时跳过。
function fadeInView(node) {
  node.classList.remove("u-view-enter");
  node.classList.add("u-view-enter");
  if (typeof node.addEventListener === "function") {
    node.addEventListener("animationend", function () {
      node.classList.remove("u-view-enter");
    }, { once: true });
  }
}

// T64：给滚动守卫开一次读者窗口（路由主动复位滚动时用），避免复位被
// 守卫当成非读者位移还原；守卫未安装（boot 前/离线桩）时为空操作。
function authorizeScrollReset(win) {
  try {
    const g = win && win.__t8ScrollGuard;
    if (!g || !g.guard || typeof g.guard.noteReader !== "function") return;
    const t = (win.performance && typeof win.performance.now === "function")
      ? win.performance.now() : Date.now();
    g.guard.noteReader(t);
  } catch (e) { /* 守卫异常不阻塞路由 */ }
}

// ============ ② createRouter：路由引擎（依赖注入，可在 node 测） ============
//
// 生命周期序（契约）：onLeave(旧) →（首进）mount(新) → onEnter(新, params)
//   → document.title = 新视图 title → 滚动容器复位 scrollTop = 0。
// keep-alive：每个视图首次进入时 mount 一次并缓存节点；再次进入仅重挂
//   + onEnter。视图自身的清理职责在 onLeave 中自管。
export function createRouter(deps) {
  const d = deps || {};
  const routes = d.routes || ROUTES;
  const viewSet = d.views || views;
  const historyApi = d.history;
  const location = d.location;
  const doc = d.doc;
  const scroll = d.scroll || { scrollTop: 0 };
  const host = d.host || null;
  const onNav = typeof d.onNav === "function" ? d.onNav : null;
  // 事件宿主：真实浏览器 = window（popstate/hashchange 均只派发到 window）；
  // 注入环境无 win 时退化为 doc（离线桩把它当事件总线）。
  const win = d.win || (typeof window !== "undefined" ? window : doc);

  // 模式解析（fix1 R1）：产品默认恒 hash；history 仅注入面显式指定。规则
  // 收在纯函数 resolveMode（seam S7 单测）。
  let mode = resolveMode({
    mode: d.mode,
    protocol: location && location.protocol ? String(location.protocol) : "",
    url: location ? String(location.href ||
      ((location.pathname || "/") + (location.search || "") + (location.hash || ""))) : "",
    pushStateOk: !!(historyApi && typeof historyApi.pushState === "function"),
  });

  const state = { current: "", currentView: null };
  const nodes = new Map(); // viewName -> mounted node（keep-alive 缓存）
  const mounts = new Map(); // viewName -> in-flight mount Promise（fix1 R2：异步防重入）
  let navToken = 0;

  function currentExtra() {
    return parseHash(location.hash).extra;
  }

  // —— 登录 = 叠加弹层（对齐 2.1 #login.login-mask：fixed 遮罩盖在当前
  //    版面上、底层视图保持挂载可见；/login 不参与视图切换，进入只叠卡、
  //    离开只收卡，不触发底层视图 onLeave/重入）——
  let loginOpen = false;
  let loginOverlay = null;
  // T19f-G：叠卡前底层视图路径（点弹窗外收卡后回原版面；深链直进兜默认）
  let loginReturnPath = DEFAULT_ROUTE;

  // T19f-G：点弹窗外层级关闭最上层弹窗（.u-overlay/抽屉的遮罩点击关闭为
  // 组件内建；登录弹层是 router 自挂层，补同语义——点卡外遮罩收卡回底层
  // 视图。.u-overlay 与本层同 z（--z-modal 6000）、DOM 序后者在上，后开的
  // 确认弹窗压住登录卡时点击由它的遮罩先接，只关最上层）。
  function onLoginMaskClick(e) {
    if (e.target !== e.currentTarget || !loginOpen) return;
    dismissLoginOverlay();
  }
  function dismissLoginOverlay() {
    if (!loginOpen) return;
    navigate(loginReturnPath || DEFAULT_ROUTE, { force: true });
  }

  async function renderLogin(params, path) {
    const lv = viewSet.login;
    if (!lv || typeof lv.mount !== "function") {
      throw new Error("[router] 视图模块缺失: login");
    }
    // 深链直进 #/login：先落默认视图（2.1 启动壳先可见），再叠卡
    if (!state.currentView) {
      const t0 = navToken;
      await render(DEFAULT_VIEW, {}, DEFAULT_ROUTE);
      if (navToken !== t0) return; // 期间有更新导航 → 放弃本次叠卡
    }
    const token = navToken;
    let node = nodes.get("login");
    if (!node) {
      let pending = mounts.get("login");
      if (!pending) {
        pending = Promise.resolve(lv.mount(null));
        mounts.set("login", pending);
      }
      const r = await pending;
      if (token !== navToken) return;
      node = r && r.nodeType ? r : null;
      nodes.set("login", node);
      mounts.delete("login");
    }
    // The browser uses the exact same overlay lifecycle as directory browsing.
    // Injected router-only test hosts retain the original direct mount seam.
    if (state.current && state.current !== path) loginReturnPath = state.current;
    loginOpen = true;
    if(node && d.makeLoginOverlay) {
      if(!loginOverlay) loginOverlay=d.makeLoginOverlay(node,()=>{if(loginOpen)dismissLoginOverlay();});
      if(!loginOverlay.isOpen())loginOverlay.open(params?.trigger);
    } else {
      if (node && node.parentNode !== doc.body) doc.body.appendChild(node);
      if (node) node.addEventListener("click", onLoginMaskClick);
    }
    if (typeof lv.onEnter === "function") lv.onEnter(params || {});
    if (typeof lv.title === "string" && lv.title) doc.title = lv.title;
    state.current = path;
    // 导航高亮保持底层视图（版面未切换，对齐 2.1 登录卡盖在主界面上）
    if (onNav) { try { onNav(state.currentView, path); } catch (e) { /* 装饰性回调不阻塞路由 */ } }
  }

  function closeLoginOverlay() {
    if (!loginOpen) return;
    loginOpen = false;
    const lv = viewSet.login;
    if (lv && typeof lv.onLeave === "function") lv.onLeave();
    const ln = nodes.get("login");
    if (loginOverlay) {
      const previous=loginOverlay;
      loginOverlay=null;
      previous.close("route");
      const delay=win.matchMedia?.("(prefers-reduced-motion: reduce)").matches?0:440;
      setTimeout(()=>previous.destroy(),delay);
    } else if (ln) {
      ln.removeEventListener("click", onLoginMaskClick); // T19f-G 对称回收
      if (ln.parentNode) ln.parentNode.removeChild(ln);
    }
    // T19b：弹层关闭兜底补拉 me（登录成功/退出后侧栏 me-box 不失真）
    if (win.__t8me && typeof win.__t8me.sync === "function") {
      try { win.__t8me.sync(); } catch (e) { /* 同步刷新失败不阻塞路由 */ }
    }
  }

  async function render(name, params, path) {
    if (name === "login") return renderLogin(params, path);
    closeLoginOverlay();
    const token = ++navToken;
    const prev = state.currentView;
    let pn = null;
    if (prev && prev !== name) {
      const pv = viewSet[prev];
      if (pv && typeof pv.onLeave === "function") pv.onLeave();
      // T64：旧视图节点延迟到 swap 内摘除——期间 startViewTransition
      // 仍能拿到旧快照，无 VT 引擎时等价于原来的立即移除。
      pn = nodes.get(prev) || null;
    }
    const v = viewSet[name];
    if (!v || typeof v.mount !== "function") {
      throw new Error("[router] 视图模块缺失: " + name);
    }
    let node = nodes.get(name);
    if (!node) {
      // fix1 R2：慢异步 mount（T11+ 可能返回 Promise）期间同视图重入
      // （hashchange/快速导航）复用同一 in-flight Promise——每视图 mount
      // 至多并发一次；恢复时 navToken 已过期（已被切走）则丢弃结果且不写
      // 缓存（不污染），后续重进复用该 Promise 或重新 mount，视图侧无需关心。
      let pending = mounts.get(name);
      if (!pending) {
        pending = Promise.resolve(v.mount(host));
        mounts.set(name, pending);
      }
      const r = await pending;
      if (token !== navToken) return; // 并发导航竞态：放弃过期挂载（不缓存）
      node = r && r.nodeType ? r : null;
      nodes.set(name, node);
      mounts.delete(name);
    }
    // T64：视图替换走 startViewTransition（壳三段已命名，不参与交叉淡出）；
    // 无引擎时 runViewTransition 同步直切，再补一次 CSS 淡入（fill:backwards）。
    const swapView = function () {
      if (pn && pn.parentNode) pn.parentNode.removeChild(pn);
      if (host && node && node.parentNode !== host) host.appendChild(node);
      if (node?.querySelectorAll) applyTranslations(node);
    };
    const allowVT = allowsViewTransition(doc.documentElement);
    const vt = allowVT
      ? runViewTransition(doc, swapView)
      : (swapView(), null);
    // A wallpaper/liquid direct swap must be truly instant: a fade would start
    // at opacity 0 and read as another blank flash before the glass appears.
    if (!vt && allowVT && node && node.classList) fadeInView(node);
    if (typeof v.onEnter === "function") v.onEnter(params || {});
    if (typeof v.title === "string" && v.title) doc.title = v.title;
    // T64：路由复位属于读者授权的编程滚动，先给守卫开窗口，避免被当作
    // 布局位移还原到旧位置（守卫缺席时为空操作）。
    authorizeScrollReset(win);
    scroll.scrollTop = 0; // 滚动复位：每次进入视图均回到顶部（契约）
    state.current = path;
    state.currentView = name;
    if (onNav) { try { onNav(name, path); } catch (e) { /* 装饰性回调不阻塞路由 */ } }
  }

  function applyAddress(r, targetPath, replace) {
    const u = buildUrl({ mode: mode, path: r.path, extra: currentExtra() });
    if (mode === "history") {
      const st = { path: r.path };
      const isFallback = r.path !== targetPath; // 兜底/重定向：replace 语义
      if (replace || isFallback) historyApi.replaceState(st, "", u.pushUrl);
      else historyApi.pushState(st, "", u.pushUrl);
    } else {
      if (location.hash !== u) location.hash = u; // 触发 hashchange（已幂等防重）
    }
  }

  async function navigate(path, opts) {
    const r = resolve(routes, path);
    // 同路径幂等（force 除外：/login 重开需重跑 onEnter 收受控提示与连接复核）
    if (!(opts && opts.force) && r.path === path && path === state.current && state.currentView) return;
    applyAddress(r, path, !!(opts && opts.replace));
    // /login 携受控提示（2.1 showLoginCard(notice)）：opts.notice 直达 onEnter
    if (r.name === "login") {
      const params={notice:(opts && opts.notice)||""};
      if(opts?.accountId)params.accountId=opts.accountId;
      if(opts?.trigger)params.trigger=opts.trigger;
      await renderLogin(params, r.path);
      return;
    }
    await render(r.name, r.params, r.path);
  }

  function queueRender(path) {
    const t = ++navToken;
    Promise.resolve().then(async function () {
      if (t !== navToken) return;
      const r = resolve(routes, path);
      await render(r.name, r.params, r.path);
    });
  }

  function onPop(ev) {
    const st = ev && ev.state;
    const p = st && st.path ? st.path : location.pathname;
    queueRender(p);
  }
  function onHash() {
    const p = parseHash(location.hash);
    if (p.path === state.current) return; // navigate 已渲染（幂等防重）
    queueRender(p.path);
  }

  async function start() {
    if (mode === "history") win.addEventListener("popstate", onPop);
    else win.addEventListener("hashchange", onHash);
    let init;
    if (mode === "history") init = { path: location.pathname, extra: parseHash(location.hash).extra };
    else init = parseHash(location.hash);
    const r = resolve(routes, init.path);
    // 引导期归一：根路径/无效深链 → 默认路由；t= 等 token 参数保留；
    // 仅在内容确有差异时写入，避免多余历史/无谓 hashchange。
    const u = buildUrl({ mode: mode, path: r.path, extra: init.extra });
    if (mode === "history") {
      const cur0 = location.pathname;
      if (r.path !== cur0 || location.hash !== u.has) {
        historyApi.replaceState({ path: r.path }, "", u.pushUrl);
      }
    } else {
      if (location.hash !== u) location.hash = u;
    }
    await render(r.name, r.params, r.path);
  }

  return {
    get current() { return state.current; },
    mode: mode,
    navigate: navigate,
    start: start,
  };
}

// ============ ③ 外壳挂载（仅真实浏览器执行；node import 本文件时不触 DOM） ============

const NAV_ITEMS = [
  { name: "active", label: "下载中", ico: "⬇" },
  { name: "tasks", label: "任务库", ico: "◈" },
  { name: "new", label: "新建下载", ico: "＋" },
  { name: "settings", label: "设置", ico: "⚙" },
];

// 位移贴图（data: URI 内联 SVG，零网络请求）：
//   基底 rgb(128,128,128) = 零位移；左右边缘窄带 R 通道偏移 128±23
//   → feDisplacementMap scale 采样出内容向外/内挤压的折射观感；
//   G 恒 128（不做垂直位移），贴图 preserveAspectRatio=none 拉伸到胶囊 bbox。
function lensMapDataUri() {
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="48">' +
    '<rect width="120" height="48" fill="rgb(128,128,128)"/>' +
    '<rect x="0" width="22" height="48">' +
    '<linearGradient id="a" x1="0" x2="1">' +
    '<stop offset="0" stop-color="rgb(82,128,128)"/>' +
    '<stop offset="1" stop-color="rgb(128,128,128)"/>' +
    "</linearGradient></rect>" +
    '<rect x="0" width="22" height="48" fill="url(#a)"/>' +
    '<rect x="98" width="22" height="48">' +
    '<linearGradient id="b" x1="0" x2="1">' +
    '<stop offset="0" stop-color="rgb(128,128,128)"/>' +
    '<stop offset="1" stop-color="rgb(174,128,128)"/>' +
    "</linearGradient></rect>" +
    '<rect x="98" width="22" height="48" fill="url(#b)"/>' +
    "</svg>";
  return "data:image/svg+xml," + encodeURIComponent(svg);
}

const NAV_LINE_ICONS = {
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  tasks: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8m-8 6h6"/>',
  active: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>',
  new: '<path d="M12 5v14M5 12h14"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M10.42 4.57 10.56 2.91 13.44 2.91 13.58 4.57 16.14 5.63 17.41 4.56 19.44 6.59 18.37 7.86 19.43 10.42 21.09 10.56 21.09 13.44 19.43 13.58 18.37 16.14 19.44 17.41 17.41 19.44 16.14 18.37 13.58 19.43 13.44 21.09 10.56 21.09 10.42 19.43 7.86 18.37 6.59 19.44 4.56 17.41 5.63 16.14 4.57 13.58 2.91 13.44 2.91 10.56 4.57 10.42 5.63 7.86 4.56 6.59 6.59 4.56 7.86 5.63z"/>',
};
function navLineIcon(name) {
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
    NAV_LINE_ICONS[name] + '</svg>';
}

export function navLinkHtml(name, label, ico, shortLabel = name, variant = "") {
  const create = name === "new";
  const ariaKey = create ? "newTaskShort" : name;
  const textKey = create ? "newTaskShort" : shortLabel;
  const text = create ? t(textKey, "zh-CN") : label;
  const classes = "sh-nav-item" + (create ? " sh-new-task" : "") + (variant ? " " + variant : "");
  return '<a class="' + classes + '" data-nav="' + name + '" href="#" ' +
    'data-i18n-aria="' + ariaKey + '" aria-label="' + text +
    '"><span class="sh-nav-ico" aria-hidden="true">' + ico + '</span><span class="sh-nav-label" ' +
    'data-i18n="' + textKey + '">' + text + "</span></a>";
}

function drawerLink(it) {
  return navLinkHtml(it.name, it.label, navLineIcon(it.name));
}

// 侧底/抽屉脚 me-box（T19a 布局对标：2.1 index.html:91-111）：me 主体
// data-nav=login（委托开登录弹层）。Telegram 账号断开只放在设置页各自
// 账号行；壳层不再提供重复的登出动作。T19b：双实例共用类钩子（抽屉脚
// 同款承接，id 会撞重复故一律类选择器）。
// Account-list is the authoritative cached account snapshot, not the primary
// me() profile. Do not expose a full phone in navigation or invent online state.
export function navAccountRows(reply) {
  return loginView.accountOverviewRows(reply);
}

function meBoxHtml() {
  return  '<div class="sh-me" data-nav="login" data-account-id="main" role="button" tabindex="0" ' +
    'aria-label="账号与登录" data-i18n-aria="account">' +
    '<div class="sh-me-avatar" aria-hidden="true"></div>' +
    '<div class="sh-me-meta"><div class="sh-me-name" data-i18n="signedOut">未登录</div>' +
    '<div class="sh-me-user"></div></div></div>';
}

function recentTaskSection() {
  return '<section class="sh-drawer-recent sh-side-recent" aria-labelledby="sh-side-recent-label">' +
    '<p class="sh-drawer-caption" id="sh-side-recent-label" data-i18n="recent">最近任务</p>' +
    '<p class="sh-drawer-task-note" id="sh-side-task-note" role="status" hidden></p>' +
    '<ul id="sh-side-task-list" class="sh-drawer-task-list"></ul></section>';
}

function buildShellDom() {
  const root = document.createElement("div");
  root.id = "sh-root";
  const sideNav = NAV_ITEMS.filter(it => it.name === "active" || it.name === "tasks").map(drawerLink).join("");
  const actions = NAV_ITEMS.filter(it => it.name === "new" || it.name === "settings").map(drawerLink).join("");
  // 手机悬浮底栏五槽（对齐参考图形态）：菜单（开抽屉）+ 四页签（含中央 FAB 化“新建”）。
  // IA 承接：旧壳侧栏四页签 active/tasks/new/settings + 侧底 me-box（登录）→
  // 四槽页签 + ☰ 抽屉（含登录/账号区）；登录不进底栏（模态态路由，T11 实现）。
  const barItems =
    '<button class="sh-bar-menu" id="sh-burger" type="button" aria-label="打开导航菜单" data-i18n-aria="openNav" ' +
    'aria-haspopup="dialog" aria-controls="sh-side" aria-expanded="false">' + navLineIcon("menu") + "</button>" +
    navLinkHtml("tasks", "任务库", navLineIcon("tasks"), "phoneTasks") +
    navLinkHtml("new", "", navLineIcon("new"), "newTaskShort", "sh-bar-fab") +
    navLinkHtml("active", "下载中", navLineIcon("active"), "phoneActive") +
    navLinkHtml("settings", "设置", navLineIcon("settings"));
  root.innerHTML =
    // 液态玻璃折射滤镜 defs：仅新壳 DOM 存在；旧壳（开关关）零出现。
    '<svg class="sh-svgdefs" width="0" height="0" aria-hidden="true" focusable="false">' +
    '<defs><filter id="t8-lens" x="-10%" y="-10%" width="120%" height="120%" ' +
    'color-interpolation-filters="sRGB">' +
    '<feImage href="' + lensMapDataUri() + '" x="0" y="0" width="100%" height="100%" ' +
    'preserveAspectRatio="none" result="map"/>' +
    '<feDisplacementMap in="SourceGraphic" in2="map" scale="46" ' +
    'xChannelSelector="R" yChannelSelector="G"/>' +
    "</filter></defs></svg>" +
    // One sidebar component. Only the mobile bottom bar has its own shortcuts.
    '<div class="sh-drawer-mask" id="sh-drawer-mask" aria-hidden="true"></div>' +
    '<aside class="sh-side" id="sh-side" aria-label="主导航" data-i18n-aria="mainNav">' +
    '<span class="sh-drawer-optics" aria-hidden="true"></span>' +
    '<div class="sh-brand sh-drawer-head"><span class="sh-logo" aria-hidden="true" data-xian-brand>TG</span>' +
    '<span class="sh-brand-name" data-i18n="brand">视频下载器</span>' +
    '<button class="sh-rail-menu" id="sh-rail-menu" type="button" aria-label="展开导航" data-i18n-aria="expandNav" ' +
    'aria-haspopup="dialog" aria-controls="sh-side" aria-expanded="false">' +
    '<span class="sh-rail-expand">' + navLineIcon("menu") + '</span>' +
    '<span class="sh-rail-collapse">' + navLineIcon("close") + '</span></button>' +
    '<button class="sh-drawer-close" id="sh-drawer-close" type="button" aria-label="关闭导航" data-i18n-aria="closeNav">' +
    navLineIcon("close") + '</button></div>' +
    '<div class="sh-side-body sh-drawer-scroll">' +
    '<nav class="sh-side-nav sh-drawer-nav" aria-label="下载导航" data-i18n-aria="downloadNav">' + sideNav + "</nav>" +
    recentTaskSection() +
    '<section class="sh-side-foot sh-drawer-account" aria-label="Telegram 账号" data-i18n-aria="telegramAccount">' +
    '<p class="sh-drawer-caption" data-i18n="telegramAccount">Telegram 账号</p>' + meBoxHtml() + '<div class="sh-me-alternates" aria-live="polite" hidden></div></section></div>' +
    '<nav class="sh-side-actions sh-drawer-foot" aria-label="快捷操作" data-i18n-aria="shortNav">' + actions + '</nav>' +
    "</aside>" +
    // 主内容（视图宿主）；guest-bar/boot-err 置顶（对齐 2.1 .main 首子：
    // 旧壳 index.html:117-119 guest-bar 在 #sheet 前、随内容滚动）
    '<main class="sh-main"><div class="sh-scroll" id="sh-scroll">' +
    '<div class="sh-guestbar" id="sh-guestbar" tabindex="0" hidden></div>' +
    '<div class="sh-booterr" id="sh-booterr" hidden></div>' +
    '<div class="sh-viewhost" id="sh-viewhost"></div>' +
    "</div></main>" +
    // 手机悬浮液态玻璃底栏（<640）
    '<nav class="sh-bottombar" aria-label="底部导航" data-i18n-aria="bottomNav">' +
    '<div class="sh-lens" aria-hidden="true"><div class="sh-lens-content" id="sh-lens-content"></div></div>' +
    '<div class="sh-bar-mat" aria-hidden="true"></div>' +
    '<div class="sh-bar-thumb" aria-hidden="true"></div>' +
    barItems +
    "</nav>" +
    // T19f-B 全局下载悬浮卡宿主（2.1 #job-progress-host 新壳等价物；逻辑在
    // jobdock.js，样式在 shell.css §T19f-B；sh- 前缀避开旧壳隐藏名单）
    '<div class="sh-jobdock" id="sh-jobdock"></div>';
  return root;
}

let booted = false;

export async function boot() {
  if (booted) return; // 幂等
  booted = true;
  const doc = document;
  const win = window;

  // Resolve stylesheet URLs alongside this module so the release namespace
  // is retained when the app runs over HTTP (and previews still work).
  ["login", "new", "active", "tasks", "settings", "editor", "xian", "stage"].forEach(function (n) {
    const l = doc.createElement("link");
    l.rel = "stylesheet";
    l.href = new URL("../css/views/" + n + ".css", import.meta.url).href;
    doc.head.appendChild(l);
  });
  // T10 组件库样式（t8_contract.md §7 R4-① 预授权的同型引导；随新壳
  // 引导装载）
  const uiCss = doc.createElement("link");
  uiCss.rel = "stylesheet";
  uiCss.href = new URL("../css/ui.css", import.meta.url).href;
  doc.head.appendChild(uiCss);
  // TVG Glass System: unified nav/panel/overlay/inset material. Loaded after
  // the dynamic view styles so component geometry remains unchanged.
  const glassSystem = doc.createElement("link");
  glassSystem.rel = "stylesheet";
  glassSystem.href = new URL("../css/glass-system.css", import.meta.url).href;
  doc.head.appendChild(glassSystem);

  // —— 视觉底层三件套（对齐 2.1 旧壳 style.css:49-126）——
  // #sh-backdrop（液态玻璃背景图层）/ .sh-ambient（静态暗亮光斑）/
  // #sh-frost（霜层面）；样式在 shell.css §0b。层元素由本壳自建（index.html
  // 零改动，WC-4a 冻结保持绿）。
  const backdropEl = doc.createElement("div");
  backdropEl.id = "sh-backdrop";
  const ambientEl = doc.createElement("div");
  ambientEl.className = "sh-ambient";
  ambientEl.setAttribute("aria-hidden", "true");
  ambientEl.innerHTML = '<div class="sh-blob sh-b1"></div><div class="sh-blob sh-b2"></div>';
  const frostEl = doc.createElement("div");
  frostEl.id = "sh-frost";
  frostEl.setAttribute("aria-hidden", "true");
  doc.body.appendChild(backdropEl);
  doc.body.appendChild(ambientEl);
  doc.body.appendChild(frostEl);
  const root = buildShellDom();
  // These two stable surfaces own every optical pseudo-element. The dock
  // mounts its children later. Keep each changing URL out of the list tree.
  const opticalSurfaces = [
    root.querySelector(".sh-drawer-optics"),
    root.querySelector("#sh-jobdock"),
  ].filter(Boolean);

  // bridge.js:85-92 _setBackdrop → window._setBackdrop 消费方（2.1
  // app.js:2546-2548 同口径：写背景图；空串清图）
  // T19d 亮底可见度自适应：液态玻璃背景是窗口后方实时捕获帧（gui.py
  // :2504 data:image/jpeg），亮捕获上 2.1 的浅墨文字几乎不可见。这里
  // 采样背景帧亮度挂 html[data-lum]，tokens.css §7 亮底换浅色墨+亮玻璃面。
  // 节流 1.5s（捕获 5fps 推帧，逐帧采样纯浪费）；统一阈值 140/255
  // （归一化 0.55）；中间亮度按 bright/dark 就近归类，避免中间带回落到实底。
  const lumCv = doc.createElement("canvas");
  lumCv.width = 12;
  lumCv.height = 8;
  const lumCtx = lumCv.getContext("2d", { willReadFrequently: true });
  let lumLast = 0;
  function lumSample(url, complete) {
    try {
      const img = new Image();
      img.onload = function () {
        try {
          lumCtx.drawImage(img, 0, 0, lumCv.width, lumCv.height);
          const d = lumCtx.getImageData(0, 0, lumCv.width, lumCv.height).data;
          let sum = 0;
          for (let i = 0; i < d.length; i += 4) {
            sum += 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
          }
          complete(sum / (d.length / 4));
        } catch (e) { complete(null); }
      };
      img.onerror = function () { complete(null); };
      img.src = url;
    } catch (e) { complete(null); }
  }
  // Both liquid and the daily-wallpaper theme put an arbitrary image behind
  // the text, so both need the same brightness switch. Liquid re-samples on a
  // 1.5s throttle because its frame changes continuously; a wallpaper image is
  // static, so it is sampled once per distinct URL.
  let lumLastUrl = "";
  function themeNeedsLum() {
    const de = doc.documentElement;
    return de.classList.contains("liquid")
      || de.getAttribute("data-theme") === "wallpaper";
  }
  function paintLum(tone) {
    const de = doc.documentElement;
    if (!tone) { de.removeAttribute("data-lum"); return; }
    if (de.getAttribute("data-lum") !== tone) de.setAttribute("data-lum", tone);
  }
  function setLum(value) {
    const tone = wallpaperTone(value);
    if (!tone) return false;
    paintLum(tone);
    return true;
  }
  const staticTone = createWallpaperTone({paint: paintLum, decode: lumSample});
  let liquidGeneration = 0;
  let lastWallpaperUrl = "";
  // 壁纸换图后卡片材质会留下「第一帧」的合成接缝：backdrop-filter 的模糊面
  // 仍按旧背景栅格化，卡片左缘会多出一条 10px 亮带，直到下一次重绘才消失
  // （用户实测：刷新一下就没、重启又有）。这里在壁纸图解码完成后，用两帧
  // 关掉玻璃模糊强制重栅格化，再把材质开回来——肉眼无感，接缝不残留。
  function forceGlassRepaint() {
    const de = doc.documentElement;
    if (!de || !de.classList) return;
    de.classList.add("mat-repaint");
    const clear = function () { de.classList.remove("mat-repaint"); };
    if (typeof win.requestAnimationFrame === "function") {
      win.requestAnimationFrame(function () { win.requestAnimationFrame(clear); });
    } else {
      setTimeout(clear, 32);
    }
  }
  function repaintAfterImage(url) {
    if (!url) return;
    try {
      const img = new win.Image();
      img.onload = forceGlassRepaint;
      img.onerror = forceGlassRepaint;
      img.src = url;
      if (typeof img.decode === "function") {
        img.decode().then(forceGlassRepaint, function () { forceGlassRepaint(); });
      }
    } catch (e) { forceGlassRepaint(); }
  }
  let wallpaperMaterial = null;
  win._setBackdrop = function (url, backendLum) {
    // Only the active source may supply an image. Clearing is also used
    // during bootstrap, before the next material has been selected.
    const isWallpaperAsset = typeof url === "string" && /\/wallpaper\//.test(url);
    const html = doc.documentElement;
    if (url && (isWallpaperAsset ? html.getAttribute("data-theme") !== "wallpaper"
                                 : !html.classList.contains("liquid"))) return;
    const nextImage = url ? 'url("' + url + '")' : "";
    if (backdropEl.style.backgroundImage !== nextImage) {
      backdropEl.style.backgroundImage = nextImage;
      const opticsImage = backdropEl.style.backgroundImage;
      for (const surface of opticalSurfaces) {
        if (opticsImage) surface.style.setProperty("--sh-optical-source", opticsImage);
        else surface.style.removeProperty("--sh-optical-source");
      }
    }
    if (isWallpaperAsset) {
      ++liquidGeneration;
      if (url !== lastWallpaperUrl) {
        lastWallpaperUrl = url;
        repaintAfterImage(url);
      }
      staticTone.select(url, backendLum);
      if (wallpaperMaterial) wallpaperMaterial(url);
      return;
    }
    lastWallpaperUrl = "";
    staticTone.reset();
    if (wallpaperMaterial) wallpaperMaterial("");
    if (!url || !themeNeedsLum()) {
      ++liquidGeneration;
      paintLum(null);
      lumLastUrl = "";
      lumLast = 0;
      return;
    }
    // Liquid capture retains the previous valid color during throttling.
    if (setLum(backendLum)) {
      ++liquidGeneration;
      lumLastUrl = url;
      lumLast = Date.now();
      return;
    }
    const now = Date.now();
    if (url === lumLastUrl || now - lumLast < 1500) return;
    lumLastUrl = url;
    lumLast = now;
    const ticket = ++liquidGeneration;
    lumSample(url, value => {
      if (ticket === liquidGeneration && doc.documentElement.classList.contains("liquid")) setLum(value);
    });
  };

  // 主题镜像（对齐 2.1 app.js:2551-2562 applyAppearance）：localStorage.appearance
  // 同一数据源（后端配置为准、这里仅镜像）。Host mode is authoritative:
  // a Windows browser pointed at the container must not inherit desktop-only
  // capabilities merely because its UA contains "Windows".
  let wallpaperPending = false;
  function applyAppearance(mode) {
    const headless = String(win.__TVG_HOST_MODE || "") === "headless";
    const eff = (mode === "liquid" && headless) ? "dark" : mode;
    const isBing = eff === "bing";
    const sameMaterial =
      (eff === "liquid" && doc.documentElement.classList.contains("liquid"))
      || (isBing && doc.documentElement.getAttribute("data-theme") === "wallpaper");
    // Drop the previous image and luminance class before selecting the next
    // material. Bing -> liquid otherwise leaves the old wallpaper visible
    // until capture succeeds (and forever if capture never arrives).
    if (!sameMaterial) doc.documentElement.removeAttribute("data-lum");
    if (!sameMaterial) win._setBackdrop("");
    // wallpaper 主题沿用暗色令牌，data-theme 只用来选中壁纸图层
    doc.documentElement.setAttribute(
      "data-theme", isBing ? "wallpaper" : (eff === "light" ? "light" : "dark"));
    doc.documentElement.classList.toggle("liquid", eff === "liquid");
    if (isBing) wallpaperPending = true;   // 图层尚未建，稍后再拉图
  }
  let startupMode = doc.documentElement.getAttribute("data-start-appearance");
  if (!startupMode) {
    try { startupMode = win.localStorage.getItem("appearance"); }
    catch (e) { /* Local storage can be disabled. */ }
  }
  applyAppearance((startupMode || "dark").toLowerCase());

  let routeTitle = "";
  function updateShellLanguage() {
    const language = activeLanguage();
    doc.documentElement.lang = language;
    applyTranslations(root, language);
    doc.querySelectorAll(".u-toaster").forEach(host => applyTranslations(host, language));
    doc.title = routeTitle ? t(routeTitle, language) + " - " + t("app", language) : t("app", language);
  }
  // Set the first track width before mounting. Starting a wide shell on
  // the 72px rail wraps its labels until the first width transition ends.
  // Later viewport changes still animate through the same breakpoints.
  const mqBar = win.matchMedia("(max-width: 639.98px)");
  const mqRail = win.matchMedia("(min-width: 640px) and (max-width: 1023.98px)");
  const railEl = root.querySelector("#sh-side");
  function setShellForm() {
    const f = mqBar.matches ? "bar" : (mqRail.matches ? "rail" : "side");
    root.setAttribute("data-shell-form", f);
    return f;
  }
  syncSideForm(setShellForm());
  doc.body.appendChild(root);
  // The trusted native SMB panel still owns its own form, credentials and
  // dismissal. Mirror its open/close visually without adding a web RPC.
  const smbScrim=doc.createElement("div");
  smbScrim.className="u-overlay-mask sh-native-smb-scrim";
  smbScrim.setAttribute("aria-hidden","true");
  doc.body.appendChild(smbScrim);
  win.addEventListener("tg:smb_panel_opened",()=>smbScrim.classList.add("is-open"));
  win.addEventListener("tg:smb_profiles_changed",()=>smbScrim.classList.remove("is-open"));
  updateShellLanguage();
  function refreshLocale() {
    updateShellLanguage();
    if (win.__t8me?.renderAlternates) win.__t8me.renderAlternates();
    for (const view of Object.values(views)) {
      if (typeof view.onLanguageChange === "function") {
        try { view.onLanguageChange(); } catch (e) { console.warn("Could not update view labels", e); }
      }
    }
  }
  subscribeLanguage(refreshLocale);
  win.addEventListener("languagechange", refreshLocale);
  wallpaperMaterial = installWallpaperMaterial(win, doc, backdropEl);
  // 壁纸主题的图片依赖 #sh-backdrop，必须在壳 DOM 之后才拉取
  if (wallpaperPending) {
    wallpaperPending = false;
    // settings.js is already imported statically above; no need to re-import.
    Promise.resolve()
      .then(function () { return settingsView.applyBingBackdrop(); })
      .catch(function () { /* 拉不到就保持暗色遮罩 */ });
  }
  // T19f-B 全局下载悬浮卡（右下角通用作业进度浮层）随壳挂载
  mountJobDock();

  // —— 能力降级三档（FR-22/NFR-8；v22degrade=1 为测试钩子模拟不支持环境）——
  // noLens：无 SVG 滤镜能力/模拟降级 → 关折射，保材质；
  // noFrost：无 backdrop-filter/模拟降级 → 不透明实色 nav 面（tokens --raw-solid）。
  const cs = win.CSS;
  const supportsBackdrop = !!(cs && (cs.supports("backdrop-filter", "blur(1px)") ||
    cs.supports("-webkit-backdrop-filter", "blur(1px)")));
  const forcedDegrade = /[?&#]v22degrade=1/.test(win.location.href);
  // 底栏折射层 = 滚动内容快照 + feDisplacementMap。切视图时快照滞后，会把上一页
  // 的文字残留在底栏里（用户实测「切换时出现别处文字」）；并且它是全栏滤镜面，
  // 在 Adreno 上很吃 GPU。默认关闭折射，材质（底色/描边/高光/投影）保持不变。
  const noLens = true;
  const noFrost = forcedDegrade || !supportsBackdrop;
  if (noLens) root.setAttribute("data-v22-nolens", "on");
  if (noFrost) root.setAttribute("data-v22-nofrost", "on");
  const reducedMotion = !!(win.matchMedia && win.matchMedia("(prefers-reduced-motion: reduce)").matches);
  if (reducedMotion) root.setAttribute("data-v22-rm", "on");

  // T65 弦：统一侧栏的品牌位与全局状态同源。
  // 构造失败保留原文字徽标——降级不白屏、不报错。
  root.querySelectorAll("[data-xian-brand]").forEach(function (host) {
    host.textContent = "";
    if (!mountXian(host, {
      size: 30, state: "idle", reduced: reducedMotion, win: win, doc: doc, decorative: true,
    })) host.textContent = "TG";
  });

  // —— 断点形态：matchMedia 订阅，旋转/拖窗实时切换（不刷新页面）——
  function syncForm() {
    const previous = root.getAttribute("data-shell-form");
    const f = setShellForm();
    if (previous && previous !== f) {
      closeDrawer();
      closeRail({ breakpoint: true });
    }
    syncSideForm(f);
    if (f === "side") refreshSideRecent();
    else if (sideRecentVisible) {
      sideRecentVisible = false;
      sideRecent.close();
    }
    refreshLens();
  }
  if (mqBar.addEventListener) mqBar.addEventListener("change", syncForm);
  if (mqRail.addEventListener) mqRail.addEventListener("change", syncForm);
  else { mqBar.addListener(syncForm); mqRail.addListener(syncForm); } // 老 webview 兼容
  // （首次 syncForm 调用延后到装配完成，见「—— 折射层 ——」块之后）

  // 键盘防遮挡（FR-23 布局级保证，注释即证据）：
  // 虚拟键盘弹出 → visualViewport 高度显著小于窗口 → 隐藏悬浮底栏
  // （连同折射层），避免遮挡输入框与系统候选条；收起自动恢复。
  if (win.visualViewport) {
    win.visualViewport.addEventListener("resize", function () {
      const kbdOn = win.visualViewport.height < win.innerHeight * 0.8;
      root.setAttribute("data-v22-kbd", kbdOn ? "on" : "off");
    });
  }

  // —— 隐藏时暂停动画（GPU 占用优化）——
  // 窗口切后台/最小化后，CSS 无限动画（脉冲、漂移、indeterminate）仍在推进，
  // 属于纯浪费的合成开销。给 <html> 挂 app-hidden，shell.css 末尾统一
  // animation-play-state: paused；恢复可见时移除，动画从原进度继续。
  function syncAppHidden() {
    const de = doc.documentElement;
    if (de && de.classList) de.classList.toggle("app-hidden", !!doc.hidden);
  }
  if (typeof doc.addEventListener === "function") {
    doc.addEventListener("visibilitychange", syncAppHidden);
  }
  syncAppHidden();

  // —— 折射层（滚动内容快照 + feDisplacementMap，自写实现）——
  const scrollEl = doc.getElementById("sh-scroll");
  // T64：读者滚动守卫挂主滚动容器——只有读者输入窗口内的滚动被采信，
  // 编程/布局/焦点三类滚动一律还原（点击后控件仍留在指针下）。
  try {
    const guard = createScrollGuard({ win: win, doc: doc });
    if (scrollEl) guard.attach(scrollEl);
    win.__t8ScrollGuard = guard;  // 浏览器级断言探针（只读）
  } catch (e) { /* 守卫异常不阻塞启动 */ }
  markStill(root, reducedMotion);  // reduced-motion：抑制弹簧滑行，终态保留
  const lensContent = doc.getElementById("sh-lens-content");
  const lensEl = root.querySelector(".sh-lens");
  let lensW = 0;
  function refreshLens() {
    if (!lensContent || noLens || reducedMotion) return;
    // 仅手机底栏形态启用；桌面/平板侧面导航无折射面（恒定 1 个滤镜面）
    if (root.getAttribute("data-shell-form") !== "bar") { lensContent.innerHTML = ""; return; }
    // 内容快照：路由渲染完成后重建（滚动中不重建，仅同步 transform）
    lensContent.innerHTML = scrollEl.innerHTML;
    lensW = scrollEl.getBoundingClientRect().width;
    lensContent.style.width = lensW + "px";
    syncLensTransform();
  }
  function syncLensTransform() {
    if (!lensContent || !lensContent.firstChild) return;
    const sc = scrollEl.getBoundingClientRect();
    const ln = lensEl.getBoundingClientRect();
    // 位移采样节流：scroll listener passive + rAF 合帧（见下），每帧至多一次；
    // transform 走合成器，不触发布局/重绘，不重复读 DOM。
    lensContent.style.transform =
      "translate(" + (sc.left - ln.left) + "px," + (sc.top - ln.top - scrollEl.scrollTop) + "px)";
  }
  let lensRaf = 0;
  scrollEl.addEventListener("scroll", function () {
    if (lensRaf || reducedMotion || noLens) return;
    lensRaf = win.requestAnimationFrame(function () { lensRaf = 0; syncLensTransform(); });
  }, { passive: true });

  // —— One responsive sidebar; the phone bottom bar just acts as its opener ——
  const maskEl = doc.getElementById("sh-drawer-mask");
  const phoneMenu = doc.getElementById("sh-burger");
  const drawerEl = railEl;
  const railMenu = doc.getElementById("sh-rail-menu");
  const drawerClose = doc.getElementById("sh-drawer-close");
  let recentSelection = 0;
  async function showRecentTask(taskId, active = false) {
    const selection = ++recentSelection;
    closeDrawer();
    closeRail();
    if (active) {
      await router.navigate("/active");
      const isCurrent = () => selection === recentSelection && router.current === "/active";
      if (isCurrent()) activeView.requestRecentTaskJump(taskId, isCurrent);
      return;
    }
    await router.navigate("/tasks");
    const isCurrent = () => selection === recentSelection && router.current === "/tasks";
    if (isCurrent()) await tasksView.openSheet(taskId, isCurrent);
  }
  const sideRecent = mountDrawerRecent({
    doc,
    list: doc.getElementById("sh-side-task-list"),
    note: doc.getElementById("sh-side-task-note"),
    read: tasksView.readTaskSummaries,
    select: showRecentTask,
  });
  let sideRecentVisible = false;
  let lastSideRead = -Infinity;
  // The task library already reads summaries; reuse them instead of polling chrome.
  win.addEventListener("tg:task_summaries", ev => {
    if (!Array.isArray(ev.detail)) return;
    sideRecent.acceptSummaries(ev.detail);
    lastSideRead = Date.now();
  });
  let sideRecentDirty = false;
  let sideRecentRefreshTimer = null;
  // Refresh visible chrome after real job changes without polling task summaries.
  function refreshSideRecent(reopened = false) {
    if (root.getAttribute("data-shell-form") !== "side" && !railIsOpen() && !drawerEl.classList.contains("open")) return;
    const now = Date.now();
    if (!sideRecentDirty && sideRecentVisible && (!reopened || now - lastSideRead < 5000)) return;
    const preserve = sideRecentDirty || Number.isFinite(lastSideRead);
    sideRecentDirty = false;
    sideRecentVisible = true;
    lastSideRead = now;
    sideRecent.open({ preserve });
  }
  win.addEventListener("tg:job_update", function (ev) {
    if (activeView.classifyDownloadJob(ev.detail).kind !== "refresh") return;
    sideRecentDirty = true;
    if (sideRecentRefreshTimer !== null) return;
    sideRecentRefreshTimer = win.setTimeout(function () {
      sideRecentRefreshTimer = null;
      refreshSideRecent();
    }, 120);
  });
  function syncSideForm(form) {
    const phone = form === "bar";
    railEl.classList.toggle("sh-drawer", phone);
    if (phone && !railEl.classList.contains("open")) {
      railEl.setAttribute("inert", "");
      railEl.setAttribute("aria-hidden", "true");
    } else if (!phone) {
      railEl.removeAttribute("inert");
      railEl.removeAttribute("aria-hidden");
    }
  }
  function openDrawer() {
    recentSelection++;
    drawerEl.removeAttribute("inert");
    drawerEl.setAttribute("aria-hidden", "false");
    drawerEl.setAttribute("role", "dialog");
    drawerEl.setAttribute("aria-modal", "true");
    drawerEl.classList.add("open");
    maskEl.classList.add("open");
    phoneMenu.setAttribute("aria-expanded", "true");
    drawerClose.focus({ preventScroll: true });
    refreshSideRecent(true);
  }
  function closeDrawer() {
    if (!drawerEl.classList.contains("open")) return;
    if (drawerEl.contains(doc.activeElement)) {
      const next = phoneMenu.getClientRects().length ? phoneMenu :
        railMenu.getClientRects().length ? railMenu : railEl.querySelector(".sh-nav-item.is-active, .sh-nav-item");
      next?.focus({ preventScroll: true });
    }
    drawerEl.setAttribute("inert", "");
    drawerEl.setAttribute("aria-hidden", "true");
    drawerEl.removeAttribute("role");
    drawerEl.removeAttribute("aria-modal");
    drawerEl.classList.remove("open");
    maskEl.classList.remove("open");
    phoneMenu.setAttribute("aria-expanded", "false");
  }
  function railIsOpen() { return root.hasAttribute("data-rail-open"); }
  function openRail() {
    root.setAttribute("data-rail-open", "");
    railEl.setAttribute("role", "dialog");
    railEl.setAttribute("aria-modal", "true");
    railMenu.setAttribute("aria-expanded", "true");
    railMenu.setAttribute("data-i18n-aria", "collapseNav");
    railMenu.setAttribute("aria-label", t("collapseNav"));
    maskEl.classList.add("open");
    refreshSideRecent(true);
  }
  function closeRail({ breakpoint = false } = {}) {
    if (!railIsOpen()) return;
    const containsFocus = railEl.contains(doc.activeElement);
    root.removeAttribute("data-rail-open");
    railEl.removeAttribute("role");
    railEl.removeAttribute("aria-modal");
    railMenu.setAttribute("aria-expanded", "false");
    railMenu.setAttribute("data-i18n-aria", "expandNav");
    railMenu.setAttribute("aria-label", t("expandNav"));
    maskEl.classList.remove("open");
    if (!containsFocus) return;
    const form = root.getAttribute("data-shell-form");
    if (form === "side" && breakpoint && doc.activeElement !== railMenu) return;
    const next = form === "bar" ? phoneMenu : form === "rail" ? railMenu :
      railEl.querySelector(".sh-nav-item.is-active, .sh-nav-item");
    next?.focus({ preventScroll: true });
  }
  phoneMenu.addEventListener("click", () => {
    if (drawerEl.classList.contains("open")) closeDrawer();
    else openDrawer();
  });
  railMenu.addEventListener("click", () => {
    if (railIsOpen()) closeRail();
    else openRail();
  });
  maskEl.addEventListener("click", () => {
    if (railIsOpen()) closeRail();
    else closeDrawer();
  });
  drawerClose.addEventListener("click", closeDrawer);
  // A genuine tap on bare glass dismisses the modal sidebar, not its content
  // or a gesture that happens to end over blank space.
  const sidebarBlank = target => target === railEl || target?.matches?.(
    ".sh-brand, .sh-side-body, .sh-side-recent, .sh-side-actions"
  );
  let blankPress = null;
  const cancelBlankPress = () => { blankPress = null; };
  railEl.addEventListener("pointerdown", e => {
    if (!e.isPrimary || e.button !== 0 ||
        (!railIsOpen() && !drawerEl.classList.contains("open")) ||
        !sidebarBlank(e.target)) return cancelBlankPress();
    blankPress = { pointerId: e.pointerId, x: e.clientX, y: e.clientY };
  });
  railEl.addEventListener("pointermove", e => {
    if (blankPress?.pointerId === e.pointerId &&
        Math.hypot(e.clientX - blankPress.x, e.clientY - blankPress.y) >= 8) cancelBlankPress();
  });
  railEl.addEventListener("pointercancel", cancelBlankPress);
  railEl.addEventListener("scroll", cancelBlankPress, true);
  railEl.addEventListener("click", e => {
    const press = blankPress;
    cancelBlankPress();
    if (!press || e.detail === 0 || !sidebarBlank(e.target) || e.defaultPrevented ||
        Math.hypot(e.clientX - press.x, e.clientY - press.y) >= 8 ||
        win.getSelection?.()?.isCollapsed === false) return;
    if (railIsOpen()) closeRail();
    else closeDrawer();
  });

  doc.addEventListener("keydown", function (e) {
    const activePanel = railIsOpen() ? railEl : drawerEl.classList.contains("open") ? drawerEl : null;
    if (!activePanel || e.defaultPrevented) return;
    if (e.key === "Escape") {
      e.preventDefault();
      if (railIsOpen()) closeRail();
      else closeDrawer();
    } else if (e.key === "Tab") {
      const controls = Array.from(activePanel.querySelectorAll(
        "a[href], button:not([disabled]), [tabindex='0']"
      )).filter(el => !el.hidden && el.getClientRects().length > 0);
      if (!controls.length) return;
      const index = controls.indexOf(doc.activeElement);
      if (index < 0 || (e.shiftKey ? index === 0 : index === controls.length - 1)) {
        e.preventDefault();
        controls[e.shiftKey ? controls.length - 1 : 0].focus();
      }
    }
  });

  // 首次断点形态同步（syncForm 依赖 closeDrawer/refreshLens；其内部引用的
  // drawerEl/lensContent 等 const 至此全部就绪，避免 TDZ）
  syncForm();

  // —— 导航点击（委托：侧栏/窄栏/底栏/抽屉全部 data-nav）——
  function navHref(name) {
    const routePath = name === "editor" ? "/task/-/edit" : "/" + name;
    const u = router.mode === "history" ? routePath : buildUrl({ mode: "hash", path: routePath, extra: parseHash(win.location.hash).extra });
    return u;
  }
  function refreshNav(name) {
    root.querySelectorAll("[data-nav]").forEach(function (el) {
      const nm = el.getAttribute("data-nav");
      el.classList.toggle("is-active", nm === name);
      if (el.tagName === "A") {
        if (nm === name) el.setAttribute("aria-current", "page");
        else el.removeAttribute("aria-current");
      }
      el.setAttribute("href", String(navHref(nm)));
    });
    root.setAttribute("data-bar-page", name);
  }

  const router = createRouter({
    // 模式由 resolveMode 统一解析（fix1 R1）：产品默认恒 hash；history 仅
    // 注入面（seam）。测试钩子已随 T18 翻版清理。
    mode: "auto",
    history: win.history,
    location: win.location,
    doc: doc,
    win: win,
    scroll: scrollEl,
    host: doc.getElementById("sh-viewhost"),
    views: views,
    makeLoginOverlay(node,onClose) {
      const overlay=createOverlay({content:node,ariaLabel:t("account"),onClose});
      overlay.el.classList.add("lg-shared-overlay");
      doc.body.appendChild(overlay.el);
      return overlay;
    },
    onNav: function (name, path) {
      routeTitle = path === "/login" ? "login" : name;
      updateShellLanguage();
      refreshNav(name);
      refreshSideRecent();
      refreshLens();
      closeDrawer();
      closeRail();
    },
  });
  win.__t8router = router; // TR-8.1 浏览器级断言探针（只读）
  // TR-8.2 探针：折射快照手动刷新（测试注入伪列表后重建快照用），只读调试性质
  win.__t8shell = { refreshLens: refreshLens };

  // —— 导航点击委托（侧栏/窄栏/底栏/抽屉所有 data-nav 元素统一于此；
  //    href 由 refreshNav 维护，仅供语义/中键，点击一律 preventDefault 同页导航）——
  root.addEventListener("click", function (e) {
    const t = e.target && e.target.closest ? e.target.closest("[data-nav]") : null;
    if (!t) return;
    e.preventDefault();
    const nm = t.getAttribute("data-nav");
    recentSelection++;
    if(t.dataset.accountId) router.navigate("/login",{force:true,accountId:t.dataset.accountId,trigger:t});
    else router.navigate(nm === "editor" ? "/task/-/edit" : "/" + nm);
  });

  await router.start();

  // —— 启动登录态提示（对齐 2.1 bootLogin/bootConnect：旧壳 app.js:188-272）——
  // 主壳先可见 → guest-bar 显中性「正在连接 Telegram…」不可点 → connect()
  // 按 stage 分流：就绪隐藏条 / 未登录开登录弹层（卡内步骤由 login onEnter
  // 复核定）/ 网络错·超时·busy 留壳内转「未登录 · 点此重试」+ 非阻断小字
  //（#boot-err，app.js:274-284）。点击条 = 开登录弹层（app.js:312-316）。
  const guestBar = doc.getElementById("sh-guestbar");
  const bootErr = doc.getElementById("sh-booterr");
  let booting = false;
  let guestPollId = null;
  let guestPollBusy = false;
  let guestRecoveryOnly = false;

  function guestBarShow(text) {
    if (!guestBar) return;
    const label = text === "未登录 · 点此重试" ? "skydiveUi70" : "skydiveUi69";
    guestBar.setAttribute("data-i18n", label);
    guestBar.textContent = t(label);
    guestBar.hidden = false;
  }
  function guestBarHide() {
    if (guestBar) guestBar.hidden = true;
    guestBarBootOff();
    guestPollStop();
    guestRecoveryOnly = false;
    bootErrShow("");
  }
  function guestBarBootOn() {
    if (!guestBar) return;
    booting = true;
    guestBar.setAttribute("data-i18n", "skydiveUi71");
    guestBar.textContent = t("skydiveUi71");
    guestBar.hidden = false;
    guestBar.classList.add("sh-guestbar--booting");
  }
  function guestBarBootOff() {
    booting = false;
    if (guestBar) guestBar.classList.remove("sh-guestbar--booting");
  }
  function bootErrShow(msg) {
    if (!bootErr) return;
    bootErr.textContent = msg || "";
    bootErr.hidden = !msg;
  }

  // 游客态登录状态轮询（app.js:379-415）：guest-bar 可见期间约 2s 一拍，
  // 发现 logged_in&&!guest → 收条；发现登出（!guest&&!logged_in）→ 开登录
  // 弹层停轮询。boot 中性态不发（app.js:395）。
  function guestPollStart() {
    if (guestPollId != null) return;
    guestPollId = win.setInterval(guestPollTick, 2000);
  }
  function guestPollStop() {
    if (guestPollId != null) {
      win.clearInterval(guestPollId);
      guestPollId = null;
    }
  }
  async function guestPollTick() {
    if (booting || guestPollBusy || doc.hidden) return;
    const api = win.pywebview && win.pywebview.api;
    if (!api) return;
    guestPollBusy = true;
    try {
      const st = await api.login_state();
      if (st && st.logged_in && st.guest !== true) {
        guestBarHide();
        meSync();
      } else if (!guestRecoveryOnly && st && st.guest !== true && st.logged_in !== true) {
        guestPollStop();
        guestBarHide();
        if (win.__t8router.current !== "/login") {
          win.__t8router.navigate("/login", { force: true });
        }
      }
    } catch (e) { /* 轮询静默容错（app.js:412 catch） */ } finally {
      guestPollBusy = false;
    }
  }

  // login.js 钩子：doGuest 成功显条+轮询（app.js:437-438）、登录成功收条
  //（afterLogin → hideGuestBar）。sync 为保底同步（按 login_state 裁决）。
  win.__t8guest = {
    show: function (text) {
      guestRecoveryOnly = false;
      guestBarBootOff();
      guestBarShow(text);
      bootErrShow("");
      guestPollStart();
    },
    hide: function () {
      guestBarHide();
      bootErrShow("");
    },
    sync: async function () {
      const api = win.pywebview && win.pywebview.api;
      if (!api) return;
      try {
        const st = await api.login_state();
        if (st && st.logged_in && st.guest !== true) guestBarHide();
        else if (!guestRecoveryOnly) {
          guestBarShow("未登录 · 点此登录");
          guestPollStart();
        }
      } catch (e) { /* 保底同步静默容错 */ }
    },
  };

  function openLoginOverlay() {
    if (booting) return; // T56 Bug4：boot 中性态条不可点（app.js:313）
    if (win.__t8router.current === "/login") return;
    win.__t8router.navigate("/login", { force: true });
  }
  if (guestBar) {
    guestBar.addEventListener("click", openLoginOverlay);
    guestBar.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openLoginOverlay();
      }
    });
  }

  // —— 侧底/抽屉脚 me-box（T19a 布局对标：2.1 index.html:91-111 /
  //    app.js:535-540）——__t8me 镜像钩子（login.js renderMeCard/
  //    showMeError 调 set 三串、doGuest 调 reset）。壳层只负责账号入口，
  //    不承载 Telegram 登出；断开动作在设置页主号/小号各自行内完成。
  //    T19b：侧栏+抽屉双实例统一类钩子同刷。
  let meGeneration=0;
  let alternateRows=[];
  let mainState="",mainIdentifier="";
  function renderPrimaryStatus() {
    const node=root.querySelector('.sh-me[data-account-id="main"] .sh-me-user');
    if(!node)return;
    node.replaceChildren();
    if(mainState) {
      const state=doc.createElement("span");
      const key=mainState==="online"?"navAccountOnline":"navAccountStandby";
      state.textContent=t(key);state.dataset.i18n=key;
      node.append(state);
      if(mainIdentifier)node.append(" · "+mainIdentifier);
    } else node.textContent=mainIdentifier;
  }
  function meSet(name, user, avatar) {
    const primary=root.querySelector('.sh-me[data-account-id="main"]');
    if(!primary)return;
    const n=primary.querySelector(".sh-me-name");
    n.removeAttribute("data-i18n");
    n.textContent=name || t("qaUi2_23");
    mainIdentifier=user || "";
    renderPrimaryStatus();
    primary.querySelector(".sh-me-avatar").textContent=avatar && avatar!=="·"?avatar:"";
  }
  function renderAlternates() {
    renderPrimaryStatus();
    const host=root.querySelector(".sh-me-alternates");
    if(!host)return;
    host.replaceChildren();
    host.hidden=!alternateRows.length;
    for(const a of alternateRows) {
      const button=doc.createElement("button");
      button.type="button";
      button.className="sh-me sh-me-alt";
      button.dataset.nav="login";
      button.dataset.accountId=a.id;
      button.setAttribute("aria-label",a.name+" · "+t(a.state==="online"?"navAccountOnline":"navAccountStandby"));
      const avatar=doc.createElement("div");
      avatar.className="sh-me-avatar";
      avatar.setAttribute("aria-hidden","true");
      avatar.textContent=a.avatar;
      const meta=doc.createElement("div");
      meta.className="sh-me-meta";
      const label=doc.createElement("div");
      label.className="sh-me-name";
      label.textContent=a.name;
      const sub=doc.createElement("div");
      sub.className="sh-me-user";
      const state=doc.createElement("span");
      state.textContent=t(a.state==="online"?"navAccountOnline":"navAccountStandby");
      state.dataset.i18n=a.state==="online"?"navAccountOnline":"navAccountStandby";
      sub.append(state);
      if(a.identifier)sub.append(" · "+a.identifier);
      meta.append(label,sub);
      button.append(avatar,meta);
      host.append(button);
    }
  }
  function meReset() {
    ++meGeneration;
    alternateRows=[];
    mainState="";
    mainIdentifier="";
    renderAlternates();
    meSet(t("signedOut"), "", "");
    const n=root.querySelector('.sh-me[data-account-id="main"] .sh-me-name');
    if(n)n.setAttribute("data-i18n","signedOut");
  }
  function applyAccountSnapshot(reply) {
    const rows=navAccountRows(reply);
    if(rows===null)return false;
    if(reply.guest){meReset();return true;}
    const main=rows.find(a=>a.id==="main");
    mainState=main?.state||"";
    alternateRows=rows.filter(a=>a.id!=="main");
    renderAlternates();
    if(main)meSet(main.name,main.identifier,main.avatar);
    return !!main;
  }
  function updateAccounts(reply) {
    if(navAccountRows(reply)===null)return;
    ++meGeneration;
    applyAccountSnapshot(reply);
  }
  async function meSync() {
    const ticket=++meGeneration;
    const api=win.pywebview && win.pywebview.api;
    if(!api)return;
    try {
      const reply=await api.account_list();
      if(ticket!==meGeneration)return;
      if(applyAccountSnapshot(reply))return;
    } catch(e) { /* cached snapshot not available; primary fallback below */ }
    if(ticket!==meGeneration)return;
    try {
      const m=await api.me();
      if(ticket!==meGeneration || !m || !m.ok)return;
      const safe=loginView.accountIdentity(m);
      meSet(safe.name,safe.identifier,safe.avatar);
    } catch(e) { /* retain existing display */ }
  }
  win.__t8me={set:meSet,reset:meReset,sync:meSync,updateAccounts,renderAlternates};

  doc.querySelectorAll(".sh-me").forEach(function (meBoxEl) {
    // role=button 键盘可达（Enter/Space 等价点击开登录弹层）
    meBoxEl.addEventListener("keydown", function (e) {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        router.navigate("/login",{force:true,accountId:meBoxEl.dataset.accountId||"main",trigger:meBoxEl});
      }
    });
  });
  // bridge 就绪等待（同 login.js bridgeReady 口径；桩宿主立即就绪）。
  // 只 resolve 布尔、不 resolve api 代理本身——Promise 吸收 thenable 会
  // 取 .then 值，被同形桥桩记成假 RPC（tr15 K1「then」误报教训）。
  function apiReady(timeoutMs) {
    return new Promise(function (res) {
      if (win.pywebview && win.pywebview.api) return res(true);
      let done = false;
      function fin() {
        if (done) return;
        done = true;
        win.removeEventListener("pywebviewready", fin);
        clearTimeout(timer);
        res(!!(win.pywebview && win.pywebview.api));
      }
      const timer = setTimeout(fin, timeoutMs);
      win.addEventListener("pywebviewready", fin);
    });
  }

  async function bootAuth() {
    if (!guestBar) return;
    guestBarBootOn();
    bootErrShow("");
    await apiReady(8000);
    const api = win.pywebview && win.pywebview.api;
    let r = null;
    try {
      r = api ? await api.connect() : { ok: false, error: "应用服务未就绪，请稍后重试" };
    } catch (e) {
      r = { ok: false, error: (e && e.message) || String(e) };
    }
    // 已就绪（stage=ready，或 client 已在场的 {ok:true} 无 stage 形状）
    if (r && r.ok && (r.stage === "ready" || !r.stage)) {
      guestBarHide();
      bootErrShow("");
      meSync(); // T19a：启动已登录补拉 me 三串镜像侧底 me-box
      return;
    }
    // need_code（含软成功 warning）→ 登录弹层停码步；否则复核 login_state
    //（T58 2.3：has_session=后端内存标志「本轮已发码待验证」，零本地推断）
    let codeStep = !!(r && r.ok && r.stage === "need_code");
    if (!codeStep && api) {
      let st = null;
      try { st = await api.login_state(); } catch (e) { st = null; }
      if (st && st.logged_in) {
        guestBarHide();
        bootErrShow("");
        meSync(); // T19a：启动已登录补拉 me 三串镜像侧底 me-box
        return;
      }
      codeStep = !!(st && st.has_session && !(r && r.busy));
    }
    if (codeStep || (r && r.ok && r.stage === "need_phone")) {
      // 未登录：收中性条、开登录弹层（need_phone 的 phone_prefill 预填由
      // login onEnter 的 connect 复核承接，app.js:253-263 口径零发码）
      guestBarHide();
      bootErrShow("");
      if (win.__t8router.current !== "/login") {
        win.__t8router.navigate("/login", { force: true });
      }
      return;
    }
    // 网络错/超时/busy：留在壳内，条转可点重试（错误仅非阻断小字）
    guestBarBootOff();
    guestRecoveryOnly = true;
    guestBarShow("未登录 · 点此重试");
    bootErrShow((r && (r.warning || r.error)) || "连接 Telegram 失败");
    guestPollStart();
  }
  bootAuth();
}
