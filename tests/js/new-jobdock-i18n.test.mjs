import test from "node:test";
import assert from "node:assert/strict";
import { setLanguage } from "../../web/js/i18n.js";
import { classifySearchJob, collectParams, emptyReason, mergeItems, reconcileFinal } from "../../web/js/views/new.js";
import { describeJob, summarizeJobs } from "../../web/js/jobdock.js";

test("new-download localizes validation, streamed status and empty states without altering content", () => {
  const message = { src: "频道", mid: 123, name: "旅行.mp4", text: "原文" };
  const phase = { job_id: "s", state: "running", phase: "local_scan", phase_detail: "已扫描 45 条 · 已匹配 7 条 · 最早 2026-12-01" };
  try {
    setLanguage("en");
    assert.equal(collectParams({}).error, "Enter a channel");
    assert.match(emptyReason({ candidates: 4 }), /Scanned 4 messages/);
    assert.equal(classifySearchJob(phase, "s").text,
      "Searching… Scanning messages · Scanned 45 · Matched 7 · Earliest 2026-12-01");
    assert.deepEqual(mergeItems({}, [message]).fresh, [message]);
    assert.equal(reconcileFinal({ items: [message], meta: { title: "旅行" } }).title, "旅行");
    setLanguage("ja");
    assert.equal(collectParams({}).error, "チャンネルを入力してください");
    assert.match(classifySearchJob(phase, "s").text, /スキャン 45 件・一致 7 件/);
    assert.equal(classifySearchJob({ ...phase, phase_detail: "アップストリーム原文" }, "s").text.endsWith("アップストリーム原文"), true);
  } finally {
    setLanguage("zh-CN");
  }
});

test("job summaries use stable phase semantics across locales and preserve truthful progress", () => {
  const download = { kind: "download", state: "running", phase: "downloading",
    phase_detail: "下载中 · 引用已刷新", done: 5, total: 7 };
  try {
    setLanguage("en");
    const en = describeJob(download);
    assert.equal(en.label, "Downloading");
    assert.equal(en.detail, "Downloading · Reference refreshed");
    assert.equal(summarizeJobs([en]).title, "Downloading");
    assert.equal(summarizeJobs([en]).compact, "5/7");
    setLanguage("ja");
    const ja = describeJob({ ...download, phase: "flood_wait", phase_detail: "Telegram custom diagnostic" });
    assert.equal(ja.label, "制限解除を待機中");
    assert.equal(ja.detail, "Telegram custom diagnostic");
    assert.equal(summarizeJobs([ja]).moving, false);
    assert.equal(summarizeJobs([ja]).metric, "5/7");
  } finally {
    setLanguage("zh-CN");
  }
});
