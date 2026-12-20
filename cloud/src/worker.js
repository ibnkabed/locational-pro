// Locational Pro service: the site, the download, and the access API the app talks to.
//
// Access: the app sends its PC id (a hash), its license key if it has one, and the hash of the
// paired phone (iPhone or Android). The answer is a short-lived signed token (Ed25519), or the reason it was refused.
//  - Trial: one hour, counted here, tied to the PC and to the phone, started on the app's request
//    once a phone is paired.
//  - License: a Gumroad license key of the monthly membership, or a key the owner issued from his admin tool
//    (ownerkeys.js), bound to the first PC that uses it. Wrong keys are limited to MISS_LIMIT an hour.
// The phone apps left Locational Pro on 2026-12-20 (owner): they are Locational Phone, with its own site and service.
// Region (owner, 2026-12-17): only the site's page is refused to the blocked countries. The download, the video,
// the API, the app and payment work from anywhere, so a visitor who opened the page over a VPN is never stopped later.
// Before launch the site answers only to the preview link; the API stays up for the test builds.

import { admin, blocked, keyHash, missIds, missed, ownerAccess } from "./ownerkeys.js";

const TRIAL_S = 3600;
const TOKEN_S = 900;
const VERIFY_CACHE_S = 600;
const BLOCKED = new Set(["SA"]);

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

async function licenseAccess(env, machine, key, now, request) {
  const ids = await missIds(request, machine);
  if (await blocked(env, ids, now)) return refuse(env, "too_many_tries");
  const keyHash_ = await keyHash("pro", key);
  const owned = await ownerAccess(env, "pro", keyHash_, machine, now);
  if (owned === "") return grant(env, machine, "license", now);
  if (owned) return refuse(env, owned);
  const answer = await gumroadAccess(env, machine, key, now);
  if (!answer.ok && answer.reason === "key_invalid") await missed(env, ids, now);
  return answer.ok ? grant(env, machine, "license", now) : refuse(env, answer.reason, answer.status);
}

// A Gumroad key: { ok } or { ok: false, reason, status }.
async function gumroadAccess(env, machine, key, now) {
  if (!env.GUMROAD_PRODUCT_ID) return { ok: false, reason: "key_invalid" };
  const keyHash = await sha256("lpro-key:" + key);
  let row = await env.DB.prepare("SELECT machine, verified_at, active FROM licenses WHERE key_hash = ?").bind(keyHash).first();
  if (row && row.machine !== machine) return { ok: false, reason: "key_other_machine" };
  if (!(row && row.active && now - row.verified_at < VERIFY_CACHE_S)) {
    let reply;
    try {
      reply = await gumroadVerify(env, key);
    } catch (error) {
      // Gumroad is unreachable: a key verified lately keeps working for a day, others wait.
      if (row && row.active && now - row.verified_at < 86400) return { ok: true };
      return { ok: false, reason: "offline", status: 503 };
    }
    const problem = purchaseProblem(reply, now);
    if (problem) {
      if (row) await env.DB.prepare("UPDATE licenses SET active = 0, verified_at = ? WHERE key_hash = ?").bind(now, keyHash).run();
      return { ok: false, reason: problem };
    }
    await env.DB.prepare("INSERT OR IGNORE INTO licenses (key_hash, machine, first_at, verified_at, active) VALUES (?, ?, ?, ?, 1)")
      .bind(keyHash, machine, now, now).run();
    row = await env.DB.prepare("SELECT machine FROM licenses WHERE key_hash = ?").bind(keyHash).first();
    if (!row || row.machine !== machine) return { ok: false, reason: "key_other_machine" };   // lost a race for the key
    await env.DB.prepare("UPDATE licenses SET active = 1, verified_at = ? WHERE key_hash = ?").bind(now, keyHash).run();
  }
  return { ok: true };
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
  if (versionBelow(body.version, env.MIN_VERSION)) return refuse(env, "update_required");
  const key = typeof body.key === "string" ? body.key.trim() : "";
  if (key) {
    if (key.length > 100) return refuse(env, "key_invalid");
    return licenseAccess(env, machine, key, now, request);
  }
  return trialAccess(env, machine, typeof body.phone === "string" ? body.phone : "", body.start_trial === true, now);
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

// The page itself (what the region block covers): HTML and extension-less paths, never a file the page or the
// app fetches (download, video, images, site-config.json).
// Every public page, for /sitemap.xml: the home page and the guides (site/<name>.html).
export const SITE_PAGES = ["", "change-iphone-location-on-windows", "android-mock-location-from-pc", "test-location-based-apps"];

export const isPage = (path) => !path.startsWith("/download/") && !path.startsWith("/video/")
  && (path === "/" || /\.html?$/i.test(path) || !/\.[a-z0-9]+$/i.test(path.split("/").pop()));

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;
    const launched = env.LAUNCHED === "1";

    if (path === "/api/check" && request.method === "POST") return check(request, env);
    if (path === "/api/admin" && request.method === "POST") return admin(request, env);
    if (path.startsWith("/api/")) return json({ ok: false, reason: "not_found" }, 404);
    if (path === "/robots.txt") return text(launched ? `User-agent: *\nAllow: /\nSitemap: ${url.origin}/sitemap.xml\n` : "User-agent: *\nDisallow: /\n");
    // Google Search Console ownership file (kept for good: removing it drops the verification).
    if (path === "/google28a9a2a5be90bbb4.html") return new Response("google-site-verification: google28a9a2a5be90bbb4.html",
      { headers: { "content-type": "text/html; charset=utf-8" } });
    if (path === "/sitemap.xml" && launched) return new Response(
      `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${SITE_PAGES.map((p) => `  <url><loc>${url.origin}/${p}</loc></url>\n`).join("")}</urlset>\n`,
      { headers: { "content-type": "application/xml; charset=utf-8" } });
    if (request.method !== "GET" && request.method !== "HEAD") return text("Method not allowed", 405);

    // The owner's link: sets a cookie that opens the site before launch and passes the page's region block.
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
    if (BLOCKED.has(request.cf?.country) && !owner && isPage(path)) {
      return new Response("<!doctype html><meta charset=utf-8><title>Not available</title><body style=\"font:16px system-ui;margin:15vh auto;max-width:32em;text-align:center\"><h1>Not available in your region</h1><p>Locational Pro is not offered in your country.</p>",
        { status: 451, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }
    if (path.startsWith("/_")) return text("Not found", 404);      // installer parts and the worker files
    if (path === "/download/LocationalPro-Setup.exe") return download(request, env);
    if (path === "/download/LocationalPro-Mac.dmg") return download(request, env, "/_dl/dmg/");
    if (path === "/site-config.json") return json({ buy_url: env.BUY_URL || "", launched, price: "$5 / month" });

    if (path.startsWith("/video/")) return video(request, env, launched);

    const reply = await env.ASSETS.fetch(request);
    const headers = new Headers(reply.headers);
    if (!launched) headers.set("x-robots-tag", "noindex, nofollow");
    headers.set("cache-control", path.startsWith("/video/") ? "private, max-age=3600" : "no-store");
    return new Response(reply.body, { status: reply.status, headers });
  },
};
