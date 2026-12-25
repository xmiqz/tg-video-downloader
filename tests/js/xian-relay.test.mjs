import test from "node:test";
import assert from "node:assert/strict";
import { poseAt, wakeModel, cargoColor, relaySourcesFor, mountRelay } from "../../web/js/motion/xian-relay.js";
test("细节展开不改变任务速率含义：更高速率使用更长、更快的尾迹",()=>{
  const low=wakeModel(400000), high=wakeModel(7000000);
  assert.equal(wakeModel(0).length,0);
  assert.ok(high.length>low.length && high.cycle<low.cycle && high.strength>low.strength);
});
test("弦随航线方向转向，落点仍对准行首",()=>{
  const samples=[{x:0,y:0},{x:0,y:10},{x:15,y:10},{x:30,y:10}];
  assert.equal(poseAt(samples,0).angle,90);
  assert.deepEqual(poseAt(samples,1),{x:30,y:10,angle:0});
});

test("只有活动流量有包，色阶与速率阈值一致",()=>{
  assert.equal(cargoColor(0),"");
  assert.equal(cargoColor(1024),"#83a7ff");
  assert.equal(cargoColor(1048576),"#58e6cf");
  assert.equal(cargoColor(5*1048576),"#ffd181");
});


test("route origins sum measured live rates per executing account and never guess the main account", () => {
  assert.deepEqual(relaySourcesFor([
    {acct:"main",speed:4},{acct:"alt",speed:2},{acct:"main",speed:1},{acct:"auto",speed:3},
  ],10),[{account:"main",rate:5},{account:"alt",rate:2},{account:"",rate:3}]);
  assert.deepEqual(relaySourcesFor([{acct:"alt"}],10),[{account:"alt",rate:10}]);
  assert.deepEqual(relaySourcesFor([{acct:"alt"},{acct:"main"}],10),[
    {account:"alt",rate:0},{account:"main",rate:0}]);
  assert.deepEqual(relaySourcesFor([],10),[]);
});

test("courier departures slow down with the account's transfer rate and stop without throughput", async () => {
  const { courierInterval } = await import("../../web/js/motion/xian-relay.js");
  const mb = 1024**2;
  assert.equal(courierInterval(0), Infinity);
  assert.equal(courierInterval(NaN), Infinity);
  assert.equal(courierInterval(mb / 2), 22000);
  assert.equal(courierInterval(2 * mb), 12000);
  assert.equal(courierInterval(5 * mb), 4800);
  assert.equal(courierInterval(100 * mb), 4600);
});

test("courier placement keeps the cargo center on its anchor at each heading", async () => {
  const { carrierPlacement } = await import("../../web/js/motion/xian-relay.js");
  for (const angle of [-135, -90, -30, 0, 45, 90, 180, 270]) {
    const point = {x:39,y:162};
    const placed = carrierPlacement(point, angle);
    const a = angle * Math.PI / 180;
    assert.ok(Math.abs(placed.x + 7*Math.cos(a) + 6*Math.sin(a) - point.x) < 1e-8);
    assert.ok(Math.abs(placed.y + 7*Math.sin(a) - 6*Math.cos(a) - point.y) < 1e-8);
  }
});

function relayHarness() {
  let points = 0, launches = 0, sequence = 0, now = 0;
  const queue = new Map();
  function element() {
    const attrs = new Map();
    return {
      children: [], style: { setProperty(){}, removeProperty(){} },
      classList: { add(){}, remove(){} },
      setAttribute(key,value) {
        attrs.set(key,String(value));
        if (key === "data-departures") launches++;
      },
      getAttribute(key) { return attrs.get(key) ?? null; },
      removeAttribute(key) { attrs.delete(key); },
      append(...children) { for (const child of children) this.appendChild(child); },
      appendChild(child) { child.parent = this; this.children.push(child); return child; },
      replaceChildren() { this.children.length = 0; },
      remove() { if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this); },
      getTotalLength() { return 200; },
      getPointAtLength(x) { points++; return { x, y:x/2 }; },
    };
  }
  const box = (left,top,width,height) => ({left,top,width,height,right:left+width,bottom:top+height});
  const source = element(), host = element(), row = element(), inlet = element();
  host.isConnected = true;
  host.getBoundingClientRect = () => box(0,0,1000,500);
  source.getBoundingClientRect = () => box(15,75,130,35);
  source.setAttribute("data-stage-account","main");
  inlet.getBoundingClientRect = () => box(460,100,25,20);
  row.querySelector = () => inlet;
  row.setAttribute("data-task-id","test");
  host.querySelector = (selector) => selector === '[data-node="src"]' ? source : null;
  host.querySelectorAll = (selector) => selector === "[data-stage-account]" ? [source] : [row];
  const win = {
    requestAnimationFrame(callback) { queue.set(++sequence,callback); return sequence; },
    cancelAnimationFrame(id) { queue.delete(id); },
  };
  const relay = mountRelay(host,{doc:{createElementNS:element},win,reduced:false});
  return {
    rate(rate) {
      const values = rate === null ? [] : [{account:"main",rate}];
      row.setAttribute("data-route-sources",JSON.stringify(values));
      relay.sync();
    },
    tick(ms) {
      const end = now+ms;
      while (now < end) {
        now = Math.min(end,now + 16);
        const batch = [...queue.values()];
        queue.clear();
        batch.forEach(fn=>fn(now));
      }
    },
    points:()=>points, launches:()=>launches, pending:()=>queue.size,
  };
}

test("rate jitter changes pace without remeasuring fixed relay geometry", () => {
  const h = relayHarness();
  h.rate(55 * 1024);
  h.tick(500);
  assert.equal(h.points(),49);
  h.rate(55 * 1024 + 1);
  h.tick(500);
  h.rate(55 * 1024 + 31);
  h.tick(500);
  assert.equal(h.points(),49);
});

test("bursty throughput gets a first courier while no motion or credit accrues at zero", () => {
  const h = relayHarness();
  h.rate(55 * 1024);
  h.tick(900);
  assert.equal(h.launches(),0);
  h.rate(0);
  assert.equal(h.pending(),0);
  h.tick(5000);
  assert.equal(h.launches(),0);
  h.rate(55 * 1024);
  h.tick(800);
  assert.equal(h.launches(),1);
});

test("leaving the downloading state clears credit before a subsequent resume", () => {
  const h = relayHarness();
  h.rate(55 * 1024);
  h.tick(900);
  h.rate(0);
  h.rate(null); // no downloading item following explicit pause/finish
  h.tick(5000);
  h.rate(55 * 1024);
  h.tick(800);
  assert.equal(h.launches(),0);
  h.tick(800);
  assert.equal(h.launches(),1);
});
