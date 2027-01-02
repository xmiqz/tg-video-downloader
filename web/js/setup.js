import { serviceRoot } from "./browser-session.js";

// Keep setup and login transitions relative to the current installation.
const location = {
  get pathname() { return globalThis.location.pathname.slice(serviceRoot.length); },
  replace(path) { globalThis.location.replace(serviceRoot + path); },
};
import { activeLanguage, languageOptions, languagePreference, setLanguage, t, tr } from "./i18n.js";
import { buildLabel, projectLink, PROJECT_LINK_LABEL } from "./build-label.js";

const $ = (id) => document.getElementById(id);

const COPY = {
  "TG 视频下载器 · 首次设置": ["TG Video Downloader · Setup", "TG 動画ダウンローダー · 初期設定"],
  "准备你的下载服务": ["Set up your download service", "ダウンロードサービスを設定"],
  "设置进度": ["Setup progress", "設定の進捗"],
  "管理员": ["Admin", "管理者"],
  "欢迎": ["Welcome", "ようこそ"],
  "手机号": ["Phone number", "電話番号"],
  "验证码": ["Verification code", "確認コード"],
  "完成": ["Done", "完了"],
  "先给这个 Web 服务设置管理员密码。它只用于保护浏览器界面，不是 Telegram 两步验证密码。": ["Set an admin password for this web service. It protects the browser interface and is not your Telegram two-step verification password.", "この Web サービスの管理者パスワードを設定します。ブラウザー画面を保護するもので、Telegram の二段階認証パスワードとは異なります。"],
  "一次性初始化令牌": ["One-time setup token", "初期設定用ワンタイムトークン"],
  "令牌位于数据目录的": ["Find the token in the data directory's", "トークンはデータディレクトリの"],
  "文件。设置成功后该文件会被删除。": ["file. The file is removed after setup.", "ファイルにあります。設定が完了するとファイルは削除されます。"],
  "管理员密码": ["Admin password", "管理者パスワード"],
  "再次输入密码": ["Confirm password", "パスワードを再入力"],
  "保存中…": ["Saving…", "保存中…"],
  "设置并继续": ["Set up and continue", "設定して続ける"],
  "输入管理员密码以继续。": ["Enter the admin password to continue.", "管理者パスワードを入力してください。"],
  "记住此设备（7 天）": ["Remember this device for 7 days", "この端末を 7 日間記憶する"],
  "登录中…": ["Signing in…", "ログイン中…"],
  "登录": ["Sign in", "ログイン"],
  "接下来连接 Telegram。程序内置公开 API 凭证，通常可以直接跳过凭据步骤。": ["Next, connect Telegram. Public API credentials are built in, so you can usually skip the credentials step.", "次に Telegram に接続します。公開 API 認証情報が組み込まれているため、通常は認証情報の入力を省略できます。"],
  "登录会话保存在数据卷": ["The sign-in session is stored on the data volume", "ログインセッションはデータボリュームに保存されます"],
  "不会读取联系人": ["Contacts are not read", "連絡先は読み取りません"],
  "验证码与 2FA 只提交给 Telegram": ["Codes and two-step verification passwords are sent only to Telegram", "確認コードと二段階認証パスワードは Telegram にのみ送信します"],
  "开始连接": ["Connect", "接続を開始"],
  "填写自己的 API 凭证，或两者都留空使用内置凭证。": ["Enter your own credentials, or leave both fields blank to use the built-in credentials.", "独自の API 認証情報を入力するか、両方を空欄にして内蔵の認証情報を使います。"],
  "可留空": ["Optional", "任意"],
  "如需自定义，请在 my.telegram.org/apps 创建应用。": ["To use your own credentials, create an app at my.telegram.org/apps.", "独自の認証情報を使うには、my.telegram.org/apps でアプリを作成してください。"],
  "返回": ["Back", "戻る"],
  "继续": ["Continue", "続ける"],
  "推荐用手机 Telegram 扫码登录，无需等待短信或 App 推送。": ["Recommended: scan the code in the Telegram mobile app instead of waiting for a text or notification.", "Telegram モバイルアプリで QR コードを読み取る方法がおすすめです。SMS やアプリ通知を待つ必要はありません。"],
  "Telegram 登录二维码": ["Telegram sign-in QR code", "Telegram ログイン用 QR コード"],
  "打开手机 Telegram → 设置 → 已登录设备 → 扫码登录。": ["In the Telegram mobile app, open Settings → Devices → Link Desktop Device and scan the code.", "Telegram モバイルアプリで「設定」→「デバイス」→「デスクトップ端末をリンク」を開き、QR コードを読み取ります。"],
  "改用手机号": ["Use a phone number instead", "電話番号でログイン"],
  "刷新二维码": ["Refresh QR code", "QR コードを更新"],
  "输入包含国家区号的手机号，开头不要加": ["Enter your phone number with the country code, without a leading", "国番号を含む電話番号を入力し、先頭に"],
  "。": [".", "は付けないでください。"],
  "发送中…": ["Sending…", "送信中…"],
  "发送验证码": ["Send verification code", "確認コードを送信"],
  "请按页面上方提示的渠道，填写 Telegram 发来的最新验证码。": ["Use the latest verification code from Telegram, delivered via the method shown above.", "上に表示された方法で Telegram から届いた最新の確認コードを入力してください。"],
  "重新发送": ["Resend", "再送信"],
  "验证中…": ["Verifying…", "確認中…"],
  "验证": ["Verify", "確認"],
  "此账号启用了两步验证，请输入 Telegram 两步验证密码。": ["Two-step verification is enabled on this account. Enter your Telegram two-step verification password.", "二段階認証が有効です。Telegram の二段階認証パスワードを入力してください。"],
  "Telegram 两步验证密码": ["Telegram two-step verification password", "Telegram 二段階認証パスワード"],
  "完成登录": ["Finish signing in", "ログインを完了"],
  "设置完成": ["Setup complete", "設定完了"],
  "Telegram 已连接，任务和下载内容会保存在服务端数据目录。": ["Telegram is connected. Tasks and downloads are saved in the server's data directory.", "Telegram に接続しました。タスクとダウンロードはサーバーのデータディレクトリに保存されます。"],
  "进入下载器": ["Open downloader", "ダウンローダーを開く"],
  "处理中…": ["Working…", "処理中…"],
  "管理员会话已过期，请重新登录": ["The admin session has expired. Please sign in again.", "管理者セッションの有効期限が切れました。再度ログインしてください。"],
  "无法连接服务，请刷新页面重试": ["Could not connect to the service. Reload the page to try again.", "サービスに接続できません。ページを再読み込みして再試行してください。"],
  "两次输入的密码不一致": ["The passwords do not match.", "パスワードが一致しません。"],
  "设置中…": ["Setting up…", "設定中…"],
  "api_id 与 api_hash 需要同时填写，或两者都留空": ["Enter both api_id and api_hash, or leave both blank.", "api_id と api_hash の両方を入力するか、両方を空欄にしてください。"],
  "正在生成二维码…": ["Generating QR code…", "QR コードを作成中…"],
  "生成二维码失败": ["Could not generate the QR code.", "QR コードを作成できませんでした。"],
  "请用手机 Telegram 扫码。": ["Scan the code in the Telegram mobile app.", "Telegram モバイルアプリで QR コードを読み取ってください。"],
  "二维码已失效，请刷新": ["This QR code has expired. Refresh it to try again.", "QR コードの有効期限が切れました。更新して再試行してください。"],
  "请输入手机号": ["Enter your phone number.", "電話番号を入力してください。"],
  "发送失败": ["Could not send the verification code.", "確認コードを送信できませんでした。"],
  "验证失败": ["Verification failed.", "確認できませんでした。"]
};
function local(zh) {
  const copy = COPY[zh];
  if (!copy) throw new Error("Missing setup locale text: " + zh);
  return tr(zh, ...copy);
}

function localizeSetup() {
  document.documentElement.lang = activeLanguage();
  document.title = location.pathname === "/login" ? t("login") + " - " + t("app") : local("TG 视频下载器 · 首次设置");
  const choice = $("setup-language");
  for (const [index, item] of languageOptions().entries()) {
    if (choice.options[index]) choice.options[index].textContent = item.label;
    else choice.add(new Option(item.label, item.value));
  }
  choice.value = languagePreference();
  document.querySelectorAll("[data-locale-copy]").forEach(n => {
    n.textContent = local(n.getAttribute("data-locale-copy"));
  });
  document.querySelectorAll("[data-locale-button]:not([disabled])").forEach(n => {
    n.textContent = local(n.getAttribute("data-locale-button"));
  });
  for (const attr of ["aria-label", "placeholder", "data-busy"]) {
    const key = "data-locale-" + attr;
    document.querySelectorAll("[" + key + "]").forEach(n => {
      n.setAttribute(attr, local(n.getAttribute(key)));
    });
  }
  document.querySelector('[data-i18n="language"]').textContent = t("language");
}

$("setup-language").addEventListener("change", ev => {
  if (setLanguage(ev.target.value)) localizeSetup();
});
window.addEventListener("languagechange", localizeSetup);
localizeSetup();

const steps = {
  admin: "admin-form",
  login: "login-form",
  welcome: "welcome-step",
  credentials: "credentials-form",
  qr: "qr-step",
  phone: "phone-form",
  code: "code-form",
  password: "password-form",
  done: "done-step",
};
const progressOrder = ["admin", "welcome", "credentials", "qr", "phone", "code", "done"];
let phase = location.pathname === "/login" ? "login" : "admin";
let setupMode = location.pathname === "/setup";
let qrPollId = null;

function showError(message) {
  const node = $("error");
  node.textContent = message || "";
  node.hidden = !message;
}

function showNotice(message) {
  const node = $("notice");
  if (!node) return;
  node.textContent = message || "";
  node.hidden = !message;
}

function stopQrPoll() {
  if (qrPollId) {
    clearInterval(qrPollId);
    qrPollId = null;
  }
}

function renderFoot(status) {
  const label = $("build-info");
  if (label) label.textContent = buildLabel(status);
  const link = $("project-link");
  if (link) {
    link.href = projectLink(status);
    link.textContent = PROJECT_LINK_LABEL;
  }
}

function setPhase(next) {
  stopQrPoll();
  phase = next;
  Object.entries(steps).forEach(([name, id]) => {
    $(id).hidden = name !== next;
  });
  const index = progressOrder.indexOf(next === "login" || next === "password"
    ? (next === "password" ? "code" : "admin") : next);
  document.querySelectorAll("#progress li").forEach((node, i) => {
    const phaseName = node.dataset.phase;
    const phaseIndex = progressOrder.indexOf(phaseName);
    node.classList.toggle("active", phaseIndex === index);
    node.classList.toggle("done", phaseIndex >= 0 && phaseIndex < index);
  });
  const focus = document.querySelector(`#${steps[next]} input, #${steps[next]} button`);
  if (focus) setTimeout(() => focus.focus(), 40);
}

function busy(form, on, label) {
  const button = form.querySelector("button[type=submit]");
  if (!button) return;
  if (on) {
    button.dataset.label = button.textContent;
    button.textContent = label || button.dataset.busy || local("处理中…");
    button.disabled = true;
  } else {
    const key = button.getAttribute("data-locale-button");
    button.textContent = key ? local(key) : button.dataset.label || button.textContent;
    button.disabled = false;
  }
}

async function jsonFetch(url, body) {
  const resp = await fetch(serviceRoot + url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  let data = null;
  try { data = await resp.json(); } catch (e) {}
  if (!resp.ok || !data || data.ok === false) {
    if (resp.status === 401 && url !== "/auth/login") {
      location.replace("/login");
    }
    throw new Error((data && data.error) || `HTTP ${resp.status}`);
  }
  return data;
}

async function rpc(method, ...params) {
  const resp = await fetch(serviceRoot + "/rpc", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ method, params }),
  });
  let data = null;
  try { data = await resp.json(); } catch (e) {}
  if (resp.status === 401) {
    if (location.pathname !== "/login") location.replace("/login");
    setPhase("login");
    throw new Error((data && data.error) || local("管理员会话已过期，请重新登录"));
  }
  if (!resp.ok) throw new Error((data && data.error) || `HTTP ${resp.status}`);
  return data;
}

async function continueAfterAdmin() {
  const state = await rpc("login_state").catch(() => null);
  if (state && state.logged_in) {
    setPhase("done");
  } else if (state && state.qr && state.qr.need_password) {
    setPhase("password");
  } else if (setupMode) {
    setPhase("welcome");
  } else {
    location.replace("/");
  }
}

async function init() {
  let status;
  try {
    const resp = await fetch(serviceRoot + "/auth/status", { cache: "no-store" });
    status = await resp.json();
    renderFoot(status);
  } catch (e) {
    renderFoot(null);
    showError(local("无法连接服务，请刷新页面重试"));
    return;
  }
  if (status.setup_required) {
    setupMode = true;
    setPhase("admin");
    return;
  }
  if (!status.configured) {
    setPhase("welcome");
    return;
  }
  if (status.authenticated) {
    await continueAfterAdmin();
    return;
  }
  // 已配置的服务：任何新浏览器都必须先输入管理员密码。
  // 未认证时进入 Telegram 设置向导会让用户在 401 上打转，也会暴露
  // 一个本应登录后才能看到的页面。
  setupMode = false;
  setPhase("login");
}

$("admin-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const first = $("admin-password").value;
  if (first !== $("admin-password-2").value) {
    showError(local("两次输入的密码不一致"));
    return;
  }
  const form = event.currentTarget;
  busy(form, true, local("设置中…"));
  try {
    await jsonFetch("/auth/setup", {
      bootstrap_token: $("bootstrap-token").value,
      password: first,
    });
    $("admin-password").value = "";
    $("admin-password-2").value = "";
    $("bootstrap-token").value = "";
    await continueAfterAdmin();
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const form = event.currentTarget;
  busy(form, true, local("登录中…"));
  try {
    await jsonFetch("/auth/login", {
      password: $("login-password").value,
      remember: $("login-remember").checked,
    });
    $("login-password").value = "";
    location.replace("/");
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

document.querySelectorAll("[data-back]").forEach((button) => {
  button.addEventListener("click", () => setPhase(button.dataset.back));
});
document.querySelectorAll("[data-next]").forEach((button) => {
  button.addEventListener("click", () => setPhase(button.dataset.next));
});

$("credentials-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const form = event.currentTarget;
  const apiId = $("api-id").value.trim();
  const apiHash = $("api-hash").value.trim();
  if (!!apiId !== !!apiHash) {
    showError(local("api_id 与 api_hash 需要同时填写，或两者都留空"));
    return;
  }
  busy(form, true, local("保存中…"));
  try {
    if (apiId) await rpc("set_api_credentials", apiId, apiHash);
    setPhase("qr");
    await startQrLogin();
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

async function startQrLogin() {
  stopQrPoll();
  showError("");
  showNotice(local("正在生成二维码…"));
  const image = $("qr-image");
  if (image) image.innerHTML = "";
  try {
    const result = await rpc("qr_login_start");
    if (!result || !result.ok) throw new Error((result && result.error) || local("生成二维码失败"));
    if (image) image.innerHTML = result.svg || "";
    showNotice(result.expires_in
      ? tr("二维码 " + result.expires_in + " 秒内有效，扫码后无需重复点击。",
           "The QR code expires in " + result.expires_in + "s. You only need to scan it once.",
           "QR コードは " + result.expires_in + " 秒間有効です。一度だけ読み取ってください。")
      : local("请用手机 Telegram 扫码。"));
    stopQrPoll();
    qrPollId = setInterval(async () => {
      try {
        const state = await rpc("qr_login_poll");
        if (!state || !state.ok) {
          stopQrPoll();
          showError(state && state.error ? state.error : local("二维码已失效，请刷新"));
          return;
        }
        if (state.stage === "need_password") {
          stopQrPoll();
          setPhase("password");
        } else if (state.stage === "ready") {
          stopQrPoll();
          setPhase("done");
        }
      } catch (e) {
        stopQrPoll();
        showError(e.message);
      }
    }, 1500);
  } catch (e) {
    showError(e.message);
    showNotice("");
  }
}

$("qr-refresh")?.addEventListener("click", () => startQrLogin());

$("phone-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  showNotice("");
  stopQrPoll();
  const form = event.currentTarget;
  const phone = $("phone").value.trim().replace(/^\+/, "");
  if (!phone) {
    showError(local("请输入手机号"));
    return;
  }
  busy(form, true, local("发送中…"));
  try {
    const result = await rpc("send_code", phone);
    if (!result || !result.ok) throw new Error((result && result.error) || local("发送失败"));
    if (result.warning) showError(result.warning);
    if (result.notice) showNotice(result.notice);
    setPhase("code");
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

$("code-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const form = event.currentTarget;
  busy(form, true, local("验证中…"));
  try {
    const result = await rpc("verify_code", $("code").value.trim());
    if (!result || !result.ok) throw new Error((result && result.error) || local("验证失败"));
    if (result.stage === "need_password") {
      setPhase("password");
    } else {
      $("code").value = "";
      setPhase("done");
    }
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

$("password-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const form = event.currentTarget;
  busy(form, true, local("验证中…"));
  try {
    const password = $("tg-password").value;
    const state = await rpc("qr_login_status").catch(() => null);
    const result = state && state.stage === "need_password"
      ? await rpc("qr_login_password", password)
      : await rpc("verify_password", password);
    if (!result || !result.ok) throw new Error((result && result.error) || local("验证失败"));
    $("tg-password").value = "";
    setPhase("done");
  } catch (e) {
    showError(e.message);
  } finally {
    busy(form, false);
  }
});

$("enter-app").addEventListener("click", () => location.replace("/"));
init();
