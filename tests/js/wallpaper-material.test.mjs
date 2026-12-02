import test from "node:test";
import assert from "node:assert/strict";
import { coverPoint, wallpaperGlass } from "../../web/js/wallpaper-material.js";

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
