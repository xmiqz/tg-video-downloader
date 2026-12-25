// Presentation only: the application's task speed drives a carrier and wake.
import { createXian } from "./xian.js";
// Flow styling reference: yetone/magpie, routing.css and client.js (slowTick)
// https://github.com/yetone/magpie/tree/72c234c404f27259a895b9ebcc92581d71079189/internal/gui/assets/plugins/routing
const DASH_STEP_MS = 1000 / 15;
const DASH_PERIOD_MS = 700;
const DASH_LENGTH = 8; // CSS: 3px dash + 5px gap
const CARGO_X=7, CARGO_Y=-6;
const FIRST_DEPARTURE_MS = 1500;
const DEPARTURE_STAGGER_MS = 250;
export function carrierPlacement(point, angle) {
  const theta=angle*Math.PI/180;
  const c=Math.cos(theta), sin=Math.sin(theta);
  return {x:point.x-(CARGO_X*c-CARGO_Y*sin),y:point.y-(CARGO_X*sin+CARGO_Y*c)};
}
const NS = "http://www.w3.org/2000/svg";
const clamp = (v) => Math.max(0, Math.min(1, v));
const lerp = (a, b, c) => a + (b - a) * c;
function node(doc, tag, attrs) {
  const n = doc.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
}
export function wakeModel(rate) {
  if (!(rate > 0)) return { strength:0, length:0, cycle:0 };
  const strength = clamp(Math.log2(1 + rate / 262144) / 6);
  return { strength, length:.08 + strength*.21, cycle:3200 - strength*1050 };
}
// Rate is sampled from the executing account's transfer, not task progress.
export function courierInterval(rate) {
  if (!(rate > 0) || !Number.isFinite(rate)) return Infinity;
  return Math.max(4600, Math.min(22000, 24000 * 1024**2 / rate));
}
export function cargoColor(rate) {
  if (!(rate > 0)) return "";
  if (rate < 1048576) return "#83a7ff";
  if (rate < 5*1048576) return "#58e6cf";
  return "#ffd181";
}
export function poseAt(samples, progress) {
  const i = clamp(progress)*(samples.length-1);
  const lo = samples[Math.floor(i)], hi = samples[Math.ceil(i)];
  const a = samples[Math.max(0,Math.floor(i)-1)], b = samples[Math.min(samples.length-1,Math.ceil(i)+1)];
  const t=i-Math.floor(i);
  return { x:lerp(lo.x,hi.x,t), y:lerp(lo.y,hi.y,t), angle:Math.atan2(b.y-a.y,b.x-a.x)*180/Math.PI };
}
// Only confirmed in-flight entries can link a task to an executing account.
export function relaySourcesFor(liveItems, taskRate) {
  const groups = new Map();
  const rateOf = v => Number.isFinite(Number(v)) ? Math.max(0, Number(v)) : 0;
  for (const item of liveItems || []) {
    if (!item) continue;
    const raw = String(item.acct || "");
    const account = raw === "auto" ? "" : raw;
    groups.set(account, (groups.get(account) || 0) + rateOf(item.speed));
  }
  const grouped = [...groups].map(([account, rate]) => ({account, rate}));
  if (grouped.length === 1 && !grouped[0].rate) grouped[0].rate = rateOf(taskRate);
  return grouped;
}
export function mountRelay(host, { doc, win, reduced }) {
  if (!doc || !win || !host.getBoundingClientRect || !win.requestAnimationFrame) return null;
  const svg = node(doc,"svg",{class:"xian-stage-relay","aria-hidden":"true"});
  const lines = node(doc,"g",{}), flow = node(doc,"g",{class:"xian-relay-flow"}), flights = node(doc,"g",{});
  svg.style.pointerEvents="none"; svg.append(lines,flow,flights); host.append(svg);
  const ships = new Map();
  let tracks=[], key="", raf=0, dashStep=-1, stopped=false, originDots=new Map(), targetDots=new Map();
  function shipFor(track) {
    let ship=ships.get(track.id);
    if (ship) return ship;
    const group=node(doc,"g",{class:"xian-relay-ship","data-task":track.taskId,"data-account":track.account});
    const runner=node(doc,"g",{class:"xian-relay-carrier"});
    const size=track.mobile?26:33;
    const xian=createXian(runner,{doc,win,size,state:"downloading",decorative:true,autoTick:false});
    xian.el.setAttribute("x",String(Math.round(-size*.57))); xian.el.setAttribute("y",String(Math.round(-size*.48)));
    const wake=node(doc,"path",{class:"xian-relay-wake"});
    const cargo=node(doc,"rect",{class:"xian-relay-cargo",x:CARGO_X-3,y:CARGO_Y-3,width:6,height:6,rx:1.5,transform:`rotate(12 ${CARGO_X} ${CARGO_Y})`});
    runner.append(cargo);
    group.style.display="none";
    group.append(wake,runner); flights.append(group);
    // Keep repeat cadence tied to measured speed, but let the first real
    // transfer be visible without requiring ten continuous seconds of data.
    const firstDelay = FIRST_DEPARTURE_MS + track.order * DEPARTURE_STAGGER_MS;
    const credit = 1 - firstDelay / courierInterval(track.rate);
    ship={group,runner,xian,wake,cargo,last:null,credit,flight:null,angle:null,departures:0};
    ships.set(track.id,ship);
    return ship;
  }
  function frame(now) {
    raf=0;
    // Use the existing animation loop, but repaint dash offsets only 15x/sec.
    const step=Math.floor(now/DASH_STEP_MS);
    if (step!==dashStep) {
      dashStep=step;
      const elapsed=step*DASH_STEP_MS;
      flow.style.setProperty("--xian-dash-offset",(-(elapsed%DASH_PERIOD_MS)/DASH_PERIOD_MS*DASH_LENGTH).toFixed(2)+"px");
    }
    const departing = new Map(), arriving = new Map();
    for(const tr of tracks) {
      if(!tr.live) continue;
      const s=shipFor(tr);
      const model=wakeModel(tr.rate);
      const dt=s.last===null?0:Math.min(now-s.last,48);
      s.last=now;
      s.credit=Math.min(1,s.credit+dt/courierInterval(tr.rate));
      if(s.flight===null && s.credit>=1) {
        s.credit=0;
        s.flight=0;
        s.angle=null;
        s.group.style.display="";
        s.group.setAttribute("data-departures",String(++s.departures));
      }
      if(s.flight===null || (s.flight+=dt/model.cycle)>=1) {
        if(s.flight!==null) {
          s.flight=null;
          s.group.style.display="none";
        }
        continue;
      }
      const t=s.flight;
      const color=cargoColor(tr.rate);
      const originPulse = t < .15 ? Math.sin(Math.PI * t / .15) : 0;
      const prior = departing.get(tr.account);
      if (originPulse && (!prior || prior.pulse < originPulse)) {
        departing.set(tr.account,{pulse:originPulse,color});
      }
      s.cargo.style.fill=color;
      const handingOff=t>=.86;
      s.cargo.setAttribute("visibility",handingOff?"hidden":"visible");
      const time=clamp((t-.08)/.76);
      s.group.setAttribute("data-flight-phase",handingOff?"handoff":t<=.08?"pickup":"transit");
      // Ease out near the receiving row, without drifting off the path.
      const p=time*(2-time);
      const at=poseAt(tr.samples,p);
      const aim=at.angle+9; // canonical paper wing's nose points slightly up
      if(s.angle===null || t<.06) s.angle=aim;
      else s.angle+=(((aim-s.angle+540)%360)-180)*.3;
      const placed=carrierPlacement(at,s.angle);
      s.runner.setAttribute("transform","translate("+placed.x.toFixed(3)+" "+placed.y.toFixed(3)+") rotate("+s.angle.toFixed(3)+")");
      s.runner.setAttribute("opacity",Math.min(1,t*16,(1-t)*9).toFixed(3));
      s.group.setAttribute("data-heading",s.angle.toFixed(1));
      s.group.setAttribute("data-speed-grade",model.strength.toFixed(3));
      let d="";
      for(let i=6;i>=0;i--){
        const q=poseAt(tr.samples,p-model.length*i/6);
        d+=(i===6?"M":" L")+q.x.toFixed(1)+" "+q.y.toFixed(1);
      }
      s.wake.setAttribute("d",d);
      s.wake.setAttribute("opacity",Math.min(.46,t*6,(1-t)*6).toFixed(3));
      s.wake.setAttribute("stroke-width",(.8+1.05*model.strength).toFixed(2));
      s.wake.setAttribute("stroke-dasharray",model.strength>.55?"none":"3 3");
      s.xian.tick(now,.44+model.strength*.5);
      if (handingOff) {
        const opacity=clamp((1-t)/.14);
        if (opacity>(arriving.get(tr.taskId)?.opacity || 0)) arriving.set(tr.taskId,{opacity,color});
      }
    }
    for (const [taskId,{socket,parcel}] of targetDots) {
      const a=arriving.get(taskId);
      parcel.setAttribute("opacity", (a?.opacity || 0).toFixed(2));
      parcel.style.fill=a?.color || "";
      socket.setAttribute("r", (2.5+3*(a?.opacity || 0)).toFixed(2));
      socket.style.fill=a?.color || "";
    }
    for (const [account,dot] of originDots) {
      const event = departing.get(account);
      dot.style.fill = event?.color || "";
      dot.setAttribute("r", (2.5 + (event?.pulse || 0)*1.5).toFixed(2));
    }
    if(!stopped && tracks.some((v)=>v.live)) raf=win.requestAnimationFrame(frame);
  }
  function clear(id,s){s.xian.destroy();s.group.remove();ships.delete(id);}
  function sync(fromObserver=false) {
    if(stopped && fromObserver) return;
    if(!host.isConnected) return;
    const rect=host.getBoundingClientRect();
    const org=host.querySelector('[data-node="src"]')?.getBoundingClientRect();
    if(!org||rect.width<1||rect.height<1)return;
    stopped=false;
    const mobile=host.getAttribute("data-stage-layout")==="mobile";
    const accounts = new Map(Array.from(host.querySelectorAll("[data-stage-account]")).map(el =>
      [el.getAttribute("data-stage-account"),el.getBoundingClientRect()]));
    const origins = new Map();
    const lanes = new Map([...accounts.keys()].map((id,index)=>[id,index]));
    for (const [id,box] of accounts) {
      origins.set(id, mobile
        ? [Math.round(box.left + 8 - rect.left),Math.round(box.bottom - rect.top)]
        : [Math.round(box.right + 1 - rect.left),Math.round(box.top + box.height/2 - rect.top)]);
    }
    const guide = mobile
      ? [Math.round(org.left+9-rect.left),Math.round(org.bottom-rect.top)]
      : [Math.round(org.right-rect.left),Math.round(org.top+org.height/2-rect.top)];
    let moving = 0;
    const known = new Set();
    const rows=Array.from(host.querySelectorAll(".xian-stage-task-item")).flatMap((row)=>{
      const inlet=row.querySelector(".xian-route-inlet").getBoundingClientRect();
      const taskId=row.getAttribute("data-task-id");
      const x=Math.round(inlet.right-2-rect.left), y=Math.round(inlet.top+inlet.height/2-rect.top);
      let sources = [];
      try { sources = JSON.parse(row.getAttribute("data-route-sources") || "[]"); } catch {}
      // Zero is a valid measurement between chunks for an item still
      // downloading. Keep its pacing state, but paint no live route at zero.
      for (const source of sources) {
        if (source.account && origins.has(source.account)) known.add(JSON.stringify([taskId,source.account]));
      }
      sources = sources.filter(v=>v.account && v.rate>0 && origins.has(v.account));
      if (!sources.length) return [{id:JSON.stringify([taskId,null]),taskId,account:null,rate:0,x,y,origin:guide,active:false,live:false,order:0}];
      return sources.map(({account,rate})=>{
        const active=rate>0&&account!=="";
        const order=active?moving++:0;
        return {id:JSON.stringify([taskId,account]),taskId,account,rate,x,y,origin:origins.get(account),lane:lanes.get(account),mobile,active,live:active&&!reduced&&order<4,order};
      });
    });
    // The current runtime only reports its default download volume. Never
    // draw that as a task's actual destination; allow a visibly marked demo.
    const disk = host.querySelector('[data-node="disk"][data-storage-route-demo="true"]')?.getBoundingClientRect();
    const selected = host.querySelector(".xian-stage-task-item.is-active")?.getBoundingClientRect();
    let outgoing = null;
    if (disk && selected) {
      const sx=selected.right-rect.left-3;
      const sy=selected.top+selected.height*.5-rect.top;
      if (mobile) {
        const endY=disk.top-rect.top+3, endX=disk.right-rect.left-13;
        const gutter=Math.min(rect.width-4, Math.max(sx+3,endX+8));
        outgoing={d:`M${sx} ${sy} Q${gutter} ${sy} ${gutter} ${sy+14}
          L${gutter} ${endY-8} Q${gutter} ${endY} ${endX} ${endY}`,endX,endY};
      } else {
        const endX=disk.left-rect.left-2, endY=disk.top-rect.top+22;
        const gutter=(sx+endX)/2;
        outgoing={d:`M${sx} ${sy} C${gutter} ${sy} ${gutter} ${endY} ${endX} ${endY}`,endX,endY};
      }
    }
    const liveIds = new Set(rows.filter(r=>r.live).map(r=>r.id));
    for (const [id,s] of ships) {
      if (!known.has(id)) clear(id,s);
      else if (!liveIds.has(id)) {
        s.last=null;
        s.flight=null;
        s.angle=null;
        s.group.style.display="none";
      }
    }
    // Rates affect pacing and paint, not the SVG geometry or path samples.
    const geometry = rows.map(({rate,...route})=>route);
    const next=JSON.stringify([Math.round(rect.width),Math.round(rect.height),geometry,outgoing]);
    if(key===next) {
      for (let i=0;i<tracks.length;i++) tracks[i].rate=rows[i].rate;
      return;
    }
    key=next;
    svg.setAttribute("viewBox","0 0 "+rect.width+" "+rect.height);
    lines.replaceChildren();
    flow.replaceChildren();
    if (!rows.some(r=>r.live)) {
      flow.style.removeProperty("--xian-dash-offset");
      dashStep=-1;
    }
    originDots = new Map(); targetDots = new Map();
    tracks=rows.map((r)=>{
      if (!r.active) {
        // Waiting/unknown: a neutral task marker, not an invented account link.
        lines.append(node(doc,"circle",{class:"xian-relay-socket",cx:r.x,cy:r.y,r:2.5,opacity:.55}));
        return r;
      }
      const [sx,sy]=r.origin;
      // Use a dedicated mobile trunk per account; the exits never share a
      // vertical segment. Keep the outside trunk far enough in for the wings.
      const laneCount=Math.max(2,accounts.size);
      const bend=mobile
        ? Math.round(23+(r.lane/(laneCount-1))*Math.max(0,r.x-34))
        : Math.max(sx+4,r.x-40);
      const end=r.y, approach=Math.max(sy,end-13);
      const branchY=mobile?Math.min(end,Math.max(sy+5,guide[1]+5)+(r.lane%2)*7):sy;
      const d=mobile
        ? `M${sx} ${sy} C${sx} ${branchY} ${bend} ${branchY-5} ${bend} ${branchY} L${bend} ${Math.max(approach,branchY)} Q${bend} ${end} ${r.x} ${end}`
        : `M${sx} ${sy} C${bend} ${sy} ${bend} ${end} ${r.x} ${end}`;
      const path=node(doc,"path",{class:"xian-relay-wire"+(r.active?" is-live":""),d,
        "data-source-account":r.account ?? "","data-target-task":r.taskId,
        "data-source-lane":mobile?bend:""});
      const hue=mobile && r.lane%2===1?"#d6bcff":"";
      if (hue) path.setAttribute("data-source-tone","alternate");
      if (r.account!==null && !originDots.has(r.account)) {
        const dot=node(doc,"circle",{class:"xian-relay-origin",cx:sx,cy:sy,r:2.5,"data-source-account":r.account});
        if(hue) dot.setAttribute("data-source-tone","alternate");
        originDots.set(r.account,dot);
        lines.append(dot);
      }
      (r.live ? flow : lines).append(path);
      if(!targetDots.has(r.taskId)) {
        const socket=node(doc,"circle",{class:"xian-relay-socket is-live",cx:r.x,cy:r.y,r:2.5,"data-target-task":r.taskId});
        const parcel=node(doc,"rect",{class:"xian-relay-cargo xian-relay-handoff",x:r.x-3,y:r.y-3,width:6,height:6,rx:1,opacity:0,"data-target-task":r.taskId});
        lines.append(socket,parcel);
        targetDots.set(r.taskId,{socket,parcel});
      }
      const length=path.getTotalLength();
      const samples=Array.from({length:49},(_,i)=>path.getPointAtLength(length*i/48));
      return {...r,samples};
    });
    if (outgoing) {
      const {d,endX,endY}=outgoing;
      lines.append(node(doc,"path",{class:"xian-relay-storage-link",d,"data-route-state":"demonstration"}),
        node(doc,"circle",{class:"xian-relay-storage-socket",cx:endX,cy:endY,r:2.5}));
    }
    if (!liveIds.size && raf) {
      win.cancelAnimationFrame(raf);
      raf=0;
    } else if (!raf && liveIds.size) raf=win.requestAnimationFrame(frame);
  }
  const observer=typeof win.ResizeObserver==="function"?new win.ResizeObserver(()=>sync(true)):null;
  if(observer)observer.observe(host);
  function pause(){
    stopped=true;
    if(raf)win.cancelAnimationFrame(raf);
    raf=0; key=""; tracks=[]; dashStep=-1;
    flow.style.removeProperty("--xian-dash-offset");
    for(const [id,s] of ships)clear(id,s);
  }
  return {sync,pause,destroy(){observer?.disconnect();pause();svg.remove();}};
}
