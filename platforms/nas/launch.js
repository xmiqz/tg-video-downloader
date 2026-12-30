"use strict";
// Never forward DSM query parameters, fragments or authorization to TVD.
const address = new URL("http://localhost:8787/");
address.hostname = location.hostname;
const openLink = document.getElementById("open");
openLink.href = address.href;
const lang = navigator.language.toLowerCase();
if (lang.startsWith("zh")) {
  document.getElementById("note").textContent = "内置 HTTP 服务仅适用于可信局域网。跨网络访问请使用已配置的 HTTPS 地址。";
  openLink.textContent = "在此 NAS 上打开 TVD";
} else if (lang.startsWith("ja")) {
  document.getElementById("note").textContent = "HTTP 接続は信頼できるローカルネットワーク内でのみ使用してください。";
  openLink.textContent = "この NAS で TVD を開く";
}
if (location.protocol === "http:") location.replace(address.href);
