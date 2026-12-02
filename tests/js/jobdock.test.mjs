import test from "node:test";
import assert from "node:assert/strict";
import { describeJob, summarizeJobs } from "../../web/js/jobdock.js";

test("shows count-based download progress separately from bytes; never adds guessed progress", () => {
  const ui = describeJob({ kind: "download", state: "running", phase: "downloading",
    done: 695, total: 922, bytes_done: 1024, bytes_total: 2048 });
  assert.equal(ui.label, "下载中");
  assert.equal(ui.pct, 695 / 922 * 100);
  assert.equal(ui.bytes, "1.0 KB / 2.0 KB");
  const mini = summarizeJobs([ui]);
  assert.equal(mini.title, "下载中");
  assert.equal(mini.metric, "695/922");
  assert.equal(describeJob({ state: "running", done: 3, total: 0 }).pct, null);
  assert.equal(describeJob({ done: 3, total: 2 }).pct, 100);
  assert.equal(describeJob({ bytes_done: 2, bytes_total: 4 }).pct, 50);
});

test("shows authoritative waiting phase; queued, cancelling and terminal never animate", () => {
  const wait = describeJob({ kind: "download", state: "running", phase: "flood_wait",
    phase_detail: "稍后重试", done: 3, total: 10 });
  assert.equal(wait.label, "限流等待");
  assert.equal(wait.detail, "稍后重试");
  assert.equal(summarizeJobs([wait]).pct, 30);
  assert.equal(summarizeJobs([wait]).moving, false);
  for (const state of ["queued", "cancelling", "done", "error", "cancelled"]) {
    const ui = describeJob({ kind: "download", state, phase: "downloading" });
    assert.notEqual(ui.label, "下载中");
    assert.equal(summarizeJobs([ui]).moving, false);
  }
  assert.equal(describeJob({ kind: "download", state: "running", phase: "some_future_phase" }).label, "进行中");
});

test("summarizes jobs by activity without mixing units or counting completions as active", () => {
  const views = [
    describeJob({ kind: "download", state: "running", total: 5, done: 2 }),
    describeJob({ kind: "scan_append", state: "queued", total: 1000 }),
    describeJob({ kind: "download", state: "error" }),
  ];
  const summary = summarizeJobs(views);
  assert.equal(summary.title, "1 项进行中");
  assert.equal(summary.metric, "1 项等待");
  assert.equal(summary.pct, null);
  assert.equal(summary.moving, false);
  assert.equal(summarizeJobs(views.slice(1)).title, "1 项等待处理");
  assert.equal(summarizeJobs([views[2], views[2]]).title, "2 项已结束");
});

test("offers a genuinely short mobile label without sacrificing the descriptive label", () => {
  const known = describeJob({ kind: "download", state: "running", phase: "downloading", done: 695, total: 922 });
  assert.equal(summarizeJobs([known]).compact, "695/922");
  const unknown = describeJob({ kind: "download", state: "queued" });
  assert.equal(summarizeJobs([unknown]).compact, "排队中");
  assert.equal(summarizeJobs([known, unknown]).compact, "2 项作业");
});
