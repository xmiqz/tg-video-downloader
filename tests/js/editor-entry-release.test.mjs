import test from "node:test";
import assert from "node:assert/strict";

const originalWindow = globalThis.window;
const originalLocation = globalThis.location;

function installBrowser(api) {
  const calls = [];
  globalThis.window = {
    pywebview: { api: api || {} },
    __t8router: { current: "/tasks" },
  };
  globalThis.location = {
    hash: "#/tasks&t=entry-token",
    origin: "http://127.0.0.1:43100",
    assign(url) { calls.push(["assign", url]); },
  };
  return calls;
}

function restoreGlobals(t) {
  t.after(() => {
    globalThis.window = originalWindow;
    globalThis.location = originalLocation;
  });
}

test("legacy entry opens the standalone editor once and leaves the task library current", async (t) => {
  const calls = [];
  installBrowser({
    async open_editor(taskId) {
      calls.push(["open_editor", taskId]);
      return { ok: true };
    },
  });
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");

  const opened = tasks.openEditorEntry("legacy-task");
  const duplicate = tasks.openEditorEntry("legacy-task");
  assert.equal(await duplicate, false, "同一任务的并发入口被抑制");
  assert.equal(await opened, true);
  assert.deepEqual(calls, [["open_editor", "legacy-task"]]);
  assert.equal(globalThis.window.__t8router.current, "/tasks");
});

test("headless entry uses the standalone document with the same token", async (t) => {
  const calls = installBrowser();
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");

  assert.equal(await tasks.openEditorEntry("a b", { headless: true }), true);
  assert.deepEqual(calls, [["assign", "/taskedit.html?id=a%20b#t=entry-token"]]);
});

test("desktop headless fallback rejects a cross-origin URL", async (t) => {
  const calls = installBrowser({
    async open_editor() {
      return { ok: false, headless: true, url: "https://untrusted.example/taskedit.html" };
    },
  });
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");
  const notices = [];

  assert.equal(await tasks.openEditorEntry("legacy-task", {
    notify(type, title, detail) { notices.push([type, title, detail]); },
  }), false);
  assert.deepEqual(calls, [], "跨站回退不得导航");
  assert.deepEqual(notices, [["error", "无法打开编辑页", "返回地址不在本站"]]);
});

test("desktop entry keeps the native auxiliary-window permission path", async (t) => {
  const calls = [];
  installBrowser({
    async open_editor(taskId) {
      calls.push(taskId);
      return { ok: true };
    },
  });
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");

  assert.equal(await tasks.openEditorEntry("native-task"), true);
  assert.deepEqual(calls, ["native-task"]);
});

test("legacy entry detects headless mode without reading sheet state", async (t) => {
  const calls = [];
  installBrowser({
    async get_settings() {
      calls.push(["get_settings"]);
      return { mode: "headless" };
    },
    async open_editor(taskId) {
      calls.push(["open_editor", taskId]);
      return { ok: true };
    },
  });
  globalThis.location.assign = url => calls.push(["assign", url]);
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");

  assert.equal(await tasks.openEditorEntry("legacy-task"), true);
  assert.deepEqual(calls, [
    ["get_settings"],
    ["assign", "/taskedit.html?id=legacy-task#t=entry-token"],
  ]);
});

test("rejected native open clears pending state for a retry", async (t) => {
  let attempts = 0;
  installBrowser({
    async open_editor() {
      attempts++;
      if (attempts === 1) throw new Error("native host unavailable");
      return { ok: true };
    },
  });
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");
  const notices = [];
  const notify = (type, title, detail) => notices.push([type, title, detail]);

  assert.equal(await tasks.openEditorEntry("retry-task", { headless: false, notify }), false);
  assert.equal(await tasks.openEditorEntry("retry-task", { headless: false, notify }), true);
  assert.equal(attempts, 2);
  assert.deepEqual(notices, [["error", "无法打开编辑页", "服务连接失败"]]);
});

test("a null options object still uses the native entry", async (t) => {
  const calls = [];
  installBrowser({
    async open_editor(taskId) {
      calls.push(taskId);
      return { ok: true };
    },
  });
  restoreGlobals(t);
  const tasks = await import("../../web/js/views/tasks.js");

  assert.equal(await tasks.openEditorEntry("native-task", null), true);
  assert.deepEqual(calls, ["native-task"]);
});
