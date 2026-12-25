import test from "node:test";
import assert from "node:assert/strict";
import { installWallpaperMaterial } from "../../web/js/wallpaper-material.js";

test("wallpaper glass does not resample clipped cards while the shell is scrolling", () => {
  let next = 0;
  const timers = new Map();
  const listeners = new Map();
  const flush = () => {
    const jobs = [...timers.values()];
    timers.clear();
    jobs.forEach(cb => cb());
  };
  const rect = { left: 0, top: 0, right: 500, bottom: 800, width: 500, height: 800 };
  let samplePasses = 0;
  const node = {
    classList: { contains: () => false },
    style: { getPropertyValue: () => "", setProperty: () => {} },
    getBoundingClientRect: () => (samplePasses++, rect),
  };
  const doc = {
    documentElement: {
      dataset: { theme: "wallpaper", lum: "dark" },
      classList: { add() {}, remove() {}, contains: () => false },
      style: { removeProperty() {}, setProperty() {} },
    },
    getElementById: id => id === "sh-scroll"
      ? { addEventListener: (event, fn) => listeners.set(event, fn) } : {},
    querySelectorAll: selector => selector.includes(".tk-card") ? [node] : [],
    createElement: () => ({
      getContext: () => ({ drawImage() {}, getImageData: () => ({ data: new Uint8Array(48 * 28 * 4) }) }),
      toDataURL: () => "data:image/jpeg;base64,test",
    }),
  };
  const win = {
    innerWidth: 500, innerHeight: 800,
    matchMedia: () => ({ matches: false }),
    addEventListener() {},
    MutationObserver: class { observe() {} },
    Image: class { naturalWidth = 500; naturalHeight = 800; set src(_) { this.onload(); } },
    setTimeout: cb => (timers.set(++next, cb), next),
    clearTimeout: id => timers.delete(id),
  };
  const load = installWallpaperMaterial(win, doc, { getBoundingClientRect: () => rect });
  load("daily.jpg");
  flush();
  assert.equal(samplePasses, 1);
  for (let i = 0; i < 10; ++i) listeners.get("scroll")();
  assert.equal(samplePasses, 1);
  assert.equal(timers.size, 1);
  flush();
  assert.equal(samplePasses, 1);
  flush();
  assert.equal(samplePasses, 2);
  assert.equal(timers.size, 0);
});
