// Per-layout, browser-local preference. Never changes server transfers.
const STAGE_SIMPLIFIED_KEY = "tgdl.active.stage.simplified";
const profiles = new Set(["mobile", "tablet", "desktop"]);
const fallback = new Map();

export function stageViewportProfile(width) {
  return width < 640 ? "mobile" : width < 1024 ? "tablet" : "desktop";
}

function keyFor(profile) {
  if (!profiles.has(profile)) throw new TypeError("Unknown stage profile");
  return STAGE_SIMPLIFIED_KEY + "." + profile;
}

export function stageEffectsReduced(profile) {
  const key = keyFor(profile);
  try {
    const value = globalThis.localStorage?.getItem(key);
    if (value === "1" || value === "0") return value === "1";
    if (!fallback.has(profile)) return globalThis.localStorage?.getItem(STAGE_SIMPLIFIED_KEY) === "1";
  } catch (e) { /* storage may be disabled */ }
  return fallback.get(profile) === true;
}

export function setStageEffectsReduced(profile, value) {
  const key = keyFor(profile);
  const reduced = value === true;
  fallback.set(profile, reduced);
  try { globalThis.localStorage?.setItem(key, reduced ? "1" : "0"); }
  catch (e) { /* keep the current tab's preference */ }
}
