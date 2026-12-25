import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  attachSmbRenamesToKeys,
  buildStartDownloadArguments,
  customLocalSavePath,
  normalizeSmbSubdir,
  smbDestinationFrom,
  startBatchIsCurrent,
} from "../../web/js/views/new.js";
import { t } from "../../web/js/i18n.js";

const SOURCE = readFileSync(
  new URL("../../web/js/views/new.js", import.meta.url), "utf8");
const TARGET_ID = "smb-" + "a".repeat(64);

test("custom local destination stays per batch and rejects UNC paths", () => {
  const slash = String.fromCharCode(92);
  const windows = "C:" + slash + "downloads";
  assert.equal(customLocalSavePath(windows), windows);
  assert.equal(customLocalSavePath("/srv/downloads"), "/srv/downloads");
  for (const bad of [
    "", "relative", slash + slash + "nas" + slash + "media",
    "//nas/media", "/a\nb",
  ]) {
    assert.equal(customLocalSavePath(bad), null);
  }
  assert.equal(customLocalSavePath(windows, true), null);
  assert.match(SOURCE, /window\.pywebview\.api\.choose_folder\(\)/);
  assert.doesNotMatch(SOURCE, /set_download_root\(/);
});

test("SMB subdirectory is relative and canonically slash-separated", () => {
  const slash = String.fromCharCode(92);
  assert.equal(normalizeSmbSubdir(""), "");
  assert.equal(normalizeSmbSubdir("batch" + slash + "day"), "batch/day");
  for (const bad of [
    "../outside", "batch/../outside", "/absolute", slash + slash + "host",
    "batch/", "batch//nested", "C:" + slash + "absolute",
    "batch:stream", "batch\nname",
  ]) {
    assert.equal(normalizeSmbSubdir(bad), null);
  }
});

test("only a verified direct SMB target id can become a destination", () => {
  assert.deepEqual(smbDestinationFrom(TARGET_ID, "batch/a"), {
    kind: "smb",
    id: TARGET_ID,
    subdir: "batch/a",
  });
  for (const bad of [
    "", "smb-" + "A".repeat(64), "smb-" + "a".repeat(63),
    "smb-" + "a".repeat(65), "profile", undefined,
  ]) {
    assert.equal(smbDestinationFrom(bad, ""), null);
  }
  assert.equal(smbDestinationFrom(TARGET_ID, "../outside"), null);
});

test("normal batches send null ninth and optional tenth; scan stays ninth-only", () => {
  const base = {
    channel: "@fixture",
    title: "Fixture",
    keys: [{ src: "channel", mid: 1 }],
    parallel: 2,
    folder: "",
    jobId: "job-1",
    query: "query",
    nameWide: "",
  };
  const local = buildStartDownloadArguments(base);
  assert.equal(local.length, 9);
  assert.equal(local[8], null);
  const customLocal = buildStartDownloadArguments({
    ...base, folder: "/fixture/output",
  });
  assert.equal(customLocal[4], "/fixture/output");

  const destination = { kind: "smb", id: TARGET_ID, subdir: "batch" };
  const smb = buildStartDownloadArguments({ ...base, destination });
  assert.equal(smb.length, 10);
  assert.equal(smb[4], "");
  assert.equal(smb[8], null);
  assert.deepEqual(smb[9], destination);

  const scan = { token: "token", task_id: "task-1" };
  const scanned = buildStartDownloadArguments({ ...base, scan });
  assert.equal(scanned.length, 9);
  assert.deepEqual(scanned[8], scan);
  assert.throws(
    () => buildStartDownloadArguments({ ...base, scan, destination }),
    /scan-new cannot override/);
});

test("only SMB copies checked renames into the matching start keys", () => {
  const keys = [
    { src: "channel", mid: "11" },
    { src: "comments", mid: "12" },
    { src: "channel", mid: "13" },
  ];
  const renames = [
    { src: "channel", mid: 11, name: "renamed-a.mp4" },
    { src: "comments", mid: 12, name: "renamed-b.mp4" },
  ];
  const smb = attachSmbRenamesToKeys(
    keys, renames, { kind: "smb", id: TARGET_ID, subdir: "" });
  assert.deepEqual(smb, [
    { src: "channel", mid: "11", rename: "renamed-a.mp4" },
    { src: "comments", mid: "12", rename: "renamed-b.mp4" },
    { src: "channel", mid: "13" },
  ]);
  assert.deepEqual(keys, [
    { src: "channel", mid: "11" },
    { src: "comments", mid: "12" },
    { src: "channel", mid: "13" },
  ]);
  assert.equal(attachSmbRenamesToKeys(keys, renames, null), keys);
  assert.equal(attachSmbRenamesToKeys(keys, renames, {
    kind: "local", id: TARGET_ID, subdir: "",
  }), keys);
});

test("a start remains bound to the preview and scan captured at click time", () => {
  const preview = { job_id: "job-1" };
  const scan = { token: "scan-1" };
  const snapshot = {
    preview, jobId: "job-1", scan, scanToken: "scan-1",
  };
  assert.equal(startBatchIsCurrent(snapshot, preview, scan), true);
  assert.equal(startBatchIsCurrent(snapshot, { job_id: "job-1" }, scan), false);
  assert.equal(startBatchIsCurrent(snapshot, preview, { token: "scan-1" }), false);
  assert.equal(startBatchIsCurrent(snapshot, preview, null), false);
  assert.equal(startBatchIsCurrent(
    { preview, jobId: "job-1", scan: null, scanToken: "" },
    preview, { token: "new-scan" }), false);
  assert.equal(startBatchIsCurrent(
    { ...snapshot, jobId: "job-0" }, preview, scan), false);
});

test("start processing is single-flight and rechecks the locked batch before sending", () => {
  const doStart = SOURCE.slice(
    SOURCE.indexOf("async function doStart("),
    SOURCE.indexOf('navigate("/active")', SOURCE.indexOf("async function doStart(")));
  assert.match(doStart, /if \(!refs \|\| startBusy\) return/);
  assert.ok(doStart.indexOf("startBusy = true") <
    doStart.indexOf("await ensureApi()"));
  assert.ok(doStart.indexOf("await ensureApi()") <
    doStart.indexOf("startBatchIsCurrent(batch"));
  assert.ok(doStart.indexOf("startBatchIsCurrent(batch") <
    doStart.indexOf("api.start_download("));
  assert.equal((doStart.match(/api\.start_download\(/g) || []).length, 1);
  assert.match(doStart, /scan: lockedScan/);
  assert.match(doStart, /destination: lockedScan \? null : destination/);
  assert.doesNotMatch(doStart, /scanFlow \? null : destination/);
  assert.match(doStart, /refs\.customLocalMode\.disabled = true/);
  assert.match(doStart, /refs\.customSmbMode\.disabled = true/);
  assert.match(doStart, /newSaveBatchChanged/);
  assert.match(doStart, /attachSmbRenamesToKeys\(\s*keys, renames/);
  assert.match(doStart, /keys: startKeys/);
  assert.match(doStart, /if \(!isSmbDestination && renames\.length\)/);
  assert.ok(doStart.indexOf("attachSmbRenamesToKeys") <
    doStart.indexOf("api.start_download("),
  "SMB 名称必须在创建任务调用前进入第三参 keys");
});

test("new previews clear the prior local path, SMB choice and subdirectory", () => {
  const reset = SOURCE.slice(
    SOURCE.indexOf("function resetCustomSaveSelection("),
    SOURCE.indexOf("// 分步与折叠", SOURCE.indexOf(
      "function resetCustomSaveSelection(")));
  assert.match(reset, /customProfiles = \[\]/);
  assert.match(reset, /customSavePath\.value = ""/);
  assert.match(reset, /smbChoice\.replaceChildren\(\)/);
  assert.match(reset, /smbChoice\.value = ""/);
  assert.match(reset, /smbSubfolder\.value = ""/);
  assert.match(reset, /smbSubfolder\.disabled = true/);
  assert.ok((SOURCE.match(/resetCustomSaveSelection\(\);/g) || []).length >= 4,
    "扫新预填、快照恢复和普通预览 ACK 都必须清空旧目标");
  assert.match(
    SOURCE,
    /if \(wasNew\) \{\s*resetCustomSaveSelection\(\);\s*previewData =/);
  assert.match(
    SOURCE,
    /resetCustomSaveSelection\(\);\s*previewData = \{\s*items: \[\], channel: r0\.params\.channel/s);
});

test("new UI filters verified direct ids and contains no web password field", () => {
  const checked = SOURCE.slice(
    SOURCE.indexOf("customProfiles = (Array.isArray"),
    SOURCE.indexOf("renderCustomProfiles();", SOURCE.indexOf(
      "customProfiles = (Array.isArray")));
  assert.match(checked, /row\.status === "verified"/);
  assert.match(checked, /\^smb-\[a-f0-9\]\{64\}\$/);
  assert.match(SOURCE, /api\.start_download\(\.\.\.args\)/);
  assert.match(SOURCE, /scan-new cannot override its destination/);
  assert.doesNotMatch(SOURCE, /type:\s*"password"/);
  assert.doesNotMatch(SOURCE, /direct task delivery is not enabled/i);
});

test("every custom-save locale key resolves in Chinese, English and Japanese", () => {
  const keys = new Set(
    Array.from(SOURCE.matchAll(/\bt\("([^"]+)", activeLanguage\(\)\)/g),
      match => match[1]));
  assert.ok(keys.has("newCustomSave"));
  for (const key of keys) {
    for (const language of ["zh-CN", "en", "ja"]) {
      assert.equal(typeof t(key, language), "string");
      assert.ok(t(key, language).length > 0);
    }
  }
});
