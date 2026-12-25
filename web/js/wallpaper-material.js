// Sample the visible wallpaper crop, not the entire source photo. Keep one
// foreground palette for the shell and use the smallest local tint needed
// by each surface. Sampling never touches live Windows capture frames.
const weights = [.2126, .7152, .0722];
const smooth = (v, a, b) => Math.min(b, Math.max(a, v));
const level = rgb => weights.reduce((sum, w, i) => sum + rgb[i] * w, 0);
const quantile = (samples, p) => samples[Math.round((samples.length - 1) * p)];

// A static picture has one foreground palette for its lifetime. Missing
// metadata is not black; late image decodes cannot replace a newer picture.
export function wallpaperTone(value) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 255
    ? (value >= 140 ? "bright" : "dark") : null;
}

export function createWallpaperTone({paint, decode}) {
  let current = "", resolved = null, pending = false, generation = 0;
  function reset() {
    ++generation;
    current = "";
    resolved = null;
    pending = false;
  }
  function select(url, hint) {
    const changed = current !== url;
    if (changed) { reset(); current = url; }
    if (!url) { paint(null); return; }
    if (resolved) { paint(resolved); return; }
    const candidate = wallpaperTone(hint);
    if (candidate) {
      ++generation;
      resolved = candidate;
      pending = false;
      paint(candidate);
      return;
    }
    if (pending) return;
    if (changed) paint(null);
    pending = true;
    const ticket = ++generation;
    decode(url, value => {
      if (ticket !== generation || current !== url) return;
      pending = false;
      const sampled = wallpaperTone(value);
      if (sampled) { resolved = sampled; paint(sampled); }
    });
  }
  return {select, reset};
}

export function wallpaperGlass(samples, light, kind = "panel") {
  if (!samples.length) return null;
  const points = samples.map(level).sort((a, b) => a - b);
  const mean = [0, 1, 2].map(c => samples.reduce((s, x) => s + x[c], 0) / samples.length);
  const center = level(mean);
  const color = mean.map(v => Math.round(light
    ? smooth(246 + (v - center) * .23, 226, 254)
    : smooth(22 + (v - center) * .22, 11, 43)));
  const base = kind === "chrome" ? .27 : .34;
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

// A single aspect-preserving bitmap per wallpaper is enough for Settings
// glass. Keep no full-size canvas and never rasterize in a scroll handler.
export function wallpaperFrostSize(width, height) {
  if (!(width > 0 && height > 0)) return null;
  const scale = Math.min(1, 240 / Math.max(width, height));
  return [Math.max(1, Math.round(width * scale)), Math.max(1, Math.round(height * scale))];
}

function makeSettingsFrost(doc, image) {
  const size = wallpaperFrostSize(image.naturalWidth, image.naturalHeight);
  if (!size) return "";
  const texture = doc.createElement("canvas");
  [texture.width, texture.height] = size;
  const ink = texture.getContext("2d");
  if (!ink) return "";
  ink.imageSmoothingQuality = "high";
  // Draw a clean edge under the blur, without a transparent halo at the
  // bitmap boundaries. Cropping stays centered and preserves aspect ratio.
  ink.drawImage(image, 0, 0, ...size);
  ink.filter = "blur(1.2px) saturate(122%)";
  ink.drawImage(image, -2, -2, size[0] + 4, size[1] + 4);
  return texture.toDataURL("image/jpeg", .78);
}

const groups = [
  ["chrome", ".sh-side,.sh-bottombar"],
  ["panel", ".tk-card,.st-card,.nw-wiz > .u-card,.ac-group,.xian-stage-bay,.xian-stage-aggregate,.ac-head-actions .u-btn,.tk-input,.sh-guestbar"],
];

export function installWallpaperMaterial(win, doc, backdrop) {
  const W = 48, H = 28;
  const canvas = doc.createElement("canvas");
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  let pixels, iw, ih, url = "", pending = false, version = 0, scrollSettles = 0;
  const active = () => doc.documentElement.dataset.theme === "wallpaper";
  const update = () => {
    pending = false;
    if (!active() || !pixels || scrollSettles) return;
    const frame = backdrop.getBoundingClientRect();
    if (!frame.width || !frame.height) return;
    const light = doc.documentElement.dataset.lum === "bright";
    const fixedSettings = doc.documentElement.classList.contains("wp-scroll-frost") &&
      win.matchMedia("(min-width: 640px) and (prefers-reduced-transparency: no-preference)").matches;
    for (const [kind, selector] of groups) {
      for (const node of doc.querySelectorAll(selector)) {
        if (fixedSettings && node.classList.contains("st-card")) continue;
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
    if (!active() || !pixels || pending || scrollSettles) return;
    pending = true;
    win.setTimeout(update, 70);
  };
  const shell = doc.getElementById("sh-root");
  if (shell) {
    new win.MutationObserver(schedule).observe(shell, { childList: true, subtree: true });
    doc.getElementById("sh-scroll")?.addEventListener("scroll", () => {
      if (!active() || !pixels) return;
      // Stick with the previous tint during momentum scrolling. Partial
      // viewport samples can change abruptly as a card crosses the edge.
      if (scrollSettles) win.clearTimeout(scrollSettles);
      scrollSettles = win.setTimeout(() => {
        scrollSettles = 0;
        schedule();
      }, 160);
    }, { passive: true });
  }
  new win.MutationObserver(schedule).observe(doc.documentElement,
    { attributes: true, attributeFilter: ["data-lum"] });
  win.addEventListener("resize", schedule, { passive: true });
  return function load(next) {
    if (!ctx || (next && next === url)) return;
    url = next;
    if (scrollSettles) win.clearTimeout(scrollSettles);
    scrollSettles = 0;
    const generation = ++version;
    pixels = null;
    doc.documentElement.classList.remove("wp-adaptive", "wp-scroll-frost");
    doc.documentElement.style.removeProperty("--tvg-settings-frost");
    if (!url) return;
    const img = new win.Image();
    img.onload = () => {
      if (generation !== version || !active()) return;
      try {
        iw = img.naturalWidth; ih = img.naturalHeight;
        ctx.drawImage(img, 0, 0, W, H);
        pixels = ctx.getImageData(0, 0, W, H).data;
        schedule();
        const frost = makeSettingsFrost(doc, img);
        if (frost.startsWith("data:image/")) {
          doc.documentElement.style.setProperty("--tvg-settings-frost", 'url("' + frost + '")');
          doc.documentElement.classList.add("wp-scroll-frost");
        }
      } catch (_) { /* the legacy wallpaper materials are the fallback */ }
    };
    img.src = url;
  };
}
