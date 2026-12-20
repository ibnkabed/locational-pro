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

// ---------- a real database for the access tests (node:sqlite, shaped like D1) ----------
import worker from "../src/worker.js";
import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";

function d1() {
  const db = new DatabaseSync(":memory:");
  db.exec(fs.readFileSync(new URL("../schema.sql", import.meta.url), "utf8"));
  return { raw: db, prepare(sql) {
    let args = [];
    const st = { bind: (...a) => { args = a; return st; },
      first: async () => db.prepare(sql).get(...args) ?? null,
      run: async () => db.prepare(sql).run(...args),
      all: async () => ({ results: db.prepare(sql).all(...args) }) };
    return st;
  } };
}
const MACHINE = "a".repeat(64);
async function makeEnv() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const pkcs8 = Buffer.from(await crypto.subtle.exportKey("pkcs8", pair.privateKey)).toString("base64");
  return { LAUNCHED: "1", GUMROAD_PRODUCT_ID: "p", SIGNING_KEY: pkcs8, MIN_VERSION: "1.0.0", ADMIN_TOKEN: "admin-secret-123",
    DB: d1(), ASSETS: { fetch: async () => new Response("asset") } };
}
const post = (env, path, body, headers = {}) => worker.fetch(new Request("https://x.test" + path,
  { method: "POST", body: JSON.stringify(body), headers: { "cf-connecting-ip": "203.0.113.9", ...headers } }), env, {});
const adminCall = (env, body, token = "admin-secret-123") => post(env, "/api/admin", body, { authorization: "Bearer " + token });
const checkKey = async (env, key, machine = MACHINE) => (await post(env, "/api/check", { machine, key, version: "1.3.0" })).json();
import { keyHash } from "../src/ownerkeys.js";
const KEY = "0A1B2C3D-4E5F6071-8293A4B5-C6D7E8F9";

test("the admin door is closed without the secret", async () => {
  const env = await makeEnv();
  assert.equal((await adminCall(env, { action: "list" }, "wrong")).status, 404);
  assert.equal((await adminCall(env, { action: "list" }, "")).status, 404);
  assert.equal((await adminCall({ ...env, ADMIN_TOKEN: "" }, { action: "list" }, "")).status, 404);
});
test("an owner key opens Locational Pro like a subscription, on one PC", async () => {
  const env = await makeEnv();
  const hash = await keyHash("pro", KEY);
  assert.equal((await adminCall(env, { action: "add", product: "pro", key_hash: hash, days: 90, label: "friend" })).status, 200);
  const first = await checkKey(env, KEY.toLowerCase());
  assert.equal(first.ok, true);
  assert.equal(first.kind, "license");
  assert.equal((await checkKey(env, KEY, "b".repeat(64))).reason, "key_other_machine");
  const list = await (await adminCall(env, { action: "list" })).json();
  assert.equal(list.keys[0].bound, MACHINE);
  assert.deepEqual(list.events.map((e) => e.event).sort(), ["activated", "created"]);
});
test("revoke, restore, extend and expiry", async () => {
  const env = await makeEnv();
  const hash = await keyHash("pro", KEY);
  await adminCall(env, { action: "add", product: "pro", key_hash: hash, days: 1 });
  await adminCall(env, { action: "revoke", key_hash: hash });
  assert.equal((await checkKey(env, KEY)).reason, "sub_inactive");
  await adminCall(env, { action: "restore", key_hash: hash });
  assert.equal((await checkKey(env, KEY)).ok, true);
  env.DB.raw.prepare("UPDATE owner_keys SET expires_at = 1").run();
  assert.equal((await checkKey(env, KEY)).reason, "sub_inactive");
  await adminCall(env, { action: "extend", key_hash: hash, days: 30 });
  const row = env.DB.raw.prepare("SELECT expires_at FROM owner_keys").get();
  assert.ok(row.expires_at > Date.now() / 1000 + 29 * 86400);
  assert.equal((await checkKey(env, KEY)).ok, true);
});
test("a Phone owner key does not open Pro", async () => {
  const env = await makeEnv();
  await adminCall(env, { action: "add", product: "phone", key_hash: await keyHash("phone", KEY), days: 90 });
  await adminCall(env, { action: "add", product: "pro", key_hash: await keyHash("phone", KEY), days: 90 });  // refused: exists
  const saved = globalThis.fetch;
  globalThis.fetch = async () => new Response("", { status: 404 });       // Gumroad: unknown key
  try { assert.equal((await checkKey(env, KEY)).reason, "key_invalid"); } finally { globalThis.fetch = saved; }
});
test("wrong keys are limited to five an hour", async () => {
  const env = await makeEnv();
  const saved = globalThis.fetch;
  globalThis.fetch = async () => new Response("", { status: 404 });
  try {
    for (let i = 0; i < 5; i++) assert.equal((await checkKey(env, "WRONG-" + i)).reason, "key_invalid");
    assert.equal((await checkKey(env, "WRONG-6")).reason, "too_many_tries");
    assert.equal((await checkKey(env, "WRONG-7", "c".repeat(64))).reason, "too_many_tries");   // same address
  } finally { globalThis.fetch = saved; }
});
test("the phone app endpoints left Locational Pro", async () => {
  const env = await makeEnv();
  for (const path of ["/api/phone-app", "/api/phone-pass"]) assert.equal((await post(env, path, {})).status, 404, path);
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
  const env = await makeEnv();
  assert.equal((await worker.fetch(fromSA("/"), env, {})).status, 451);
  assert.equal((await worker.fetch(fromSA("/site-config.json"), env, {})).status, 200);
  assert.notEqual((await worker.fetch(fromSA("/img/icon.png"), env, {})).status, 451);
  const check = await worker.fetch(fromSA("/api/check", { method: "POST", body: JSON.stringify({ machine: MACHINE, version: "1.1.0" }) }), env, {});
  assert.notEqual((await check.json()).reason, "region");
});

// ---------- search engines: robots.txt names the sitemap, only after launch ----------
test("robots.txt points to the sitemap, and the sitemap lists the page", async () => {
  const get = (path, env) => worker.fetch(new Request("https://lp.test" + path), env, {});
  const robots = await (await get("/robots.txt", { LAUNCHED: "1" })).text();
  assert.match(robots, /Allow: \//);
  assert.match(robots, /Sitemap: https:\/\/lp\.test\/sitemap\.xml/);
  const map = await get("/sitemap.xml", { LAUNCHED: "1" });
  assert.equal(map.status, 200);
  assert.match(map.headers.get("content-type"), /xml/);
  assert.match(await map.text(), /<loc>https:\/\/lp\.test\/<\/loc>/);
  assert.match(await (await get("/robots.txt", {})).text(), /Disallow: \//);
});

test("the sitemap lists every guide, and each guide file exists", async () => {
  const { SITE_PAGES } = await import("../src/worker.js");
  const fs = await import("node:fs");
  const body = await (await worker.fetch(new Request("https://lp.test/sitemap.xml"), { LAUNCHED: "1" }, {})).text();
  for (const page of SITE_PAGES) {
    assert.match(body, new RegExp(`<loc>https://lp\\.test/${page}</loc>`));
    if (page) assert.ok(fs.existsSync(new URL(`../site/${page}.html`, import.meta.url)), page);
  }
});

test("the Google Search Console ownership file stays served, from every country", async () => {
  const reply = await worker.fetch(new Request("https://lp.test/google28a9a2a5be90bbb4.html", { cf: { country: "SA" } }), { LAUNCHED: "1" }, {});
  assert.equal(reply.status, 200);
  assert.equal(await reply.text(), "google-site-verification: google28a9a2a5be90bbb4.html");
});
