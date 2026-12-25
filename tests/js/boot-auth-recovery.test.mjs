import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";

const src=readFileSync(new URL("../../web/js/router.js",import.meta.url),"utf8");
const a=src.slice(src.indexOf("  const guestBar = doc.getElementById"),src.indexOf("  function openLoginOverlay()"));
const b=src.slice(src.indexOf("  async function bootAuth()"),src.lastIndexOf("  bootAuth();"));
function fixture(){
  const node=()=>({hidden:true,textContent:"",classList:{add(){},remove(){}},setAttribute(){}});
  const bar=node(),err=node(), doc={hidden:false,getElementById:id=>id==="sh-guestbar"?bar:err};
  let status={logged_in:false,guest:false}, tick=null, sync=0, nav=0;
  const win={pywebview:{api:{connect:async()=>({ok:false,error:"timeout"}),login_state:async()=>status}},
    setInterval:fn=>(tick=fn,1),clearInterval:()=>{tick=null;},
    __t8router:{current:"/active",navigate(){nav++;}}};
  const api=new Function("doc","win","t","meSync","apiReady",a+b+
    "return {bootAuth,guestPollTick,guestBar,bootErr};")(doc,win,s=>s,()=>{sync++;},async()=>true);
  return {api,bar,err,setStatus:v=>status=v,tick:()=>tick,sync:()=>sync,nav:()=>nav};
}
test("boot timeout becomes retryable and recovery clears both notices without opening login",async()=>{
  const f=fixture();
  await f.api.bootAuth();
  assert.equal(f.bar.hidden,false);
  assert.equal(f.err.textContent,"timeout");
  assert.equal(typeof f.tick(),"function");
  await f.tick()();
  assert.equal(f.bar.hidden,false);
  assert.equal(f.nav(),0);
  f.setStatus({logged_in:true,guest:false});
  await f.tick()();
  assert.equal(f.bar.hidden,true);
  assert.equal(f.err.hidden,true);
  assert.equal(f.err.textContent,"");
  assert.equal(f.tick(),null);
  assert.equal(f.sync(),1);
});
