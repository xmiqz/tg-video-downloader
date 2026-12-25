import test from "node:test";
import assert from "node:assert/strict";
import { stageViewportProfile, stageEffectsReduced, setStageEffectsReduced } from "../../web/js/stage-preferences.js";

test("stage visual preferences are independent across both layout breakpoints", () => {
  assert.deepEqual([320,639,640,1023,1024,1440].map(stageViewportProfile),
    ["mobile","mobile","tablet","tablet","desktop","desktop"]);
  assert.equal(stageEffectsReduced("mobile"), false);
  assert.equal(stageEffectsReduced("tablet"), false);
  assert.equal(stageEffectsReduced("desktop"), false);
  setStageEffectsReduced("mobile", true);
  assert.equal(stageEffectsReduced(stageViewportProfile(390)), true);
  assert.equal(stageEffectsReduced(stageViewportProfile(800)), false);
  assert.equal(stageEffectsReduced(stageViewportProfile(1440)), false);
  setStageEffectsReduced("desktop", true);
  setStageEffectsReduced("mobile", false);
  assert.equal(stageEffectsReduced("desktop"), true);
  assert.equal(stageEffectsReduced("tablet"), false);
  assert.equal(stageEffectsReduced("mobile"), false);
});
