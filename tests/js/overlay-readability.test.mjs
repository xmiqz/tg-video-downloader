import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
test("body-portaled dialogs do not inherit the browser default text color", () => {
  const css=readFileSync(new URL("../../web/css/ui.css",import.meta.url),"utf8");
  assert.match(css,/\.u-overlay-panel\s*\{[^}]*color:\s*var\(--color-text\)/);
});

test("popup reveal reuses navigation timing and supports directional anchoring and reduced motion", () => {
  const css=readFileSync(new URL("../../web/css/tokens.css",import.meta.url),"utf8");
  for (const edge of ["to right","to top","to left"]) assert.ok(css.includes("--tvd-pop-direction: "+edge));
  assert.match(css,/--tvd-pop-reveal var\(--nav-wipe-in\)/);
  assert.match(css,/--tvd-pop-reveal var\(--nav-wipe-out\)/);
  assert.match(css,/prefers-reduced-motion:reduce[\s\S]*mask-image:none !important/);
});

test("the mask enhancement keeps the trigger-origin modal on its existing origin path", () => {
  const css=readFileSync(new URL("../../web/css/tokens.css",import.meta.url),"utf8");
  const ui=readFileSync(new URL("../../web/css/ui.css",import.meta.url),"utf8");
  assert.ok(css.includes('not([data-origin="trigger"][data-form="modal"])'));
  assert.match(ui,/transform-origin:\s*var\(--u-overlay-origin-x/);
});
