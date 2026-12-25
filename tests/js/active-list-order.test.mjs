import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { activeGroupOrder, activeListOrderModes, activeListOrderCopy } from "../../web/js/views/active-group-order.js";

test("single active list sort uses six presentation modes and localized titles", () => {
  assert.deepEqual(activeListOrderModes, ["original","name-asc","name-desc","date-asc","date-desc","size-asc","size-desc"]);
  for (const language of ["zh-CN","en","ja"]) {
    assert.equal(activeListOrderCopy(language).length, 8);
    assert.equal(new Set(activeListOrderCopy(language)).size, 8);
  }
  assert.equal(activeListOrderCopy("zh-CN")[6], "文件大小（最小）");
  assert.equal(activeListOrderCopy("en")[6], "File size (smallest)");
  assert.equal(activeListOrderCopy("ja")[6], "ファイルサイズ（小さい順）");
});
test("same sort applies independently to nine groups, preserving backend snapshots", () => {
  const groups = Array.from({length:9}, (_,n) => ({task_id:n+1, items:[
    {mid:3,name:"clip 10",date:"2026-01-02",size:30},
    {mid:2,name:"clip 2",date:"2026-01-03",size:10},
    {mid:1,name:"clip 1",date:"2026-01-01",size:20},
  ]}));
  const baseline = JSON.stringify(groups);
  const want = [[3,2,1],[1,2,3],[3,2,1],[1,3,2],[2,3,1],[2,1,3],[3,1,2]];
  for (const language of ["zh-CN","en","ja"]) {
    activeListOrderModes.forEach((mode,index) => {
      assert.deepEqual(groups.map(g => activeGroupOrder(g.items,mode,language).map(r => r.mid)), Array.from({length:9},()=>want[index]));
      assert.equal(JSON.stringify(groups), baseline);
    });
  }
});
test("active sort is a single control under stage and reorders live DOM by keyed cards", () => {
  const s = readFileSync(new URL("../../web/js/views/active.js",import.meta.url),"utf8");
  assert.equal((s.match(/id: "ac-list-order"/g)||[]).length,1);
  assert.doesNotMatch(s, /ac-group-sort|groupSortMode/);
  assert.match(s, /bulkHint, el\("div", \{ class: "ac-list-select-tools" \}, \[listOrder, selAllBtn, selectBtn\]/);
  assert.match(s,/overview, fetchBar, ptrBar, listSelect, bulkBar, list, empty/);
  const reorder = s.match(/function reorderActiveList\(\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(reorder);
  assert.match(reorder,/for \(const state of lastStates\)/);
  assert.match(reorder,/syncCards\(body, state\)/);
  assert.doesNotMatch(reorder,/window\.pywebview|refreshActive\(|localStorage|sort\(/);
  assert.match(s,/activeGroupOrder\(backend, activeOrderMode, activeLanguage\(\)\)/);
});
