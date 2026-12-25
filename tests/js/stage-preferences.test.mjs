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

test("a rejected write retains the current tab's choice rather than the stale stored value", async () => {
  const old = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const data = new Map([["tgdl.active.stage.simplified.mobile","1"]]);
  Object.defineProperty(globalThis, "localStorage", {configurable:true, value:{
    getItem: k => data.get(k) ?? null,
    setItem: () => { throw Error("storage unavailable"); },
  }});
  try {
    const p = await import("../../web/js/stage-preferences.js?rejected-write");
    assert.equal(p.stageEffectsReduced("mobile"),true);
    p.setStageEffectsReduced("mobile",false);
    assert.equal(p.stageEffectsReduced("mobile"),false);
    assert.equal(p.stageEffectsReduced("tablet"),false);
    assert.equal(data.get("tgdl.active.stage.simplified.mobile"),"1");
  } finally {
    if(old) Object.defineProperty(globalThis,"localStorage",old);
    else delete globalThis.localStorage;
  }
});

test("successful storage writes persist and later storage values are observed", async () => {
  const old = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const data = new Map([["tgdl.active.stage.simplified","1"]]);
  Object.defineProperty(globalThis, "localStorage", {configurable:true, value:{
    getItem: k => data.get(k) ?? null,
    setItem: (k,v) => data.set(k,v),
  }});
  try {
    const p = await import("../../web/js/stage-preferences.js?successful-write");
    assert.equal(p.stageEffectsReduced("mobile"),true);
    p.setStageEffectsReduced("mobile",false);
    assert.equal(data.get("tgdl.active.stage.simplified.mobile"),"0");
    assert.equal(p.stageEffectsReduced("mobile"),false);
    assert.equal(p.stageEffectsReduced("tablet"),true);
    data.set("tgdl.active.stage.simplified.mobile","1");
    assert.equal(p.stageEffectsReduced("mobile"),true);
  } finally {
    if(old) Object.defineProperty(globalThis,"localStorage",old);
    else delete globalThis.localStorage;
  }
});

test("last successfully persisted value survives a later storage read failure", async () => {
  const old = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const data = new Map();let readable = true;
  Object.defineProperty(globalThis, "localStorage", {configurable:true,value:{
    getItem:k=>{if(!readable)throw Error("storage blocked");return data.get(k)??null;},
    setItem:(k,v)=>data.set(k,v),
  }});
  try {
    const p=await import("../../web/js/stage-preferences.js?later-read-failure");
    p.setStageEffectsReduced("mobile",true);
    assert.equal(p.stageEffectsReduced("mobile"),true);
    readable=false;
    assert.equal(p.stageEffectsReduced("mobile"),true);
    assert.equal(p.stageEffectsReduced("tablet"),false);
    readable=true;data.set("tgdl.active.stage.simplified.mobile","0");
    assert.equal(p.stageEffectsReduced("mobile"),false);
  } finally {
    if(old) Object.defineProperty(globalThis,"localStorage",old);
    else delete globalThis.localStorage;
  }
});
