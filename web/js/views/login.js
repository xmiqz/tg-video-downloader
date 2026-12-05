import { tr } from "../i18n.js";
// ============================================================
// views/login.js — T11 登录视图（v2.2 W4-a）
//
// 契约：
//   t8_contract.md §1 模块形状 { path, title, mount, onEnter, onLeave }；
//   t58_contract.md 登录三步可靠性（七类异常/recoverable 入口/软成功
//   warning/me 重试/login_state 三态/guest 轮询）；
//   t10_contract.md 组件库（本文件 import ../ui/index.js 桶，仅此入口）。
//
// 行为对齐（旧壳出处，均为只读参照）：
//   app.js bootConnect(209-272)/tryConnect(288-310)/showLoginStep(317-323)/
//   doSendCode(447-474)/doVerifyCode(475-489)/doVerifyPassword(490-502)/
//   afterLogin(503-531)/renderMe(535-540)/showMeError(548-558)/retryMe
//   (562-579)/doGuest(418-440)/guestPollTick(394-415)。
//
// 纪律：零 alert/confirm/prompt（错误一律内联）；零新 RPC（只走
// window.pywebview.api 既有方法）；模块顶层零副作用（一切 DOM/监听/轮询
// 在 mount/onEnter 内起、onLeave 全清理）；动效仅 --dur-*/--ease-* 令牌。
// ============================================================

import { el, createOverlay, createToaster } from "../ui/index.js";
// T65 弦：登录徽章与壳品牌位同源（构造失败回退文字徽标）
import { mountXian } from "../motion/xian.js";
// 登录页页脚构建信息（与 /auth/status 同源；v2.5 起桌面登录视图也要显示）
import { buildLabel, projectLink, PROJECT_LINK_LABEL } from "../build-label.js";
import { hasBrowserSession, logoutBrowser } from "../browser-session.js";

// ------------------------------------------------------------
// ① 契约导出（t8_contract.md §1 恰五员）
// ------------------------------------------------------------
// T17 手势增量（聚焦保持；登录流无返回目标，刻意不挂边缘返回——见 t17_diff_list.md）
import { attachFocusKeep } from "../gestures.js";
let gsDetach = [];

export const path = "login";

// 非空静态 title：router 进入视图后写入 document.title（保 T8 占位原值，
// 禁改——T8 TR-8.1 E2 断言锚点）。
export const title = "登录 - TG 视频下载器";

const COPY = {
  "发送验证码失败": ["Could not send the verification code", "確認コードを送信できませんでした"],
  "网络异常，验证码可能已发送到你的 Telegram；如已收到可直接点下方入口输入": ["A network error occurred. Telegram may still have sent the code. If you received it, use the option below to enter it.", "通信エラーが発生しました。Telegram から確認コードが届いた場合は、下のボタンから入力できます。"],
  "二维码已失效，请刷新": ["The QR code has expired. Refresh it to try again.", "QR コードの有効期限が切れました。更新して再試行してください。"],
  "正在生成二维码…": ["Generating QR code…", "QR コードを作成中…"],
  "生成二维码失败": ["Could not generate the QR code", "QR コードを作成できませんでした"],
  "请用手机 Telegram 扫码；二维码过期后点刷新。": ["Scan the code in the Telegram mobile app. Refresh it if it expires.", "Telegram モバイルアプリで読み取ってください。有効期限が切れた場合は更新してください。"],
  "请输入手机号": ["Enter your phone number", "電話番号を入力してください"],
  "发送中…": ["Sending…", "送信中…"],
  "发送验证码失败：": ["Could not send the code: ", "確認コードを送信できませんでした："],
  "验证中…": ["Verifying…", "確認中…"],
  "验证码校验失败：": ["Could not verify the code: ", "確認コードを確認できませんでした："],
  "确认中…": ["Confirming…", "確認中…"],
  "两步验证失败：": ["Two-step verification failed: ", "二段階認証に失敗しました："],
  "进入中…": ["Opening…", "準備中…"],
  "进入游客模式失败：": ["Could not enter guest mode: ", "ゲストモードを開始できませんでした："],
  "进入游客模式失败": ["Could not enter guest mode", "ゲストモードを開始できませんでした"],
  "未登录 · 点此登录": ["Not signed in · Sign in", "未ログイン · ログイン"],
  "已隐藏": ["Hidden", "非表示"],
  "尾号 ": ["Ending in ", "末尾 "],
  "Telegram 用户": ["Telegram user", "Telegram ユーザー"],
  "手机号": ["Phone number ", "電話番号"],
  "获取账号资料中…": ["Loading account details…", "アカウント情報を取得中…"],
  "已登录": ["Signed in", "ログイン済み"],
  "获取账号资料失败：": ["Could not load account details: ", "アカウント情報を取得できませんでした："],
  "未知错误": ["Unknown error", "不明なエラー"],
  "未能获取账号信息": ["Account information unavailable", "アカウント情報を取得できません"],
  "重试中…": ["Retrying…", "再試行中…"],
  "重试获取资料失败：": ["Could not reload account details: ", "アカウント情報を再取得できませんでした："],
  "确认操作": ["Confirm action", "操作を確認"],
  "确定": ["Confirm", "確認"],
  "取消": ["Cancel", "キャンセル"],
  "退出此浏览器失败，请重试。": ["Could not sign out of this browser. Try again.", "このブラウザーからログアウトできませんでした。再試行してください。"],
  "有下载任务正在进行，请先到「下载中」中止下载后再退出。": ["Downloads are active. Stop them in Downloads before signing out.", "ダウンロード中のタスクがあります。「ダウンロード中」で停止してからログアウトしてください。"],
  "退出 Telegram 主号？": ["Sign out of the primary Telegram account?", "Telegram のメインアカウントからログアウトしますか？"],
  "登录中的小号将自动成为主号；本地任务与已下载文件不受影响。": ["The signed-in secondary account will become primary. Local tasks and downloads are unchanged.", "ログイン中のサブアカウントが自動的にメインになります。ローカルタスクとダウンロード済みファイルには影響しません。"],
  "退出并提升小号": ["Sign out and promote secondary account", "ログアウトしてサブアカウントをメインにする"],
  "退出 Telegram 账号？": ["Sign out of this Telegram account?", "この Telegram アカウントからログアウトしますか？"],
  "下载服务将移除此 Telegram 账号的登录会话，下次需重新登录。": ["The download service will remove this Telegram session. Sign in again to use it later.", "ダウンロードサービスが Telegram セッションを削除します。次回は再ログインが必要です。"],
  "任务清单和已下载的视频会保留。": ["Your task list and downloaded videos will be kept.", "タスク一覧とダウンロード済み動画は保持されます。"],
  "退出 Telegram": ["Sign out of Telegram", "Telegram からログアウト"],
  "退出登录失败": ["Could not sign out", "ログアウトできませんでした"],
  "小号已提升为主号": ["Secondary account is now primary", "サブアカウントがメインになりました"],
  "重新连接中，重启后可自动恢复": ["Reconnecting. The session can recover automatically after a restart.", "再接続中です。再起動後にセッションが自動復旧する場合があります。"],
  "手机号（含国家区号，不带 +）": ["Phone number with country code, without +", "国番号付き電話番号（+ は不要）"],
  "Telegram 登录验证码": ["Telegram verification code", "Telegram ログイン確認コード"],
  "两步验证密码": ["Two-step verification password", "二段階認証パスワード"],
  "如 12345": ["e.g. 12345", "例：12345"],
  "验证码": ["Verification code", "確認コード"],
  "2FA 密码": ["2FA password", "二段階認証パスワード"],
  "发送验证码": ["Send verification code", "確認コードを送信"],
  "扫码登录（推荐）": ["Sign in with QR code (recommended)", "QR コードでログイン（推奨）"],
  "刷新二维码": ["Refresh QR code", "QR コードを更新"],
  "已收到验证码？直接输入": ["Already have a code? Enter it", "確認コードを受信済みですか？ コードを入力"],
  "登录": ["Sign in", "ログイン"],
  "返回": ["Back", "戻る"],
  "收不到验证码？改用扫码登录": ["No code? Sign in with a QR code", "確認コードが届かない場合は QR コードでログイン"],
  "确认": ["Confirm", "確認"],
  "暂不登录（游客模式）": ["Continue as a guest", "ゲストとして続ける"],
  "TG 视频下载器": ["TG Video Downloader", "TG 動画ダウンローダー"],
  "登录后开始下载频道视频": ["Sign in to download channel videos", "ログインしてチャンネル動画をダウンロード"],
  "退出此浏览器": ["Sign out of this browser", "このブラウザーからログアウト"],
  "重试获取资料": ["Retry loading details", "情報の取得を再試行"],
  "去任务库": ["Open task library", "タスク一覧を開く"],
  "管理账号": ["Manage accounts", "アカウントを管理"],
  "添加小号、查看账号状态": ["Add a secondary account or view account status", "サブアカウントの追加と状態の確認"],
  "仅结束网页会话，Telegram 和下载任务不受影响": ["Ends this web session only. Telegram and downloads are unchanged.", "この Web セッションのみ終了します。Telegram とダウンロードには影響しません。"],
  "版本信息": ["Version information", "バージョン情報"],
  "登录视图加载失败，请稍后重试。": ["Could not load the sign-in view. Try again shortly.", "ログイン画面を読み込めませんでした。しばらくしてから再試行してください。"],
  "正在连接应用服务…完成后即可登录": ["Connecting to the service. You can sign in when it is ready.", "サービスに接続しています。接続後にログインできます。"]
};
const local = zh => tr(zh, ...COPY[zh]);

// ------------------------------------------------------------
// ② seam 纯函数（T11 任务书 §3 S1–S6；命名导出仅供测试，零 DOM 依赖）
// ------------------------------------------------------------

// S1 login_state → "connected" | "guest" | "anonymous"。
// 兜底（T58 2.3 三态口径 + app.js bootConnect/guestPollTick 消费规则纯化）：
//   logged_in===true 且 guest!==true → connected（已授权就绪）；
//   否则 guest===true → guest（游客态，含矛盾形状 logged_in&&guest ——
//     logged_in 须 !guest 才立，游客态保留轮询待快照自愈）；
//   其余（null/缺字段/字符串形状）→ anonymous。
export function resolveEntryState(st) {
  if (st && typeof st === "object") {
    if (st.logged_in === true && st.guest !== true) return "connected";
    if (st.guest === true) return "guest";
  }
  return "anonymous";
}

// S2 send_code 返回 → {step:"code",warning,notice} | {recover:true,error} | {error}
// （app.js doSendCode 447-474 纯化；T58 3.2 分支唯一入口）。
export function resolveSendCodeOutcome(r, fallbackError) {
  const fallback = fallbackError || local("发送验证码失败");
  if (r && typeof r === "object") {
    if (r.ok === true) {
      // 完全成功 / 软成功：只信 ok → 码步；warning 保留错误/特殊说明，
      // 投递渠道说明走 notice，不再硬编码为 Telegram App 消息。
      return { step: "code", warning: r.warning || "", notice: r.notice || "" };
    }
    if (r.recoverable === true) {
      // 网络抖动（码可能已发出但响应回程失败）：停 phone 步 + 明示
      // 恢复入口；缺 error 时给可用兜底文案。
      return {
        recover: true,
        error: r.error || local("网络异常，验证码可能已发送到你的 Telegram；如已收到可直接点下方入口输入"),
      };
    }
    // flood_wait（文案含秒数，后端拼好透传）/bad_phone/banned/api_invalid/
    // AuthKeyDuplicated/其余：显错无恢复入口。
    return { error: r.error || fallback };
  }
  return { error: fallback };
}

// S3 verify_code / verify_password 共用 → "ready" | "need_password" | {error}
// （app.js doVerifyCode 475-489 / doVerifyPassword 490-502 纯化：
//   ok+ready → 成功；ok+need_password → 密步；ok 其他 stage / !ok / null →
//   {error}（旧壳 loginErr(m||"") 空文案留当前步）；异常前缀由调用方拼）。
export function resolveVerifyOutcome(r) {
  if (r && typeof r === "object") {
    if (r.ok === true && r.stage === "ready") return "ready";
    if (r.ok === true && r.stage === "need_password") return "need_password";
    return { error: r.error || "" };
  }
  return { error: "" };
}

// S4 步骤机（task §3.S4）：三步向导 phone→code→pwd 单链；
//   phone 不可再退（prevStep 钳制）、pwd 末步钳制；未知输入安全默认
//   phone。返回上一步纯前端切步零 RPC、保值（TR11-1 走查）。
const STEP_CHAIN = ["qr", "phone", "code", "pwd"];
export function nextStep(cur) {
  const i = STEP_CHAIN.indexOf(cur);
  if (i < 0) return "phone";
  return STEP_CHAIN[Math.min(i + 1, STEP_CHAIN.length - 1)];
}
export function prevStep(cur) {
  const i = STEP_CHAIN.indexOf(cur);
  if (i < 0) return "phone";
  return STEP_CHAIN[Math.max(i - 1, 0)];
}

// S5 游客态轮询裁决 → "connected" | "logged_out" | "keep"
// （app.js guestPollTick 394-415 纯化；T58 FE-D：发码中 poll 不收卡）。
export function resolvePollTick(st) {
  if (st && typeof st === "object") {
    if (st.logged_in === true && st.guest !== true) return "connected";
    if (st.guest !== true && st.logged_in !== true) return "logged_out";
  }
  return "keep";
}

// S6 输入清洗（旧壳口径：手机号/验证码仅 trim —— app.js:450/481，
// 零自创校验不拦合法输入；密码敏感不 trim —— app.js:496 直取 .value）。
export function sanitizePhone(v) {
  return String(v == null ? "" : v).trim();
}
export function sanitizeCode(v) {
  return String(v == null ? "" : v).trim();
}
export function sanitizePwd(v) {
  return String(v == null ? "" : v);
}

// ------------------------------------------------------------
// ③ 视图实现（mount 内构建一次、keep-alive；onEnter 重入重判）
// ------------------------------------------------------------

const POLL_MS = 2000;           // 轮询节拍（app.js:386 setInterval 2000）
const BRIDGE_TIMEOUT_MS = 8000; // bridge 就绪等待上限（桩宿主立即就绪）

let root = null;                // 视图根节点缓存（mount 恰一次）
let epoch = 0;                  // onEnter 世代（重入/离开使旧异步回调失效）
let pollId = null;              // 游客态轮询句柄（onLeave 必清）
let pollBusy = false;
let qrPollId = null;
let busy = false;               // 提交互斥（防重复发码/重复校验）

const $ = {};                   // 节点引用（mount 时赋值）
const stepEls = {};             // step 名 → 步骤块元素（phone|code|pwd，动态访问映射）
const submitLabels = new Map(); // busy 换文案用：按钮 -> 默认文案

// —— 桥就绪（bridge 未起时等 pywebviewready；解析后监听即除）——
function bridgeReady(timeoutMs) {
  return new Promise(function (resolve) {
    let done = false;
    function finish(v) {
      if (done) return;
      done = true;
      window.removeEventListener("pywebviewready", finish);
      clearTimeout(timer);
      resolve(v);
    }
    const timer = setTimeout(function () { finish(false); }, timeoutMs);
    window.addEventListener("pywebviewready", finish);
    if (window.pywebview && window.pywebview.api) finish(true);
  });
}

function api() {
  return window.pywebview.api;
}

function idle(my) { return my !== epoch; }

// 导航：去任务库（新壳 router 优先，缺位降级 hash —— 任务书 §1.4）。
function goTasks() {
  const r = window.__t8router;
  if (r && typeof r.navigate === "function") r.navigate("/tasks");
  else window.location.hash = "#/tasks";
}

// —— 登录 = 叠加弹层唯一入口（active/new 的 need_login 与受限动作共用）——
// 受控提示暂存 pendingNotice，弹层重开时由 onEnter 消费（2.1 showLoginCard
// app.js:360-369：phone 步起、清错误、notice 与错误互不残留）。
let pendingNotice = "";
let buildFootLoaded = false;    // 页脚构建信息只拉一次
export function openLogin(notice) {
  pendingNotice = notice || "";
  const r = window.__t8router;
  if (r && typeof r.navigate === "function") r.navigate("/login", { force: true });
  else window.location.hash = "#/login";
}

// —— 三步向导 ——
function setStep(step) {
  const s = STEP_CHAIN.indexOf(step) >= 0 ? step : "phone";
  STEP_CHAIN.forEach(function (k) {
    const node = stepEls[k];
    if (node) node.hidden = k !== s;
  });
  if (s !== "code") showQrFallback(false);
  // T58 3.2：每次进入 phone 步重置“直接输入”恢复入口。
  if (s === "phone") hideRecover();
}

function hideRecover() {
  if ($.btnRecover) $.btnRecover.hidden = true;
}

// App-only 卡死态（delivery=app 且无 next_delivery）：Telegram 只把验证码
// 发到其他已登录会话，此时码步必须露出扫码兜底入口。
function showQrFallback(show) {
  if ($.btnQrFromCode) $.btnQrFromCode.hidden = !show;
}

// —— 内联错误 / 受控提示（零 alert；role=alert 区域）——
function errShow(msg) {
  if (!$.err) return;
  $.err.textContent = msg || "";
  $.err.hidden = !msg;
}
function noticeShow(msg) {
  if (!$.notice) return;
  $.notice.textContent = msg || "";
  $.notice.hidden = !msg;
}

function stopQrPoll() {
  if (qrPollId) {
    clearInterval(qrPollId);
    qrPollId = null;
  }
}

function startQrPoll() {
  stopQrPoll();
  qrPollId = setInterval(async () => {
    try {
      const state = await api().qr_login_poll();
      if (!state || !state.ok) {
        stopQrPoll();
        errShow(state && state.error ? state.error : local("二维码已失效，请刷新"));
        return;
      }
      if (state.stage === "need_password") {
        stopQrPoll();
        setStep("pwd");
      } else if (state.stage === "ready") {
        stopQrPoll();
        const me = await api().me();
        showAccountCard();
        fetchMe(me);
      }
    } catch (e) {
      stopQrPoll();
      errShow(e.message);
    }
  }, 1500);
}

async function startQrLogin() {
  stopQrPoll();
  errShow("");
  noticeShow(local("正在生成二维码…"));
  if ($.qrImage) $.qrImage.innerHTML = "";
  if ($.qrImage) $.qrImage.hidden = true;
  try {
    const result = await api().qr_login_start();
    if (!result || !result.ok) throw new Error((result && result.error) || local("生成二维码失败"));
    if ($.qrImage) $.qrImage.innerHTML = result.svg || "";
    setStep("qr");
    if ($.qrImage) $.qrImage.hidden = false;
    if ($.btnQrRefresh) $.btnQrRefresh.hidden = false;
    noticeShow(local("请用手机 Telegram 扫码；二维码过期后点刷新。"));
    startQrPoll();
  } catch (e) {
    errShow(e.message);
    noticeShow("");
  }
}
function errShowAcct(msg) {
  if (!$.acctErr) return;
  $.acctErr.textContent = msg || "";
  $.acctErr.hidden = !msg;
}

// —— busy 呈现（提交即忙态 + 全动作钮禁用防重复，settled 恢复；
//    目标按钮换“发送中…/验证中…/确认中…”文案，app.js withBusy 口径）——
function setBusyUi(on, targetBtn, pendingText) {
  busy = on;
  if ($.btnPhone) $.btnPhone.disabled = on;
  if ($.btnCode) $.btnCode.disabled = on;
  if ($.btnPwd) $.btnPwd.disabled = on;
  if ($.btnGuestEnter) $.btnGuestEnter.disabled = on;
  if ($.btnRetryMe) $.btnRetryMe.disabled = on;
  if (on && targetBtn) {
    if (targetBtn) targetBtn.textContent = pendingText;
  } else {
    submitLabels.forEach(function (label, b) { b.textContent = label; });
  }
  if ($.loginCard) $.loginCard.setAttribute("aria-busy", on ? "true" : "false");
}

async function withSubmit(targetBtn, pendingText, fn) {
  if (busy) return;
  setBusyUi(true, targetBtn, pendingText);
  try {
    await fn();
  } catch (e) {
    // 意外异常兜底（不产生未捕获 rejection；文案由 fn 内部分支处理）。
    console.error("[v22login] 提交异常：", e);
  } finally {
    setBusyUi(false);
  }
}

// —— 三个提交动作（七类 send_code 分支唯一入口 resolveSendCodeOutcome）——
function doSendCode() {
  const phone = sanitizePhone($.inputPhone.value);
  if (!phone) { errShow(local("请输入手机号")); return; }
  errShow("");
  noticeShow("");
  stopQrPoll();
  hideRecover(); // T58 3.2：新一轮发送即重置恢复按钮
  withSubmit($.btnPhone, local("发送中…"), async function () {
    let r = null;
    let exc = null;
    try { r = await api().send_code(phone); }
    catch (e) { exc = e; }
    const out = resolveSendCodeOutcome(
      r,
      exc ? local("发送验证码失败：") + (exc && exc.message ? exc.message : String(exc)) : undefined);
    if (out.step === "code") {
      setStep("code");
      errShow(out.warning || "");
      noticeShow(out.notice || "");
      const info = (r && r.delivery_info) || null;
      showQrFallback(!!info && info.delivery === "app" && !info.next_delivery);
    } else if (out.recover) {
      showQrFallback(false);
      errShow(out.error);           // 停 phone 步显错 + 明示入口
      $.btnRecover.hidden = false;
    } else {
      showQrFallback(false);
      errShow(out.error);           // flood/bad_phone/banned/api_invalid…无恢复入口
    }
  });
}

function doVerifyCode() {
  errShow("");
  withSubmit($.btnCode, local("验证中…"), async function () {
    let r = null;
    let exc = null;
    try { r = await api().verify_code(sanitizeCode($.inputCode.value)); }
    catch (e) { exc = e; }
    const out = resolveVerifyOutcome(r);
    if (out === "ready") {
      await afterLoginAction();
    } else if (out === "need_password") {
      setStep("pwd");
    } else {
      // 留码步：可改码重验 / 返回重发（T58 3.2）。
      errShow(exc
        ? local("验证码校验失败：") + (exc && exc.message ? exc.message : String(exc))
        : out.error);
    }
  });
}

function doVerifyPassword() {
  errShow("");
  withSubmit($.btnPwd, local("确认中…"), async function () {
    let r = null;
    let exc = null;
    const password = sanitizePwd($.inputPwd.value);
    try {
      const state = await api().login_state();
      r = state && state.qr && state.qr.need_password
        ? await api().qr_login_password(password)
        : await api().verify_password(password);
    }
    catch (e) { exc = e; }
    const out = resolveVerifyOutcome(r);
    if (out === "ready") {
      await afterLoginAction();
    } else {
      // 留密步（app.js:490-502）。
      errShow(exc
        ? local("两步验证失败：") + (exc && exc.message ? exc.message : String(exc))
        : out.error);
    }
  });
}

// —— 「暂不登录（游客模式）」（2.1 doGuest 单钮合一：app.js:418-440）——
// guest 态（已激活）点击=仅收卡回任务库；anonymous 点击=set_guest(true)
// 成功后收卡跳任务库并显 guest-bar，失败内联显错。
let isGuestEntry = false;
function doGuest() {
  if (isGuestEntry) {
    goTasks();
    return;
  }
  withSubmit($.btnGuestEnter, local("进入中…"), async function () {
    let r = null;
    let exc = null;
    try { r = await api().set_guest(true); }
    catch (e) { exc = e; }
    if (exc) {
      return errShow(local("进入游客模式失败：") + (exc && exc.message ? exc.message : String(exc)));
    }
    if (!r || !r.ok) return errShow((r && r.error) || local("进入游客模式失败"));
    // 2.1 doGuest 成功：showGuestBar()+startGuestPoll（app.js:437-438）→ 跳任务库
    const g = window.__t8guest;
    if (g && typeof g.show === "function") g.show(local("未登录 · 点此登录"));
    const mm = window.__t8me;
    if (mm && typeof mm.reset === "function") mm.reset(); // T19a：侧底 me-box 复位
    goTasks();
  });
}

// Account identity is display-only. Phone fallback never reaches the DOM or
// the sidebar mirror in full (including hidden and accessible copies).
function maskedAccountNumber(value) {
  const digits = value.replace(/\D/g, "");
  const suffix = digits.length >= 7 ? digits.slice(-4) : "";
  return { text: suffix ? "•••• " + suffix : local("已隐藏"), accessible: suffix ? local("尾号 ") + suffix : local("已隐藏") };
}

function looksLikePhone(value) {
  return /^\+?[\d .()–-]+$/.test(value) && value.replace(/\D/g, "").length >= 7;
}

export function accountIdentity(me) {
  const clean = (value) => typeof value === "string" ? value.trim().normalize("NFKC") : "";
  const name = clean(me?.name);
  const user = clean(me?.username).replace(/^@+/, "");
  const phone = clean(me?.phone);
  const safeName = name && !looksLikePhone(name) ? name : local("Telegram 用户");
  const masked = user && looksLikePhone(user) ? maskedAccountNumber(user)
    : !user && (phone || looksLikePhone(name)) ? maskedAccountNumber(phone || name) : null;
  return {
    name: safeName,
    avatar: safeName === local("Telegram 用户") ? "TG" : Array.from(safeName)[0],
    identifier: masked ? masked.text : user ? "@" + user : "",
    accessible: masked ? local("手机号") + masked.accessible : "",
  };
}

function setMeIdentifier(value, accessible = "") {
  $.meUser.textContent = value;
  if (accessible) $.meUser.setAttribute("aria-hidden", "true");
  else $.meUser.removeAttribute("aria-hidden");
  $.meUserAccessible.textContent = accessible;
  $.meUser.hidden = !value;
}

// —— 登录成功：账号卡 + me（app.js afterLogin 503-531 / T58 3.3）——
function renderMeCard(m) {
  const me = accountIdentity(m);
  $.meName.textContent = me.name;
  setMeIdentifier(me.identifier, me.accessible);
  $.meAvatar.textContent = me.avatar;
  errShowAcct("");
  $.btnRetryMe.hidden = true;
  // T19a：镜像侧底 me-box 三串（router __t8me；2.1 renderMe 同步侧栏口径）
  const mm = window.__t8me;
  if (mm && typeof mm.set === "function") {
    mm.set($.meName.textContent, $.meUser.textContent, $.meAvatar.textContent);
  }
}

function renderMePending() {
  $.meName.textContent = local("获取账号资料中…");
  setMeIdentifier("");
  $.meAvatar.textContent = "…";
  errShowAcct("");
  $.btnRetryMe.hidden = true;
}

// me 失败：保底“已登录”卡 + 错误文案 + 内联“重试获取资料”
// （T58 3.3 R5：文案不出现“重启应用”；app.js showMeError 548-558）。
function showMeError(text) {
  $.meName.textContent = local("已登录");
  setMeIdentifier("");
  $.meAvatar.textContent = "·";
  errShowAcct(local("获取账号资料失败：") + (text || local("未知错误")));
  $.btnRetryMe.hidden = false;
  // T19a：镜像侧底 me-box（连兜底三串也精确镜像）
  const mm = window.__t8me;
  if (mm && typeof mm.set === "function") {
    mm.set($.meName.textContent, $.meUser.textContent, $.meAvatar.textContent);
  }
}

async function fetchMe(my) {
  try {
    const m = await api().me();
    if (idle(my)) return;
    if (m && m.ok) renderMeCard(m);
    else showMeError((m && m.error) || local("未能获取账号信息"));
  } catch (e) {
    if (idle(my)) return;
    showMeError(e && e.message ? e.message : String(e));
  }
}

// 账号卡首帧：先用 account_list 的 me 缓存（零触网）填资料，避免登录卡
// 先挂一句「获取账号资料中…」等网络往返；fetchMe 回来再覆盖成最新值。
async function renderCachedMe() {
  try {
    const al = await api().account_list();
    const rows = (al && Array.isArray(al.accounts)) ? al.accounts : [];
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i] || {};
      if (row.id === "main" && row.me) {
        const me = row.me;
        if (me.name || me.username || me.phone) renderMeCard(me);
        return;
      }
    }
  } catch (e) { /* 缓存只是首帧加速，失败交给 fetchMe */ }
}

function showAccountCard() {
  $.loginCard.hidden = true;
  $.acctCard.hidden = false;
  renderMePending();
  renderCachedMe();
}

function afterLoginAction() {
  stopPoll();
  showAccountCard();
  // 登录成功收起未登录提示条（2.1 afterLogin → hideGuestBar）
  const g = window.__t8guest;
  if (g && typeof g.hide === "function") g.hide();
  return fetchMe(epoch);
}

function doRetryMe() {
  // 手动重试：成功回填资料 + 清错误（T58 3.3 retryMe 562-579）。
  withSubmit($.btnRetryMe, local("重试中…"), async function () {
    let m = null;
    try { m = await api().me(); }
    catch (e) {
      return errShowAcct(local("重试获取资料失败：") + (e && e.message ? e.message : String(e)));
    }
    if (!m || !m.ok) {
      return errShowAcct(local("重试获取资料失败：") + ((m && m.error) || local("未能获取账号信息")));
    }
    renderMeCard(m);
  });
}

// —— T19f-D：账号卡「＋ 添加小号」跳转（设置页账号卡 st-add-btn 所在）——
function goSettings() {
  const r = window.__t8router;
  if (r && typeof r.navigate === "function") r.navigate("/settings");
  else window.location.hash = "#/settings";
}

// —— toast（settings.js/tasks.js 同款惰性单例；退出三态反馈承接 alert 逐字）——
let toaster = null;
function toast(type, text, detail) {
  if (!toaster) toaster = createToaster({ max: 5 });
  toaster.show({ type: type, text: text, detail: detail });
}

// —— 确认弹层（settings.js:305-343 同款 Promise 化；createOverlay 叠在登录
//    卡之上——.u-overlay 与登录层同 z，DOM 序后者在上，点窗外只关它）——
let confirmOv = null;
function confirmAskP(opts) {
  return new Promise(function (resolve) {
    let settled = false;
    const done = function (v) {
      if (settled) return;
      settled = true;
      resolve(v);
    };
    destroyConfirm();
    confirmOv = createOverlay({
      title: (opts && opts.title) || local("确认操作"),
      content: (opts && opts.content) || "",
      form: "modal",
      actions: [
        {
          key: "ok",
          label: (opts && opts.confirmLabel) || local("确定"),
          primary: !(opts && opts.danger),
          danger: !!(opts && opts.danger),
        },
        { key: "cancel", label: local("取消") },
      ],
      onAction: function (k) {
        if (k === "ok") done(true);   // 非 false → 组件自动 close
      },
      onClose: function () { done(false); },
      ariaLabel: (opts && opts.title) || local("确认操作"),
    });
    confirmOv.el.classList.add("lg-confirm");
    document.body.appendChild(confirmOv.el);
    confirmOv.open();
  });
}

function destroyConfirm() {
  if (confirmOv) {
    // 先 close 收敛 Promise（destroy 不触发 onClose，直接 destroy 会悬死 await）
    if (confirmOv.isOpen()) confirmOv.close("destroy");
    confirmOv.destroy();
    confirmOv = null;
  }
}

// —— T19f-D：退出登录（settings.js:1207-1285 / app.js:632-693 三态逐字承接；
//    本弹层内收口：promoted 刷账号卡、logged_out 切登录表单手机步）——
async function doLogoutBrowser(button, account) {
  if (button.disabled) return;
  button.disabled = true;
  const showError = account ? errShowAcct : errShow;
  showError("");
  try {
    await logoutBrowser();
  } catch {
    showError(local("退出此浏览器失败，请重试。"));
    button.disabled = false;
  }
}

let logoutBusy = false;
async function doLogoutAcct(btn) {
  if (logoutBusy) return;
  logoutBusy = true;
  if (btn) btn.disabled = true;
  try {
    // is_active 守卫（app.js:637-640 alert 逐字 → toast 承接）
    try {
      const ready = await bridgeReady(BRIDGE_TIMEOUT_MS);
      if (ready && await api().is_active()) {
        toast("error", local("有下载任务正在进行，请先到「下载中」中止下载后再退出。"));
        return;
      }
    } catch (e) { /* 探测失败不拦截（app.js:640 空 catch 原状） */ }

    // 有小号 → 提升语义（app.js:642-650）
    let hasAlt = false;
    try {
      const al = await api().account_list();
      if (al && al.ok && Array.isArray(al.accounts)) {
        hasAlt = al.accounts.some(function (x) {
          return x.id && x.id !== "main";
        });
      }
    } catch (e) { /* 拿不到按无小号走原确认 */ }

    if (hasAlt) {
      const ok = await confirmAskP({
        title: local("退出 Telegram 主号？"),
        content: local("登录中的小号将自动成为主号；本地任务与已下载文件不受影响。"),
        confirmLabel: local("退出并提升小号"),                  // app.js:597 逐字
        danger: true,
      });
      if (!ok) return;
    } else {
      const ok = await confirmAskP({
        title: local("退出 Telegram 账号？"),
        content: el("ul", { class: "lg-logout-details" }, [
          el("li", { text: local("下载服务将移除此 Telegram 账号的登录会话，下次需重新登录。") }),
          el("li", { text: local("任务清单和已下载的视频会保留。") }),
        ]),
        confirmLabel: local("退出 Telegram"),
        danger: true,
      });
      if (!ok) return;
    }

    let r = null;
    try { r = await api().logout(); }
    catch (e) {
      toast("error", local("退出登录失败"), (e && e.message) || String(e));
      return;
    }
    if (!r || !r.ok) {
      toast("error", (r && r.error) || local("退出登录失败"));   // app.js:652 逐字兜底
      return;
    }

    const mm = window.__t8me;
    if (r.stage === "promoted") {
      // 小号提升为主号：不切登录表单，账号卡刷新资料（app.js:609-630）
      toast("ok", local("小号已提升为主号"),                    // app.js:628 逐字
        r.warning ? local("重新连接中，重启后可自动恢复") : null);
      if (mm && typeof mm.sync === "function") {
        try { mm.sync(); } catch (e) { /* 镜像刷新失败不阻塞 */ }
      }
      renderMePending();
      fetchMe(epoch);
      return;
    }

    // stage=logged_out：清光回登录表单（app.js:655-686 收口，弹层内手机步起）
    stopPoll();
    showLoginForm("anonymous");
    setStep("phone");
    const g = window.__t8guest;
    if (g && typeof g.hide === "function") g.hide();       // app.js:677 hideGuestBar
    if (mm && typeof mm.reset === "function") mm.reset();  // 侧底 me 三串回未登录
    errShow("");
    errShowAcct("");
    noticeShow("");
  } finally {
    logoutBusy = false;
    if (btn) btn.disabled = false;
  }
}

// —— 游客态轮询（app.js 379-415：约 2s 一拍、document.hidden 跳过、
//    busy 门；发现 logged_in&&!guest → 转账号卡；发现登出 → 停轮询显手机步）——
function startPoll() {
  if (pollId != null) return;
  pollId = setInterval(pollTick, POLL_MS);
}
function stopPoll() {
  if (pollId != null) {
    clearInterval(pollId);
    pollId = null;
  }
}
async function pollTick() {
  const my = epoch;
  if (pollBusy || document.hidden) return;
  pollBusy = true;
  try {
    const st = await api().login_state();
    if (idle(my)) return;
    const verdict = resolvePollTick(st);
    if (verdict === "connected") {
      stopPoll();
      showAccountCard();
      fetchMe(my);
    } else if (verdict === "logged_out") {
      stopPoll();
      showLoginForm("anonymous");
      setStep("phone");
    }
  } catch (e) {
    /* 轮询静默容错（app.js:412 catch）；epoch 失效自然停 */
  } finally {
    pollBusy = false;
  }
}

// —— 登录卡形态切换 ——
function showLoginForm(entryState) {
  $.acctCard.hidden = true;
  $.loginCard.hidden = false;
  isGuestEntry = entryState === "guest";
  // 2.1 #guest-btn 恒显（app.js:66）：guest 态点击=收卡继续浏览；
  // anonymous 点击=进游客模式（doGuest 合一分支）。
  if ($.btnGuestEnter) $.btnGuestEnter.hidden = false;
}

// ------------------------------------------------------------
// DOM 构建（mount 恰一次；自身 try/catch 兜底 —— t8 契约 std2 J 项：
// 失败返回带错误文案的降级元素 + console.error，绝不抛 rejected Promise）
// ------------------------------------------------------------
function buildDom() {
  const labelPhone = el("label", { class: "lg-label", for: "lg-phone", text: local("手机号（含国家区号，不带 +）") });
  const labelCode = el("label", { class: "lg-label", for: "lg-code", text: local("Telegram 登录验证码") });
  const labelPwd = el("label", { class: "lg-label", for: "lg-pwd", text: local("两步验证密码") });

  $.inputPhone = el("input", {
    class: "lg-input", id: "lg-phone", type: "tel",
    inputmode: "tel", autocomplete: "tel", placeholder: "8613800000000",
    "aria-label": local("手机号"), enterkeyhint: "go",
  });
  $.inputCode = el("input", {
    class: "lg-input", id: "lg-code", type: "text",
    inputmode: "numeric", autocomplete: "one-time-code", placeholder: local("如 12345"),
    "aria-label": local("验证码"), enterkeyhint: "go",
  });
  $.inputPwd = el("input", {
    class: "lg-input", id: "lg-pwd", type: "password",
    autocomplete: "current-password", placeholder: local("2FA 密码"),
    "aria-label": local("两步验证密码"), enterkeyhint: "go",
  });

  $.btnPhone = el("button", { class: "u-btn u-btn--primary lg-block", type: "button", text: local("发送验证码"), onClick: function () { doSendCode(); } });
  $.btnQr = el("button", {
    class: "u-btn u-btn--ghost lg-block", type: "button",
    text: local("扫码登录（推荐）"), onClick: function () { startQrLogin(); },
  });
  $.btnQrRefresh = el("button", {
    class: "u-btn u-btn--ghost lg-block", type: "button", hidden: true,
    text: local("刷新二维码"), onClick: function () { startQrLogin(); },
  });
  $.qrImage = el("div", { class: "lg-qr", hidden: true });
  // T58 3.2：可恢复错误明示入口（默认隐藏；仅用户主动点击才进码步）。
  $.btnRecover = el("button", {
    class: "u-btn u-btn--ghost lg-block", type: "button", hidden: true,
    text: local("已收到验证码？直接输入"),
    onClick: function () { $.btnRecover.hidden = true; setStep("code"); },
  });
  $.btnCode = el("button", { class: "u-btn u-btn--primary lg-block", type: "button", text: local("登录"), onClick: function () { doVerifyCode(); } });
  // 2.1 code 步返回钮逐字「返回」（index.html:57）；pwd 步无返回钮（:59-62）
  $.btnBackCode = el("button", { class: "u-btn u-btn--ghost lg-block", type: "button", text: local("返回"), onClick: function () { setStep(prevStep("code")); } });
  // App-only 投递卡死态的出路：Telegram 只把验证码发到已登录会话时，
  // 已退出/已换机的用户在码步永远等不到，这里提供直接切扫码的入口。
  $.btnQrFromCode = el("button", {
    class: "u-btn u-btn--ghost lg-block", type: "button", hidden: true,
    text: local("收不到验证码？改用扫码登录"),
    onClick: function () { startQrLogin(); },
  });
  $.btnPwd = el("button", { class: "u-btn u-btn--primary lg-block", type: "button", text: local("确认"), onClick: function () { doVerifyPassword(); } });

  $.stepPhone = el("div", { class: "lg-step", dataset: { step: "phone" } },
    [labelPhone, $.inputPhone, $.btnPhone, $.btnRecover, $.btnQr]);
  $.stepQr = el("div", { class: "lg-step", dataset: { step: "qr" }, hidden: true },
    [$.qrImage, $.btnQrRefresh]);
  $.stepCode = el("div", { class: "lg-step", dataset: { step: "code" }, hidden: true },
    [labelCode, $.inputCode, $.btnCode, $.btnBackCode, $.btnQrFromCode]);
  $.stepPwd = el("div", { class: "lg-step", dataset: { step: "pwd" }, hidden: true },
    [labelPwd, $.inputPwd, $.btnPwd]);
  stepEls.phone = $.stepPhone;
  stepEls.qr = $.stepQr;
  stepEls.code = $.stepCode;
  stepEls.pwd = $.stepPwd;

  $.err = el("p", { class: "lg-err", role: "alert", hidden: true, text: "" });
  $.notice = el("p", { class: "lg-notice", hidden: true, text: "" });

  $.btnGuestEnter = el("button", {
    class: "u-btn u-btn--ghost lg-block lg-guest-btn", type: "button",
    text: local("暂不登录（游客模式）"),
    onClick: function () { doGuest(); },
  });

  // 登录卡（2.1 .login-card 解剖逐序：logo-badge→h1→sub→三步→err→notice→
  // #guest-btn；旧壳 index.html:40-67。步骤指示点/lg-note 为 2.1 所无，不设）
  // T65 弦：徽章内挂同源 XIAN（构造失败回退文字徽标，降级不白屏）
  function brandBadge(size) {
    const badge = el("div", { class: "lg-logo-badge xian-host", "aria-hidden": "true" });
    if (!mountXian(badge, { size, state: "idle", decorative: true })) badge.textContent = "TG";
    return badge;
  }
  const projectTitle = local("TG 视频下载器");
  const logoBadge = brandBadge(40);
  const cardTitle = el("h1", { class: "lg-title", text: projectTitle });
  const cardSub = el("p", { class: "lg-sub", text: local("登录后开始下载频道视频") });

  $.btnBrowserLogoutGuest = el("button", {
    class: "lg-web-logout", type: "button", hidden: true,
    text: local("退出此浏览器"),
    onClick: function () { doLogoutBrowser(this, false); },
  });

  $.loginCard = el("div", {
    class: "u-card lg-card lg-login-card", role: "dialog",
    "aria-label": local("登录"), "aria-busy": "false",
  }, [logoBadge, cardTitle, cardSub, $.stepPhone, $.stepCode, $.stepPwd,
    $.stepQr, $.err, $.notice, $.btnGuestEnter, $.btnBrowserLogoutGuest]);

  // Only the logged-in presentation is replaced; all account actions preserve
  // the existing settings, task-library, and logout-confirmation callbacks.
  $.meAvatar = el("div", { class: "lg-avatar", "aria-hidden": "true", text: "…" });
  $.meName = el("div", { class: "lg-me-name", text: "" });
  $.meUser = el("div", { class: "lg-me-user", text: "" });
  $.meUserAccessible = el("span", { class: "lg-account-sr", text: "" });
  const meRow = el("div", { class: "lg-me" }, [
    $.meAvatar,
    el("div", { class: "lg-me-meta" }, [$.meName, $.meUser, $.meUserAccessible]),
  ]);
  $.acctErr = el("p", { class: "lg-err", role: "alert", hidden: true, text: "" });
  $.btnRetryMe = el("button", {
    class: "lg-account-link", type: "button", hidden: true,
    text: local("重试获取资料"),
    onClick: function () { doRetryMe(); },
  });
  $.btnGoTasks = el("button", {
    class: "lg-account-link", type: "button",
    text: local("去任务库"),
    onClick: function () { goTasks(); },
  });
  $.btnAddAcct = el("button", {
    class: "u-btn u-btn--primary lg-account-manage", type: "button",
    "aria-labelledby": "lg-account-manage-title", "aria-describedby": "lg-account-options",
    onClick: function () { goSettings(); },
  }, [
    el("span", { id: "lg-account-manage-title", text: local("管理账号") }),
    el("span", { class: "lg-account-guide", id: "lg-account-options", text: local("添加小号、查看账号状态") }),
    el("span", { class: "lg-account-arrow", "aria-hidden": "true", text: "›" }),
  ]);
  $.btnLogout = el("button", {
    class: "lg-account-link lg-account-logout", type: "button",
    text: local("退出 Telegram"),
    onClick: function () { doLogoutAcct(this); },
  });
  $.btnBrowserLogout = el("button", {
    class: "lg-account-link", type: "button", hidden: true,
    text: local("退出此浏览器"),
    title: local("仅结束网页会话，Telegram 和下载任务不受影响"),
    onClick: function () { doLogoutBrowser(this, true); },
  });
  $.acctCard = el("section", {
    class: "u-card lg-card lg-account", role: "dialog", "aria-labelledby": "lg-account-heading", hidden: true,
  }, [
    el("header", { class: "lg-account-head" }, [
      brandBadge(34),
      el("h1", { id: "lg-account-heading", class: "lg-title", text: projectTitle }),
      el("span", { class: "lg-account-status", text: local("已登录") }),
    ]),
    meRow, $.acctErr, $.btnRetryMe, $.btnAddAcct,
    el("div", { class: "lg-account-links" }, [$.btnGoTasks, $.btnBrowserLogout, $.btnLogout]),
  ]);

  submitLabels.set($.btnPhone, local("发送验证码"));
  submitLabels.set($.btnQrFromCode, local("收不到验证码？改用扫码登录"));
  submitLabels.set($.btnQr, local("扫码登录（推荐）"));
  submitLabels.set($.btnQrRefresh, local("刷新二维码"));
  submitLabels.set($.btnCode, local("登录"));
  submitLabels.set($.btnPwd, local("确认"));
  submitLabels.set($.btnRetryMe, local("重试获取资料"));
  submitLabels.set($.btnGuestEnter, local("暂不登录（游客模式）"));

  // 构建信息随弹层卡底部走，不再固定在视口底部。
  function buildFooter() {
    return el("footer", { class: "lg-build", "aria-label": local("版本信息"), hidden: true }, [
      el("span", { class: "lg-build-label" }),
      el("a", { class: "lg-build-link", target: "_blank", rel: "noopener noreferrer",
        text: PROJECT_LINK_LABEL }),
    ]);
  }
  $.buildFoot = buildFooter();
  $.buildFootAcct = buildFooter();
  $.loginCard.append($.buildFoot);
  $.acctCard.append($.buildFootAcct);

  // 弹层根（2.1 .login-mask：fixed 遮罩盖在当前版面上，只含卡）
  const view = el("div", { class: "lg-view", "data-view-name": "login" },
    [$.loginCard, $.acctCard]);
  return view;
}

// mount：缓存节点（router keep-alive 首进恰一次；返回 Node 本值）。
export function mount(container) {
  if (root) return root;
  try {
    root = buildDom();
    return root;
  } catch (e) {
    // 兜底降级元素（契约 R2 教训：不让 rejected Promise 进 mounts 缓存）。
    console.error("[v22login] 登录视图构建失败：", e);
    root = el("div", { class: "lg-view", "data-view-name": "login" },
      el("p", { class: "lg-err", role: "alert", text: local("登录视图加载失败，请稍后重试。") }));
    return root;
  }
}

// ------------------------------------------------------------
// 生命周期
// ------------------------------------------------------------

function resetTransient() {
  stopPoll();
  pollBusy = false;
  if (busy) setBusyUi(false);
  if ($.inputPhone) $.inputPhone.value = "";   // 重开卡清值（app.js showLoginCard 360-363）
  if ($.inputCode) $.inputCode.value = "";
  if ($.inputPwd) $.inputPwd.value = "";
  errShow("");
  errShowAcct("");
  noticeShow("");
}

// 页脚构建信息：/auth/status 与首跑页同源（version/build），缺值为开发态。
// 只在首次进入拉一次；失败保持空白，不影响登录流程。
async function loadBuildFoot() {
  if (buildFootLoaded || (!$.buildFoot && !$.buildFootAcct)) return;
  buildFootLoaded = true;
  try {
    const resp = await fetch("/auth/status", { cache: "no-store" });
    if (!resp.ok) return;
    const st = await resp.json();
    const browser = hasBrowserSession(st);
    if ($.btnBrowserLogout) $.btnBrowserLogout.hidden = !browser;
    if ($.btnBrowserLogoutGuest) $.btnBrowserLogoutGuest.hidden = !browser;
    for (const foot of [$.buildFoot, $.buildFootAcct]) {
      if (!foot) continue;
      foot.querySelector(".lg-build-label").textContent = buildLabel(st);
      foot.querySelector(".lg-build-link").href = projectLink(st);
      foot.hidden = false;
    }
  } catch (e) { /* 页脚只是附加信息 */ }
}

// onEnter：login_state 定初始态 → connect 复核（零发码，T58 2.2/3.1）。
//   connected → 账号卡 + me；
//   guest     → 受限提示条 + 登录卡 + “继续游客浏览”（不调 set_guest）；
//   anonymous → 登录卡 + “暂不登录（游客模式）”（set_guest(true) 成功跳转）；
//   connect 复核：need_code / has_session（本轮已发码）→ 卡首现即码步；
//   need_phone + phone_prefill → 仅预填（绝不触发发送）；
//   已就绪 → 账号卡。guest 态卡片前台期间起 2s 轮询。
export function onEnter(params) {
  resetTransient();
  loadBuildFoot();
  // 受控提示消费（2.1 showLoginCard(notice) 口径：notice 与错误互不残留；
  // params.notice 经 router.navigate opts 直达，pendingNotice 兜 openLogin 入口）
  const notice = (params && params.notice) || pendingNotice;
  pendingNotice = "";
  if (notice) noticeShow(notice);
  // T17 手势增量：聚焦保持（虚拟键盘遮挡补偿；幂等）
  if (!gsDetach.length && root) gsDetach = [attachFocusKeep(root)];
  const my = ++epoch;
  (async function () {
    const bridgeOk = await bridgeReady(BRIDGE_TIMEOUT_MS);
    if (idle(my)) return;
    if (!bridgeOk) {
      showLoginForm("anonymous");
      setStep("phone");
      noticeShow(local("正在连接应用服务…完成后即可登录"));
      return;
    }
    let st = null;
    try { st = await api().login_state(); } catch (e) { st = null; }
    if (st && st.notice) noticeShow(st.notice);
    if (idle(my)) return;
    const entry = resolveEntryState(st);
    if (entry === "connected") {
      showAccountCard();
      fetchMe(my);
      return;
    }
    if (st && st.qr && st.qr.active) {
      showLoginForm(entry);
      setStep("qr");
      if ($.qrImage) $.qrImage.hidden = false;
      if ($.btnQrRefresh) $.btnQrRefresh.hidden = false;
      startQrPoll();
      return;
    }
    showLoginForm(entry);
    // 发码中（has_session 新语义=本轮 _code_sent）：卡首现即码步
    //（app.js:241-252 口径；guest 同样只信后端发码信号）。
    setStep(st && st.has_session ? "code" : "phone");
    if (st && st.qr && st.qr.need_password) setStep("pwd");
    let r = null;
    try { r = await api().connect(); } catch (e) { r = null; }
    if (idle(my)) return;
    const codeStep = (r && r.ok && r.stage === "need_code") ||
                     (st && st.has_session && !(r && r.busy));
    if (r && r.ok && (r.stage === "ready" || !r.stage)) {
      // connect 复核发现已就绪 → 账号卡（connect 全路径零发码）。
      showAccountCard();
      fetchMe(my);
      return;
    }
    if (r && r.ok && r.stage === "qr_waiting") {
      setStep("qr");
      if ($.qrImage) $.qrImage.hidden = false;
      if ($.btnQrRefresh) $.btnQrRefresh.hidden = false;
      startQrPoll();
      return;
    }
    if (codeStep) {
      setStep("code");
      if (r && r.warning) errShow(r.warning);
      else if (r && r.notice) noticeShow(r.notice);
    } else if (r && r.ok && r.stage === "need_phone") {
      setStep("phone");
      // T58 3.1：cfg 旧手机号仅预填输入框，不触发任何发送。
      if (r.phone_prefill) $.inputPhone.value = r.phone_prefill;
    } else {
      setStep("phone");
      if (r && !r.ok) errShow(r.error || "");
      else if (r && r.warning) errShow(r.warning);
    }
    if (entry === "guest") startPoll();
  })();
}

// onLeave：全局资源全清（轮询 clearInterval；epoch 使在途回调失效；
// 元素级监听随 keep-alive 节点常驻属缓存语义，零 window 级订阅残留）。
export function onLeave() {
  epoch++;
  stopPoll();
  stopQrPoll();
  pollBusy = false;
  if (busy) setBusyUi(false);
  destroyConfirm(); // T19f-D：离场收确认弹层（close 先行收敛 await）
  // T17 手势增量对称回收（attach* 均返回 detach）
  for (let i = 0; i < gsDetach.length; i++) gsDetach[i]();
  gsDetach = [];
}
