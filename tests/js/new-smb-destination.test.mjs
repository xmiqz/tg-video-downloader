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

test("custom save wizard has a third step, returns to results when selection disappears, and shares the busy gate", () => {
  function fixtureNode() {
    return {hidden:false, dataset:{}, attrs:{}, classes:new Set(),
      classList:{toggle(k,v){if(v)this.owner.classes.add(k);else this.owner.classes.delete(k);}},
      setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];}};
  }
  const refs=Object.fromEntries(['root','wiz1','wiz2','customPanel','step1','step2','step3','step3Line','customSave','selCount'].map(k=>[k,fixtureNode()]));
  for(const n of Object.values(refs))n.classList.owner=n;
  const gotoSource=SOURCE.slice(SOURCE.indexOf('function gotoStep(n)'),SOURCE.indexOf('function toggleAdv()'));
  const countSource=SOURCE.slice(SOURCE.indexOf('function setSelCount(n)'),SOURCE.indexOf('function renderEmpty(state)'));
  const run=new Function('refs',gotoSource+countSource+`
let startBusy=false,scanFlow=null;function closeCustomSaveStep(){gotoStep(2)};return {gotoStep,setSelCount,setBusy(v){startBusy=v;}}`)(refs);
  run.gotoStep(3);
  assert.equal(refs.wiz2.hidden,true);assert.equal(refs.customPanel.hidden,false);
  assert.equal(refs.step3.hidden,false);assert.equal(refs.step3.attrs['aria-current'],'step');
  assert.equal(refs.customSave.attrs['aria-expanded'],'true');
  run.setSelCount(2);assert.equal(refs.customPanel.hidden,false);
  run.setSelCount(0);assert.equal(refs.wiz2.hidden,false);assert.equal(refs.customPanel.hidden,true);
  assert.equal(refs.customSave.attrs['aria-expanded'],'false');
  run.gotoStep(3);run.setBusy(true);run.setSelCount(2);assert.equal(refs.customSave.disabled,true);
  run.setSelCount(0);assert.equal(refs.customPanel.hidden,false,'do not interrupt in-flight submission');
  assert.match(SOURCE,/if \(startBusy\) return/);
  assert.match(SOURCE,/if \(!selected\.size \|\| scanFlow\) \{[\s\S]{0,280}newSaveUseTaskRoot[\s\S]{0,280}newSaveSelectFirst/);
  assert.match(SOURCE,/refs\.customSave\.disabled = startBusy/);
});

test('custom save validates an explicit verified connection separately from its subfolder', async () => {
  const {validateCustomSmbSelection} = await import('../../web/js/views/new.js');
  const profiles=[{id:TARGET_ID,status:'verified'}];
  assert.deepEqual(validateCustomSmbSelection(TARGET_ID,'',profiles),{destination:{kind:'smb',id:TARGET_ID,subdir:''},error:''});
  assert.equal(validateCustomSmbSelection(TARGET_ID,'../outside',profiles).error,'newSaveInvalidSubdir');
  assert.equal(validateCustomSmbSelection('', '',profiles).error,'newSaveInvalidDestination');
  assert.equal(validateCustomSmbSelection(TARGET_ID,'',[]).error,'newSaveNoProfiles');
  assert.equal(validateCustomSmbSelection(TARGET_ID,'',[{id:TARGET_ID,status:'saved'}]).error,'newSaveInvalidDestination');
  assert.match(SOURCE,/const nextId = rows\.some[\s\S]*?refs\.smbChoice\.value = nextId/);
});

test('custom folder chooser accepts only a readable, writable local path from the editor browse contract', async () => {
  const {customFolderChoice}=await import('../../web/js/views/new.js');
  assert.equal(customFolderChoice({ok:true,path:'/allowed/folder',writable:true}),'/allowed/folder');
  for(const row of [{ok:false,path:'/allowed',writable:true},{ok:true,path:'/allowed',writable:false},{ok:true,path:'//network/share',writable:true},{ok:true,path:'',writable:true},null])assert.equal(customFolderChoice(row),null);
  assert.match(SOURCE,/window\.pywebview\.api\.browse_folders\(path \|\| ""\)/);
  assert.match(SOURCE,/ticket === gen && ov\.isOpen\(\) && epoch === customSaveEpoch/);
  assert.match(SOURCE,/const customSaveSeg = createSegmented\(/);
  assert.match(SOURCE,/class: "u-card nw-save-card"/);
  assert.match(SOURCE,/localSaveConfirm\.hidden = smb/);
  assert.match(SOURCE,/smbSaveConfirm\.hidden = !smb/);
});

test("successful task acknowledgement clears just dispatched selections; failure preserves them", async () => {
  const {settledStartSelection} = await import("../../web/js/views/new.js");
  const selected = new Set(["channel|1","channel|2","comments|3"]);
  const sent = [{src:"channel",mid:1},{src:"comments",mid:3}];
  const ok = settledStartSelection(selected,sent,{ok:true,task_id:"actual-job"});
  assert.deepEqual([...ok.remaining],["channel|2"]);
  assert.deepEqual([...ok.acknowledged],["channel|1","comments|3"]);
  assert.deepEqual([...settledStartSelection(selected,sent,{ok:false}).remaining],[...selected]);
  assert.deepEqual([...settledStartSelection(selected,sent,{ok:true}).acknowledged],[]);
  assert.match(SOURCE,/feedbackButton.setAttribute\("aria-busy", "true"\)/);
  assert.match(SOURCE,/feedbackButton.removeAttribute\("aria-busy"\)/);
  assert.ok(SOURCE.includes("returnAfterStartScroll = {...saved, jobId:"));
});

test("SMB mode remains in scope after the start RPC resolves", () => {
  const body=SOURCE.slice(SOURCE.indexOf("async function doStart("));
  assert.ok(body.indexOf("const isSmbDestination") < body.indexOf("let r = null;"));
  assert.ok(body.indexOf("let r = null;") < body.indexOf('navigate("/active")'));
});

test("verified SMB chooser supports root, nested path and refuses stale or unsafe responses", async()=>{
 const {customSmbFolderChoice}=await import("../../web/js/views/new.js");
 const ok={ok:true,id:TARGET_ID,selectable:true,path:""};
 assert.deepEqual(customSmbFolderChoice(ok,TARGET_ID),{kind:"smb",id:TARGET_ID,subdir:""});
 assert.deepEqual(customSmbFolderChoice({...ok,path:"folder/sub"},TARGET_ID),{kind:"smb",id:TARGET_ID,subdir:"folder/sub"});
 for(const value of [{...ok,id:"other"},{...ok,selectable:false},{...ok,path:"../outside"},{...ok,path:"/absolute"},{...ok,path:null}])assert.equal(customSmbFolderChoice(value,TARGET_ID),null);
 assert.match(SOURCE,/browse_smb_folders\(profile.id, path \|\| ""\)/);
 assert.match(SOURCE,/refs.smbSubfolder.value = choice.subdir/);
 assert.match(SOURCE,/parent !== null/);
});

test("local and SMB custom folder name defaults to channel title and checkbox controls direct save",async()=>{
 const {smbDefaultFolderName,smbFolderErrorKey,buildStartDownloadArguments}=await import("../../web/js/views/new.js");
 assert.equal(smbDefaultFolderName("新闻频道"),"新闻频道");
 assert.equal(smbDefaultFolderName("频道/视频"),"频道_视频");
 assert.equal(smbDefaultFolderName("CON"),"_CON");
 assert.equal(smbFolderErrorKey("permission"),"newSmbFolderPermission");
 assert.equal(smbFolderErrorKey("unconfirmed"),"newSmbFolderUnconfirmed");
 assert.match(SOURCE,/customSaveName.value = smbDefaultFolderName\(previewData\?\.title/);
 assert.match(SOURCE,/customSaveCreate.checked = true/);
 assert.match(SOURCE,/if \(!customSaveCreate.checked\) return ""/);
 assert.doesNotMatch(SOURCE,/api.create_smb_folder/);
 const local=buildStartDownloadArguments({channel:"c",title:"t",keys:[],parallel:1,folder:"C:/test",folderName:""});
 assert.deepEqual(local.slice(-3),[null,null,""]);
 const smb=buildStartDownloadArguments({channel:"c",title:"t",keys:[],parallel:1,destination:{kind:"smb",id:TARGET_ID,subdir:"test"},folderName:"Custom"});
 assert.equal(smb.at(-1),"Custom");
 assert.equal(smb.at(-2).subdir,"test");
 assert.throws(()=>buildStartDownloadArguments({scan:{},folderName:""}));
});
