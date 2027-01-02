// Per-layout, browser-local preference. Never changes server transfers.
const STAGE_SIMPLIFIED_KEY = "tgdl.active.stage.simplified";
const profiles = new Set(["mobile", "tablet", "desktop"]);
const fallback = new Map();
const override = new Set();

export function stageViewportProfile(width) {
  return width < 640 ? "mobile" : width < 1024 ? "tablet" : "desktop";
}

function keyFor(profile) {
  if (!profiles.has(profile)) throw new TypeError("Unknown stage profile");
  return STAGE_SIMPLIFIED_KEY + "." + profile;
}

export function stageEffectsReduced(profile) {
  const key = keyFor(profile);
  // Failed writes keep an explicit in-tab override. Successful writes release
  // the override so persisted changes in another tab remain observable. Keep
  // the last observed preference if a later storage read becomes unavailable.
  if (override.has(profile)) return fallback.get(profile) === true;
  try {
    const storage = globalThis.localStorage;
    if (storage) {
      const value = storage.getItem(key);
      const reduced = (value === "1" || value === "0") ? value === "1" : storage.getItem(STAGE_SIMPLIFIED_KEY) === "1";
      fallback.set(profile, reduced);
      return reduced;
    }
  } catch (e) { /* storage may be disabled */ }
  return fallback.get(profile) === true;
}

export function setStageEffectsReduced(profile, value) {
  const key = keyFor(profile);
  const reduced = value === true;
  fallback.set(profile, reduced);
  override.add(profile);
  try {
    const storage = globalThis.localStorage;
    if (storage) {
      storage.setItem(key, reduced ? "1" : "0");
      override.delete(profile);
    }
  } catch (e) { /* keep the current tab's preference */ }
}
