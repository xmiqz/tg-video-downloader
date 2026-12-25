import test from "node:test";
import assert from "node:assert/strict";
import { activeText, activeCount, activeLocale } from "../../web/js/active-locale.js";
import { setLanguage } from "../../web/js/i18n.js";
import { groupStatText, itemButtonsFor, selCountText, overviewSubText } from "../../web/js/views/active.js";

test("display labels follow language while action decisions keep the server status", () => {
  const storage = { setItem() {} };
  for (const [language, status] of [["en", "Skipped"], ["ja", "スキップ済み"], ["zh-CN", "已跳过"]]) {
    setLanguage(language, storage);
    assert.equal(activeLocale(), language);
    assert.equal(activeText("已跳过"), status);
    assert.equal(activeText("sample-123.mp4"), "sample-123.mp4");
    assert.deepEqual(itemButtonsFor("已跳过"), ["resume", "remove"]);
  }
});

test("active list counters carry the same values across languages", () => {
  assert.equal(overviewSubText(1, "en"), "1 active task");
  assert.equal(overviewSubText(3, "en"), "3 active tasks");
  assert.equal(groupStatText({ task_finished: 3, task_total: 9 }, "ja"), "3/9 完了");
  assert.equal(selCountText(12, "en"), "12 selected");
  assert.equal(activeCount("sources", 2, "ja"), "取得元 2 アカウント");
  assert.equal(activeCount("skipped", 4, "zh-CN"), "恢复跳过 4 个");
});
