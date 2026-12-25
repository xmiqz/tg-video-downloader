import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  collectParams, filterRowsByDuration,
} from "../../web/js/views/new.js";
import { newViewText } from "../../web/js/views/new-locale.js";

const ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (rel) => readFileSync(path.join(ROOT, rel), "utf8");


test("new-download params carry date and duration ranges", () => {
  const result = collectParams({
    channel: "@sample",
    minDuration: "60",
    maxDuration: "120",
    dateFrom: "2026-01-01",
    dateTo: "2026-01-31",
  });
  assert.equal(result.ok, true);
  assert.equal(result.params.min_duration, "60");
  assert.equal(result.params.max_duration, "120");
  assert.equal(result.params.date_from, "2026-01-01");
  assert.equal(result.params.date_to, "2026-01-31");
});


test("duration row filter uses inclusive one-sided bounds", () => {
  const rows = [
    { mid: 1, duration: 59 },
    { mid: 2, duration: 60 },
    { mid: 3, duration: 120 },
    { mid: 4, duration: 121 },
    { mid: 5 },
  ];
  assert.deepEqual(
    filterRowsByDuration(rows, 60, 120).map((row) => row.mid), [2, 3]);
  assert.deepEqual(
    filterRowsByDuration(rows, 0, 60).map((row) => row.mid), [1, 2]);
  assert.deepEqual(
    filterRowsByDuration(rows, 120, 0).map((row) => row.mid), [3, 4]);
  assert.deepEqual(filterRowsByDuration(rows, 120, 60), []);
  assert.deepEqual(
    filterRowsByDuration(rows, 0, 0).map((row) => row.mid), [1, 2, 3, 4, 5]);
  assert.deepEqual(filterRowsByDuration(rows, NaN, 120).map((row) => row.mid),
    []);
  assert.deepEqual(filterRowsByDuration(rows, 0, Infinity), []);
});


test("new-download UI exposes labelled controls and result duration", () => {
  const js = read("web/js/views/new.js");
  const css = read("web/css/views/new.css");
  assert.match(js, /id:\s*"nw-minduration"/);
  assert.match(js, /"aria-label":\s*t\("skydiveUi31"\)/);
  assert.match(js, /id:\s*"nw-maxduration"/);
  assert.match(js, /"aria-label":\s*t\("skydiveUi32"\)/);
  assert.match(js, /class: "nw-dual nw-dual--duration"/);
  assert.match(
    js,
    /filterRowsByDuration\(\s*previewData\.items,\s*searchParams\.min_duration,\s*searchParams\.max_duration/);
  assert.match(js, /formatDuration\(it\.duration\)/);
  assert.match(js, /subscribeLanguage\(/);
  assert.match(js, /refs\.durationLabel\.textContent/);
  assert.match(js, /refs\.advHint\.textContent/);
  assert.match(css, /\.nw-field\.nw-field--duration\s*\{\s*flex:\s*1 1 280px/);
  assert.match(css, /@media \(max-width: 520px\)/);
  assert.match(css, /\.nw-dual--duration\s*\{\s*display:\s*grid/);
  assert.match(css, /\.nw-dual--duration\s*\{[^}]*grid-template-columns:\s*1fr/,
    "手机宽度应把时长两端上下排列");
});


test("new-download duration copy is available in all three languages", () => {
  assert.match(newViewText("durationLabel", "zh-CN"), /视频时长区间/);
  assert.match(newViewText("durationLabel", "en"), /Video duration range/);
  assert.match(newViewText("durationLabel", "ja"), /再生時間範囲/);
  assert.notEqual(
    newViewText("durationEmpty", "en"),
    newViewText("durationEmpty", "zh-CN"));
  assert.notEqual(
    newViewText("durationEmptyHint", "ja"),
    newViewText("durationEmptyHint", "en"));
});


test("localized duration accessible names resolve in all languages", async () => {
  const { t } = await import("../../web/js/i18n.js");
  assert.equal(t("skydiveUi31","en"), "Minimum duration (seconds)");
  assert.equal(t("skydiveUi32","en"), "Maximum duration (seconds)");
  assert.equal(t("skydiveUi31","zh-CN"), "视频时长下限（秒）");
  assert.equal(t("skydiveUi32","ja"), "最長再生時間（秒）");
});
