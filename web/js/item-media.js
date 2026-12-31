// Registered task items only. Local frames load in view; a Telegram preview
// always needs a user gesture. No task metadata, images or copies are persisted.
import { createOverlay, el } from "./ui/index.js";
import { activeLanguage, tr } from "./i18n.js";

function text(zh, en, ja) {
  const language = document.getElementById("ed2-rows") ? document.documentElement.lang : activeLanguage();
  return tr(zh, en, ja, language);
}

function reason(code) {
  switch (code) {
    case "media_copy_expired": return text("副本已过期或已处理，请重新生成。", "This copy expired or was already handled. Create another copy.", "コピーの期限が切れたか、処理済みです。もう一度作成してください。");
    case "media_save_failed": return text("无法保存副本。请检查 ~/Downloads/TVD/ 的写入权限和可用空间。", "Could not save. Check write access to ~/Downloads/TVD/ and available disk space.", "保存できません。~/Downloads/TVD/ の書き込み権限と空き容量を確認してください。");
    case "media_busy": return text("正在处理其他视频，请稍后重试。", "Another video is being processed. Try again shortly.", "他の動画を処理中です。しばらくしてから再試行してください。");
    case "media_missing": return text("本地成片不可用，无法读取媒体信息。", "The completed local video is unavailable.", "ダウンロード済みのローカル動画が見つかりません。");
    case "media_format": return text("当前封装、视频或音轨不支持此操作。", "This container, video or audio track is unsupported.", "この形式、映像または音声には対応していません。");
    case "media_changed": return text("文件已变化，请重新打开媒体信息。", "The video changed. Reopen media details.", "ファイルが変更されました。メディア情報を開き直してください。");
    case "media_unauthorized": return text("登录已失效，请重新登录。", "Session expired. Sign in again.", "セッションが切れました。再度ログインしてください。");
    case "media_limit": return text("视频超过处理上限。补帧限 15 分钟、30 fps、约 220 万像素，副本最大 256 MiB。", "Processing limit reached. Copies support up to 15 min, 30 fps, 2.2 MP and 256 MiB output.", "処理上限を超えています。補間は15分、30 fps、約220万画素、出力256 MiBまでです。");
    case "media_timeout": return text("处理超时，原文件未更改。", "Processing timed out. The original is unchanged.", "タイムアウトしました。元のファイルは変更されていません。");
    case "media_unavailable": return text("当前安装未包含视频解码组件。", "Video decoding is unavailable in this installation.", "この環境では動画のデコードを利用できません。");
    default: return text("处理失败，请重试。", "Could not process the video. Try again.", "処理に失敗しました。再試行してください。");
  }
}

async function request(body, signal) {
  const call = window.pywebview?.itemMedia;
  if (!call) throw Object.assign(new Error(), {code:"media_unavailable"});
  const timeout = new AbortController();
  const abort = () => timeout.abort();
  const timer = setTimeout(abort, ["interpolate", "save"].includes(body.operation) ? 660000 : 15000);
  signal.addEventListener("abort", abort, {once:true});
  try {
    if (signal.aborted) abort();
    return await call(body, timeout.signal);
  } catch (err) {
    if (timeout.signal.aborted) throw Object.assign(new Error(), {code:"media_timeout"});
    throw err;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
  }
}

function dataImage(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

const waiting = new Set();
let reading = 0, visibility;

function pump() {
  // Leave the second read slot available for an explicit info/preview click.
  while (reading < 1 && waiting.size) {
    const [item] = waiting;
    waiting.delete(item);
    if (!item.isConnected || item.image || item.loading) continue;
    reading++;
    item.load("thumbnail").catch(() => {}).finally(() => { reading--; pump(); });
  }
}

function defineItemMedia() {
  if (customElements.get("tvd-item-media")) return;
  customElements.define("tvd-item-media", class extends HTMLElement {
    connectedCallback() {
      if (!this.local || !this.visibleLoad || this.image || !window.IntersectionObserver) return;
      visibility ??= new IntersectionObserver(entries => {
        for (const entry of entries) {
          const item = entry.target;
          if (entry.isIntersecting && item.isConnected && !item.image) waiting.add(item);
          else waiting.delete(item);
        }
        pump();
      });
      visibility.observe(this);
    }
    disconnectedCallback() {
      visibility?.unobserve(this);
      waiting.delete(this);
      this.loading?.abort();
    }
    async load(operation) {
      if (this.image) return this.image;
      if (this.loading && !this.loading.signal.aborted) return this.pending;
      const controller = this.loading = new AbortController();
      this.button.setAttribute("aria-busy", "true");
      this.pending = request({...this.identity, operation}, controller.signal)
        .then(dataImage).then(src => {
          if (!this.isConnected || controller.signal.aborted) return;
          this.image = src;
          visibility?.unobserve(this);
          this.button.replaceChildren(el("img", {alt:"", src, draggable:"false"}));
          return src;
        }).finally(() => {
          if (controller === this.loading) {
            this.loading = null;
            this.button.removeAttribute("aria-busy");
          }
        });
      return this.pending;
    }
  });
}

export function createItemMedia(task, item, visibleLoad = true) {
  if (!globalThis.customElements || typeof task !== "string" ||
      !/^[A-Za-z0-9_-]{1,100}$/.test(task) || !item) return null;
  const raw = item.mid ?? item.msg;
  const mid = typeof raw === "string" && /^[1-9]\d*$/.test(raw) ? Number(raw) : raw;
  if (!Number.isSafeInteger(mid) || mid <= 0) return null;
  const src = item.src ?? "频道";
  if (!["频道", "评论", "channel", "comments", "cmt"].includes(src)) return null;
  defineItemMedia();
  const host = el("tvd-item-media");
  host.identity = {task, src, mid};
  host.local = ["完成", "已存在", "done", "exists"].includes(item.status);
  host.visibleLoad = visibleLoad;
  host.name = String(item.name || "");
  const label = host.local
    ? text("媒体信息与补帧", "Media details and interpolation", "メディア情報とフレーム補間")
    : text("加载 Telegram 封面", "Load Telegram thumbnail", "Telegram のサムネイルを読み込む");
  host.button = el("button", {
    type:"button", class:"u-media-thumb", title:label, "aria-label":label + " · " + host.name,
    onclick(event) { event.stopPropagation(); openDetails(host); },
  }, [el("span", {"aria-hidden":"true", text:host.local ? "ⓘ" : "▹"})]);
  host.append(host.button);
  return host;
}

function details(data) {
  const rows = [
    [text("视频", "Video", "映像"), data.video.toUpperCase() + " · " + data.width + " × " + data.height],
    [text("封装", "Container", "コンテナ"), data.container],
    [text("帧率", "Frame rate", "フレームレート"), data.fps ? data.fps + " fps" : "—"],
    [text("时长", "Duration", "再生時間"), data.duration ? data.duration.toFixed(2) + " s" : "—"],
    [text("音轨", "Audio", "音声"), data.audio.map(a => a.toUpperCase()).join(" · ") || "—"],
    [text("文件大小", "File size", "ファイルサイズ"), data.size < 1048576 ?
      (data.size / 1024).toFixed(1) + " KiB" : (data.size / 1048576).toFixed(2) + " MiB"],
    [text("比特率", "Bit rate", "ビットレート"), data.bitrate ? Math.round(data.bitrate / 1000) + " kb/s" : "—"],
  ];
  return el("dl", {class:"u-media-facts"}, rows.flatMap(([label, value]) =>
    [el("dt", {text:label}), el("dd", {text:value})]));
}

function openDetails(host) {
  const title = text("媒体信息", "Media details", "メディア情報");
  const preview = el("div", {class:"u-media-preview"});
  const facts = el("div");
  const status = el("p", {class:"u-media-note", role:"status"});
  const actions = el("div", {class:"u-media-actions"});
  const body = el("div", {class:"u-media-details"}, [
    el("strong", {text:host.name}), preview, facts, status, actions,
  ]);
  let operation, url, ticket, expiry;
  function release(id) {
    if (id) void request({operation:"discard", ticket:id}, new AbortController().signal).catch(() => {});
  }
  function discard() {
    clearTimeout(expiry);
    release(ticket);
    ticket = null;
    if (url) URL.revokeObjectURL(url);
    url = null;
  }
  const close = () => overlay.close("navigation");
  const overlay = createOverlay({
    title, ariaLabel:title, content:body,
    onClose() {
      operation?.abort();
      if (!host.local) host.loading?.abort();
      discard();
      window.removeEventListener("hashchange", close);
      window.removeEventListener("pagehide", close);
      setTimeout(() => overlay.destroy(), 440);
    },
  });
  overlay.el.querySelector(".u-overlay-x").setAttribute("aria-label", text("关闭", "Close", "閉じる"));
  window.addEventListener("hashchange", close);
  window.addEventListener("pagehide", close);
  document.body.append(overlay.el);
  overlay.open(host.button);

  const button = (label, click, primary = false) =>
    el("button", {type:"button", class:"u-btn" + (primary ? " u-btn--primary" : ""), text:label, onclick:click});

  function ready(info) {
    discard();
    status.textContent = info.copy_error ? reason(info.copy_error) :
      text("混合相邻画面，将帧率提高至两倍。原文件保留，生成后可另存 MP4。", "Blend adjacent frames to double the frame rate. Save a separate MP4 and keep the original.", "隣接フレームを合成し、フレームレートを2倍にします。元の動画を残してMP4を別に保存できます。");
    actions.replaceChildren();
    if (!info.copy_error) {
      actions.append(button(text("生成补帧副本", "Create interpolated copy", "補間したコピーを作成"), () => generate(info), true));
    }
  }

  function offerNativeCopy(info, receipt, deadline = performance.now() + receipt.expires_in * 1000, errorCode = "") {
    const id = ticket = receipt.native_copy;
    expiry = setTimeout(() => {
      if (!overlay.isOpen() || id !== ticket) return;
      ticket = null;
      ready(info);
      status.textContent = reason("media_copy_expired");
    }, Math.max(0, deadline - performance.now()));
    const save = button(text("保存副本", "Save copy", "コピーを保存"), async () => {
      if (ticket !== id) return;
      ticket = null;
      clearTimeout(expiry);
      actions.replaceChildren();
      status.textContent = text(
        "正在保存。若关闭或刷新窗口，请先到 ~/Downloads/TVD/ 查看保存结果。",
        "Saving copy. If you close or reload the window, check ~/Downloads/TVD/ before saving again.",
        "保存中です。画面を閉じたり再読み込みした場合は、再度保存する前に ~/Downloads/TVD/ を確認してください。");
      try {
        // An explicit save can finish even if this view closes.
        const result = await request({operation:"save", ticket:id}, new AbortController().signal);
        if (!overlay.isOpen()) return;
        status.replaceChildren(text("副本已保存到 ", "Copy saved to ", "コピーを保存しました　"),
          el("code", {class:"u-media-path", text:result.saved}));
        actions.append(button(text("关闭", "Close", "閉じる"), close));
      } catch (error) {
        const retry = error.code === "media_busy" || error.code === "media_save_failed";
        if (retry && overlay.isOpen() && performance.now() < deadline) {
          offerNativeCopy(info, receipt, deadline, error.code);
          return;
        }
        release(id);
        if (!overlay.isOpen()) return;
        ready(info);
        status.textContent = retry ? reason("media_copy_expired") : error.code ? reason(error.code) :
          text("无法确认结果，请先查看 ~/Downloads/TVD/。", "Check ~/Downloads/TVD/ to see whether the copy was saved.",
            "保存結果を確認できません。まず ~/Downloads/TVD/ を確認してください。");
      }
      actions.firstChild?.focus();
    }, true);
    status.textContent = errorCode ? reason(errorCode) + " " + text(
      "有效期内可重试保存，无需重新补帧。",
      "Retry saving before the copy expires. No need to interpolate again.",
      "有効期限内は補間をやり直さずに再度保存できます。") : text(
      "副本保留 5 分钟。点“保存副本”写入 ~/Downloads/TVD/。关闭或刷新会丢弃未保存的副本。",
      "Copy ready for 5 minutes. Save to ~/Downloads/TVD/. Closing or reloading discards unsaved copies.",
      "コピーの有効期限は5分です。~/Downloads/TVD/ に保存できます。画面を閉じたり再読み込みすると未保存のコピーは破棄されます。");
    actions.replaceChildren(save, button(text("丢弃副本", "Discard copy", "コピーを破棄"), () => ready(info)));
    save.focus();
  }

  async function generate(info) {
    const current = operation = new AbortController();
    status.textContent = text("正在补帧，关闭窗口将取消处理。", "Interpolating frames. Closing this dialog cancels processing.", "補間中です。閉じると処理を中止します。");
    actions.replaceChildren(button(text("取消处理", "Cancel processing", "処理を中止"), () => {
      current.abort();
      ready(info);
    }));
    actions.firstChild.focus();
    try {
      const blob = await request({...host.identity, operation:"interpolate", revision:info.revision}, current.signal);
      if (!overlay.isOpen() || current.signal.aborted) {
        release(blob.native_copy);
        return;
      }
      if (blob.native_copy) return offerNativeCopy(info, blob);
      const deviceSave = typeof window.tvdSaveDocument === "function";
      if (!deviceSave) url = URL.createObjectURL(blob);
      const name = host.name.replace(/\.[^.]+$/, "").replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_") || "video";
      const label = text("另存副本", "Save copy", "コピーを保存");
      const save = deviceSave
        ? button(label, () => window.tvdSaveDocument(blob), true)
        : el("a", {class:"u-btn u-btn--primary", href:url, download:name + ".2x.mp4", text:label});
      status.textContent = text("副本已生成，关闭窗口会丢弃未保存的副本。", "Copy ready. Closing discards the unsaved copy.", "コピーができました。閉じると未保存のコピーは破棄されます。");
      actions.replaceChildren(save, button(text("丢弃副本", "Discard copy", "コピーを破棄"), () => ready(info)));
      save.focus();
    } catch (err) {
      if (!overlay.isOpen() || current.signal.aborted) return;
      ready(info);
      status.textContent = reason(err.code);
      if (err.code === "media_changed") actions.replaceChildren();
      else actions.firstChild?.focus();
    }
  }

  async function read() {
    const current = operation = new AbortController();
    status.textContent = text("正在读取…", "Loading…", "読み込み中…");
    actions.replaceChildren();
    if (host.local) {
      host.load("thumbnail").then(showImage).catch(() => {});
    }
    try {
      if (!host.local) {
        const src = await host.load("preview");
        if (!overlay.isOpen() || current.signal.aborted) return;
        showImage(src);
        status.textContent = text("文件下载完成后可读取媒体信息。", "Media details appear when the download finishes.", "ダウンロードが完了するとメディア情報が表示されます。");
        return;
      }
      const info = await request({...host.identity, operation:"info"}, current.signal);
      if (!overlay.isOpen() || current.signal.aborted) return;
      facts.replaceChildren(details(info));
      ready(info);
    } catch (err) {
      if (!overlay.isOpen() || current.signal.aborted) return;
      status.textContent = !host.local && err.code === "media_missing"
        ? text("此条目没有可用的 Telegram 封面。", "No Telegram thumbnail is available for this item.", "この項目の Telegram サムネイルは利用できません。")
        : reason(err.code);
      actions.append(button(text("重试", "Retry", "再試行"), read));
    }
  }

  function showImage(src) {
    if (overlay.isOpen() && src) preview.replaceChildren(el("img", {alt:"", src}));
  }
  void read();
}
