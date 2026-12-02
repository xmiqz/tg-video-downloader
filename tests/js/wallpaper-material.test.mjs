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
