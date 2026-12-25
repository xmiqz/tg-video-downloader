import test from "node:test";
import assert from "node:assert/strict";
import { buildStageScene, stageSourceRows } from "../../web/js/views/active.js";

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

test("stage keeps only valid reported account session DCs", () => {
  const scene = buildStageScene([], "", "", [
    { id: "main", state: "ready", session_dc: 5 },
    { id: "alt", state: "ready", session_dc: "8" },
  ]);
  assert.equal(scene.sourceRows.find(a => a.id === "main").sessionDc, 5);
  assert.equal(scene.sourceRows.find(a => a.id === "alt").sessionDc, undefined);
});