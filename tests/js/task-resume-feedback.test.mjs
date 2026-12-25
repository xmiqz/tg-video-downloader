import test from "node:test";
import assert from "node:assert/strict";
import { setLanguage } from "../../web/js/i18n.js";
// These fixtures assert the Chinese strings, not the host OS locale.
test.beforeEach(() => setLanguage("zh-CN"));
test.afterEach(() => setLanguage("system"));
import { classifyResumeAck, resumeButton, resumeRequestError } from "../../web/js/views/tasks.js";

test("unknown resume result keeps guidance distinct from a rejected or started task", () => {
  const timeout = resumeRequestError({ code: "timeout" });
  const network = resumeRequestError({ code: "network_error", message: "raw private error" });
  const generic = resumeRequestError(new Error("raw private error"));
  assert.match(timeout, /\u4e0b\u8f7d\u4e2d/);
  assert.match(network, /\u7f51\u7edc/);
  assert.doesNotMatch(generic + network, /raw private error/);
  assert.notEqual(timeout, network);
  assert.notEqual(generic, network);
  assert.deepEqual(classifyResumeAck({ok:true}), {kind:"ok"});
  assert.deepEqual(classifyResumeAck({ok:false, error:"\u5df2\u5728\u4e0b\u8f7d"}), {kind:"already"});
  assert.deepEqual(classifyResumeAck({ok:false, error:"Cannot start"}), {kind:"error", error:"Cannot start"});
});

test("failed-only and pending task details keep distinct actions", () => {
  assert.equal(resumeButton({pending:1, failed:1}).text, "\u7ee7\u7eed\u4e0b\u8f7d");
  assert.equal(resumeButton({pending:0, failed:1}).text, "\u91cd\u8bd5\u5931\u8d25");
  assert.equal(resumeButton({pending:0, failed:0}).disabled, true);
});
