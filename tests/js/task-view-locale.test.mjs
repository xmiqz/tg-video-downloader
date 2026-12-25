import assert from "node:assert/strict";
import test from "node:test";
import { taskStatusText, taskViewText } from "../../web/js/views/task-view-locale.js";

test("task detail display text follows the requested language", () => {
  assert.equal(taskViewText("继续下载", "en"), "Resume download");
  assert.equal(taskViewText("任务条目分页", "en"), "Task item pages");
  assert.equal(taskStatusText("跳过", "en"), "Skipped");
  assert.equal(taskViewText("继续下载", "ja"), "ダウンロードを再開");
  assert.equal(taskStatusText("失败", "ja"), "失敗");
  assert.equal(taskViewText("公开视频_客户.mp4", "ja"), "公开视频_客户.mp4");
  assert.equal(taskViewText("继续下载", "zh-CN"), "继续下载");
});
