// Sample the visible wallpaper crop, not the entire source photo. Keep one
// foreground palette for the shell and use the smallest local tint needed
// by each surface. Sampling never touches live Windows capture frames.
const weights = [.2126, .7152, .0722];
const smooth = (v, a, b) => Math.min(b, Math.max(a, v));
const level = rgb => weights.reduce((sum, w, i) => sum + rgb[i] * w, 0);
const quantile = (samples, p) => samples[Math.round((samples.length - 1) * p)];

export function wallpaperGlass(samples, light, kind = "panel") {
  if (!samples.length) return null;
  const points = samples.map(level).sort((a, b) => a - b);
  const mean = [0, 1, 2].map(c => samples.reduce((s, x) => s + x[c], 0) / samples.length);
  const center = level(mean);
  const color = mean.map(v => Math.round(light
    ? smooth(246 + (v - center) * .23, 226, 254)
    : smooth(22 + (v - center) * .22, 11, 43)));
  const base = kind === "chrome" ? .27 : kind === "caption" ? .18 : .34;
  const incoming = quantile(points, light ? .08 : .92);
  const tint = level(color);
  const target = light ? 170 : 78;
  const required = light && incoming < target
    ? (target - incoming) / (tint - incoming)
    : !light && incoming > target ? (incoming - target) / (incoming - tint) : 0;
  const alpha = smooth(Math.max(base, required + (kind === "panel" ? .075 : .025)), base, .89);
  return { color, alpha: Math.round(alpha * 1000) / 1000 };
}

export function coverPoint(x, y, width, height, imageW, imageH) {
  const zoom = Math.max(width / imageW, height / imageH);
  return [
    (x + (imageW * zoom - width) / 2) / (zoom * imageW),
    (y + (imageH * zoom - height) / 2) / (zoom * imageH),
  ];
}

const groups = [
  ["caption", ".ac-head-main,.tk-head,.nw-head,.st-head"],
  ["chrome", ".sh-side,.sh-bottombar"],
  ["panel", ".tk-card,.st-card,.nw-wiz > .u-card,.ac-group,.xian-stage-bay,.xian-stage-aggregate,.ac-head-actions .u-btn,.tk-input,.sh-guestbar"],
];

export function installWallpaperMaterial(win, doc, backdrop) {
  const W = 48, H = 28;
  const canvas = doc.createElement("canvas");
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  let pixels, iw, ih, url = "", pending = false, version = 0;
  const active = () => doc.documentElement.dataset.theme === "wallpaper";
  const update = () => {
    pending = false;
    if (!active() || !pixels) return;
    const frame = backdrop.getBoundingClientRect();
    if (!frame.width || !frame.height) return;
    const light = doc.documentElement.dataset.lum === "bright";
    for (const [kind, selector] of groups) {
      for (const node of doc.querySelectorAll(selector)) {
        const r = node.getBoundingClientRect();
        const x = Math.max(r.left, 0), y = Math.max(r.top, 0);
        const width = Math.min(r.right, win.innerWidth) - x;
        const height = Math.min(r.bottom, win.innerHeight) - y;
        if (width < 1 || height < 1) continue;
        const samples = [];
        for (let row = 0; row < 5; row++) {
          for (let col = 0; col < 5; col++) {
            const [u,v] = coverPoint(x + width * (col + .5) / 5 - frame.left,
              y + height * (row + .5) / 5 - frame.top,
              frame.width, frame.height, iw, ih);
            const off = 4 * (smooth(Math.floor(v * H), 0, H - 1) * W
              + smooth(Math.floor(u * W), 0, W - 1));
            samples.push([pixels[off], pixels[off+1], pixels[off+2]]);
          }
        }
        const glass = wallpaperGlass(samples, light, kind);
        const value = glass.color.join(" ");
        const a = String(glass.alpha);
        if (node.style.getPropertyValue("--wp-local-rgb") !== value)
          node.style.setProperty("--wp-local-rgb", value);
        if (node.style.getPropertyValue("--wp-local-alpha") !== a)
          node.style.setProperty("--wp-local-alpha", a);
      }
    }
    doc.documentElement.classList.add("wp-adaptive");
  };
  const schedule = () => {
    if (!active() || !pixels || pending) return;
    pending = true;
    win.setTimeout(update, 70);
  };
  const shell = doc.getElementById("sh-root");
  if (shell) {
    new win.MutationObserver(schedule).observe(shell, { childList: true, subtree: true });
    doc.getElementById("sh-scroll")?.addEventListener("scroll", schedule, { passive: true });
  }
  new win.MutationObserver(schedule).observe(doc.documentElement,
    { attributes: true, attributeFilter: ["data-lum"] });
  win.addEventListener("resize", schedule, { passive: true });
  return function load(next) {
    if (!ctx || (next && next === url)) return;
    url = next;
    const generation = ++version;
    pixels = null;
    doc.documentElement.classList.remove("wp-adaptive");
    if (!url) return;
    const img = new win.Image();
    img.onload = () => {
      if (generation !== version || !active()) return;
      try {
        iw = img.naturalWidth; ih = img.naturalHeight;
        ctx.drawImage(img, 0, 0, W, H);
        pixels = ctx.getImageData(0, 0, W, H).data;
        schedule();
      } catch (_) { /* the legacy wallpaper materials are the fallback */ }
    };
    img.src = url;
  };
}
