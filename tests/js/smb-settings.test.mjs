import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../../web/js/views/settings.js", import.meta.url), "utf8");
const handlers = src.slice(src.indexOf("function canAddSmb("), src.indexOf("function buildDom()"));

test("SMB settings require a trusted local desktop navigation", () => {
  let allowed = 0;
  const window = {
    chrome: { webview: {} }, navigator: { userActivation: { isActive: true } },
    location: { hostname: "127.0.0.1", pathname: "/" },
  };
  window.top = window;
  const document = { hasFocus: () => true, visibilityState: "visible" };
  let href = "about:blank#tvd-add-smb";
  const link = { getAttribute: () => href, setAttribute: (_, value) => { href = value; } };
  const ctx = { window, document, HOST_MODE: "desktop", activeLanguage: () => "ja" };
  vm.runInNewContext(handlers, ctx);
  assert.equal(ctx.canAddSmb("headless"), false);
  assert.equal(ctx.canAddSmb("desktop"), true);
  const click = (options = {}) => {
    let blocked = false;
    ctx.requestSmbPanel({ currentTarget: link, isTrusted: true, preventDefault() { blocked = true; }, ...options });
    if (!blocked) allowed++;
  };
  click({ isTrusted: false });
  click({ ctrlKey: true });
  for (const [obj, key, value] of [
    [window, "top", {}], [window, "chrome", undefined], [window.location, "hostname", "example.test"],
    [document, "hasFocus", () => false], [document, "visibilityState", "hidden"],
    [window.navigator.userActivation, "isActive", false], [ctx, "HOST_MODE", "headless"],
  ]) {
    const old = obj[key];
    obj[key] = value;
    click();
    obj[key] = old;
  }
  assert.equal(allowed, 0);
  assert.equal(href, "about:blank#tvd-add-smb");
  click();
  assert.equal(allowed, 1);
  assert.equal(href, "about:blank#tvd-add-smb/locale/ja/theme/dark");
  ctx.activeLanguage = () => "en";
  click();
  assert.equal(href, "about:blank#tvd-add-smb/locale/en/theme/dark");
  assert.match(src, /href: "about:blank#tvd-add-smb"/);
  assert.match(src, /"data-i18n": "settingsSmbAdvanced", onclick: requestSmbPanel/);
});

test("standard SMB uses host and share fields without rendering credentials", () => {
  const start = src.indexOf("  const storageList =");
  const end = src.indexOf("  root.append(storageCard);", start);
  const card = src.slice(start, end);
  assert.match(card, /id: "st-smb-host"/);
  assert.match(card, /id: "st-smb-path"/);
  assert.ok(card.includes(
    '"about:blank#tvd-add-smb/direct/" + encodeURIComponent(parsed.address)'));
  assert.ok(card.includes("data-i18n\": \"settingsSmbPolicy"));
  assert.ok(card.includes("settingsSmbAdvanced"));
  assert.ok(!card.includes('type: "password"'));
});

test("server and share accept separate input or a pasted UNC / SMB URL", async () => {
  const { parseSmbAddressInput: parse } =
    await import("../../web/js/views/settings.js");
  const slash = String.fromCharCode(92);
  const unc = slash + slash + ["fixture-nas", "media", "sub"].join(slash);
  assert.equal(parse("fixture-nas", "media/sub").address, unc);
  assert.equal(parse(unc, "").address, unc);
  assert.equal(parse("smb://fixture-nas/media/sub", "").address, unc);
  assert.equal(parse("", unc, true).address, unc);
  assert.equal(parse("192.168.1.10", "media").host, "192.168.1.10");
  for (const [host, share] of [
    ["host:444", "media"],
    ["user@host", "media"],
    ["300.0.0.1", "media"],
    ["host", "media/../private"],
    ["host", "media:stream"],
    ["host", ""],
  ]) {
    assert.equal(parse(host, share).address, "");
  }
});

test("SMB settings copy is present in all three languages", async () => {
  const { t } = await import("../../web/js/i18n.js");
  for (const key of [
    "settingsSmbHost", "settingsSmbPath", "settingsSmbConnect",
    "settingsSmbDirectNote", "settingsSmbPolicy", "settingsSmbAdvanced",
  ]) {
    for (const language of ["zh-CN", "en", "ja"]) {
      assert.equal(typeof t(key, language), "string");
      assert.ok(t(key, language).length > 0);
    }
  }
});


test("settings profile refresh rejects stale response after native manager closes", async () => {
  const source=src.slice(src.indexOf("let smbRefreshGeneration = 0;"),src.indexOf("export function parseSmbAddressInput"));
  const pending=[], rendered=[];
  const ctx={refs:{storageCard:{hidden:false}},HOST_MODE:"desktop",canAddSmb:()=>true,
    renderSmbProfiles:rows=>rendered.push(rows),window:{pywebview:{api:{get_settings:()=>new Promise(resolve=>pending.push(resolve))}}}};
  vm.runInNewContext(source,ctx);
  const a=ctx.refreshSmbProfiles(), b=ctx.refreshSmbProfiles();
  pending[1]({mode:"desktop",smb_profiles:[]});await b;
  pending[0]({mode:"desktop",smb_profiles:[{name:"stale"}]});await a;
  assert.deepEqual(rendered,[[]]);
  assert.match(src,/tg:smb_profiles_changed/);
});

test("SMB profile statuses use understandable labels in all three languages without exposing raw codes", async () => {
  const { smbProfilePresentation }=await import("../../web/js/views/settings.js");
  const states=["dfs_unsupported","flush_failed","read_failed","storage_error","encryption_failed","verified","unknown_private_code"];
  for(const language of ["zh-CN","en","ja"]){
    const rows=smbProfilePresentation(states.map(status=>({status,name:"fixture",checked:"invalid"})),language);
    assert.equal(rows.length,states.length);
    for(const row of rows){
      assert.ok(row.label.length>0);
      assert.doesNotMatch(row.label,/DFS|SHA-256|(?:^| )flush(?: |$)|unknown_private_code|vault/i);
      assert.equal(row.time,"");
    }
    assert.equal(rows.at(-1).state,"unavailable");
    assert.equal(rows[5].state,"verified");
    assert.match(rows[0].label,language==="zh-CN"?/实际服务器/:language==="en"?/actual server/:/実際のサーバー/);
  }
});

test("invalid saved profile rows and dates cannot break settings rendering", async () => {
  const { smbProfilePresentation }=await import("../../web/js/views/settings.js");
  const actual=smbProfilePresentation([null,undefined,42,[],{name:42,status:{},checked:"not a date"},{name:"NAS",status:"verified",checked:"2026-12-25T00:00:00Z"}],"en");
  assert.equal(actual.length,2);
  assert.deepEqual(actual[0],{state:"unavailable",name:"SMB",label:"Connection unavailable",time:""});
  assert.equal(actual[1].state,"verified");assert.ok(actual[1].time);
});
