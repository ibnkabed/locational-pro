// Locational Pro service: the site, the download, and the access API the app talks to.
//
// Access: the app sends its PC id (a hash), its license key if it has one, and the hash of the
// paired phone (iPhone or Android). The answer is a short-lived signed token (Ed25519), or the reason it was refused.
//  - Trial: one hour, counted here, tied to the PC and to the phone, started on the app's request
//    once a phone is paired.
//  - License: a Gumroad license key of the monthly membership, bound to the first PC that uses it.
// Region: requests from the blocked countries are refused everywhere (site, download, video, API).
// Before launch the site answers only to the preview link; the API stays up for the test builds.

const TRIAL_S = 3600;
const TOKEN_S = 900;
const VERIFY_CACHE_S = 600;
const BLOCKED = new Set(["SA"]);
const BLOCKED_BUYER_COUNTRIES = new Set(["saudi arabia", "sa"]);

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});
const text = (body, status = 200, headers = {}) => new Response(body, { status, headers: { "content-type": "text/plain; charset=utf-8", ...headers } });
const b64u = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
const sha256 = async (value) => hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
const isHash = (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const list = (value) => new Set(String(value || "").split(",").map((v) => v.trim()).filter(Boolean));

export function versionBelow(version, minimum) {
  const a = String(version || "0").split(".").map((n) => parseInt(n, 10) || 0);
  const b = String(minimum || "0").split(".").map((n) => parseInt(n, 10) || 0);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    if ((a[i] || 0) !== (b[i] || 0)) return (a[i] || 0) < (b[i] || 0);
  }
  return false;
}

function cookie(request, name) {
  const found = (request.headers.get("cookie") || "").split(/;\s*/).find((c) => c.startsWith(name + "="));
  return found ? decodeURIComponent(found.slice(name.length + 1)) : "";
}

function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length || !a.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

async function sign(env, payload) {
  const key = await crypto.subtle.importKey("pkcs8", Uint8Array.from(atob(env.SIGNING_KEY), (c) => c.charCodeAt(0)),
    { name: "Ed25519" }, false, ["sign"]);
  const body = b64u(new TextEncoder().encode(JSON.stringify(payload)));
  return body + "." + b64u(await crypto.subtle.sign("Ed25519", key, new TextEncoder().encode(body)));
}

// ---------- Gumroad ----------
// The reason a purchase gives no access, or "" when it does.
export function purchaseProblem(reply, now) {
  if (!reply || reply.success !== true || !reply.purchase) return "key_invalid";
  const p = reply.purchase;
  if (p.refunded || p.chargebacked || p.disputed) return "sub_inactive";
  // Gumroad sets these three to the date the membership ends (not the date it was cancelled),
  // and back to null when it is renewed or restarted: access runs until that date.
  for (const field of ["subscription_ended_at", "subscription_cancelled_at", "subscription_failed_at"]) {
    if (p[field] && !(Date.parse(p[field]) > now * 1000)) return "sub_inactive";
  }
  return "";
}

async function gumroadVerify(env, key) {
  const form = new URLSearchParams({ product_id: env.GUMROAD_PRODUCT_ID, license_key: key, increment_uses_count: "false" });
  const reply = await fetch("https://api.gumroad.com/v2/licenses/verify", { method: "POST", body: form });
  if (reply.status === 404) return { success: false };
  if (!reply.ok) throw new Error("gumroad " + reply.status);
  return reply.json();
}

// ---------- access ----------
async function grant(env, machine, kind, now, extra = {}) {
  const exp = Math.min(now + TOKEN_S, extra.trial_end || Infinity);
  return json({ ok: true, kind, token: await sign(env, { m: machine, k: kind, exp, iat: now }), now, exp,
    buy_url: env.BUY_URL || "", ...extra });
}
const refuse = (env, reason, status = 200) => json({ ok: false, reason, buy_url: env.BUY_URL || "", now: Math.floor(Date.now() / 1000) }, status);

async function licenseAccess(env, machine, key, now, buyerRegionExempt) {
  if (!env.GUMROAD_PRODUCT_ID) return refuse(env, "key_invalid");
  const keyHash = await sha256("lpro-key:" + key);
  let row = await env.DB.prepare("SELECT machine, verified_at, active FROM licenses WHERE key_hash = ?").bind(keyHash).first();
  if (row && row.machine !== machine) return refuse(env, "key_other_machine");
  if (!(row && row.active && now - row.verified_at < VERIFY_CACHE_S)) {
    let reply;
    try {
      reply = await gumroadVerify(env, key);
    } catch (error) {
      // Gumroad is unreachable: a key verified lately keeps working for a day, others wait.
      if (row && row.active && now - row.verified_at < 86400) return grant(env, machine, "license", now);
      return refuse(env, "offline", 503);
    }
    const problem = purchaseProblem(reply, now);
    if (problem) {
      if (row) await env.DB.prepare("UPDATE licenses SET active = 0, verified_at = ? WHERE key_hash = ?").bind(now, keyHash).run();
      return refuse(env, problem);
    }
    const country = String(reply.purchase.ip_country || "").toLowerCase();
    if (BLOCKED_BUYER_COUNTRIES.has(country) && !buyerRegionExempt) return refuse(env, "region", 403);
    await env.DB.prepare("INSERT OR IGNORE INTO licenses (key_hash, machine, first_at, verified_at, active) VALUES (?, ?, ?, ?, 1)")
      .bind(keyHash, machine, now, now).run();
    row = await env.DB.prepare("SELECT machine FROM licenses WHERE key_hash = ?").bind(keyHash).first();
    if (!row || row.machine !== machine) return refuse(env, "key_other_machine");   // lost a race for the key
    await env.DB.prepare("UPDATE licenses SET active = 1, verified_at = ? WHERE key_hash = ?").bind(now, keyHash).run();
  }
  return grant(env, machine, "license", now);
}

async function trialAccess(env, machine, phone, startTrial, now) {
  const rows = (await env.DB.prepare("SELECT started FROM trials WHERE machine = ?1 OR (?2 != '' AND phone = ?2) ORDER BY started ASC LIMIT 1")
    .bind(machine, phone).all()).results;
  let started = rows.length ? rows[0].started : null;
  if (started === null) {
    if (!startTrial || !isHash(phone)) return refuse(env, "trial_ready");
    await env.DB.prepare("INSERT OR IGNORE INTO trials (machine, phone, started) VALUES (?, ?, ?)").bind(machine, phone, now).run();
    started = (await env.DB.prepare("SELECT started FROM trials WHERE machine = ?").bind(machine).first()).started;
  }
  const trialEnd = started + TRIAL_S;
  if (now >= trialEnd) return refuse(env, "trial_over");
  return grant(env, machine, "trial", now, { trial_end: trialEnd });
}

async function check(request, env) {
  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_request" }, 400); }
  const machine = body.machine, now = Math.floor(Date.now() / 1000);
  if (!isHash(machine)) return json({ ok: false, reason: "bad_request" }, 400);
  const exempt = list(env.ALLOW_MACHINES).has(machine);
  if (BLOCKED.has(request.cf?.country) && !exempt) return refuse(env, "region", 403);
  if (versionBelow(body.version, env.MIN_VERSION)) return refuse(env, "update_required");
  const key = typeof body.key === "string" ? body.key.trim() : "";
  if (key) {
    if (key.length > 100) return refuse(env, "key_invalid");
    return licenseAccess(env, machine, key, now, exempt);
  }
  return trialAccess(env, machine, typeof body.phone === "string" ? body.phone : "", body.start_trial === true, now);
}

// ---------- the Locational phone app ----------
// Subscribers only: the request carries the same PC id and license key as /api/check; with an active license the
// app's file is streamed from the site's hidden /_apps/ folder (never served to the public).
const PHONE_APPS = { ios: { file: "Locational.ipa", type: "application/octet-stream" },
  android: { file: "Locational.apk", type: "application/vnd.android.package-archive" } };

async function phoneApp(request, env) {
  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_request" }, 400); }
  const machine = body.machine, now = Math.floor(Date.now() / 1000);
  const app = PHONE_APPS[body.platform];
  if (!isHash(machine) || !app) return json({ ok: false, reason: "bad_request" }, 400);
  const exempt = list(env.ALLOW_MACHINES).has(machine);
  if (BLOCKED.has(request.cf?.country) && !exempt) return refuse(env, "region", 403);
  if (versionBelow(body.version, env.MIN_VERSION)) return refuse(env, "update_required", 403);
  const key = typeof body.key === "string" ? body.key.trim() : "";
  if (!key || key.length > 100) return refuse(env, "license_needed", 402);
  const access = await (await licenseAccess(env, machine, key, now, exempt)).json();
  if (!access.ok) return refuse(env, access.reason || "key_invalid", 402);
  // The files are cut into parts (the site serves files up to 25 MiB); the manifest lists them.
  const listed = await env.ASSETS.fetch(new Request(new URL("/_apps/manifest.json", request.url)));
  const entry = listed.ok ? (await listed.json())[app.file] : null;
  if (!entry || !Array.isArray(entry.parts) || !entry.parts.length) return refuse(env, "not_ready", 404);
  const { readable, writable } = new TransformStream();
  (async () => {
    try {
      for (const part of entry.parts) {
        const reply = await env.ASSETS.fetch(new Request(new URL("/_apps/" + part, request.url)));
        if (!reply.ok) throw new Error("missing part " + part);
        await reply.body.pipeTo(writable, { preventClose: true });
      }
      await writable.close();
    } catch (error) {
      await writable.abort(error);
    }
  })().catch(() => {});
  return new Response(readable, { headers: { "content-type": app.type, "cache-control": "no-store",
    "content-length": String(entry.size), "content-disposition": `attachment; filename="${app.file}"`,
    "x-checksum-sha256": entry.sha256 || "" } });
}

// ---------- the phone app's pass ----------
// The Locational phone app works only while it holds a pass: a token signed like the PC's, of kind "phone", valid
// PHONE_PASS_S. Locational Pro gets the first one with the license key when it installs the app; the app then renews
// it here by itself (with the pass alone) about once a day. The license key travels inside the pass encrypted with a
// key only this service has, so the app never reads it and nothing more is stored. When the subscription ends the
// renewal is refused and the app stops changing the location within PHONE_PASS_S.
export const PHONE_PASS_S = 3 * 86400;
const DEFINITE = new Set(["key_invalid", "key_other_machine", "sub_inactive", "region", "license_needed"]);

async function passSecret(env) {
  const raw = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("lpro-phone-pass:" + env.SIGNING_KEY));
  return crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}
const unb64u = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - text.length % 4) % 4)), (c) => c.charCodeAt(0));

async function sealKey(env, key) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const sealed = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await passSecret(env), new TextEncoder().encode(key));
  return b64u(new Uint8Array([...iv, ...new Uint8Array(sealed)]));
}
async function openKey(env, sealed) {
  const bytes = unb64u(sealed);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: bytes.slice(0, 12) }, await passSecret(env), bytes.slice(12));
  return new TextDecoder().decode(plain);
}

// The payload of a pass this service signed (expired or not), or null.
export async function readPass(env, token) {
  try {
    const [body, signature] = String(token).split(".");
    const jwk = await crypto.subtle.exportKey("jwk", await crypto.subtle.importKey("pkcs8",
      Uint8Array.from(atob(env.SIGNING_KEY), (c) => c.charCodeAt(0)), { name: "Ed25519" }, true, ["sign"]));
    const pub = await crypto.subtle.importKey("jwk", { kty: "OKP", crv: "Ed25519", x: jwk.x }, { name: "Ed25519" }, false, ["verify"]);
    if (!await crypto.subtle.verify("Ed25519", pub, unb64u(signature), new TextEncoder().encode(body))) return null;
    const payload = JSON.parse(new TextDecoder().decode(unb64u(body)));
    return payload.k === "phone" ? payload : null;
  } catch {
    return null;
  }
}

async function phonePass(request, env) {
  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_request" }, 400); }
  const now = Math.floor(Date.now() / 1000);
  let machine, key, platform;
  if (typeof body.pass === "string") {                // the app renews its own pass
    const old = await readPass(env, body.pass);
    if (!old) return refuse(env, "key_invalid", 401);
    machine = old.m; platform = old.p;
    try { key = await openKey(env, old.ek); } catch { return refuse(env, "key_invalid", 401); }
  } else {                                            // Locational Pro, with the license key
    machine = body.machine; platform = body.platform;
    if (versionBelow(body.version, env.MIN_VERSION)) return refuse(env, "update_required", 403);
    key = typeof body.key === "string" ? body.key.trim() : "";
  }
  if (!isHash(machine) || !PHONE_APPS[platform]) return json({ ok: false, reason: "bad_request" }, 400);
  const exempt = list(env.ALLOW_MACHINES).has(machine);
  if (BLOCKED.has(request.cf?.country) && !exempt) return refuse(env, "region", 403);
  if (!key || key.length > 100) return refuse(env, "license_needed", 402);
  const access = await (await licenseAccess(env, machine, key, now, exempt)).json();
  if (!access.ok) {
    const reason = access.reason || "key_invalid";
    return refuse(env, reason, DEFINITE.has(reason) ? 402 : 503);
  }
  const exp = now + PHONE_PASS_S;
  const pass = await sign(env, { k: "phone", m: machine, p: platform, ek: await sealKey(env, key), iat: now, exp });
  return json({ ok: true, pass, now, exp });
}

// ---------- the site ----------
async function download(request, env, folder = "/_dl/") {
  const manifestReply = await env.ASSETS.fetch(new Request(new URL(folder + "manifest.json", request.url)));
  if (!manifestReply.ok) return text("The download is not available yet.", 404);
  const manifest = await manifestReply.json();
  const { readable, writable } = new TransformStream();
  const pump = (async () => {
    try {
      for (const part of manifest.parts) {
        const reply = await env.ASSETS.fetch(new Request(new URL(folder + part, request.url)));
        if (!reply.ok) throw new Error("missing part " + part);
        await reply.body.pipeTo(writable, { preventClose: true });
      }
      await writable.close();
    } catch (error) {
      await writable.abort(error);
    }
  })();
  pump.catch(() => {});
  return new Response(readable, { headers: {
    "content-type": "application/octet-stream", "content-length": String(manifest.size),
    "content-disposition": `attachment; filename="${manifest.name}"`, "cache-control": "no-store",
    "x-checksum-sha256": manifest.sha256 || "",
  } });
}

// The video answers byte ranges itself, so players can seek.
async function video(request, env, launched) {
  const reply = await env.ASSETS.fetch(new Request(new URL(new URL(request.url).pathname, request.url)));
  if (!reply.ok) return text("Not found", 404);
  const headers = { "content-type": "video/mp4", "accept-ranges": "bytes", "cache-control": "private, max-age=3600" };
  if (!launched) headers["x-robots-tag"] = "noindex, nofollow";
  const match = /^bytes=(\d*)-(\d*)$/.exec(request.headers.get("range") || "");
  if (!match || (match[1] === "" && match[2] === "")) {
    return new Response(reply.body, { headers: { ...headers, "content-length": reply.headers.get("content-length") || "" } });
  }
  const data = await reply.arrayBuffer();
  const size = data.byteLength;
  let start = match[1] === "" ? Math.max(0, size - Number(match[2])) : Number(match[1]);
  let end = match[1] === "" || match[2] === "" ? size - 1 : Math.min(Number(match[2]), size - 1);
  if (start >= size || start > end) return new Response(null, { status: 416, headers: { "content-range": `bytes */${size}` } });
  return new Response(data.slice(start, end + 1), { status: 206, headers: {
    ...headers, "content-range": `bytes ${start}-${end}/${size}`, "content-length": String(end - start + 1) } });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;
    const launched = env.LAUNCHED === "1";

    if (path === "/api/check" && request.method === "POST") return check(request, env);
    if (path === "/api/phone-app" && request.method === "POST") return phoneApp(request, env);
    if (path === "/api/phone-pass" && request.method === "POST") return phonePass(request, env);
    if (path.startsWith("/api/")) return json({ ok: false, reason: "not_found" }, 404);
    if (path === "/robots.txt") return text(launched ? "User-agent: *\nAllow: /\n" : "User-agent: *\nDisallow: /\n");
    if (request.method !== "GET" && request.method !== "HEAD") return text("Method not allowed", 405);

    // The owner's link: sets a cookie that opens the site before launch and passes the region block.
    const given = url.searchParams.get("k");
    if (given !== null) {
      if (!safeEqual(given, env.PREVIEW_KEY || "")) return text("Not found", 404);
      url.searchParams.delete("k");
      return new Response(null, { status: 302, headers: {
        location: url.pathname + url.search,
        "set-cookie": `lp_k=${encodeURIComponent(given)}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax`,
      } });
    }
    const owner = safeEqual(cookie(request, "lp_k"), env.PREVIEW_KEY || "");
    if (!launched && !owner) return text("Not found", 404);
    if (BLOCKED.has(request.cf?.country) && !owner) {
      return new Response("<!doctype html><meta charset=utf-8><title>Not available</title><body style=\"font:16px system-ui;margin:15vh auto;max-width:32em;text-align:center\"><h1>Not available in your region</h1><p>Locational Pro is not offered in your country.</p>",
        { status: 451, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (path.startsWith("/_")) return text("Not found", 404);      // installer parts and the worker file itself
    if (path === "/download/LocationalPro-Setup.exe") return download(request, env);
    if (path === "/download/Downloadal.exe") return download(request, env, "/_downloadal/");
    if (path === "/site-config.json") return json({ buy_url: env.BUY_URL || "", launched, price: "$5 / month" });

    if (path.startsWith("/video/")) return video(request, env, launched);

    const reply = await env.ASSETS.fetch(request);
    const headers = new Headers(reply.headers);
    if (!launched) headers.set("x-robots-tag", "noindex, nofollow");
    headers.set("cache-control", path.startsWith("/video/") ? "private, max-age=3600" : "no-store");
    return new Response(reply.body, { status: reply.status, headers });
  },
};
