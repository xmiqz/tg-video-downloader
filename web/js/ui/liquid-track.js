// TVD v6 LGX displacement maps and highlight shader.
// Based on liquid-glass, Copyright (c) 2026 Riz Roze, MIT.
const LGX=(()=>{const NS='http://www.w3.org/2000/svg',cache=new Map();let n=0;
  function map(w,h,r,sc,bd,bl){const k=[w,h,r,sc,bd,bl].join(':');if(cache.has(k))return cache.get(k);
    const p=Math.ceil(Math.max(Math.abs(sc)*.5,20)),W=w+p*2,H=h+p*2,c=document.createElement('canvas');c.width=W;c.height=H;
    const x=c.getContext('2d');x.fillStyle='rgb(128,128,128)';x.fillRect(0,0,W,H);x.save();x.beginPath();
    x.roundRect?x.roundRect(p,p,w,h,r):x.rect(p,p,w,h);x.clip();x.fillStyle='#000';x.fillRect(p,p,w,h);
    let g=x.createLinearGradient(p+w,p,p,p);g.addColorStop(0,'#000');g.addColorStop(1,'#f00');x.fillStyle=g;x.fillRect(p,p,w,h);
    x.globalCompositeOperation='difference';g=x.createLinearGradient(p,p,p,p+h);g.addColorStop(0,'#000');g.addColorStop(1,'#00f');x.fillStyle=g;x.fillRect(p,p,w,h);
    x.globalCompositeOperation='source-over';const b=Math.min(w,h)*bd*.5;x.filter=`blur(${bl}px)`;x.fillStyle='rgb(128,128,128)';
    x.beginPath();x.roundRect?x.roundRect(p+b,p+b,w-b*2,h-b*2,Math.max(0,r-b)):x.rect(p+b,p+b,w-b*2,h-b*2);x.fill();x.restore();
    const u=c.toDataURL();if(cache.size>=48)cache.delete(cache.keys().next().value);cache.set(k,u);return u;}
  /* 卡片折射贴图：折射轮廓按 Kyant0/AndroidLiquidGlass（Apache-2.0）的 AGSL 着色器逐像素算——
     圆角矩形 SDF，离边 sd<H 的环带内位移 d=circleMap(1-|sd|/H)*A，方向为 SDF 梯度（圆角处用 1.5 倍半径）+ depth×径向。
     结果编码进 R/B 通道给 feDisplacementMap（scale=−2A，向内取样：backdrop-filter 拿不到元素外的背景，向外取样边缘会是空的），内部 128 = 不动。 */
  const cmap=x=>1-Math.sqrt(Math.max(0,1-x*x));
  function sdRR(px,py,hx,hy,r){const cx=Math.abs(px)-(hx-r),cy=Math.abs(py)-(hy-r);return Math.hypot(Math.max(cx,0),Math.max(cy,0))-r+Math.min(Math.max(cx,cy),0);}
  function gRR(px,py,hx,hy,r){const cx=Math.abs(px)-(hx-r),cy=Math.abs(py)-(hy-r),sx=px<0?-1:1,sy=py<0?-1:1;
    if(cx>=0||cy>=0){const ax=Math.max(cx,0),ay=Math.max(cy,0),l=Math.hypot(ax,ay)||1;return [sx*ax/l,sy*ay/l];}return cy>cx?[0,sy]:[sx,0];}
  function kmap(w,h,r,H,A,dep){const k='k'+[w,h,r,H,A,dep].join(':');if(cache.has(k))return cache.get(k);
    const p=Math.ceil(A+2),W=w+p*2,Hh=h+p*2,c=document.createElement('canvas');c.width=W;c.height=Hh;
    const x=c.getContext('2d'),im=x.createImageData(W,Hh),D=im.data,hx=w/2,hy=h/2,gr=Math.min(r*1.5,hx,hy);
    for(let j=0;j<Hh;j++)for(let i=0;i<W;i++){const o=(j*W+i)*4;let R=128,B=128;
      const px=i-p+.5-hx,py=j-p+.5-hy;if(Math.abs(px)<=hx&&Math.abs(py)<=hy){const sd=Math.min(sdRR(px,py,hx,hy,r),0);
        if(-sd<H){const d=cmap(1+sd/H)*A,g=gRR(px,py,hx,hy,gr),l=Math.hypot(px,py)||1;let gx=g[0]+dep*px/l,gy=g[1]+dep*py/l;const gl=Math.hypot(gx,gy)||1;
          R=Math.round(128+127*d*gx/gl/A);B=Math.round(128+127*d*gy/gl/A);}}
      D[o]=R;D[o+1]=128;D[o+2]=B;D[o+3]=255;}
    x.putImageData(im,0,0);const u=c.toDataURL();if(cache.size>=48)cache.delete(cache.keys().next().value);cache.set(k,u);return u;}
  /* 卡片高光：一圈描边 + 两盏方向光（左上主光、右下补光），光强按边缘法线与光向点积的平方，
     环带内向里衰减。思路参考 Aurora 的高光着色器（描边 + 双光源模型），这里用 canvas 自行实现，参数自定。 */
  function hmap(w,h,r,dark){const q=Math.min(3,Math.max(1,Math.round(devicePixelRatio||1))),k='h'+[w,h,r,q,dark].join(':');if(cache.has(k))return cache.get(k);
    const W=w*q,Hh=h*q,c=document.createElement('canvas');c.width=W;c.height=Hh;const x=c.getContext('2d'),im=x.createImageData(W,Hh),D=im.data,
      hx=w/2,hy=h/2,ib=Math.min(18,hx,hy),sw=1.6,L1=[-.6,-.8],L2=[.6,.8],I1=dark?.8:.95,I2=dark?.45:.6,SM=dark?.85:1,rr=Math.min(r,hx,hy);
    for(let j=0;j<Hh;j++){const py=(j+.5)/q-hy;for(let i=0;i<W;i++){const px=(i+.5)/q-hx;
      if(Math.abs(px)<hx-rr-ib&&Math.abs(py)<hy-ib)continue;const sd=sdRR(px,py,hx,hy,rr);if(sd>0||sd<-ib)continue;
      const om=Math.min(1,-sd*q+.5),st=Math.max(0,Math.min(1,sd+sw)),g=gRR(px,py,hx,hy,rr),t=1+sd/ib,f=t*t*t;
      const l1=g[0]*L1[0]+g[1]*L1[1],l2=g[0]*L2[0]+g[1]*L2[1];
      let a=SM*st*st+f*((l1>0?l1*l1:0)*I1+(l2>0?l2*l2:0)*I2);a=Math.min(1,a)*om;const o=(j*W+i)*4;D[o]=D[o+1]=D[o+2]=255;D[o+3]=Math.round(a*255);}}
    x.putImageData(im,0,0);const u=c.toDataURL();if(cache.size>=48)cache.delete(cache.keys().next().value);cache.set(k,u);return u;}
  function attach(el,o){const id='lgx'+(++n),s=document.createElementNS(NS,'svg');s.setAttribute('aria-hidden','true');
    s.style.cssText='position:absolute;width:0;height:0;pointer-events:none';
    const ch=(c,m)=>`<feDisplacementMap in="SourceGraphic" in2="m" xChannelSelector="R" yChannelSelector="B" result="d${c}"/><feColorMatrix in="d${c}" type="matrix" values="${m} 0 0 0 1 0" result="${c}"/>`;
    s.innerHTML=o.mono?`<filter id="${id}" color-interpolation-filters="sRGB"><feImage result="m" preserveAspectRatio="none"/><feDisplacementMap in="SourceGraphic" in2="m" xChannelSelector="R" yChannelSelector="B"/></filter>`:`<filter id="${id}" color-interpolation-filters="sRGB"><feImage result="m" preserveAspectRatio="none"/>${ch('r','1 0 0 0 0 0 0 0 0 0 0 0 0 0 0')}${ch('g','0 0 0 0 0 0 1 0 0 0 0 0 0 0 0')}${ch('b','0 0 0 0 0 0 0 0 0 0 0 0 1 0 0')}<feBlend in="r" in2="g" mode="screen" result="rg"/><feBlend in="rg" in2="b" mode="screen"/></filter>`;
    document.body.appendChild(s);const f=s.querySelector('filter'),im=s.querySelector('feImage'),dm=s.querySelectorAll('feDisplacementMap');
    let lw=0,lh=0;
    function upd(w,h){w=Math.round(w);h=Math.round(h);if(!w||!h||(w===lw&&h===lh))return;lw=w;lh=h;
      const r=o.r==null?h/2:Math.min(o.r,h/2),sc=o.scale;if(o.ky){const A=Math.abs(sc),u=kmap(w,h,r,o.band,A,o.dep||0),p=Math.ceil(A+2);
        f.setAttribute('filterUnits','userSpaceOnUse');f.setAttribute('x',-p);f.setAttribute('y',-p);f.setAttribute('width',w+p*2);f.setAttribute('height',h+p*2);
        im.setAttribute('href',u);im.setAttributeNS('http://www.w3.org/1999/xlink','href',u);dm.forEach((e,i)=>e.setAttribute('scale',String(-2*A*(o.chromatic?([.985,1,1.025][i]||1):1))));
        const v=`url(#${id}) ${o.post||''}`;el.style.backdropFilter=v;el.style.setProperty('-webkit-backdrop-filter',v);return;}
      const u=o.band?map(w,h,r,sc,o.band*2/Math.min(w,h),o.band*.55):map(w,h,r,sc,o.border||.07,o.blur==null?11:o.blur),d=Math.max(Math.abs(sc)*.5,20),
        px=Math.ceil(d/w*100),py=Math.ceil(d/h*100);
      f.setAttribute('x',-px+'%');f.setAttribute('y',-py+'%');f.setAttribute('width',100+px*2+'%');f.setAttribute('height',100+py*2+'%');
      im.setAttribute('href',u);im.setAttributeNS('http://www.w3.org/1999/xlink','href',u);
      const ab=o.ab||[0,8,16];dm.forEach((e,i)=>e.setAttribute('scale',String(sc+ab[i])));
      const v=`url(#${id}) ${o.post||''}`;el.style.backdropFilter=v;el.style.setProperty('-webkit-backdrop-filter',v);}
    const ro=new ResizeObserver(()=>{if(o.w)return;upd(el.offsetWidth,el.offsetHeight);});ro.observe(el);
    if(o.w)upd(o.w,o.h);else upd(el.offsetWidth,el.offsetHeight);
    return {size(w,h){upd(w,h);},post(p){o.post=p;const w=lw,h=lh;lw=lh=0;upd(w,h);},off(){ro.disconnect();s.remove();el.style.backdropFilter='';el.style.removeProperty('-webkit-backdrop-filter');}};}
  return {attach,hmap,ok:typeof navigator!=="undefined" && /Chrome\//.test(navigator.userAgent)};})();

// Keep the live controls as the single source of labels, focus and routing.
// A local optical surface cannot retain a previous page's scroll snapshot.
export function bindLiquidTrack(track, buttons, {bar = false, selected, activate}) {
  const win = track?.ownerDocument?.defaultView;
  if (!win?.PointerEvent || !win.matchMedia || !buttons.length) return () => {};
  const doc = track.ownerDocument;
  const motion = win.matchMedia("(prefers-reduced-motion: reduce)");
  const solid = win.matchMedia("(prefers-reduced-transparency: reduce)");
  const mat = bar ? track.querySelector(".sh-bar-mat") : track.parentElement;
  const events = new AbortController();
  const listen = (el, type, fn, extra = {}) =>
    el.addEventListener(type, fn, {signal: events.signal, ...extra});
  let gesture = null, lens = null, filter = null, surface = null, raf = 0;
  let suppress = false, clearClick = 0;
  let x = 0, y = 0, tx = 0, ty = 0, vx = 0, vy = 0, s = 0, vs = 0, ts = 0;
  let pw, ph, bw, bh, bounds, zoom;
  const glass = () => !motion.matches && !solid.matches && LGX.ok && win.ResizeObserver &&
    win.CSS?.supports("backdrop-filter", "url(#glass)") &&
    !track.closest("[data-v22-nofrost]");
  // WebViews can expose canvas yet decline bitmap reads. Keep all inputs
  // usable on those hosts and fall back to the CSS rim.
  function decorate(...args) {
    try { return material(...args); }
    catch { return null; }
  }
  function material(node, width, height, scale, band, depth, post, chromatic) {
    if (!glass() || !width || !height) return null;
    const dark = doc.documentElement.dataset.theme !== "light";
    const map = LGX.hmap(width, height, height / 2, dark);
    node.style.setProperty("--lgHl", "url(" + map + ")");
    return LGX.attach(node, {ky:1, mono:!chromatic, chromatic,
      scale:Math.round(height * scale), band:Math.round(height * band),
      dep:depth, w:width, h:height, r:height / 2, post});
  }
  function reset() {
    gesture = null;
    win.cancelAnimationFrame(raf);
    raf = 0;
    filter?.off();
    filter = null;
    lens?.remove();
    lens = null;
    track.style.removeProperty("scale");
    track.classList.remove("is-lensing");
    for (const name of ["cx","cy","rx","ry"]) mat?.style.removeProperty("--ref-lens-" + name);
  }
  function layout() {
    reset();
    surface?.off();
    surface = null;
    mat?.style.removeProperty("--lgHl");
    if (!track.isConnected || !track.offsetWidth || !mat) return;
    if (bar && track.closest("[data-shell-form]")?.dataset.shellForm !== "bar") return;
    const scrolls = !bar && track.scrollWidth > track.clientWidth + 1;
    track.classList.toggle("liquid-track", !scrolls);
    if (!scrolls && glass() && mat.offsetHeight <= 96) {
      surface = decorate(mat, mat.offsetWidth, mat.offsetHeight, .4, .45, .15,
        "blur(8px) saturate(1.8) brightness(1.04)", false);
    }
  }
  function paint() {
    const a = Math.max(0, Math.min(1.15, s));
    const kx = bw / pw + (1 - bw / pw) * a;
    const ky = bh / ph + (1 - bh / ph) * a;
    const k = 1 + zoom * Math.min(1, a);
    track.style.scale = String(k);
    lens.style.transform = "translate3d(" + (x - pw/2) + "px," + (y - ph/2) +
      "px,0) scale(" + kx/k + "," + ky/k + ")";
    lens.style.opacity = String(Math.min(1, a * 3));
    if (bar) {
      mat.style.setProperty("--ref-lens-cx", x + "px");
      mat.style.setProperty("--ref-lens-cy", y + "px");
      mat.style.setProperty("--ref-lens-rx", pw*kx/k/2 + "px");
      mat.style.setProperty("--ref-lens-ry", ph*ky/k/2 + "px");
    }
  }
  // v6 LENS uses the same spring for the track and a softer pressure spring.
  function step() {
    raf = 0;
    if (!track.isConnected || !lens) return reset();
    const dt = 1/60;
    vx += ((tx-x)*420-vx*30)*dt; x += vx*dt;
    vy += ((ty-y)*420-vy*30)*dt; y += vy*dt;
    vs += ((ts-s)*360-vs*20)*dt; s += vs*dt;
    if (Math.abs(ts-s)<.002 && Math.abs(vs)<.02) {s=ts;vs=0;}
    if (!gesture && !s) return reset();
    paint();
    if (s!==ts || Math.abs(tx-x)>.3 || Math.abs(ty-y)>.3 || Math.abs(vx)+Math.abs(vy)>3) kick();
  }
  function kick() { if (lens && !raf) raf = win.requestAnimationFrame(step); }
  function locate(e) {
    const px = e.clientX - bounds.left, py = e.clientY - bounds.top;
    const cells = gesture.cells;
    const near = cells.reduce((best, c) =>
      Math.hypot(c.x-px,c.y-py)<Math.hypot(best.x-px,best.y-py) ? c : best);
    const row = cells.filter(c => Math.abs(c.y-near.y)<near.h/2);
    tx = Math.max(row[0].x, Math.min(row[row.length-1].x, px));
    ty = near.y;
    return near;
  }
  function press(e) {
    if (gesture || e.button!==0 || !e.isPrimary || !track.classList.contains("liquid-track")) return;
    const target = buttons.find(b => b.contains(e.target));
    if (!target || target.disabled) return;
    reset();
    suppress = false;
    bounds = track.getBoundingClientRect();
    const cells = buttons.map((b,i) => {
      const r = b.getBoundingClientRect();
      return {i,x:r.left+r.width/2-bounds.left,y:r.top+r.height/2-bounds.top,w:r.width,h:r.height};
    }).filter(c => c.w && c.h && !buttons[c.i].disabled);
    const hit = cells.find(c => buttons[c.i]===target);
    if (!hit) return;
    const active = cells.find(c => c.i===selected()) || hit;
    gesture = {cells,id:e.pointerId,startX:e.clientX,startY:e.clientY,moved:false};
    if (motion.matches || solid.matches) return;
    bw = bar ? (bounds.width-8)/5 : hit.w;
    bh = bar ? bounds.height-8 : hit.h;
    pw = Math.round(bw*1.22); ph = Math.round(bh*1.42);
    zoom = 16 / Math.max(1, bounds.width);
    x=active.x; y=active.y; tx=hit.x; ty=hit.y; s=vs=vx=vy=0; ts=1;
    lens = doc.createElement("div");
    lens.className = "tvd-track-lens";
    lens.setAttribute("aria-hidden","true");
    lens.style.width=pw+"px"; lens.style.height=ph+"px";
    track.append(lens);
    track.classList.add("is-lensing");
    // Confine the original displacement field to the rim. A half-height
    // band pulled the label baseline and the download glyph out of alignment.
    filter=decorate(lens,pw,ph,.18,.23,.25,"saturate(1.4) brightness(1.06)",bar);
    paint(); kick();
  }
  function move(e) {
    if (!gesture || e.pointerId!==gesture.id) return;
    if (!gesture.moved) {
      if (Math.hypot(e.clientX-gesture.startX,e.clientY-gesture.startY)<=6) return;
      gesture.moved=true;
      track.setPointerCapture(e.pointerId);
    }
    locate(e); kick();
  }
  function release(e) {
    if (!gesture || e.pointerId!==gesture.id) return;
    const drag = gesture.moved;
    const next = drag ? locate(e) : null;
    gesture=null;
    if (next) {tx=next.x;ty=next.y;}
    ts=0; kick();
    if (!drag) return;
    suppress=true;
    win.clearTimeout(clearClick);
    clearClick=win.setTimeout(()=>{suppress=false;},400);
    activate(next.i);
  }
  listen(track,"pointerdown",press);
  listen(win,"pointerup",e=>{
    if (gesture && e.pointerId===gesture.id) reset();
  });
  listen(win,"pointercancel",e=>{if(e.pointerId===gesture?.id)reset();});
  listen(track,"pointermove",move);
  listen(track,"pointerup",release);

  // Touch starts with implicit capture on the child. Its loss bubbles
  // while the track takes over the same pointer for dragging.
  listen(track,"lostpointercapture",e=>{
    if (e.pointerId===gesture?.id && !track.hasPointerCapture(e.pointerId)) reset();
  });
  listen(track,"dragstart",e=>{if(gesture)e.preventDefault();});
  listen(track,"click",e=>{
    if (!suppress || !e.detail) return;
    suppress=false; e.preventDefault(); e.stopImmediatePropagation();
  },{capture:true});
  listen(win,"blur",reset);
  listen(track,"keydown",e=>{ if(e.key==="Escape" && gesture) reset(); });
  listen(track,"contextmenu",e=>{ if(gesture)e.preventDefault(); });
  listen(motion,"change",layout);
  listen(solid,"change",layout);
  const observer = win.ResizeObserver ? new win.ResizeObserver(layout) : null;
  const theme = win.MutationObserver ? new win.MutationObserver(layout) : null;
  theme?.observe(doc.documentElement, {attributes:true, attributeFilter:["data-theme","data-lum"]});
  observer?.observe(track);
  for (const b of buttons) observer?.observe(b);
  layout();
  return () => {
    events.abort(); observer?.disconnect(); theme?.disconnect(); win.clearTimeout(clearClick);
    reset(); surface?.off(); mat?.style.removeProperty("--lgHl");
    track.classList.remove("liquid-track");
  };
}
