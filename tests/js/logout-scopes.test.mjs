// Static contract: Telegram account disconnect, browser-session sign-out and
// native client close are separate actions. No test performs a real logout.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { t } from "../../web/js/i18n.js";

const ROOT = new URL("../../", import.meta.url);
const read = (name) => readFileSync(new URL(name, ROOT), "utf8");
const ROUTER = read("web/js/router.js");
const LOGIN = read("web/js/views/login.js");
const SETTINGS = read("web/js/views/settings.js");

function block(source, startNeedle, endNeedle) {
  const start = source.indexOf(startNeedle);
  assert.ok(start >= 0, "missing " + startNeedle);
  const end = source.indexOf(endNeedle, start);
  return source.slice(start, end > start ? end : source.length);
}

test("the app shell has no Telegram logout action", () => {
  assert.doesNotMatch(ROUTER, /sh-me-logout/);
  assert.doesNotMatch(ROUTER, /onMeLogout/);
  assert.doesNotMatch(ROUTER, /api\.logout\s*\(/);
  assert.match(ROUTER, /data-nav="login"/,
    "the account entry still opens the login/account overlay");
});

test("the login overlay only signs out the browser session", () => {
  assert.doesNotMatch(LOGIN, /doLogoutAcct/);
  assert.doesNotMatch(LOGIN, /api\(\)\.logout/);
  assert.doesNotMatch(LOGIN, /confirmLabel/);
  assert.doesNotMatch(LOGIN, /退出 Telegram 账号/);
  assert.match(LOGIN, /await logoutBrowser\(\)/);
  assert.match(LOGIN, /t\("browserLogout"\)/);
});

test("settings keeps each account's own disconnect action", () => {
  const main = block(SETTINGS, "function mainRow(", "function altRow(");
  assert.match(main, /logoutButton\(\)/);
  const logout = block(SETTINGS, "function logoutButton(", "function applyLogoutScopeHint(");
  assert.match(logout, /doLogout\(e\.currentTarget\)/);
  const alt = block(SETTINGS, "function altRow(", "function logoutButton(");
  assert.match(alt, /askRemove\(a\.id\)/);
  assert.doesNotMatch(alt, /logoutButton|doLogout/);
  const remove = block(SETTINGS, "async function askRemove(", "// ============================================================\n// 退出登录");
  assert.match(remove, /account_remove/);
  assert.match(remove, /t\("removeAltTitle", activeLanguage\(\)\)/);
  assert.match(remove, /t\("removeAltConfirm", activeLanguage\(\)\)/);
});

test("main-account promotion, busy guard and active-download refusal survive", () => {
  assert.match(SETTINGS, /r\.stage === "promoted"/);
  assert.match(SETTINGS, /logoutBusy/);
  assert.match(SETTINGS, /api\.is_active\(\)/);
  assert.match(SETTINGS, /有下载任务正在进行/);
  assert.match(SETTINGS, /title: t\("logoutMainTitle", activeLanguage\(\)\)/);
  assert.match(SETTINGS, /confirmLabel: t\("promoteConfirm", activeLanguage\(\)\)/);
});

test("browser-session sign-out stays independent", () => {
  assert.match(SETTINGS, /logoutBrowser\(\)/);
  assert.match(SETTINGS, /data-i18n": "browserLogout"/);
  assert.match(SETTINGS, /text: t\("stWebNote"\)/);
  assert.match(t("stWebNote", "zh-CN"), /只结束浏览器管理员会话/);
  assert.match(t("stWebNote", "en"), /Telegram sign-in and downloads are unchanged/);
  assert.match(t("stWebNote", "ja"), /Telegram/);
});

test("client exit is only the native window and has no web RPC", () => {
  for (const source of [ROUTER, LOGIN, SETTINGS]) {
    assert.doesNotMatch(source, /close_window|closeWindow|quit_app|exit_app|window\.close\(/);
  }
  assert.equal(t("clientExit", "zh-CN"), "关闭客户端窗口");
  assert.equal(t("clientExit", "en"), "Close the app window");
  assert.equal(t("clientExit", "ja"), "アプリのウィンドウを閉じる");
});

test("three sign-out scopes have distinct zh/en/ja copy", () => {
  const scopes = ["logoutAction", "browserLogout", "disconnectAlt", "clientExit"];
  for (const key of scopes) {
    assert.notEqual(t(key, "zh-CN"), t(key, "en"));
    assert.notEqual(t(key, "zh-CN"), t(key, "ja"));
    assert.notEqual(t(key, "en"), t(key, "ja"));
  }
  assert.match(SETTINGS, /desktopLogoutScopeNote/);
  assert.match(SETTINGS, /headlessLogoutScopeNote/);
  assert.match(t("desktopLogoutScopeNote", "zh-CN"), /下载中无法断开/);
  assert.match(t("headlessLogoutScopeNote", "zh-CN"), /Web 服务/);
});
