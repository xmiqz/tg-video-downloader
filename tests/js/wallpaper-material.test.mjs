import test from "node:test";
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { coverPoint, wallpaperGlass, wallpaperFrostSize } from "../../web/js/wallpaper-material.js";

test("cover projection samples the visible centered crop in portrait", () => {
  const [x, y] = coverPoint(195, 422, 390, 844, 1920, 1080);
  assert.ok(Math.abs(x-.5)<1e-9 && Math.abs(y-.5)<1e-9);
  const [edge] = coverPoint(0, 0, 390, 844, 1920, 1080);
  assert.ok(edge > .35);
});
test("tints respond in opposite directions for light and dark ink", () => {
  const dark = [[16, 18, 19]], bright = [[240, 242, 245]];
  assert.ok(wallpaperGlass(dark,false).alpha < wallpaperGlass(bright,false).alpha);
  assert.ok(wallpaperGlass(bright,true).alpha < wallpaperGlass(dark,true).alpha);
  assert.ok(wallpaperGlass(dark,false).alpha < .5);
  assert.ok(wallpaperGlass(bright,true).alpha < .5);
});
test("neutral floors retain transparency and a tint inherits photo hue", () => {
  const warm = wallpaperGlass([[150, 89, 36]],true);
  const cool = wallpaperGlass([[41, 95, 189]],true);
  assert.ok(warm.color[0] > warm.color[2]);
  assert.ok(cool.color[2] > cool.color[0]);
  assert.ok(warm.alpha <= .89 && cool.alpha <= .89);
  assert.equal(wallpaperGlass([],true),null);
});


test("the real New Download panel participates in desktop glass adaptation", () => {
  const material = readFileSync(new URL("../../web/js/wallpaper-material.js", import.meta.url), "utf8");
  const styles = readFileSync(new URL("../../web/css/glass-system.css", import.meta.url), "utf8");
  const view = readFileSync(new URL("../../web/js/views/new.js", import.meta.url), "utf8");
  assert.match(view, /wiz1\.append\(card\.el\)/);
  assert.match(material, /\.nw-wiz > \.u-card/);
  assert.match(styles, /@media \(min-width: 640px\) \{[\s\S]*?\.nw-wiz > \.u-card[\s\S]*?--bright-glass-hue/);
  assert.match(styles, /prefers-reduced-transparency: reduce\)[\s\S]*?\.nw-wiz > \.u-card/);
});

test("bright segments use one modern and legacy recipe without a focus-like ring", () => {
  const css = readFileSync(new URL("../../web/css/glass-system.css", import.meta.url), "utf8");
  const light = css.slice(css.indexOf("In light appearances a blue outer stroke"));
  assert.match(light, /\[data-theme="light"\].*\[data-lum="bright"\]/);
  assert.match(light, /:is\(\.u-seg-thumb, \.seg-thumb\)\s*\{[^}]*backdrop-filter: none/);
  assert.doesNotMatch(light, /--color-primary|0 0 0 1px/);
  assert.match(light, /:focus-visible\s*\{[^}]*outline: 2px/);
});

test("static settings frost preserves both source axes with bounded pixel memory", () => {
  assert.deepEqual(wallpaperFrostSize(3840, 2160), [240, 135]);
  assert.deepEqual(wallpaperFrostSize(2160, 3840), [135, 240]);
  assert.deepEqual(wallpaperFrostSize(100, 91), [100, 91]);
  assert.equal(wallpaperFrostSize(0, 100), null);
  assert.deepEqual(wallpaperFrostSize(16384, 1), [240, 1]);
});

test("wallpaper tone never flips on duplicate status or missing luminance", async () => {
  const { createWallpaperTone, wallpaperTone } = await import("../../web/js/wallpaper-material.js");
  const paints=[], pending=[];
  const tone=createWallpaperTone({paint:t=>paints.push(t),decode:(url,done)=>pending.push({url,done})});
  for (const invalid of [null,undefined,"",false,"180",-1,256,NaN]) assert.equal(wallpaperTone(invalid),null);
  tone.select("/wallpaper/snow.jpg",180);
  tone.select("/wallpaper/snow.jpg",null);
  tone.select("/wallpaper/snow.jpg",undefined);
  tone.select("/wallpaper/snow.jpg",120);
  assert.deepEqual(paints,["bright","bright","bright","bright"]);
  assert.equal(pending.length,0);
  tone.select("/wallpaper/night.jpg",null);
  tone.select("/wallpaper/night.jpg",null);
  assert.equal(pending.length,1);
  tone.select("/wallpaper/snow2.jpg",200);
  pending[0].done(25);
  assert.equal(paints.at(-1),"bright");
  tone.select("/wallpaper/dark2.jpg",null);
  pending[1].done(25);
  assert.equal(paints.at(-1),"dark");
  tone.select("/wallpaper/dark2.jpg",null);
  assert.equal(paints.at(-1),"dark");
  assert.equal(pending.length,2);
  tone.select("/wallpaper/stale.jpg",null);
  tone.reset();
  pending[2].done(210);
  assert.equal(paints.at(-1),null);
});

test("settings refresh does not discard luminance metadata or clear same-material tone", () => {
  const src=readFileSync(new URL("../../web/js/views/settings.js",import.meta.url),"utf8");
  const router=readFileSync(new URL("../../web/js/router.js",import.meta.url),"utf8");
  assert.match(src,/if \(cur\.file\) setWallpaperImage\(cur\.file, cur\.lum\)/);
  for(const code of [src,router]) assert.match(code,/if \(!sameMaterial\) (?:doc|document)\.documentElement\.removeAttribute\("data-lum"\)/);
});
