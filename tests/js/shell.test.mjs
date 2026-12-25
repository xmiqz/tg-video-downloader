// ============================================================
// TR3 - buildShellDom 结构契约 + 窄栏/底栏互斥
//
// buildShellDom 是模块私有、只由 boot() 调用；boot() 需要一整套浏览器 DOM
// （innerHTML 解析 / matchMedia / CSS.supports / canvas / Image / rAF）。
// 零依赖下不引入 jsdom，故改为「只读源码 + 静态契约断言」。
// 壳层接缝回归：覆盖空态、导航与容器挂载边界。
// ============================================================
import test, { after } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { navLinkHtml } from "../../web/js/router.js";
import { t } from "../../web/js/i18n.js";

const ROUTER = readFileSync(new URL("../../web/js/router.js", import.meta.url), "utf8");
const SHELL_CSS = readFileSync(new URL("../../web/css/shell.css", import.meta.url), "utf8");
const INDEX_HTML = readFileSync(new URL("../../web/index.html", import.meta.url), "utf8");

let N = 0;
function ok(v, label) { N++; assert.ok(v, label); }
function eq(a, b, label) { N++; assert.equal(a, b, label); }
function deep(a, b, label) { N++; assert.deepEqual(a, b, label); }

// 截出壳装配相关函数（navLinkHtml / meBoxHtml / buildShellDom），
// 到下一个顶层 "let booted" 为止。
function shellFnBody() {
  const start = ROUTER.indexOf("function navLinkHtml(");
  assert.notEqual(start, -1, "router.js 中应存在 navLinkHtml");
  assert.notEqual(ROUTER.indexOf("function buildShellDom()"), -1, "router.js 中应存在 buildShellDom");
  const end = ROUTER.indexOf("let booted = false", start);
  return ROUTER.slice(start, end > start ? end : ROUTER.length);
}
const SHELL = shellFnBody();

// 解析 NAV_ITEMS 字面量（name 顺序即契约）
function navItems() {
  const m = ROUTER.match(/const NAV_ITEMS = \[([\s\S]*?)\n\];/);
  assert.ok(m, "router.js 中应存在 NAV_ITEMS 字面量");
  return [...m[1].matchAll(/name:\s*"([^"]+)"/g)].map((x) => x[1]);
}

// 抽出某段 @media 块体（按花括号配平）
function mediaBlock(query) {
  const at = SHELL_CSS.indexOf("@media " + query);
  if (at < 0) return "";
  const open = SHELL_CSS.indexOf("{", at);
  let depth = 0;
  for (let i = open; i < SHELL_CSS.length; i++) {
    const ch = SHELL_CSS[i];
    if (ch === "{") depth++;
    else if (ch === "}") { depth--; if (depth === 0) return SHELL_CSS.slice(open + 1, i); }
  }
  return "";
}

test("TR3-A 六个外壳锚点存在", () => {
  const ids = ["sh-root", "sh-side", "sh-drawer-mask", "sh-viewhost", "sh-bottombar", "sh-jobdock"];
  for (const id of ids) {
    const esc = id.replace(/-/g, "\\-");
    const asId = new RegExp('id="' + esc + '"').test(SHELL);
    const asClass = new RegExp('class="[^"]*\\b' + esc + '\\b').test(SHELL);
    const asAssignment = new RegExp('\\.id = "' + esc + '"|\\.className = "' + esc + '"').test(SHELL);
    ok(asId || asClass || asAssignment, "buildShellDom 含锚点 " + id);
  }
  ok(/root\.id = "sh-root";/.test(SHELL), "根容器 id 为 sh-root");
  ok(SHELL.indexOf('id="sh-viewhost"') >= 0, "视图宿主 id 为 sh-viewhost");
  ok(SHELL.indexOf('id="sh-jobdock"') >= 0, "作业浮层宿主 id 为 sh-jobdock");
  ok(SHELL.indexOf('id="sh-side"') >= 0, "all forms share the same sidebar id");
  ok(SHELL.indexOf('class="sh-side"') >= 0, "侧栏 class 为 sh-side");
  ok(SHELL.indexOf('class="sh-bottombar"') >= 0, "底栏 class 为 sh-bottombar");
  ok(SHELL.indexOf('class="sh-bar-thumb"') >= 0, "底栏含独立滑动指示器");
  // 滚动容器与提示条（boot 内 getElementById 依赖）
  ok(SHELL.indexOf('id="sh-scroll"') >= 0, "滚动容器 id 为 sh-scroll");
  ok(SHELL.indexOf('id="sh-guestbar"') >= 0, "游客提示条 id 为 sh-guestbar");
  ok(SHELL.indexOf('id="sh-booterr"') >= 0, "启动错误条 id 为 sh-booterr");
});

test("TR3-B data-nav 集合与 NAV_ITEMS 一致（底栏不引入第五页签）", () => {
  const nav = navItems();
  deep(nav, ["active", "tasks", "new", "settings"], "NAV_ITEMS 四页签且顺序冻结");

  eq((SHELL.match(/\+\s*sideNav\s*\+/g) || []).length, 1, "one group of main links");
  ok(/sh-side-nav[^\n]*\+ sideNav/.test(SHELL), "sidebar contains the main routes");
  ok(/sh-side-actions[^\n]*\+ actions/.test(SHELL), "same sidebar contains the action routes");
  ok(/const sideNav = NAV_ITEMS\.filter\(it => it\.name === "active" \|\| it\.name === "tasks"\)/.test(SHELL),
    "main routes come from NAV_ITEMS");
  ok(/const actions = NAV_ITEMS\.filter\(it => it\.name === "new" \|\| it\.name === "settings"\)/.test(SHELL),
    "action routes come from the same source");

  // 静态 data-nav 字面量（底栏 FAB + me-box 登录）；排除 navLinkHtml 的拼接模板
  const literals = [...SHELL.matchAll(/data-nav="([^"'+]+)"/g)].map((x) => x[1]);
  // 源码序：meBoxHtml 定义在前（login），底栏 barItems 的 FAB 在后（new）
  deep(literals.sort(), ["login"], "新建底栏与侧栏使用相同 renderer，登录是唯一静态 route");
  ok(SHELL.includes('navLinkHtml("new", "", navLineIcon("new"), "newTaskShort", "sh-bar-fab")'), "底栏主按钮共用 renderer");

  // 汉堡钮不参与 data-nav 集合
  ok(/id="sh-burger"/.test(SHELL), "汉堡钮 id 存在");
  ok(!/id="sh-burger"[^>]*data-nav=/.test(SHELL), "汉堡钮不带 data-nav（仅开抽屉）");

  // navLinkHtml 生成的页签名来自 NAV_ITEMS（单一数据源）
  ok(/function navLinkHtml\(name, label, ico, shortLabel = name, variant = ""\)/.test(ROUTER), "full labels by default");
  ok(ROUTER.includes('data-i18n-aria="\' + ariaKey'), "accessible name remains full for compact list tabs");
  ok(ROUTER.includes('navLineIcon("tasks"), "phoneTasks"') &&
     ROUTER.includes('navLineIcon("active"), "phoneActive"'), "short phone labels");
  ok(/function drawerLink\(it\)[\s\S]*?navLinkHtml\(it\.name, it\.label, navLineIcon/.test(SHELL), "links share icon rendering");

  // 底栏四槽只取 tasks/new/active/settings，不含 login
  const bar = SHELL.slice(SHELL.indexOf("const barItems"), SHELL.indexOf("root.innerHTML"));
  for (const name of ["tasks", "new", "active", "settings"]) {
    ok(bar.indexOf('"' + name + '"') >= 0, "底栏含 " + name);
  }
  ok(bar.indexOf('"login"') < 0, "登录不进底栏（模态态路由）");
});

test("TR3-C 窄栏与底栏互斥（CSS 断点）", () => {
  const desktop = mediaBlock("(min-width: 640px)");
  ok(desktop.length > 0, "存在 min-width:640px 断点块");
  ok(/\.sh-bottombar[^{]*\{[^}]*display:\s*none\s*!important/.test(desktop),
    "≥640px 隐藏 .sh-bottombar");
  ok(!/\.sh-drawer\s/.test(desktop), "responsive sidebar is not disabled above phone width");
  ok(/@media \(min-width: 1024px\)\s*\{\s*\.sh-drawer-mask\s*\{\s*display:\s*none\s*!important/.test(SHELL_CSS),
    "wide desktop hides the modal mask");
  ok(/aria-controls="sh-side" aria-expanded="false"/.test(SHELL), "compact switch points to the desktop sidebar itself");

  const phone = mediaBlock("(max-width: 639.98px)");
  ok(phone.length > 0, "存在 max-width:639.98px 断点块");
  ok(/data-shell-form="bar"\]\) \.sh-side/.test(phone), "phone sidebar is hidden until initial form is computed");

  // 底栏为等宽五列，桌面被上条 !important 关掉
  ok(/\.sh-bottombar\s*\{[^}]*display:\s*grid/.test(SHELL_CSS), "底栏基础 display:grid");

  // 运行时同步：非 bar 形态关闭抽屉；bar 形态才刷新折射快照
  ok(/const f = mqBar\.matches \? "bar" : \(mqRail\.matches \? "rail" : "side"\);/.test(ROUTER),
    "syncForm 三档判定 bar/rail/side");
  ok(/if \(previous && previous !== f\) \{\s*closeDrawer\(\);\s*closeRail/.test(ROUTER), "跨布局关闭上一层抽屉");
  ok(/if \(root\.getAttribute\("data-shell-form"\) !== "bar"\) \{ lensContent\.innerHTML = ""; return; \}/.test(ROUTER),
    "折射快照仅在 bar 形态建立");
  ok(/data-v22-kbd="on"\] \.sh-bottombar \{ display: none; \}/.test(SHELL_CSS),
    "虚拟键盘弹出时隐藏底栏（FR-23）");
});

test("TR3-D 引导顺序与页面契约", () => {
  // index.html 先加载 bridge（提供 pywebview），再动态 import router 并 boot
  const bridgeAt = INDEX_HTML.indexOf('src="js/bridge.js"');
  const routerAt = INDEX_HTML.indexOf('import("./js/router.js")');
  ok(bridgeAt > 0, "index.html 引入 bridge.js");
  ok(routerAt > 0, "index.html 动态 import router.js");
  ok(bridgeAt < routerAt, "bridge 先于 router 引导（pywebview 就绪在前）");
  ok(/m\.boot\(\)/.test(INDEX_HTML), "index.html 调用 boot()");

  // boot 幂等
  ok(/let booted = false;/.test(ROUTER), "booted 标志存在");
  ok(/export async function boot\(\) \{\s*\n\s*if \(booted\) return;/.test(ROUTER), "boot() 幂等早退");

  // boot 挂载后创建 router 并暴露只读探针
  ok(/win\.__t8router = router;/.test(ROUTER), "暴露 __t8router 探针");
  ok(/mountJobDock\(\);/.test(ROUTER), "boot 挂载作业浮层");
  ok(/host: doc\.getElementById\("sh-viewhost"\)/.test(ROUTER), "router 宿主为 sh-viewhost");
  ok(/scroll: scrollEl/.test(ROUTER), "router 滚动容器为 sh-scroll");
  ok(/mode: "auto"/.test(ROUTER), "boot 传 mode:auto（由 resolveMode 收口为 hash）");

  // 导航点击委托：全部 data-nav 统一 preventDefault + 同页导航
  ok(/root\.addEventListener\("click", function \(e\) \{/.test(ROUTER), "根节点点击委托");
  ok(/e\.target\.closest\("\[data-nav\]"\)/.test(ROUTER), "委托选择器为 [data-nav]");
  ok(/router\.navigate\(nm === "editor" \? "\/task\/-\/edit" : "\/" \+ nm\);/.test(ROUTER),
    "委托统一转 router.navigate");

  // The bar and capsule derive geometry from the same CSS grid, never an old rect.
  ok(/root\.setAttribute\("data-bar-page", name\)/.test(ROUTER), "route selects the capsule");
  ok(!/syncBarThumb|thumb\.style\.width/.test(ROUTER), "no cached viewport coordinates");
  ok(/grid-template-columns:\s*repeat\(5, minmax\(0, 1fr\)\)/.test(SHELL_CSS), "permanent five-track grid");
  ok(/--bar-slot:\s*calc\(\(100% - var\(--bar-gutter\) \* 2\) \/ 5\)/.test(SHELL_CSS), "capsule width uses the same track");
  ok(/translateX\(calc\(var\(--bar-index\) \* 100%\)\)/.test(SHELL_CSS), "capsule transform uses track units");
  ok(/data-bar-page="tasks"[^\n]*data-bar-page="active"[^\n]*data-bar-page="settings"[^\n]*\.sh-bar-thumb/.test(SHELL_CSS),
    "FAB and login do not use the page capsule");
});

after(() => {
  console.log("TR3 结论：PASS（" + N + " 项；静态源码/CSS 契约，非运行时 DOM）");
});


test("mobile drawer remains a live glass layer with reduced-motion support", () => {
  ok(/syncSideForm\(form\)[\s\S]*?railEl\.setAttribute\("inert"/.test(ROUTER), "closed phone sidebar is inert");
  ok(/aria-controls="sh-side"/.test(SHELL), "both menus identify the same sidebar");
  ok(/\.sh-drawer\s*\{[\s\S]*?backdrop-filter:\s*blur/.test(SHELL_CSS), "drawer uses translucent glass");
  ok(/@property --drawer-reveal/.test(SHELL_CSS), "sweep progress can interpolate");
  ok(/--drawer-mask:\s*linear-gradient\(to right/.test(SHELL_CSS), "sweep feathers from left to right");
  ok(/\.sh-drawer,[^\n]*\.sh-drawer-mask,[\s\S]*?transition:\s*none/.test(SHELL_CSS), "reduced motion applies to panel and scrim");
});

test("all navigation forms use the same recent list and destination", () => {
  eq((SHELL.match(/id="sh-side-task-list"/g) || []).length, 1, "one recent list");
  eq((ROUTER.match(/mountDrawerRecent\(\{/g) || []).length, 1, "one render and selection controller");
  ok(/railEl\.classList\.toggle\("sh-drawer", phone\)/.test(ROUTER), "phone changes presentation only");
  ok(/data-shell-form="rail"\]:not\(\[data-rail-open\]\)[\s\S]*?\.sh-side-recent[\s\S]*?visibility:\s*hidden/.test(SHELL_CSS), "collapsed rail conceals but retains task rows");
});

test("drawer optics use the current background, with a no-transparency fallback", () => {
  ok(/class="sh-drawer-optics" aria-hidden="true"/.test(SHELL), "rim does not create an input target");
  ok(/root\.style\.setProperty\("--sh-optical-source", opticsImage\)/.test(ROUTER), "rim uses the applied background image");
  ok(/\.sh-drawer-optics::before\s*\{[^}]*background:\s*var\(--sh-optical-source,[^}]*transform:\s*translateX/.test(SHELL_CSS),
    "rim uses a shifted copy of that backdrop, not flat decoration");
  ok(/prefers-reduced-transparency:[\s\S]*?\.sh-drawer-optics\s*\{\s*display:\s*none/.test(SHELL_CSS),
    "transparency preference suppresses the optical rim");
});


test("compact and wide layouts keep a single sidebar and animate its track", () => {
  eq((SHELL.match(/id="sh-side"/g) || []).length, 1, "one desktop side element");
  ok(/function openRail\(\)[\s\S]*?railEl\.setAttribute\("role", "dialog"\)/.test(ROUTER),
    "same sidebar is temporarily a dialog when expanded");
  ok(/transition:\s*grid-template-columns 280ms/.test(SHELL_CSS), "main grid animates across the desktop breakpoint");
  ok(/transition:\s*width 280ms/.test(SHELL_CSS), "sidebar width animates independently from the reserved track");
  ok(!/drawer-rim-light|drawer-rim-cast|\.sh-drawer-optics::after/.test(SHELL_CSS), "no fixed optical highlight");
});

test("tablet rail shares the mobile wipe timing and keeps the collapsed track", () => {
  ok(/--nav-wipe-in:\s*370ms/.test(SHELL_CSS) && /--nav-wipe-out:\s*310ms/.test(SHELL_CSS),
    "opening and closing have shared timings");
  ok(/--drawer-reveal var\(--nav-wipe-in\)/.test(SHELL_CSS) &&
     /--rail-reveal var\(--nav-wipe-in\)/.test(SHELL_CSS),
    "mobile and tablet both consume the opening wipe token");
  ok(/width:\s*calc\(var\(--side-track\) \+ var\(--rail-reveal\)\)/.test(SHELL_CSS),
    "tablet reveals over the layout instead of moving the content track");
});

test("compact footer centers real SVG boxes and uses a geometric account dot", () => {
  ok(/\.sh-side-actions \.sh-nav-ico svg \{ display: block;/.test(SHELL_CSS),
    "footer SVG has no inline baseline gap");
  ok(/\.sh-me-avatar:empty::before \{[\s\S]*?width: 4px;[\s\S]*?height: 4px;/.test(SHELL_CSS),
    "guest avatar uses a geometric, font-independent dot");
});


test("new-task primary control is one localized route in drawer, rail and phone bar", () => {
  const desktop = navLinkHtml("new", "new", "<svg></svg>");
  const phone = navLinkHtml("new", "", "<svg></svg>", "newTaskShort", "sh-bar-fab");
  for (const markup of [desktop, phone]) {
    assert.match(markup,/class="sh-nav-item sh-new-task/);
    assert.match(markup,/data-nav="new"/);
    assert.match(markup,/data-i18n-aria="newTaskShort"/);
    assert.match(markup,/data-i18n="newTaskShort">新建任务/);
  }
  assert.match(phone,/sh-bar-fab/);
  assert.deepEqual(["zh-CN","en","ja"].map(lang => t("newTaskShort",lang)),["新建任务","New task","新規作成"]);
  assert.match(SHELL_CSS, /#sh-root :is\([^)]*\.sh-side-actions[^)]*\.sh-drawer-foot[^)]*\.sh-bottombar\) \.sh-new-task\s*\{/);
  assert.match(SHELL_CSS, /\.sh-bottombar \.sh-new-task\s*\{ max-width: 60px; \}/);
  assert.match(SHELL_CSS, /data-shell-form="rail"[^}]*\.sh-side-actions \.sh-new-task\s*\{[^}]*width: min\(48px, calc\(100% \+ 6px\)\)/);
  assert.match(SHELL_CSS, /\.sh-new-task\.is-active\s*\{[^}]*var\(--color-primary-soft\)/);
  assert.match(SHELL_CSS, /\.sh-new-task \.sh-nav-label\s*\{[^}]*visibility: visible/);
});
