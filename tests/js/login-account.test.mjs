import test from "node:test";
import assert from "node:assert/strict";
import { accountIdentity } from "../../web/js/views/login.js";

test("normal public handle is useful without exposing the supplied phone", () => {
  assert.deepEqual(accountIdentity({ name: "海边", username: "@demo_user", phone: "+12025550134" }), {
    name: "海边", avatar: "海", identifier: "@demo_user", accessible: "",
  });
});

test("phone fallback only reveals the final four digits and offers readable alternate text", () => {
  const identity = accountIdentity({ name: "测试账号", phone: "＋１ (２０２) ５５５-０１３４" });
  assert.equal(identity.identifier, "•••• 0134");
  assert.equal(identity.accessible, "手机号尾号 0134");
  assert.doesNotMatch(JSON.stringify(identity), /202|555/);
});

test("a phone-like display name or handle is masked; short data isn't revealed", () => {
  assert.deepEqual(accountIdentity({ name: "+12025550134" }), {
    name: "Telegram 用户", avatar: "TG", identifier: "•••• 0134", accessible: "手机号尾号 0134",
  });
  assert.equal(accountIdentity({ username: "12025550134" }).identifier, "•••• 0134");
  assert.equal(accountIdentity({ phone: "1234" }).identifier, "已隐藏");
  assert.equal(accountIdentity({}).identifier, "");
  assert.equal(accountIdentity({ name: "🌊 海边" }).avatar, "🌊");
});
