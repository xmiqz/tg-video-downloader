import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const ROOT = new URL("../../", import.meta.url);
const read = (name) => readFileSync(new URL(name, ROOT), "utf8");

const SETUP_HTML = read("web/setup.html");
const SETUP_CSS = read("web/css/setup.css");
const LOGIN_JS = read("web/js/views/login.js");
const SETTINGS_JS = read("web/js/views/settings.js");
const LOGIN_CSS = read("web/css/views/login.css");

function rule(css, selector) {
  const start = css.indexOf(selector + " {");
  if (start < 0) return "";
  const open = css.indexOf("{", start);
  const close = css.indexOf("}", open);
  return close < 0 ? "" : css.slice(open + 1, close);
}

test("setup uses the shared XIAN app icon instead of a text badge", () => {
  assert.match(SETUP_HTML,
    /<img\s+class="setup-logo"\s+src="\/assets\/xian-icon\.svg"/,
    "首次设置页必须使用同源新版图标");
  assert.doesNotMatch(SETUP_HTML, /class="setup-logo">TG</,
    "首次设置页不得回退到无品牌文字徽标");
  assert.match(rule(SETUP_CSS, ".setup-logo"), /object-fit:\s*contain/,
    "同源 SVG 图标需按原比例渲染");
});

test("login build label lives inside the dialog and includes the build field", () => {
  assert.match(LOGIN_JS, /import \{ buildLabel, projectLink, PROJECT_LINK_LABEL \} from "\.\.\/build-label\.js"/);
  assert.match(LOGIN_JS, /\$\.loginCard\.append\(\$\.buildFoot\)/,
    "版本信息必须挂在登录弹层卡内");
  assert.match(LOGIN_JS, /\$\.acctCard\.append\(\$\.buildFootAcct\)/,
    "账号态弹层也要显示同源构建信息");
  assert.doesNotMatch(LOGIN_JS, /\[\$\.loginCard, \$\.acctCard\.el, \$\.buildFoot\]/,
    "版本信息不能再作为弹层外的孤立节点");
  const foot = rule(LOGIN_CSS, ".lg-build");
  assert.match(foot, /position:\s*static/, "构建信息不能固定在视口底部");
  assert.doesNotMatch(foot, /position:\s*fixed/, "构建信息不能脱离弹层");
  assert.match(foot, /border-top:/, "弹层底部构建信息应有分隔线");
});

test("signed-in and signed-out panels share an auth-specific glass surface", () => {
  assert.match(LOGIN_JS, /class: "u-card lg-card lg-login-card"/);
  assert.match(LOGIN_JS, /class: "u-card lg-card lg-account"/);
  const surface = rule(LOGIN_CSS,
    "html body .lg-view .u-card.lg-card:is(.lg-login-card, .lg-account)");
  assert.match(surface, /color: #f2f5ff !important/);
  assert.match(surface, /background:\s*linear-gradient/);
  const confirmation = rule(LOGIN_CSS, ".lg-confirm .u-overlay-body");
  assert.match(confirmation, /color: #e2e6f1/);
  assert.match(SETTINGS_JS, /confirmLabel: t\("logoutConfirm", activeLanguage\(\)\)/,
    "Telegram 断开确认必须留在设置页各自账号行");
  assert.match(SETTINGS_JS, /title: t\("logoutTitle", activeLanguage\(\)\)/,
    "设置页断开确认仍使用 Telegram 专属文案");
  assert.doesNotMatch(LOGIN_JS, /confirmLabel|doLogoutAcct|api\(\)\.logout/,
    "登录账号卡不再提供重复的 Telegram 断开动作");
});
