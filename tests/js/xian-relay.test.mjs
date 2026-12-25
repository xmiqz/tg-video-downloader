import test from "node:test";
import assert from "node:assert/strict";
import { poseAt, wakeModel, cargoColor, relaySourcesFor, mountRelay, handoffShape, receiverContour } from "../../web/js/motion/xian-relay.js";
test("细节展开不改变任务速率含义：更高速率使用更长、更快的尾迹",()=>{
  const low=wakeModel(400000), high=wakeModel(7000000);
  assert.equal(wakeModel(0).length,0);
  assert.ok(high.length>low.length && high.strength>low.strength);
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

function relayHarness(length=200) {
  let writes=0;
  let points = 0, launches = 0, sequence = 0, now = 0;
  const queue = new Map();
  let intersectionCallback,visibilityCallback,hidden=false;
  function element() {
    const attrs = new Map();
    return {
      children: [], style: { setProperty(){}, removeProperty(){} },
      classList: { add(){}, remove(){} },
      setAttribute(key,value) {
        writes++; attrs.set(key,String(value));
        if (key === "data-departures") launches++;
      },
      getAttribute(key) { return attrs.get(key) ?? null; },
      removeAttribute(key) { attrs.delete(key); },
      append(...children) { for (const child of children) this.appendChild(child); },
      appendChild(child) { child.parent = this; this.children.push(child); return child; },
      replaceChildren() { this.children.length = 0; },
      remove() { if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this); },
      getTotalLength() { return length; },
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
    IntersectionObserver: class {
      constructor(cb){intersectionCallback=cb;}
      observe(){}
      disconnect(){intersectionCallback=null;}
    },
    requestAnimationFrame(callback) { queue.set(++sequence,callback); return sequence; },
    cancelAnimationFrame(id) { queue.delete(id); },
  };
  const doc={createElementNS:element,get hidden(){return hidden;},
    addEventListener(n,cb){if(n==="visibilitychange")visibilityCallback=cb;},
    removeEventListener(n){if(n==="visibilitychange")visibilityCallback=null;}};
  const relay = mountRelay(host,{doc,win,reduced:false});
  return {
    visibility(visible){intersectionCallback([{target:host,isIntersecting:visible,intersectionRatio:visible?1:0}]);},
    pageHidden(on){hidden=on;visibilityCallback();},
    hiddenInlet(on){inlet.getBoundingClientRect=()=>on?box(0,0,0,0):box(460,100,25,20); relay.sync();},
    destroy(){relay.destroy();},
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
    find(name) {
      const nodes=[host];
      for (const n of nodes) { if (n.getAttribute("class")===name) return n; nodes.push(...n.children); }
      return null;
    },
    writes:()=>writes, points:()=>points, launches:()=>launches, pending:()=>queue.size,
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

test("video pushes in before the frame and film shrink together", () => {
  const start=handoffShape(0), impact=handoffShape(.24), loaded=handoffShape(.64), mid=handoffShape(.82), done=handoffShape(1);
  assert.ok(impact.filmW<start.filmW && impact.filmH>start.filmH && impact.height>start.height);
  assert.equal(loaded.close,0);
  assert.ok(loaded.width-loaded.filmW>0 && loaded.width-loaded.filmW<=2);
  assert.ok(loaded.height-loaded.filmH>0 && loaded.height-loaded.filmH<=2);
  assert.ok(mid.width<loaded.width && mid.filmW<loaded.filmW);
  assert.ok(mid.height<loaded.height && mid.filmH<loaded.filmH);
  assert.deepEqual([done.width,done.height,done.filmW,done.filmH,done.radius],[5,5,5,5,2.5]);
});
test("mounted relay keeps speed on the carrier and uses task status after swallowing", () => {
  const h=relayHarness(), rate=5*1024**2;
  h.rate(rate);
  h.tick(1850);
  const carried=h.find("xian-relay-carried");
  assert.equal(carried.getAttribute("visibility"),"visible");
  assert.equal(carried.children[0].style.fill,cargoColor(rate));
  h.tick(1700);
  const body=h.find("xian-relay-handoff");
  assert.equal(body.getAttribute("visibility"),"visible");
  assert.equal(body.getAttribute("data-task-tone"),"idle");
  assert.equal(body.children[0].style.fill,undefined);
  assert.ok(body.children[1].children[0].style.fill.includes("var(--xian-task-ink)"));
  h.rate(0);
  assert.equal(h.find("xian-relay-handoff"),null);
  assert.equal(h.pending(),0);
});

test("route length changes time in flight, while transfer speed does not", () => {
  const timing=(length, bytesPerSecond)=>{
    const h=relayHarness(length);
    h.rate(bytesPerSecond);
    let elapsed=0;
    while (!h.launches() && elapsed<4000) { h.tick(16); elapsed+=16; }
    assert.equal(h.launches(),1);
    const ship=h.find("xian-relay-ship");
    let cruise=0;
    while (ship.getAttribute("data-flight-phase")!=="handoff" && cruise<3500) { h.tick(16); cruise+=16; }
    assert.equal(ship.getAttribute("data-flight-phase"),"handoff");
    const body=h.find("xian-relay-handoff");
    let receive=0;
    while (body.getAttribute("visibility")==="visible" && receive<1800) { h.tick(16); receive+=16; }
    return {cruise, receive};
  };
  const short=timing(105,600000), wide=timing(290,600000);
  assert.ok(wide.cruise>short.cruise+1000);
  assert.deepEqual(wide,timing(290,8*1024**2));
  assert.ok(Math.abs(wide.receive-short.receive)<=16 && Math.abs(wide.receive-1420)<=16);
});

test("even the fastest transfers show a distinct hold and a shared closing beat", () => {
  const h=relayHarness();
  h.rate(100*1024**2);
  h.tick(3900);
  const body=h.find("xian-relay-handoff");
  assert.equal(body.getAttribute("visibility"),"visible");
  assert.equal(body.getAttribute("data-close"),"0.00");
  h.tick(550);
  assert.equal(body.getAttribute("visibility"),"visible");
  assert.ok(Number(body.getAttribute("data-close"))>0);
  h.tick(1700);
  assert.equal(h.launches(),2);
});

test("receiving rim wraps around the tile and closes before the joint shrink", () => {
  const start=handoffShape(0), wrap=handoffShape(.33), sealed=handoffShape(.60);
  assert.equal(start.mouth,0);
  assert.ok(wrap.mouth>.9 && wrap.close===0);
  assert.match(receiverContour(wrap).shell,/C/);
  assert.equal(sealed.mouth,0);
  assert.equal(sealed.close,0);
  assert.doesNotMatch(receiverContour(sealed).shell,/C/);
});

test("the swallowed video stays inset until its contour meets the original dot", () => {
  const sealed=handoffShape(.58), during=handoffShape(.82), done=handoffShape(1);
  for (const frame of [sealed,during]) {
    assert.equal(frame.seal,1);
    assert.ok(frame.filmW<frame.width && frame.filmH<frame.height);
  }
  assert.equal(done.filmW, done.width);
  assert.equal(done.filmH, done.height);
});

test("impact narrows the anchored dot before it bulges visibly above and below the video", () => {
  const idle=handoffShape(0), squeezed=handoffShape(.23), swell=handoffShape(.39), seated=handoffShape(.61);
  assert.equal(idle.height,5);
  assert.ok(squeezed.width < idle.width && squeezed.height > idle.height*2);
  assert.ok(swell.height > seated.height && swell.height > swell.filmH);
  assert.equal(handoffShape(1).height, idle.height);
});

test("waiting between flights does not rewrite idle SVG attributes", () => {
  const h=relayHarness();
  h.rate(6*1024**2);h.tick(32);
  const before=h.writes();
  h.tick(1100);
  assert.equal(h.writes(),before);
  assert.equal(h.launches(),0);
  h.tick(600);
  assert.equal(h.launches(),1);
});

test("the originating dot and the single emerging tile share the measured speed color", () => {
  const h=relayHarness(), rate=6*1024**2;
  h.rate(rate);h.tick(32);
  assert.equal(h.find("xian-relay-origin").style.fill,cargoColor(rate));
  h.tick(1530);
  const tile=h.find("xian-relay-carried");
  assert.equal(tile.getAttribute("visibility"),"visible");
  assert.equal(tile.children[0].style.fill,h.find("xian-relay-origin").style.fill);
  assert.ok(+tile.children[0].getAttribute("width")<17);
  h.tick(350);
  assert.equal(+tile.children[0].getAttribute("width"),17);
});

test("offscreen and hidden page suspend one frame loop, retain credit and resume without rebuilding",()=>{
  const h=relayHarness();h.rate(5*1024**2);h.tick(1900);
  const points=h.points(),ship=h.find("xian-relay-ship");
  const departing=h.launches(), writes=h.writes();
  h.visibility(false);assert.equal(h.pending(),0);h.tick(2000);
  assert.equal(h.writes(),writes);assert.equal(h.launches(),departing);
  h.visibility(true);assert.equal(h.pending(),1);assert.equal(h.points(),points);
  assert.equal(h.find("xian-relay-ship"),ship);
  h.pageHidden(true);assert.equal(h.pending(),0);
  h.visibility(false);h.visibility(true);assert.equal(h.pending(),0);
  h.pageHidden(false);assert.equal(h.pending(),1);
  h.destroy();assert.equal(h.pending(),0);
});
test("hidden inlet never produces an origin-to-zero live flight",()=>{
  const h=relayHarness();h.hiddenInlet(true);h.rate(7*1024**2);
  assert.equal(h.pending(),0);assert.equal(h.points(),0);h.tick(2500);assert.equal(h.launches(),0);
  h.hiddenInlet(false);assert.equal(h.pending(),1);h.tick(2000);assert.equal(h.launches(),1);
  h.destroy();
});
