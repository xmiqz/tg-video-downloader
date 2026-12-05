import assert from "node:assert/strict";
import test from "node:test";
import * as active from "../../web/js/views/active.js";
import * as tasks from "../../web/js/views/tasks.js";
import * as editor from "../../web/js/views/editor.js";
import { taskStatusText, taskViewText } from "../../web/js/views/task-view-locale.js";

test("task route titles and text follow language after module import", () => {
  const previous = globalThis.window;
  try {
    globalThis.window = { navigator: { languages: ["en-US"] } };
    assert.equal(active.localizedTitle(), "Downloading - TG Video Downloader");
    assert.equal(tasks.localizedTitle(), "Task Library - TG Video Downloader");
    assert.equal(editor.localizedTitle(), "Edit Task - TG Video Downloader");
    assert.equal(taskViewText("保存设置"), "Save settings");
    assert.equal(taskViewText("跳过"), "Skip");
    assert.equal(taskStatusText("跳过"), "Skipped");
    // Display-only translations never alter server status comparisons.
    assert.deepEqual(active.itemButtonsFor("已暂停"), ["resume", "remove"]);
    globalThis.window.navigator.languages = ["ja-JP"];
    assert.equal(taskViewText("已暂停"), "一時停止中");
    assert.equal(editor.localizedTitle(), "タスク編集 - TG Video Downloader");
    assert.equal(taskViewText("公开视频_客户.mp4"), "公开视频_客户.mp4");
    globalThis.window.navigator.languages = ["zh-CN"];
    assert.equal(taskViewText("保存设置"), "保存设置");
    assert.equal(tasks.localizedTitle(), tasks.title);
  } finally {
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
  }
});
