// ============================================================
// TG 视频下载器 v2.0 —— 前端传输桥（HTTP/WS 唯一通道）
//
// 对接契约（server_app，钉死）：
//   RPC  POST /rpc   Authorization: Bearer <token>（桌面）
//                    或同源 HttpOnly 会话 Cookie（v2.4 浏览器）
//        体 {"method": str, "params": [...]}；200 体即方法原返回值；
//        非 2xx 体 {"ok":false,"error": str}
//   WS   /events    首帧 {"token": token}；鉴权回 {"type":"auth_ok","seq":n}
//        客户端发送 {"type":"resync"}；服务端回 {"type":"state_snapshot","seq":n,"snapshot":{...}}
//        推送包络 {"seq":n,"event": name, "params": [...]}
//
// 本模块顶替 v1.2.6 的 window.pywebview.api 接缝：app.js / editor.js
// 零改动——模块默认 defer，于文档解析后执行，此时两页脚本的监听均已注册。
// 无外部依赖、无 polyfill、无 postMessage 分支。
// ============================================================

// ---------- ① 鉴权：桌面 Bearer 或浏览器会话 Cookie ----------
const serviceRoot = globalThis.location?.pathname?.startsWith("/app/TVD/") ? "/app/TVD" : "";
function readToken() {
  // 形如 #t=<token>；兼容与其他片段以 & 共存的情况，其余片段保持原样
  const m = location.hash.match(/[#&]t=([^&]*)/);
  if (!m) return "";
  try {
    return decodeURIComponent(m[1]);
  } catch (e) {
    return m[1];
  }
}

const token = readToken();

// The shell starts before the asynchronous auth probe finishes. Use the
// injected webview API as the synchronous host hint when available. The
// standalone taskedit page is also opened from the browser with a short-lived
// #t=<token> for asset URLs, so a token alone is not a reliable desktop hint.
// This prevents a Windows browser pointing at a container from briefly showing
// desktop-only themes (and keeps the first paint on the correct host mode).
if (typeof window !== "undefined") {
  const page = String((typeof location !== "undefined" && location.pathname) || "");
  const standaloneEditor = /\/taskedit\.html$/i.test(page);
  const hasNativeHost = !!(window.pywebview && window.pywebview.api);
  window.__TVG_HOST_MODE = (hasNativeHost || (token && !standaloneEditor))
    ? "desktop" : "headless";
}

async function startBridge() {
  if (token) {
    boot();
    return;
  }
  try {
    const resp = await fetch(serviceRoot + "/auth/status", { cache: "no-store" });
    const status = resp.ok ? await resp.json() : null;
    if (status && status.setup_required) {
      location.replace(serviceRoot + "/setup");
      return;
    }
    if (!status || !status.authenticated) {
      location.replace(serviceRoot + "/login");
      return;
    }
  } catch (e) {
    console.error("[bridge] 无法确认浏览器会话：", e);
    return;
  }
  boot();
}

startBridge();

function boot() {
  const baseUrl = location.origin + serviceRoot; // 页面与服务同源

  // ---------- ② RPC：fetch POST /rpc ----------
  const RPC_TIMEOUT_DEFAULT_MS = 30000;
  const RPC_TIMEOUTS_MS = Object.freeze({
    connect: 60000,
    send_code: 60000,
    verify_code: 60000,
    verify_password: 60000,
    qr_login_start: 60000,
    qr_login_password: 60000,
    account_add_start: 60000,
    account_verify_code: 60000,
    account_verify_password: 60000,
    account_add_qr_start: 60000,
    account_add_qr_password: 60000,
    import_tasks: 120000,
    export_tasks: 120000,
    wallpaper_refresh: 90000,
    choose_folder: 660000,
  });
  const activeRpcRequests = new Set();

  function makeRpcError(name, code, message, details, cause) {
    const error = new Error(message);
    error.name = name;
    error.code = code;
    error.isTvgRpcError = true;
    if (details && typeof details === "object") {
      Object.keys(details).forEach((key) => { error[key] = details[key]; });
    }
    if (cause !== undefined) error.cause = cause;
    return error;
  }

  function abortActiveRpcRequests(reason) {
    activeRpcRequests.forEach((request) => {
      if (request.abortKind) return;
      request.abortKind = reason;
      try { request.controller.abort(); } catch (e) {}
    });
  }

  async function rpc(method, args, options) {
    const name = String(method);
    const opts = options && typeof options === "object" ? options : {};
    const methodTimeout = Object.prototype.hasOwnProperty.call(
      RPC_TIMEOUTS_MS, name) ? RPC_TIMEOUTS_MS[name] : RPC_TIMEOUT_DEFAULT_MS;
    const timeoutMs = opts.timeoutMs === undefined
      ? methodTimeout : Number(opts.timeoutMs);
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
      throw new TypeError("timeoutMs 必须是正数");
    }
    const signal = opts.signal || null;
    if (signal && (
      typeof signal.addEventListener !== "function" ||
      typeof signal.removeEventListener !== "function"
    )) {
      throw new TypeError("signal 必须是 AbortSignal");
    }
    if (signal && signal.aborted) {
      throw makeRpcError(
        "RpcAbortError", "cancelled", "请求已取消", { method: name });
    }
    if (typeof AbortController !== "function") {
      throw makeRpcError(
        "RpcUnsupportedError", "abort_unsupported",
        "当前环境不支持请求超时与取消", { method: name });
    }

    const request = {
      controller: new AbortController(),
      abortKind: "",
    };
    activeRpcRequests.add(request);
    const abortFromCaller = () => {
      if (!request.abortKind) {
        request.abortKind = "cancelled";
        request.controller.abort();
      }
    };
    if (signal) signal.addEventListener("abort", abortFromCaller, { once: true });
    const timeoutId = setTimeout(() => {
      if (!request.abortKind) {
        request.abortKind = "timeout";
        request.controller.abort();
      }
    }, timeoutMs);

    try {
      const headers = { "Content-Type": "application/json" };
      if (token) headers.Authorization = "Bearer " + token;
      const resp = await fetch(baseUrl + "/rpc", {
        method: "POST",
        headers: headers,
        credentials: "same-origin",
        body: JSON.stringify({ method: name, params: Array.from(args || []) }),
        signal: request.controller.signal,
      });
      if (resp.status === 401 && !token) location.replace(serviceRoot + "/login");

      let raw;
      try {
        raw = await resp.text();
      } catch (e) {
        if (request.abortKind) throw e;
        throw makeRpcError(
          "RpcResponseError", "response_read_error",
          "读取服务端响应失败", { status: resp.status, method: name }, e);
      }

      const empty = typeof raw !== "string" || raw.trim() === "";
      if (empty) {
        if (resp.status === 204) return null;
        if (resp.ok) {
          throw makeRpcError(
            "RpcResponseError", "empty_response",
            "服务端返回空响应", { status: resp.status, method: name });
        }
        throw makeRpcError(
          "RpcHttpError", "http_error", "HTTP " + resp.status,
          { status: resp.status, method: name });
      }

      let data;
      try {
        data = JSON.parse(raw);
      } catch (e) {
        if (resp.ok) {
          throw makeRpcError(
            "RpcResponseError", "invalid_response",
            "服务端响应不是有效 JSON",
            { status: resp.status, method: name }, e);
        }
        throw makeRpcError(
          "RpcHttpError", "http_error", "HTTP " + resp.status,
          { status: resp.status, method: name, responseFormat: "non_json" }, e);
      }

      if (resp.ok) return data;
      const detail = data && typeof data === "object" && data.error
        ? String(data.error) : ("HTTP " + resp.status);
      throw makeRpcError(
        "RpcHttpError", "http_error", detail,
        { status: resp.status, method: name, body: data });
    } catch (e) {
      if (request.abortKind === "timeout") {
        throw makeRpcError(
          "RpcTimeoutError", "timeout",
          "请求超时（" + timeoutMs + "ms）",
          { method: name, timeoutMs }, e);
      }
      if (request.abortKind === "cancelled") {
        throw makeRpcError(
          "RpcAbortError", "cancelled", "请求已取消", { method: name }, e);
      }
      if (request.abortKind === "page_unload") {
        throw makeRpcError(
          "RpcAbortError", "page_unload",
          "页面已离开，请求已取消", { method: name }, e);
      }
      if (e && e.isTvgRpcError) throw e;
      if (e && e.name === "AbortError") {
        throw makeRpcError(
          "RpcAbortError", "cancelled", "请求已取消", { method: name }, e);
      }
      throw makeRpcError(
        "RpcNetworkError", "network_error",
        "网络错误：" + (e && e.message ? e.message : e),
        { method: name }, e);
    } finally {
      clearTimeout(timeoutId);
      if (signal) signal.removeEventListener("abort", abortFromCaller);
      activeRpcRequests.delete(request);
    }
  }

  // AbortSignal cancels the HTTP request only. Once the server has accepted
  // a background job (preview/start_download), use preview_cancel/job_cancel
  // to stop that server-side work as well.
  function rpcWithOptions(method, params, options) {
    if (!Array.isArray(params)) {
      throw new TypeError("params 必须是数组");
    }
    return rpc(method, params, options);
  }

  // 任意属性访问 -> 返回把该属性名当方法名的 RPC 函数
  const proxy = new Proxy({}, {
    get(_t, prop) {
      if (typeof prop === "symbol") return undefined;
      return (...args) => rpc(prop, args);
    },
  });

  // ---------- ③ 全局接缝 + pywebviewready ----------
  // Existing api.<method>(...args) calls keep their contract. Advanced
  // callers use pywebview.rpc(method, params, {signal, timeoutMs}).
  // Dedicated same-origin bounded binary image fetch. The desktop token
  // stays in its existing header closure (never URL/query/blob metadata).
  async function previewThumbnail(body, signal) {
    const headers={"Content-Type":"application/json"};
    if(token)headers.Authorization="Bearer "+token;
    const response=await fetch(baseUrl+"/preview/thumbnail",{
      method:"POST",headers,credentials:"same-origin",cache:"no-store",
      redirect:"error",referrerPolicy:"no-referrer",body:JSON.stringify(body),signal
    });
    if(!response.ok){
      try{await response.body?.cancel();}catch{}
      const error=new Error("thumbnail_failed");
      error.code=response.status===404?"thumbnail_unavailable":
        response.status===429?"thumbnail_busy":"thumbnail_failed";
      throw error;
    }
    return boundedMediaBlob(response, "image/jpeg", 128 * 1024);
  }

  async function boundedMediaBlob(response, mime, limit) {
    const contentLength=response.headers.get("content-length");
    if(response.headers.get("content-type")!==mime||
      (contentLength!==null&&(!/^\d+$/.test(contentLength)||Number(contentLength)>limit))||
      !response.body?.getReader){try{await response.body?.cancel();}catch{}throw Error("invalid_thumbnail");}
    const reader=response.body.getReader(),parts=[];
    let total=0;
    try{
      for(;;){
        const part=await reader.read();
        if(part.done)break;
        total+=part.value.byteLength;
        if(total>limit){await reader.cancel();throw Error("invalid_thumbnail");}
        parts.push(part.value);
      }
      if(!total || (contentLength!==null && total!==Number(contentLength)))throw Error("invalid_thumbnail");
      return new Blob(parts,{type:mime});
    }finally{reader.releaseLock();}
  }

  async function itemMedia(body, signal) {
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = "Bearer " + token;
    const finish = body.operation === "save" || body.operation === "discard";
    const response = await fetch(baseUrl + (finish ? "/media/item/copy" : "/media/item"), {
      method: "POST", headers, credentials: "same-origin", cache: "no-store",
      keepalive: body.operation === "discard",
      redirect: "error", referrerPolicy: "no-referrer", body: JSON.stringify(body), signal,
    });
    const receipt = body.operation === "interpolate" &&
      response.headers.get("content-type")?.split(";")[0] === "application/json";
    if (!response.ok || body.operation === "info" || finish || receipt) {
      const value = await response.json();
      if (!response.ok || !value?.ok) {
        const error = new Error("media_failed");
        error.code = value?.error;
        throw error;
      }
      if (receipt && (typeof value.native_copy !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(value.native_copy) ||
          !Number.isInteger(value.expires_in) || value.expires_in < 1 || value.expires_in > 600)) {
        throw new Error("invalid_copy");
      }
      return value;
    }
    return body.operation === "interpolate"
      ? boundedMediaBlob(response, "video/mp4", 256 * 1024 * 1024)
      : boundedMediaBlob(response, "image/jpeg", 128 * 1024);
  }

  window.pywebview = { api: proxy, rpc: rpcWithOptions };
  window.pywebview.previewThumbnail = previewThumbnail;
  if (token && window.__TVG_HOST_MODE === "desktop") {
    window.pywebview.previewChoices = async function (body) {
      const response = await fetch(baseUrl + "/preview/choices", {
        method: "POST", headers: {"Content-Type":"application/json", Authorization:"Bearer " + token},
        credentials: "same-origin", cache: "no-store", redirect: "error",
        referrerPolicy: "no-referrer", body: JSON.stringify(body),
      });
      if (!response.ok) return {ok:false, status:response.status};
      return response.json();
    };
  }
  window.pywebview.checkServiceUpdate = async function () {
    const headers = { "Content-Type": "application/json" };
    if (token) headers.Authorization = "Bearer " + token;
    const response = await fetch(baseUrl + "/updates/check", {
      method: "POST", headers, credentials: "same-origin", cache: "no-store",
      redirect: "error", referrerPolicy: "no-referrer", body: "{}",
      signal: globalThis.AbortSignal?.timeout?.(15000),
    });
    return response.json();
  };
  window.pywebview.itemMedia = itemMedia;
  window.dispatchEvent(new Event("pywebviewready"));

  // ---------- ④ WS：鉴权、白名单投递、断线指数退避重连 ----------
  const wsUrl =
    (location.protocol === "https:" ? "wss:" : "ws:") +
    "//" + location.host + serviceRoot + "/events";

  // 推送事件白名单：未列入的事件只 console.debug，绝不执行
  const EVENT_WHITELIST = {
    _setBackdrop: (params) => {
      if (typeof window._setBackdrop === "function") {
        window._setBackdrop(params[0], params[1]);
      }
    },
  };

  // T45：job_update/search_items/dl_phase/acct_hint 统一转发为
  // window 上的 tg:<name> CustomEvent（detail = params[0]），
  // 由 app.js 事件总线订阅；job_update 的 payload 即完整 job 对象。
  ["job_update","search_items","dl_phase","acct_hint","smb_profiles_changed","smb_panel_opened"].forEach(function (name) {
    EVENT_WHITELIST[name] = function (params) {
      window.dispatchEvent(
        new CustomEvent("tg:" + name, { detail: params[0] }));
    };
  });

  function dispatchEvent(msg) {
    if (!msg || typeof msg.event !== "string") return;
    // hasOwnProperty guard: a plain object lookup would otherwise resolve
    // Object.prototype members, so an event named "toString" would be called
    // as if it were a whitelisted handler.
    const handler = Object.prototype.hasOwnProperty.call(EVENT_WHITELIST, msg.event)
      ? EVENT_WHITELIST[msg.event]
      : null;
    if (handler) {
      try {
        handler(Array.isArray(msg.params) ? msg.params : []);
      } catch (e) {
        console.error("[bridge] 事件处理异常（" + msg.event + "）：", e);
      }
    } else {
      console.debug("[bridge] 忽略白名单外事件：", msg.event, msg.params);
    }
  }

  const BACKOFF_START = 500;      // 首次重连等待
  const BACKOFF_MAX = 10000;      // 退避封顶 10s
  const EVENT_BUFFER_LIMIT = 512; // 重同步期间的有界事件缓冲
  let backoff = BACKOFF_START;
  let stopped = false;            // 页面卸载即停止重连
  let reconnectTimer = 0;

  function scheduleReconnect() {
    if (stopped) return;
    const wait = backoff;
    console.info("[bridge] WS 断开，" + wait + "ms 后重连");
    reconnectTimer = setTimeout(connectWs, wait);
    backoff = Math.min(backoff * 2, BACKOFF_MAX);
  }

  let watchActive = false;
  let sendWatch = null;
  window.addEventListener("tg:watch_active", (ev) => {
    watchActive = ev.detail === true;
    if (sendWatch) sendWatch();
  });

  function connectWs() {
    if (stopped) return;
    const ws = new WebSocket(wsUrl);
    let authed = false;
    let sequenced = false;
    let lastSeq = 0;
    let resyncing = false;
    let pendingEvents = [];
    let pendingOverflow = false;

    function bufferEvent(msg) {
      if (pendingEvents.length < EVENT_BUFFER_LIMIT) {
        pendingEvents.push(msg);
      } else {
        // The next snapshot is authoritative; if the local buffer also
        // overflows, immediately request a newer snapshot after applying it.
        pendingOverflow = true;
        pendingEvents = [];
      }
    }

    function requestResync() {
      if (!authed || !sequenced || resyncing) return;
      resyncing = true;
      try {
        ws.send(JSON.stringify({ type: "resync" }));
      } catch (e) {
        try { ws.close(); } catch (_ignored) {}
      }
    }

    function applyEvent(msg) {
      const seq = Number(msg && msg.seq);
      if (!Number.isSafeInteger(seq) || seq <= 0) {
        requestResync();
        return;
      }
      if (seq <= lastSeq) return; // 重复/迟到消息
      if (seq !== lastSeq + 1) {
        bufferEvent(msg);
        requestResync();
        return;
      }
      lastSeq = seq;
      dispatchEvent(msg);
    }

    function applySnapshot(msg) {
      const seq = Number(msg && msg.seq);
      if (!Number.isSafeInteger(seq) || seq < lastSeq) {
        resyncing = false;
        requestResync();
        return;
      }

      const snapshot = msg.snapshot && typeof msg.snapshot === "object"
        ? msg.snapshot : {};
      lastSeq = seq;
      window.__TVG_LAST_STATE_SNAPSHOT = snapshot;
      window.dispatchEvent(
        new CustomEvent("tg:state_snapshot", { detail: snapshot }));

      const mustRetry = msg.overflow === true || pendingOverflow;
      resyncing = false;
      if (mustRetry) {
        pendingEvents = [];
        pendingOverflow = false;
        requestResync();
        return;
      }

      const buffered = pendingEvents.slice().sort(function (a, b) {
        return Number(a.seq) - Number(b.seq);
      });
      pendingEvents = [];
      for (let i = 0; i < buffered.length; i++) {
        const event = buffered[i];
        const eventSeq = Number(event && event.seq);
        if (!Number.isSafeInteger(eventSeq) || eventSeq <= lastSeq) continue;
        if (eventSeq !== lastSeq + 1) {
          for (let j = i; j < buffered.length; j++) {
            bufferEvent(buffered[j]);
          }
          requestResync();
          return;
        }
        lastSeq = eventSeq;
        dispatchEvent(event);
      }
    }

    function sendActiveWatch() {
      if (!authed || !sequenced || ws.readyState !== 1) return;
      try { ws.send(JSON.stringify({ type: "active_watch", enabled: watchActive })); }
      catch (_) { ws.close(); }
    }

    ws.addEventListener("open", () => {
      // 连上后首消息必须是鉴权
      ws.send(JSON.stringify({ token: token }));
    });

    ws.addEventListener("message", (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch (e) {
        return;
      }
      if (!authed) {
        if (msg && msg.type === "auth_ok") {
          authed = true;
          backoff = BACKOFF_START; // 鉴权成功，退避复位
          sequenced = Number.isSafeInteger(msg.seq) && msg.seq >= 0;
          if (sequenced) {
            lastSeq = msg.seq;
            requestResync(); // 每次连接/重连都先取完整状态基线
          }
          sendWatch = sendActiveWatch;
          if (watchActive) sendActiveWatch();
          console.info("[bridge] WS 已连接并通过鉴权");
        } else {
          // 鉴权阶段收到非 auth_ok：关闭后走重连
          try { ws.close(); } catch (e) {}
        }
        return;
      }

      if (msg && msg.type === "active_delta") {
        if (watchActive && sequenced && !resyncing) {
          window.dispatchEvent(new CustomEvent("tg:active_delta", { detail: msg }));
        }
        return;
      }
      if (msg && msg.type === "state_snapshot") {
        if (sequenced) applySnapshot(msg);
        if (watchActive && !resyncing) sendActiveWatch();
        return;
      }
      if (msg && msg.type === "resync_required") {
        requestResync();
        return;
      }
      if (!sequenced) {
        // 兼容仍在运行的旧服务端：旧包络没有序列号。
        dispatchEvent(msg);
      } else if (msg && Object.prototype.hasOwnProperty.call(msg, "seq")) {
        // Even a malformed/unknown event consumes its sequence slot. The
        // whitelist dispatcher will ignore its payload without creating a
        // false gap for every subsequent valid frame.
        if (resyncing) {
          bufferEvent(msg);
        } else {
          applyEvent(msg);
        }
      } else if (msg && typeof msg.event === "string") {
        requestResync();
      }
    });

    ws.addEventListener("error", () => {
      try { ws.close(); } catch (e) {}
    });

    ws.addEventListener("close", (ev) => {
      if (sendWatch === sendActiveWatch) sendWatch = null;
      if (authed || ev.code === 4401) {
        // 4401：鉴权失败；仍按退避重试（服务重启后可能恢复）
      }
      scheduleReconnect();
    });
  }

  window.addEventListener("pagehide", () => {
    abortActiveRpcRequests("page_unload");
    stopped = true;
    if (reconnectTimer) clearTimeout(reconnectTimer);
  });

  // WS 未就绪不阻塞 HTTP，也不影响已派发的 pywebviewready
  connectWs();
}
