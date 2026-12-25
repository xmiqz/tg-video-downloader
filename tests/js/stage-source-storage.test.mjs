import test from "node:test";
import assert from "node:assert/strict";
import { buildStageScene, stageSourceRows, normalizeStageDiskInfo } from "../../web/js/views/active.js";

test("stage sources group observed channel/comments by assigned account without attributing unknown work to main", () => {
  const accounts = [{id:"main",name:"主号"}, {id:"alt",name:"小号"}];
  const states = [{task_id:"one",items:[
    {acct:"main",src:"频道",status:"完成"},
    {acct:"main",src:"频道",status:"下载中"},
    {acct:"alt",src:"评论",status:"下载中"},
    {acct:"auto",src:"频道",status:"等待"},
  ]}, {task_id:"two",items:[{acct:"alt",src:"评论",status:"暂停"}]}];
  const rows = stageSourceRows(states, accounts);
  assert.deepEqual(rows.map(a => [a.id,a.scopes,a.taskCount,a.liveCount]), [
    ["main",["频道"],1,1], ["alt",["评论"],2,1], ["",["频道"],1,0],
  ]);
  assert.deepEqual(stageSourceRows([],accounts).map(a=>a.taskCount),[0,0]);
});

test("stage separates active file DC metadata from session DC and preserves unknowns", async () => {
  const accounts = [{id:"main", name:"main", sessionDc:4}, {id:"alt", name:"alt"}];
  const states = [{task_id:"t",items:[
    {acct:"main",status:"下载中",file_dc:5}, {acct:"main",status:"下载中",file_dc:2},
    {acct:"main",status:"下载中",file_dc:5}, {acct:"main",status:"下载中",file_dc:"2"},
    {acct:"main",status:"完成",file_dc:99}, {acct:"alt",status:"下载中"},
  ]}];
  const [main, alt] = stageSourceRows(states, accounts);
  assert.equal(main.sessionDc, 4);
  assert.deepEqual(main.fileDcs, [2,5]);
  assert.equal(main.fileDcUnknown, true);
  assert.equal(main.liveCount, 4);
  assert.deepEqual(alt.fileDcs, []);
  assert.equal(alt.fileDcUnknown, true);
  const {activeText} = await import("../../web/js/active-locale.js");
  assert.equal(activeText("文件 DC", "en"), "File DC");
  assert.equal(activeText("文件 DC", "ja"), "ファイル DC");
  assert.equal(activeText("未知", "en"), "Unknown");
  assert.equal(activeText("未知", "ja"), "不明");
});

test("stage keeps only valid reported account session DCs", () => {
  const scene = buildStageScene([], "", "", [
    { id: "main", state: "ready", session_dc: 5 },
    { id: "alt", state: "ready", session_dc: "8" },
  ]);
  assert.equal(scene.sourceRows.find(a => a.id === "main").sessionDc, 5);
  assert.equal(scene.sourceRows.find(a => a.id === "alt").sessionDc, undefined);
});

test("stage capacity is unknown for SMB, never inherited from a local spool or default disk", () => {
  const local = normalizeStageDiskInfo({ ok: true, scope: "task", used: 30, free: 70, total: 100, writable: true });
  assert.equal(local.available, true);
  assert.equal(local.total, 100);
  assert.equal(local.free, 70);
  assert.equal(local.writable, true);
  const remote = normalizeStageDiskInfo({ ok: false, scope: "task", capacity_unknown: true, free: 99, used: 1, total: 100, writable: true });
  for (const field of ["available", "free", "used", "total", "writable", "writeBps"]) assert.equal(remote[field], null);
  const unavailable = normalizeStageDiskInfo({ ok: false, scope: "task", free: 99 });
  assert.equal(unavailable.available, false);
  assert.equal(unavailable.free, null);
  const fallback = normalizeStageDiskInfo({ ok: true, scope: "default", free: 99 });
  assert.equal(fallback.available, false);
  assert.equal(fallback.free, null);
});

test('connection warnings only use classified current errors, not DC differences, stale errors or storage failures', async () => {
  const {stageConnectionWarnings} = await import('../../web/js/views/active.js');
  const healthy={task_id:'t',phase:'downloading',items:[{status:'下载中',acct:'main',file_dc:1,error_code:'network_timeout'},{status:'失败',error_code:'storage_unavailable'},{status:'完成',error_code:'network_stalled'}]};
  assert.deepEqual(stageConnectionWarnings([healthy]),[]);
  assert.deepEqual(buildStageScene([healthy],'t','',[{id:'main',state:'ready',session_dc:5}]).connectionWarnings,[]);
  const timeout={...healthy,health:{code:'network_timeout',action:'auto_retry',message:'private diagnostic data'},items:[{status:'重试中',error_code:'network_timeout'},{status:'失败',error_code:'network_stalled'}]};
  assert.deepEqual(stageConnectionWarnings([timeout]),['网络连接超时或断开','传输停滞']);
  assert.deepEqual(stageConnectionWarnings([{...timeout,phase:'done'}]),[]);
  assert.deepEqual(stageConnectionWarnings([{...healthy,phase:'flood_wait'}]),['Telegram 请求限流']);
  assert.deepEqual(stageConnectionWarnings([{...healthy,health:{code:'breaker_exhausted',action:'manual_retry'}}]),['自动重试已达上限']);
  assert.deepEqual(stageConnectionWarnings([{...healthy,health:{code:'unknown',action:'auto_retry'}}]),[]);
  const {activeText} = await import('../../web/js/active-locale.js');
  assert.equal(activeText('连接异常','en'),'Connection issue');
  assert.equal(activeText('连接异常','ja'),'接続異常');
});

test("SMB destination presents saved profile and relative folder without inventing realtime capacity", () => {
  const disk=normalizeStageDiskInfo({ok:false,scope:"task",capacity_unknown:true,storage_kind:"smb",
    profile_state:"verified",label:"NAS label",subdir:"media/channel",free:99,writable:true});
  assert.equal(disk.storageKind,"smb");
  assert.equal(disk.profileState,"verified");
  assert.equal(disk.label,"NAS label");
  assert.equal(disk.subdir,"media/channel");
  assert.equal(disk.available,null);
  assert.equal(disk.free,null);
  assert.equal(disk.writable,null);
});
