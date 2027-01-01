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
const smooth = (t, a, b) => { const u=clamp((t-a)/(b-a)); return u*u*(3-2*u); };
const TILE_W=17, TILE_H=10.5;
// The receiving gesture needs room to read even at the fastest transfer.
// Only the brief endpoint treatment changes; departure credit is untouched.
const PICKUP_AT=.13, PICKUP_MS=330, RECEIVE_AT=.80, RECEIVE_MS=1420;
const travelMsFor = (length) => Math.max(520, Math.min(2500, (length-20)*8.8));
function paintVideo(tile,w,h,r,color,art=1) {
  const key=[w,h,r,color,art].join("|");
  if (tile.paint === key) return;
  tile.paint=key;
  for (const [k,v] of Object.entries({x:-w/2,y:-h/2,width:w,height:h,rx:r})) tile.frame.setAttribute(k,v.toFixed(2));
  tile.frame.style.fill=color;
  tile.mark.setAttribute("opacity",art.toFixed(2));
  tile.mark.setAttribute("transform","scale("+Math.min(1,w/TILE_W,h/TILE_H).toFixed(3)+")");
}
function videoNode(doc,kind) {
  const group=node(doc,"g",{class:kind,visibility:"hidden"});
  const frame=node(doc,"rect",{class:"xian-relay-cargo"});
  const mark=node(doc,"path",{d:"M-1.5 -2.25 L2.45 0 -1.5 2.25Z",fill:"#17233f"});
  group.append(frame,mark);
  return {group,frame,mark};
}
// Time within the existing handoff window. The film and outer silhouette
// share one closing progress, so there is no separate inner disappearance.
export function handoffShape(t) {
  const push=smooth(t,.02,.17)*(1-smooth(t,.32,.54));
  const enter=smooth(t,.27,.55);
  const bulge=smooth(t,.16,.34)*(1-smooth(t,.38,.57));
  const mouth=smooth(t,.08,.29)*(1-smooth(t,.36,.57));
  const seal=smooth(t,.36,.57);
  const close=smooth(t,.64,1);
  const width=lerp(lerp(5,21,enter)-1.4*push,5,close);
  const height=lerp(lerp(5,14,enter)+6.7*push+2.7*bulge,5,close);
  return {push,enter,mouth,seal,close,width,height,radius:lerp(2.5,2.8,enter*(1-close)),
    filmW:lerp(lerp(TILE_W-6*push-3*seal,19.2,smooth(t,.48,.57)),5,close),
    filmH:lerp(lerp(TILE_H+2.2*push-1.5*seal,12.4,smooth(t,.48,.57)),5,close)};
}
export function receiverContour({width,height,radius,push,mouth}) {
  const x=-width/2+push, right=width/2+push, top=-height/2, bottom=height/2;
  const r=Math.min(width/2,height/2,radius);
  const lip=x-4.3*mouth, gap=Math.min(height*.37,6)*mouth;
  const pocket=Math.min(right-.9,x+5.2*mouth+4.6*push);
  const lower="Q"+lip+" "+bottom+" "+lip+" "+gap;
  const notch="C"+(lip+2*mouth)+" "+gap+" "+pocket+" "+(gap*.92)+" "+pocket+" 0 C"+pocket+" "+(-gap*.92)+" "+(lip+2*mouth)+" "+(-gap)+" "+lip+" "+(-gap);
  const upper="Q"+lip+" "+top+" "+(x+r)+" "+top;
  const arc="A"+r+" "+r+" 0 0 1 ";
  const lead=gap>.03
    ? lower+notch+upper
    : arc+x+" "+(bottom-r)+"V"+(top+r)+arc+(x+r)+" "+top;
  return {shell:"M"+(x+r)+" "+top+"H"+(right-r)+arc+right+" "+(top+r)+"V"+(bottom-r)+arc+(right-r)+" "+bottom+"H"+(x+r)+lead+"Z",
    rim:"M"+(x+r)+" "+bottom+lower+" M"+lip+" "+(-gap)+upper};
}
export function wakeModel(rate) {
  if (!(rate > 0)) return { strength:0, length:0 };
  const strength = clamp(Math.log2(1 + rate / 262144) / 6);
  return { strength, length:.08 + strength*.21 };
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
  const departing = new Map(), arriving = new Map(), nextInk = new Map();
  let tracks=[], key="", raf=0, dashStep=-1, stopped=false, originDots=new Map(), targetDots=new Map();
  let inViewport=true, destroyed=false;
  const canAnimate = () => !destroyed && !stopped && inViewport && !doc.hidden && host.isConnected;
  function suspend() {
    if (raf) win.cancelAnimationFrame(raf);
    raf=0;
    // Preserve the suspended flight, not elapsed wall time while hidden.
    for(const ship of ships.values()) ship.last=null;
  }
  function scheduleFrame() {
    if (canAnimate() && !raf && tracks.some(v=>v.live)) raf=win.requestAnimationFrame(frame);
  }
  const visibleBox = el => {
    const box=el?.getBoundingClientRect?.();
    return box && box.width>0 && box.height>0 ? box : null;
  };
  function firstVisibleBox(selector) {
    const first=visibleBox(host.querySelector(selector));
    if (first) return first;
    for (const el of host.querySelectorAll(selector)) {
      const b=visibleBox(el);
      if (b) return b;
    }
    return null;
  }
  function shipFor(track) {
    let ship=ships.get(track.id);
    if (ship) return ship;
    const group=node(doc,"g",{class:"xian-relay-ship","data-task":track.taskId,"data-account":track.account});
    const runner=node(doc,"g",{class:"xian-relay-carrier"});
    const size=track.mobile?26:33;
    const xian=createXian(runner,{doc,win,size,state:"downloading",decorative:true,autoTick:false});
    xian.el.setAttribute("x",String(Math.round(-size*.57))); xian.el.setAttribute("y",String(Math.round(-size*.48)));
    const wake=node(doc,"path",{class:"xian-relay-wake"});
    const cargo=videoNode(doc,"xian-relay-carried");
    cargo.group.setAttribute("transform", "translate("+CARGO_X+" "+CARGO_Y+")");
    runner.append(cargo.group);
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
    if (!canAnimate()) { suspend(); return; }
    // Use the existing animation loop, but repaint dash offsets only 15x/sec.
    const step=Math.floor(now/DASH_STEP_MS);
    if (step!==dashStep) {
      dashStep=step;
      const elapsed=step*DASH_STEP_MS;
      flow.style.setProperty("--xian-dash-offset",(-(elapsed%DASH_PERIOD_MS)/DASH_PERIOD_MS*DASH_LENGTH).toFixed(2)+"px");
    }
    departing.clear(); arriving.clear(); nextInk.clear();
    for(const tr of tracks) {
      if(!tr.live) continue;
      const s=shipFor(tr);
      if (s.rate !== tr.rate) {
        s.rate=tr.rate; s.model=wakeModel(tr.rate); s.interval=courierInterval(tr.rate); s.color=cargoColor(tr.rate);
      }
      const model=s.model;
      const dt=s.last===null?0:Math.min(now-s.last,48);
      s.last=now;
      s.credit=Math.min(1,s.credit+dt/s.interval);
      const eta=(1-s.credit)*s.interval;
      const previous=nextInk.get(tr.account);
      if (!previous || eta<previous.eta) nextInk.set(tr.account,{eta,color:s.color});
      if(s.flight===null && s.credit>=1) {
        s.credit=0;
        s.flight=0;
        s.angle=null;
        s.group.style.display="";
        s.group.setAttribute("data-departures",String(++s.departures));
      }
      const arriveMs=PICKUP_MS+tr.travelMs;
      if(s.flight===null || (s.flight+=dt)>=arriveMs+RECEIVE_MS) {
        if(s.flight!==null) {
          s.flight=null;
          s.group.style.display="none";
        }
        continue;
      }
      const handingOff=s.flight>=arriveMs;
      const phase=handingOff?clamp((s.flight-arriveMs)/RECEIVE_MS):0;
      const t=s.flight<PICKUP_MS ? PICKUP_AT*s.flight/PICKUP_MS
        : lerp(PICKUP_AT,RECEIVE_AT,clamp((s.flight-PICKUP_MS)/tr.travelMs));
      const color=s.color;
      const showCargo=!handingOff&&t>0;
      if (showCargo!==s.showCargo) {
        s.showCargo=showCargo;
        s.cargo.group.setAttribute("visibility",showCargo?"visible":"hidden");
      }
      const emerge=smooth(t,.012,.109);
      if (showCargo) paintVideo(s.cargo,lerp(5,TILE_W,emerge),lerp(5,TILE_H,emerge),lerp(2.5,1.5,emerge),color,emerge);
      const flightPhase=handingOff?"handoff":t<=.08?"pickup":"transit";
      if (flightPhase!==s.phase) {
        s.phase=flightPhase;
        s.group.setAttribute("data-flight-phase",flightPhase);
      }
      const time=clamp((t-.13)/(RECEIVE_AT-.13));
      const p=t<.13 ? tr.peel*smooth(t,.026,.13) : lerp(tr.peel,tr.near,time*(2-time));
      const opacity=1-smooth(phase,.23,.56);
      if (opacity>0) {
        const at=poseAt(tr.samples,p);
        if (t<.16 && !departing.has(tr.account)) departing.set(tr.account,{t,at,color});
        const wingInk=smooth(t,.037,.137).toFixed(3);
        if(wingInk!==s.wingInk) { s.wingInk=wingInk; s.xian.el.setAttribute("opacity",wingInk); }
        const aim=at.angle+9;
        if(s.angle===null || t<.06) s.angle=aim;
        else s.angle+=(((aim-s.angle+540)%360)-180)*.3;
        const placed=carrierPlacement(at,s.angle);
        s.runner.setAttribute("transform","translate("+placed.x.toFixed(3)+" "+placed.y.toFixed(3)+") rotate("+s.angle.toFixed(3)+")");
        s.group.setAttribute("data-heading",s.angle.toFixed(1));
        s.xian.tick(now,.72);
      }
      const ink=opacity.toFixed(3);
      if (ink!==s.ink) { s.ink=ink; s.runner.setAttribute("opacity",ink); }
      const wakeOpacity=Math.min(.46,t*6,Math.max(0,1-t)*6);
      if (wakeOpacity>0 && (s.wakeP!==p || s.wakeLength!==model.length || s.wakeTrack!==tr)) {
        s.wakeP=p; s.wakeLength=model.length; s.wakeTrack=tr;
        let d="";
        for(let i=6;i>=0;i--){
          const q=poseAt(tr.samples,p-model.length*i/6);
          d+=(i===6?"M":" L")+q.x.toFixed(1)+" "+q.y.toFixed(1);
        }
        s.wake.setAttribute("d",d);
      }
      const wakeInk=wakeOpacity.toFixed(3);
      if (wakeInk!==s.wakeInk) { s.wakeInk=wakeInk; s.wake.setAttribute("opacity",wakeInk); }
      if (s.wakeGrade!==model.strength) {
        s.wakeGrade=model.strength;
        s.group.setAttribute("data-speed-grade",model.strength.toFixed(3));
        s.wake.setAttribute("stroke-width",(.8+1.05*model.strength).toFixed(2));
        s.wake.setAttribute("stroke-dasharray",model.strength>.55?"none":"3 3");
      }
      if (handingOff) {
        // One deposit per physical inlet even when two accounts share the task.
        const receive=handoffShape(phase);
        const intensity=1-receive.close;
        if (!arriving.has(tr.taskId) || intensity>arriving.get(tr.taskId).intensity) {
          arriving.set(tr.taskId,{color,receive,intensity,hit:tr.hit,angle:tr.endAngle});
        }
      }
    }
    for (const [taskId,target] of targetDots) {
      const {socket,parcel,membrane,body,x,y}=target;
      const a=arriving.get(taskId), visible=!!a && a.receive.close<1;
      if (target.visible!==visible) {
        target.visible=visible;
        socket.setAttribute("visibility",visible?"hidden":"visible");
        body.setAttribute("visibility",visible?"visible":"hidden");
        if (visible) parcel.group.setAttribute("visibility","visible");
      }
      if (!visible) continue;
      const {push,enter,mouth,seal,close,filmW,filmH}=a.receive;
      const angle=a.angle*Math.PI/180, c=Math.cos(angle), sin=Math.sin(angle);
      const dx=a.hit.x-x,dy=a.hit.y-y;
      const along=(dx*c+dy*sin)*(1-enter)+push*3.8;
      const across=(-dx*sin+dy*c)*(1-enter);
      body.setAttribute("transform","translate("+x+" "+y+") rotate("+a.angle+")");
      body.setAttribute("data-compression",push.toFixed(2));
      body.setAttribute("data-close",close.toFixed(2));
      const contour=receiverContour(a.receive);
      membrane.setAttribute("d",contour.shell);
      body.setAttribute("data-receiver-height",a.receive.height.toFixed(2));

      body.setAttribute("data-mouth",mouth.toFixed(2));
      membrane.setAttribute("opacity",Math.min(1,lerp(.70,.43,enter)+push*.16+close*.57).toFixed(2));
      parcel.group.setAttribute("transform","translate("+along.toFixed(2)+" "+across.toFixed(2)+")");
      paintVideo(parcel,filmW,filmH,Math.min(filmH/2,lerp(1.5,2.5,close)),`color-mix(in srgb, ${a.color} ${(100*(1-seal)).toFixed(1)}%, var(--xian-task-ink))`,1-close);

      parcel.frame.setAttribute("fill-opacity",lerp(1,.59,seal).toFixed(2));
    }
    for (const [account,origin] of originDots) {
      const {dot,neck,x,y}=origin;
      const event=departing.get(account);
      // Use the next actual flight's own speed grade. A shared endpoint
      // follows the active pickup first, then the next eligible courier.
      const ink=event?.color || nextInk.get(account)?.color || "";
      if (ink!==origin.ink) { origin.ink=ink; dot.style.fill=ink; }
      if (!event) {
        if (origin.hot) {
          origin.hot=false;
          dot.setAttribute("r","2.50");
          neck.setAttribute("visibility","hidden");
        }
        continue;
      }
      origin.hot=true;
      const regrow=smooth(event.t,.072,.154), load=smooth(event.t,.005,.056);
      dot.setAttribute("r",(2.5*lerp(1,.38,load*(1-regrow))).toFixed(2));
      const dx=event.at.x-x,dy=event.at.y-y,len=Math.hypot(dx,dy);
      const bind=len>1&&event.t<.133;
      neck.setAttribute("visibility",bind?"visible":"hidden");
      if (!bind) continue;
      const nx=-dy/len,ny=dx/len;
      const pt=(along,side)=>(x+along*dx+nx*side).toFixed(2)+" "+(y+along*dy+ny*side).toFixed(2);
      const waist=lerp(.9,.08,smooth(event.t,.08,.133));
      neck.setAttribute("d","M"+pt(0,1.5)+" C"+pt(.30,waist)+" "+pt(.68,waist)+" "+pt(1,2.1)+" L"+pt(1,-2.1)+" C"+pt(.68,-waist)+" "+pt(.30,-waist)+" "+pt(0,-1.5)+"Z");
      neck.style.fill=ink;
    }
    scheduleFrame();
  }
  function clear(id,s){s.xian.destroy();s.group.remove();ships.delete(id);}
  function sync(fromObserver=false) {
    if(destroyed || (stopped && fromObserver)) return;
    stopped=false;
    if(!canAnimate()){suspend();return;}
    const rect=visibleBox(host);
    const org=firstVisibleBox('[data-node="src"]');
    if(!org||!rect){suspend();return;}
    const mobile=host.getAttribute("data-stage-layout")==="mobile";
    const accounts = new Map();
    for (const el of host.querySelectorAll("[data-stage-account]")) {
      const box=visibleBox(el);
      if (box) accounts.set(el.getAttribute("data-stage-account"),box);
    }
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
      const inlet=visibleBox(row.querySelector(".xian-route-inlet"));
      if (!inlet) return [];
      const taskId=row.getAttribute("data-task-id");
      const tone=row.getAttribute("data-task-tone") || "idle";
      const title=visibleBox(row.querySelector(".xian-stage-task-name"));
      // The receiving frame is 21px wide. Leave room for its rim without
      // painting over the first character at any breakpoint.
      const edge=Math.min(inlet.right-2,(title?.left ?? inlet.right+12)-14);
      const x=Math.round(edge-rect.left), y=Math.round(inlet.top+inlet.height/2-rect.top);
      let sources = [];
      try { sources = JSON.parse(row.getAttribute("data-route-sources") || "[]"); } catch {}
      // Zero is a valid measurement between chunks for an item still
      // downloading. Keep its pacing state, but paint no live route at zero.
      for (const source of sources) {
        if (source.account && origins.has(source.account)) known.add(JSON.stringify([taskId,source.account]));
      }
      sources = sources.filter(v=>v.account && v.rate>0 && origins.has(v.account));
      if (!sources.length) return [{id:JSON.stringify([taskId,null]),taskId,tone,account:null,rate:0,x,y,origin:guide,active:false,live:false,order:0}];
      return sources.map(({account,rate})=>{
        const active=rate>0&&account!=="";
        const order=active?moving++:0;
        return {id:JSON.stringify([taskId,account]),taskId,tone,account,rate,x,y,origin:origins.get(account),lane:lanes.get(account),mobile,active,live:active&&!reduced&&order<4,order};
      });
    });
    // The current runtime only reports its default download volume. Never
    // draw that as a task's actual destination; allow a visibly marked demo.
    const disk = firstVisibleBox('[data-node="disk"][data-storage-route-demo="true"]');
    const selected = firstVisibleBox(".xian-stage-task-item.is-active");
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
      scheduleFrame();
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
        lines.append(node(doc,"circle",{class:"xian-relay-socket",cx:r.x,cy:r.y,r:2.5,"data-task-tone":r.tone}));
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
        const neck=node(doc,"path",{visibility:"hidden"});
        originDots.set(r.account,{dot,neck,x:sx,y:sy});
        lines.append(dot,neck);
      }
      (r.live ? flow : lines).append(path);
      if(!targetDots.has(r.taskId)) {
        const socket=node(doc,"circle",{class:"xian-relay-socket is-live",cx:r.x,cy:r.y,r:2.5,"data-target-task":r.taskId,"data-task-tone":r.tone});
        const body=node(doc,"g",{class:"xian-relay-handoff",visibility:"hidden","data-target-task":r.taskId,"data-task-tone":r.tone});
        const membrane=node(doc,"path",{class:"xian-relay-cargo"});
        const parcel=videoNode(doc,"xian-relay-received");
        body.append(membrane,parcel.group);
        lines.append(socket,body);
        targetDots.set(r.taskId,{socket,parcel,membrane,body,x:r.x,y:r.y,visible:false});
      }
      const length=path.getTotalLength();
      const samples=Array.from({length:49},(_,i)=>path.getPointAtLength(length*i/48));
      const near=Math.max(0,1-11/Math.max(12,length));
      return {...r,travelMs:travelMsFor(length),samples,near,peel:Math.min(near*.22,9/Math.max(1,length)),hit:poseAt(samples,near),endAngle:poseAt(samples,1).angle};
    });
    if (outgoing) {
      const {d,endX,endY}=outgoing;
      lines.append(node(doc,"path",{class:"xian-relay-storage-link",d,"data-route-state":"demonstration"}),
        node(doc,"circle",{class:"xian-relay-storage-socket",cx:endX,cy:endY,r:2.5}));
    }
    if (!liveIds.size) suspend();
    else scheduleFrame();
  }
  const observer=typeof win.ResizeObserver==="function"?new win.ResizeObserver(()=>sync(true)):null;
  if(observer)observer.observe(host);
  // IntersectionObserver accounts for clipping by an ancestor scroll panel
  // (including the compact landscape/selection layout), not just the window.
  const intersection=typeof win.IntersectionObserver==="function"?new win.IntersectionObserver(entries=>{
    const entry=entries.find(e=>e.target===host);
    if (!entry || destroyed) return;
    const visible=entry.isIntersecting && entry.intersectionRatio>0;
    if (visible===inViewport) return;
    inViewport=visible;
    if (!visible) suspend();
    else sync(true);
  }):null;
  intersection?.observe(host);
  const onVisibility=()=>{if(doc.hidden)suspend();else sync(true);};
  doc.addEventListener?.("visibilitychange",onVisibility);
  function pause(){
    stopped=true;
    if(raf)win.cancelAnimationFrame(raf);
    raf=0; key=""; tracks=[]; dashStep=-1;
    flow.style.removeProperty("--xian-dash-offset");
    for(const [id,s] of ships)clear(id,s);
  }
  return {sync,pause,destroy(){destroyed=true;observer?.disconnect();intersection?.disconnect();doc.removeEventListener?.("visibilitychange",onVisibility);pause();svg.remove();}};
}
