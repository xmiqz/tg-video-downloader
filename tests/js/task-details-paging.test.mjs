import assert from "node:assert/strict";
import test from "node:test";
import {
  acceptFileInfoResponse,
  detailPageKeys,
  detailPageWindow,
  detailRowSignature,
  readDetailFileInfo,
  rowsToReplace,
} from "../../web/js/views/tasks.js";

test("task detail pages expose at most 80 rows and keep a stable final page", () => {
  assert.deepEqual(detailPageWindow(0), {
    page: 0, lastPage: 0, offset: 0, end: 0, caption: "",
  });
  assert.deepEqual(detailPageWindow(80), {
    page: 0, lastPage: 0, offset: 0, end: 80, caption: "1–80 / 80",
  });
  assert.deepEqual(detailPageWindow(81), {
    page: 0, lastPage: 1, offset: 0, end: 80, caption: "1–80 / 81",
  });
  assert.deepEqual(detailPageWindow(5000, 62), {
    page: 62, lastPage: 62, offset: 4960, end: 5000, caption: "4961–5000 / 5000",
  });
  assert.deepEqual(detailPageWindow(5000, 999), {
    page: 62, lastPage: 62, offset: 4960, end: 5000, caption: "4961–5000 / 5000",
  });
});

test("row signatures change only for item, file, expansion, or host changes", () => {
  const item = { src: "channel", msg: 7, status: "pending", name: "sample.mp4" };
  const initial = detailRowSignature(item, { exists: false, partial: false }, false, false);
  assert.equal(detailRowSignature({ ...item }, { exists: false, partial: true }, false, false),
    detailRowSignature(item, { exists: false, partial: true }, false, false));
  assert.notEqual(initial, detailRowSignature(item, { exists: true, partial: false }, false, false));
  assert.notEqual(initial, detailRowSignature(item, { exists: false, partial: false }, true, false));
  assert.notEqual(initial, detailRowSignature(item, { exists: false, partial: false }, false, true));
  assert.notEqual(initial, detailRowSignature({ ...item, status: "done" },
    { exists: false, partial: false }, false, false));
});

test("incremental merge replaces changed rows and removes only vanished rows", () => {
  const previous = [
    { key: "a|1", signature: "same" },
    { key: "b|2", signature: "old" },
    { key: "c|3", signature: "same" },
    { key: "d|4", signature: "same" },
  ];
  const next = [
    { key: "a|1", signature: "same" },
    { key: "b|2", signature: "new" },
    { key: "c|3", signature: "same" },
    { key: "e|5", signature: "new" },
  ];
  assert.deepEqual(rowsToReplace(previous, next), {
    replacements: [1, 3],
    removals: [3],
  });
  assert.deepEqual(rowsToReplace(previous.slice(0, 2), previous.slice(0, 2)), {
    replacements: [],
    removals: [],
  });
});

test("the visible page supplies at most 80 keys to items_file_info", async () => {
  const items = Array.from({ length: 5000 }, (_, index) => ({
    src: "channel",
    msg: index + 1,
    status: index % 2 ? "pending" : "done",
  }));
  const firstPage = detailPageKeys(items, "all", "", 0);
  const finalPage = detailPageKeys(items, "all", "", 62);
  const pendingPage = detailPageKeys(items, "pending", "", 0);
  assert.equal(firstPage.length, 80);
  assert.equal(firstPage[0], "channel|1");
  assert.equal(firstPage[79], "channel|80");
  assert.equal(finalPage.length, 40);
  assert.equal(finalPage[0], "channel|4961");
  assert.equal(pendingPage.length, 80);
  assert.equal(pendingPage[0], "channel|2");

  const calls = [];
  const api = {
    items_file_info: async (taskId, keys) => {
      calls.push([taskId, keys]);
      return { ok: true, items: {} };
    },
  };
  const oversized = Array.from({ length: 100 }, (_, index) => `channel|${index + 1}`);
  await readDetailFileInfo(api, "task-1", oversized);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "task-1");
  assert.deepEqual(calls[0][1], oversized.slice(0, 80));

  await readDetailFileInfo(api, "task-1", []);
  assert.equal(calls.length, 1);
});

test("only the latest live request for the same visible keys may update file state", () => {
  assert.equal(acceptFileInfoResponse(7, 7, true, true), true);
  assert.equal(acceptFileInfoResponse(6, 7, true, true), false);
  assert.equal(acceptFileInfoResponse(7, 7, false, true), false);
  assert.equal(acceptFileInfoResponse(7, 7, true, false), false);
});
