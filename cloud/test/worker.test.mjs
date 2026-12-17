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

// ---------- the Locational phone app: subscribers only ----------
import worker from "../src/worker.js";

const MACHINE = "a".repeat(64);
async function phoneEnv(row) {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const pkcs8 = Buffer.from(await crypto.subtle.exportKey("pkcs8", pair.privateKey)).toString("base64");
  const files = { "/_apps/ipa.000.part": "IPA-", "/_apps/ipa.001.part": "BYTES",
    "/_apps/manifest.json": JSON.stringify({ "Locational.ipa": { size: 9, sha256: "ff".repeat(32), parts: ["ipa.000.part", "ipa.001.part"] } }) };
  const statement = { bind: () => statement, first: async () => row, run: async () => ({}), all: async () => ({ results: [] }) };
  return {
    LAUNCHED: "1", GUMROAD_PRODUCT_ID: "p", SIGNING_KEY: pkcs8, MIN_VERSION: "1.0.0",
    DB: { prepare: () => statement },
    ASSETS: { fetch: async (req) => {
      const body = files[new URL(req.url).pathname];
      return body === undefined ? new Response("no", { status: 404 }) : new Response(body);
    } },
  };
}
const ask = (env, body) => worker.fetch(new Request("https://x.test/api/phone-app", { method: "POST", body: JSON.stringify(body) }), env, {});

test("the phone app needs a license key", async () => {
  const reply = await ask(await phoneEnv(null), { machine: MACHINE, platform: "ios", version: "1.1.0" });
  assert.equal(reply.status, 402);
  assert.equal((await reply.json()).reason, "license_needed");
});
test("an active license gets the iPhone app with its checksum", async () => {
  const now = Math.floor(Date.now() / 1000);
  const env = await phoneEnv({ machine: MACHINE, verified_at: now, active: 1 });
  const reply = await ask(env, { machine: MACHINE, key: "KEY-1", platform: "ios", version: "1.1.0" });
  assert.equal(reply.status, 200);
  assert.equal(await reply.text(), "IPA-BYTES");
  assert.equal(reply.headers.get("x-checksum-sha256"), "ff".repeat(32));
});
test("a key bound to another PC gets nothing", async () => {
  const env = await phoneEnv({ machine: "b".repeat(64), verified_at: 0, active: 1 });
  const reply = await ask(env, { machine: MACHINE, key: "KEY-1", platform: "ios", version: "1.1.0" });
  assert.equal(reply.status, 402);
  assert.equal((await reply.json()).reason, "key_other_machine");
});
test("an app not uploaded yet is reported, and the hidden folder is never public", async () => {
  const now = Math.floor(Date.now() / 1000);
  const env = await phoneEnv({ machine: MACHINE, verified_at: now, active: 1 });
  const reply = await ask(env, { machine: MACHINE, key: "KEY-1", platform: "android", version: "1.1.0" });
  assert.equal((await reply.json()).reason, "not_ready");
  const open = await worker.fetch(new Request("https://x.test/_apps/ipa.000.part"), env, {});
  assert.equal(open.status, 404);
});

// ---------- the phone app's pass ----------
import { PHONE_PASS_S, readPass } from "../src/worker.js";

const askPass = (env, body) => worker.fetch(new Request("https://x.test/api/phone-pass", { method: "POST", body: JSON.stringify(body) }), env, {});

test("a license gets a phone pass that hides the key, and the app renews it alone", async () => {
  const now = Math.floor(Date.now() / 1000);
  const env = await phoneEnv({ machine: MACHINE, verified_at: now, active: 1 });
  const first = await (await askPass(env, { machine: MACHINE, key: "KEY-SECRET-1", platform: "android", version: "1.2.0" })).json();
  assert.equal(first.ok, true);
  assert.ok(first.exp - first.now === PHONE_PASS_S);
  assert.ok(!Buffer.from(first.pass.split(".")[0], "base64url").toString().includes("KEY-SECRET-1"));
  const payload = await readPass(env, first.pass);
  assert.equal(payload.p, "android");
  assert.equal(payload.m, MACHINE);
  const again = await (await askPass(env, { pass: first.pass })).json();
  assert.equal(again.ok, true);
  assert.equal((await readPass(env, again.pass)).p, "android");
});
test("a forged or altered pass is refused", async () => {
  const env = await phoneEnv({ machine: MACHINE, verified_at: Math.floor(Date.now() / 1000), active: 1 });
  const { pass } = await (await askPass(env, { machine: MACHINE, key: "K", platform: "ios", version: "1.2.0" })).json();
  const [body, sig] = pass.split(".");
  const altered = Buffer.from(JSON.stringify({ ...JSON.parse(Buffer.from(body, "base64url")), exp: 9e9 })).toString("base64url");
  const reply = await askPass(env, { pass: altered + "." + sig });
  assert.equal(reply.status, 401);
  const other = await phoneEnv(null);                // signed by another key
  assert.equal((await askPass(other, { pass })).status, 401);
});
test("when the subscription ends the pass is not renewed", async () => {
  const now = Math.floor(Date.now() / 1000);
  const row = { machine: MACHINE, verified_at: now, active: 1 };
  const env = await phoneEnv(row);
  const { pass } = await (await askPass(env, { machine: MACHINE, key: "K", platform: "android", version: "1.2.0" })).json();
  row.verified_at = 0;                                // the cache is old: Gumroad is asked again
  const saved = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify(purchase({ subscription_ended_at: "2020-01-01T00:00:00Z" })));
  try {
    const reply = await askPass(env, { pass });
    assert.equal(reply.status, 402);
    assert.equal((await reply.json()).reason, "sub_inactive");
  } finally {
    globalThis.fetch = saved;
  }
});
test("a phone pass needs a license key, not the trial", async () => {
  const reply = await askPass(await phoneEnv(null), { machine: MACHINE, platform: "ios", version: "1.2.0" });
  assert.equal(reply.status, 402);
  assert.equal((await reply.json()).reason, "license_needed");
});

// ---------- Saudi Arabia: only the page is refused (owner, 2026-12-17) ----------
import { isPage } from "../src/worker.js";

const fromSA = (path, init) => {
  const req = new Request("https://x.test" + path, init);
  Object.defineProperty(req, "cf", { value: { country: "SA" } });
  return req;
};
test("only the page is a page", () => {
  for (const p of ["/", "/index.html", "/pricing", "/404.html"]) assert.equal(isPage(p), true, p);
  for (const p of ["/download/LocationalPro-Setup.exe", "/video/demo.mp4", "/img/icon.png", "/site-config.json"]) assert.equal(isPage(p), false, p);
});
test("from Saudi Arabia the page is refused, nothing else", async () => {
  const env = await phoneEnv(null);
  assert.equal((await worker.fetch(fromSA("/"), env, {})).status, 451);
  assert.equal((await worker.fetch(fromSA("/site-config.json"), env, {})).status, 200);
  assert.notEqual((await worker.fetch(fromSA("/img/icon.png"), env, {})).status, 451);
  const check = await worker.fetch(fromSA("/api/check", { method: "POST", body: JSON.stringify({ machine: MACHINE, version: "1.1.0" }) }), env, {});
  assert.notEqual((await check.json()).reason, "region");
  const app = await worker.fetch(fromSA("/api/phone-app", { method: "POST", body: JSON.stringify({ machine: MACHINE, platform: "ios", version: "1.1.0" }) }), env, {});
  assert.equal((await app.json()).reason, "license_needed");
});
