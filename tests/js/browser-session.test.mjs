import test from "node:test";
import assert from "node:assert/strict";
import { hasBrowserSession, logoutBrowser } from "../../web/js/browser-session.js";

test("only authenticated browser administrators get browser logout", () => {
  const web = {ok:true, auth_required:true, authenticated:true, desktop:false};
  assert.equal(hasBrowserSession(web), true);
  assert.equal(hasBrowserSession({...web, desktop:true}), false);
  assert.equal(hasBrowserSession({...web, auth_required:false}), false);
  assert.equal(hasBrowserSession({...web, authenticated:false}), false);
  assert.equal(hasBrowserSession(null), false);
});

test("browser logout uses only the cookie endpoint and redirects on acknowledgement", async () => {
  const calls = [];
  await logoutBrowser({
    send: async (url, opts) => {
      calls.push([url, opts.method, opts.credentials]);
      return {ok:true, json:async () => ({ok:true})};
    },
    redirect: url => calls.push(url),
  });
  assert.deepEqual(calls, [["/auth/logout", "POST", "same-origin"], "/login"]);
});

test("a refused or unreachable browser logout never pretends it succeeded", async () => {
  const redirect = () => assert.fail("must not redirect on logout failure");
  await assert.rejects(logoutBrowser({send:async () => ({ok:false}), redirect}));
  await assert.rejects(logoutBrowser({send:async () => ({ok:true, json:async () => ({ok:false})}), redirect}));
  await assert.rejects(logoutBrowser({send:async () => { throw Error("offline"); }, redirect}));
});
