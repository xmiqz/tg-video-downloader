import test from "node:test";
import assert from "node:assert/strict";

import {
  activeCount, activePhaseDetail, activeText,
} from "../../web/js/active-locale.js";
import { stagePhaseCopy } from "../../web/js/motion/stage.js";
import { setLanguage } from "../../web/js/i18n.js";

test("English and Japanese stage states keep server keys as action inputs", () => {
  const storage = { setItem() {} };
  for (const [language, expected] of [
    ["en", {
      label: "Downloading",
      status: "Downloading 2 · 2 queued",
      sub: "2 active video chunks",
      error: "Task failed · 1 retryable",
      stopped: "Stopped",
    }],
    ["ja", {
      label: "ダウンロード中",
      status: "2 件をダウンロード中 · 2 件待機",
      sub: "2 件の動画ブロックを転送中",
      error: "タスクに失敗しました · 1 件再試行可能",
      stopped: "中止済み",
    }],
  ]) {
    setLanguage(language, storage);
    const live = stagePhaseCopy("downloading", {
      counts: { active: 2 }, taskTotal: 5, taskFinished: 1,
    });
    assert.equal(live.label, expected.label);
    assert.equal(live.status, expected.status);
    assert.equal(live.sub, expected.sub);
    assert.equal(stagePhaseCopy("error", { counts: { fail: 1 } }).status, expected.error);
    assert.equal(stagePhaseCopy("aborted", {}).label, expected.stopped);
    assert.equal(activeText("正在下载", language), expected.label);
  }
});

test("structured phase details translate only the progress prefix", () => {
  assert.equal(
    activePhaseDetail("downloading", "1/7 完成 · 正在下载 2/7 · 恢复 1.mp4", "en"),
    "1/7 完成 · Downloading 2/7 · 恢复 1.mp4",
  );
  assert.equal(
    activePhaseDetail("downloading", "1/7 完了 · 下载中 2/7 · 1 件復元.mp4", "ja"),
    "1/7 完了 · ダウンロード中 2/7 · 1 件復元.mp4",
  );
  assert.equal(
    activePhaseDetail("downloading", "sample · 正在下载 2/7 · 恢复 1.mp4", "en"),
    "sample · 正在下载 2/7 · 恢复 1.mp4",
  );
  assert.equal(
    activePhaseDetail("downloading", "sample · 正在下载 2/7 · 恢复 1.mp4", "ja"),
    "sample · 正在下载 2/7 · 恢复 1.mp4",
  );
  assert.equal(
    activePhaseDetail("error", "正在下载 2/7.mp4", "en"),
    "正在下载 2/7.mp4",
  );
});

test("aggregate and restore labels do not fall back to Chinese", () => {
  assert.equal(activeCount("hiddenFailures", 3, "en"), " (including 3 failed)");
  assert.equal(activeCount("hiddenTasks", 3, "ja"), "ほか 3 件");
  assert.equal(activeCount("restore", 1, "en"), "Restore 1");
});
