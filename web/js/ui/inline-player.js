import { createOverlay } from "./overlay.js";

const copy = {
  zh: {
    title: "视频播放", close: "关闭播放器",
    play: "按播放按钮开始播放。",
    error: "无法播放此文件。请检查文件是否存在，或确认系统支持这种视频格式。",
  },
  en: {
    title: "Video player", close: "Close player",
    play: "Press Play to start the video.",
    error: "Unable to play this file. Check that it exists and your system supports this video format.",
  },
  ja: {
    title: "動画プレーヤー", close: "プレーヤーを閉じる",
    play: "再生ボタンを押すと動画が始まります。",
    error: "再生できません。ファイルの有無と動画形式の対応状況を確認してください。",
  },
};

let active = null;

// Only Unix desktop shells opt in. The media URL carries a single-item
// grant, never the desktop bearer. Do not follow arbitrary RPC URLs.
export function playInline(result, trigger, filename) {
  if (result?.inline_media !== true) return false;
  const lang = document.documentElement.lang.toLowerCase().split("-")[0];
  const label = copy[lang] || copy.zh;
  const path = result.url;
  if (!result.ok || typeof path !== "string" || !/^\/media\/inline\/[A-Za-z0-9_-]{43}$/.test(path)) {
    throw new Error(label.error);
  }
  if (active) active.close("replace");
  const video = document.createElement("video");
  video.controls = true;
  video.playsInline = true;
  video.tabIndex = 0;
  video.setAttribute("aria-label", filename || label.title);
  const notice = document.createElement("p");
  notice.className = "u-overlay-sub";
  notice.setAttribute("role", "status");
  notice.hidden = true;
  const notify = (message) => {
    if (active !== overlay) return;
    notice.textContent = message;
    notice.hidden = !message;
  };
  const dismiss = () => overlay.close("navigate");
  const overlay = createOverlay({
    title: filename || label.title,
    ariaLabel: label.title,
    form: "modal",
    onClose() {
      active = null;
      window.removeEventListener("pagehide", dismiss);
      window.removeEventListener("hashchange", dismiss);
      video.pause();
      video.removeAttribute("src");
      video.load();
      overlay.destroy();
      // Navigation may interrupt this request. Unused grants also expire
      // on the service and are bounded independently of client cleanup.
      // WebKit serializes Origin as "null" on DELETE under the document's
      // no-referrer policy. Send only the local root, never the editor URL.
      fetch(path, {
        method: "DELETE", mode: "same-origin", credentials: "omit", keepalive: true,
        referrer: location.origin + "/", referrerPolicy: "same-origin", redirect: "error",
      }).catch(() => {});
    },
  });
  active = overlay;
  overlay.el.classList.add("u-media-player");
  overlay.el.querySelector(".u-overlay-x").setAttribute("aria-label", label.close);
  overlay.body.append(video, notice);
  document.body.append(overlay.el);
  overlay.open(trigger);
  window.addEventListener("pagehide", dismiss);
  window.addEventListener("hashchange", dismiss);
  video.addEventListener("error", () => notify(label.error));
  video.addEventListener("playing", () => notify(""));
  video.src = path;
  // WebKit may require a second gesture after the asynchronous RPC.
  video.play().catch((e) => {
    if (e.name !== "AbortError") notify(e.name === "NotAllowedError" ? label.play : label.error);
  });
  return true;
}
