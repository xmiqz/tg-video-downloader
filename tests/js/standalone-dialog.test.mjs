import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const source=readFileSync(new URL("../../web/js/taskedit.js",import.meta.url),"utf8");
const section=source.slice(source.indexOf("// All editor confirmations"),source.indexOf("const TASK_ID"));
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(fail=false){
  const opened=[], notes=[];
  const createOverlay=opts=>{
    const record={opts,el:{classList:{add(){}}},open(){opened.push(record)},destroy(){record.destroyed=true}};
    record.click=k=>{opts.onAction(k);opts.onClose("action")};
    return record;
  };
  const importer=()=>fail?Promise.reject(Error("fixture")):Promise.resolve({createOverlay});
  const doc={body:{append(){},prepend(n){notes.push(n)}},createElement(){return{setAttribute(){}}}};
  const load=new Function("edTr","window","document","loadOverlay","setTimeout",
    section.replace('await import("./ui/overlay.js")',"await loadOverlay()")+
    "\nreturn {ask:edConfirmAction,notice:edNotice};");
  const api=load(x=>x,{matchMedia:()=>({matches:true})},doc,importer,fn=>fn());
  return {...api,opened,notes};
}
test("only explicit OK approves; cancel, mask, close, Escape never approve",async()=>{
  for(const reason of ["cancel","mask","x","esc","ok"]){
    const f=fixture(), result=f.ask("test",true);
    await flush(); const ov=f.opened[0];
    assert.equal(ov.opts.actions[0].key,"cancel");
    assert.equal(ov.opts.actions[1].danger,true);
    if(reason==="ok"||reason==="cancel")ov.click(reason);else ov.opts.onClose(reason);
    assert.equal(await result,reason==="ok");
    assert.equal(ov.destroyed,true);
  }
});
test("duplicate confirm rejected and notices wait rather than creating stacked overlays",async()=>{
  const f=fixture(), result=f.ask("remove"), notice=f.notice("status");
  assert.equal(await f.ask("duplicate"),false);
  await flush(); assert.equal(f.opened.length,1);
  f.opened[0].click("cancel"); assert.equal(await result,false);
  await flush(); assert.equal(f.opened.length,2);
  assert.equal(f.opened[1].opts.actions.length,1);
  f.opened[1].click("ok"); await notice;
});
test("import failure never approves; notice remains visible",async()=>{
  const f=fixture(true);assert.equal(await f.ask("remove"),false);
  await f.notice("error");assert.equal(f.notes[0].textContent,"error");
});
test("all classic confirmation and notification calls now use common UI",()=>{
  assert.doesNotMatch(source,/\b(?:confirm|alert)\(/);
  assert.equal([...source.matchAll(/await edConfirmAction\(/g)].length,3);
});
