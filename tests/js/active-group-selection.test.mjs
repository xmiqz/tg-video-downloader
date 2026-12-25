import test from "node:test";
import assert from "node:assert/strict";
import { groupSelectionState, buildActiveSelectionIndex, eligibleBulkKeys } from "../../web/js/views/active.js";
import { createSelectionController } from "../../web/js/ui/selection.js";

test("folded group membership is independent of other groups and row visibility", () => {
  const keys = ["g1", "g2"];
  const selected = new Set(["other"]);
  assert.equal(groupSelectionState(keys, selected), "false");
  selected.add("g2");
  assert.equal(groupSelectionState(keys, selected), "mixed");
  selected.add("g1");
  assert.equal(groupSelectionState(keys, selected), "true");
  assert.equal(groupSelectionState([], selected), "false");
});

test("a whole group changes selection in one notification and cannot persist after exit", () => {
  const changes = [];
  const s = createSelectionController({ onChange: e => changes.push(e) });
  s.setKeys(["a", "b", "c"]).replaceSelected(["a"]);
  assert.equal(s.state.count, 0);
  s.enter().replaceSelected(["a", "b", "b"]);
  assert.equal(changes.length, 2);
  assert.equal(s.state.count, 2);
  assert.equal(s.state.partial, true);
  s.setKeys(["a", "c"]).replaceSelected(["a"]);
  assert.equal(s.state.count, 1);
  s.selectAll();
  assert.equal(s.state.all, true);
  s.exit();
  assert.equal(s.state.active, false);
  assert.equal(s.state.count, 0);
});

test("eligible groups are derived from the snapshot, not currently rendered rows", () => {
  const { groups, actions } = buildActiveSelectionIndex([
    { task_id: "A", items: [{ src: "@room", mid: 1, status: "下载中" }, { src: "@room", mid: 2, status: "已暂停" }] },
    { task_id: "B", items: [{ src: "@room", mid: 1, status: "等待中" }, { src: "@room", mid: 3, status: "辨识中" }] },
  ]);
  const a = [...groups.get("A")], b = [...groups.get("B")];
  assert.equal(a.length, 2);
  assert.equal(b.length, 1);
  assert.equal(actions.size, 3);
  const selected = new Set([...a,...b]);
  assert.deepEqual(eligibleBulkKeys(selected, selected, actions, "pause"), [a[0],b[0]]);
  assert.deepEqual(eligibleBulkKeys([a[0]], selected, actions, "remove"), [a[0]]);
  actions.delete(a[0]);
  assert.deepEqual(eligibleBulkKeys([a[0]], selected, actions, "remove"), []);
  const s = createSelectionController();
  s.setKeys(a).enter().replaceSelected([...a, b[0],a[0]]);
  assert.equal(s.state.count,2);
});
