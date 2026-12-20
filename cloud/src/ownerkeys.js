// Keys the owner issues himself (owner, 2026-12-20), for Locational Pro or Locational Phone, beside the Gumroad keys.
// They look exactly like Gumroad license keys and go in the same field, and the holder is treated like a subscriber.
// The admin tool makes them and sends only their hash here, through the admin door (/api/admin, a bearer secret).
// Each one has an end date, can be extended, revoked and restored, and is bound to the first PC (Pro) or phone
// (Phone) that uses it. Gumroad keys never appear in these tables.
// The same file is copied verbatim into Locational Phone's service (cloud/src/ownerkeys.js there).

export const PRODUCTS = new Set(["pro", "phone"]);
export const HASH_PREFIX = { pro: "lpro-key:", phone: "lphone-key:" };
export const MISS_LIMIT = 5;          // wrong keys allowed per PC/phone and per address ...
export const MISS_WINDOW_S = 3600;    // ... in this many seconds
const LAST_SEEN_STEP_S = 3600;

const isHash = (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");
export const sha256 = async (value) => hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
export const keyHash = (product, key) => sha256(HASH_PREFIX[product] + String(key).trim().toUpperCase());

async function log(env, hash, now, event, detail = "") {
  await env.DB.prepare("INSERT INTO owner_key_log (key_hash, at, event, detail) VALUES (?, ?, ?, ?)").bind(hash, now, event, detail).run();
}

// The access an owner key gives to `who` (a PC hash for Pro, a phone hash for Phone):
// null when the key is not an owner key (ask Gumroad), "" when it opens, or the refusal reason.
export async function ownerAccess(env, product, hash, who, now) {
  const row = await env.DB.prepare("SELECT product, expires_at, revoked, bound, last_at FROM owner_keys WHERE key_hash = ?")
    .bind(hash).first();
  if (!row || row.product !== product) return null;
  if (row.revoked || now >= row.expires_at) return "sub_inactive";
  if (row.bound && row.bound !== who) return product === "pro" ? "key_other_machine" : "key_other_phone";
  if (!row.bound) {
    await env.DB.prepare("UPDATE owner_keys SET bound = ?, first_at = ?, last_at = ? WHERE key_hash = ? AND bound IS NULL")
      .bind(who, now, now, hash).run();
    const again = await env.DB.prepare("SELECT bound FROM owner_keys WHERE key_hash = ?").bind(hash).first();
    if (!again || again.bound !== who) return product === "pro" ? "key_other_machine" : "key_other_phone";
    await log(env, hash, now, "activated", who.slice(0, 12));
  } else if (!(now - (row.last_at || 0) < LAST_SEEN_STEP_S)) {
    await env.DB.prepare("UPDATE owner_keys SET last_at = ? WHERE key_hash = ?").bind(now, hash).run();
  }
  return "";
}

// ---------- wrong keys: at most MISS_LIMIT an hour, per PC/phone and per address ----------
export async function blocked(env, ids, now) {
  for (const id of ids) {
    const row = await env.DB.prepare("SELECT since, count FROM misses WHERE who = ?").bind(id).first();
    if (row && now - row.since < MISS_WINDOW_S && row.count >= MISS_LIMIT) return true;
  }
  return false;
}
export async function missed(env, ids, now) {
  for (const id of ids) {
    const row = await env.DB.prepare("SELECT since, count FROM misses WHERE who = ?").bind(id).first();
    if (!row || now - row.since >= MISS_WINDOW_S) {
      await env.DB.prepare("INSERT OR REPLACE INTO misses (who, since, count) VALUES (?, ?, 1)").bind(id, now).run();
    } else {
      await env.DB.prepare("UPDATE misses SET count = count + 1 WHERE who = ?").bind(id).run();
    }
  }
}
export async function missIds(request, who) {
  const ip = request.headers.get("cf-connecting-ip") || "";
  return ["w:" + who, ...(ip ? ["a:" + await sha256("lpro-addr:" + ip)] : [])];
}

// ---------- the admin door (the owner's admin tool only) ----------
function bearerOk(request, env) {
  const given = (request.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  const want = env.ADMIN_TOKEN || "";
  if (!want || given.length !== want.length) return false;
  let diff = 0;
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ given.charCodeAt(i);
  return diff === 0;
}
const reply = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });

export async function admin(request, env) {
  if (!bearerOk(request, env)) return reply({ ok: false, reason: "not_found" }, 404);
  let body;
  try { body = await request.json(); } catch { return reply({ ok: false, reason: "bad_request" }, 400); }
  const now = Math.floor(Date.now() / 1000);
  const hash = body.key_hash;
  const days = Number(body.days);
  const row = isHash(hash) ? await env.DB.prepare("SELECT * FROM owner_keys WHERE key_hash = ?").bind(hash).first() : null;

  switch (body.action) {
    case "add": {
      if (!isHash(hash) || !PRODUCTS.has(body.product) || !(days >= 1 && days <= 3650)) return reply({ ok: false, reason: "bad_request" }, 400);
      if (row) return reply({ ok: false, reason: "exists" }, 409);
      const label = String(body.label || "").slice(0, 80);
      await env.DB.prepare("INSERT INTO owner_keys (key_hash, product, label, created_at, expires_at, revoked) VALUES (?, ?, ?, ?, ?, 0)")
        .bind(hash, body.product, label, now, now + Math.round(days * 86400)).run();
      await log(env, hash, now, "created", `${days} days`);
      break;
    }
    case "extend": {
      if (!row || !(days >= 1 && days <= 3650)) return reply({ ok: false, reason: row ? "bad_request" : "unknown" }, row ? 400 : 404);
      await env.DB.prepare("UPDATE owner_keys SET expires_at = ? WHERE key_hash = ?")
        .bind(Math.max(row.expires_at, now) + Math.round(days * 86400), hash).run();
      await log(env, hash, now, "extended", `${days} days`);
      break;
    }
    case "revoke":
    case "restore": {
      if (!row) return reply({ ok: false, reason: "unknown" }, 404);
      await env.DB.prepare("UPDATE owner_keys SET revoked = ? WHERE key_hash = ?").bind(body.action === "revoke" ? 1 : 0, hash).run();
      await log(env, hash, now, body.action === "revoke" ? "revoked" : "restored");
      break;
    }
    case "label": {
      if (!row) return reply({ ok: false, reason: "unknown" }, 404);
      await env.DB.prepare("UPDATE owner_keys SET label = ? WHERE key_hash = ?").bind(String(body.label || "").slice(0, 80), hash).run();
      break;
    }
    case "list": {
      const keys = (await env.DB.prepare("SELECT key_hash, product, label, created_at, expires_at, revoked, bound, first_at, last_at FROM owner_keys ORDER BY created_at DESC").all()).results;
      const events = (await env.DB.prepare("SELECT key_hash, at, event, detail FROM owner_key_log ORDER BY at DESC LIMIT 2000").all()).results;
      return reply({ ok: true, now, keys, events });
    }
    default:
      return reply({ ok: false, reason: "bad_request" }, 400);
  }
  return reply({ ok: true, now });
}
