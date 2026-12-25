import { test } from "node:test";
import assert from "node:assert/strict";
import { activeGroupOrder } from "../../web/js/views/active-group-order.js";
import { editorOrder } from "../../web/js/views/editor-order-control.js";
test("sorting accepts Monitor snapshot YYYY-MM-DD HH:mm without mutating rows",()=>{
  const rows=Object.freeze([
    {id:1,date:"2026-12-18 16:05"}, {id:2,date:"2026-12-17 17:03"},
    {id:3,date:"2026-12-18 09:12"}, {id:4,date:"2026-02-30 08:00"},
    {id:5,date:"2026-12-18 24:00"}, {id:6,date:"2026-12-16"},
  ].map(Object.freeze));
  assert.deepEqual(activeGroupOrder(rows,"date-asc").map(r=>r.id),[6,2,3,1,4,5]);
  assert.deepEqual(editorOrder(rows,"date-desc","ja").map(r=>r.id),[1,3,2,6,4,5]);
  assert.deepEqual(rows.map(r=>r.id),[1,2,3,4,5,6]);
});
