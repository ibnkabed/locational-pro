-- Locational Pro service database (Cloudflare D1). Only hashes are stored: no key, no device id.
CREATE TABLE IF NOT EXISTS trials (
  machine TEXT PRIMARY KEY,          -- hash of the PC id
  phone   TEXT NOT NULL,             -- hash of the phone id (iPhone or Android)
  started INTEGER NOT NULL           -- epoch seconds
);
CREATE INDEX IF NOT EXISTS trials_phone ON trials (phone);

CREATE TABLE IF NOT EXISTS licenses (
  key_hash    TEXT PRIMARY KEY,      -- hash of the license key
  machine     TEXT NOT NULL,         -- the one PC the key works on
  first_at    INTEGER NOT NULL,
  verified_at INTEGER NOT NULL,      -- last check with Gumroad
  active      INTEGER NOT NULL DEFAULT 1
);

-- Keys the owner issues from his admin tool (2026-12-20), for Locational Pro ("pro") or Locational Phone ("phone").
-- Only the key's hash is here; the key itself stays in the admin tool. bound = the PC (pro) or phone (phone) hash.
CREATE TABLE IF NOT EXISTS owner_keys (
  key_hash   TEXT PRIMARY KEY,
  product    TEXT NOT NULL,
  label      TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  revoked    INTEGER NOT NULL DEFAULT 0,
  bound      TEXT,
  first_at   INTEGER,
  last_at    INTEGER
);
CREATE TABLE IF NOT EXISTS owner_key_log (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  key_hash TEXT NOT NULL,
  at       INTEGER NOT NULL,
  event    TEXT NOT NULL,
  detail   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS owner_key_log_key ON owner_key_log (key_hash);

-- Wrong keys per PC/phone ("w:") and per address hash ("a:"), for the hourly limit (both services).
CREATE TABLE IF NOT EXISTS misses (
  who   TEXT PRIMARY KEY,
  since INTEGER NOT NULL,
  count INTEGER NOT NULL
);

-- Locational Phone's Gumroad keys, bound to the first phone (hash) that uses them.
CREATE TABLE IF NOT EXISTS phone_licenses (
  key_hash    TEXT PRIMARY KEY,
  phone       TEXT NOT NULL,
  first_at    INTEGER NOT NULL,
  verified_at INTEGER NOT NULL,
  active      INTEGER NOT NULL DEFAULT 1
);
