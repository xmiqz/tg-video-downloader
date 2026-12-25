import test from "node:test";
import assert from "node:assert/strict";
import { activePhaseDetail, activeCount } from "../../web/js/active-locale.js";

test("only the download progress prefix changes, even for filenames containing UI phrases", () => {
  const suffix = " 2/7 · 正在下载 1/2 · 恢复 1.mp4";
  const detail = "正在下载" + suffix;
  for (const [lang, prefix, restore] of [
    ["en", "Downloading", "Restore 1"],
    ["ja", "ダウンロード中", "1 件復元"],
    ["zh-CN", "正在下载", "恢复 1"],
  ]) {
    assert.equal(activePhaseDetail("downloading", detail, lang), prefix + suffix);
    assert.equal(activePhaseDetail("error", detail, lang), detail);
    assert.equal(activePhaseDetail("downloading", "正在下载.mp4", lang), "正在下载.mp4");
    assert.equal(activeCount("restore", 1, lang), restore);
  }
});
