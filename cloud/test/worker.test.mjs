import assert from "node:assert/strict";
import test from "node:test";
import { purchaseProblem, versionBelow } from "../src/worker.js";

const now = Date.parse("2026-12-07T00:00:00Z") / 1000;
const purchase = (extra = {}) => ({ success: true, purchase: { refunded: false, chargebacked: false, disputed: false,
  subscription_ended_at: null, subscription_cancelled_at: null, subscription_failed_at: null, ...extra } });

test("an active membership gives access", () => assert.equal(purchaseProblem(purchase(), now), ""));
test("an unknown key is invalid", () => {
  assert.equal(purchaseProblem({ success: false }, now), "key_invalid");
  assert.equal(purchaseProblem(null, now), "key_invalid");
});
test("refunds and disputes end access", () => {
  for (const extra of [{ refunded: true }, { chargebacked: true }, { disputed: true }]) {
    assert.equal(purchaseProblem(purchase(extra), now), "sub_inactive");
  }
});
test("a membership works until its end date, whatever ended it", () => {
  for (const field of ["subscription_ended_at", "subscription_cancelled_at", "subscription_failed_at"]) {
    assert.equal(purchaseProblem(purchase({ [field]: "2026-12-20T00:00:00Z" }), now), "", field + " in the future");
    assert.equal(purchaseProblem(purchase({ [field]: "2026-12-06T00:00:00Z" }), now), "sub_inactive", field + " in the past");
    assert.equal(purchaseProblem(purchase({ [field]: "not a date" }), now), "sub_inactive", field + " unreadable");
  }
});
test("version comparison", () => {
  assert.equal(versionBelow("0.9.9", "1.0.0"), true);
  assert.equal(versionBelow("1.0.0", "1.0.0"), false);
  assert.equal(versionBelow("1.2", "1.10.0"), true);
  assert.equal(versionBelow(undefined, "1.0.0"), true);
});
