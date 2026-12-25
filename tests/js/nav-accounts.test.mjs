import test from "node:test";
import assert from "node:assert/strict";
import {navAccountRows} from "../../web/js/router.js";
const snapshot=(accounts,guest=false)=>({ok:true,guest,accounts});
const main={id:"main",state:"ready",me:{name:"Primary",phone:"8613800001234"}};
const alt={id:"alt1",state:"ready",me:{name:"Secondary",phone:"8613800005678"}};
test("navigation accounts reflect both authenticated identities, main first and masked",()=>{
 const rows=navAccountRows(snapshot([alt,main,alt]));
 assert.deepEqual(rows.map(r=>r.id),["main","alt1"]);
 assert.equal(rows[1].name,"Secondary");
 assert.equal(rows[1].state,"online");
 assert.match(rows[1].identifier,/5678$/);
 assert.doesNotMatch(rows[1].identifier,/8613800005678/);
});
test("removal, guest, connecting and failed snapshots are distinct",()=>{
 assert.deepEqual(navAccountRows(snapshot([main])).map(r=>r.id),["main"]);
 assert.deepEqual(navAccountRows(snapshot([main,alt],true)),[]);
 assert.equal(navAccountRows(snapshot([main,{...alt,state:"has_session"}]))[1].state,"standby");
 assert.deepEqual(navAccountRows(snapshot([main,{...alt,state:"adding"}])).map(r=>r.id),["main"]);
 assert.deepEqual(navAccountRows(snapshot([main,{...alt,state:"logged_out"}])).map(r=>r.id),["main"]);
 assert.equal(navAccountRows({ok:false}),null);
});
