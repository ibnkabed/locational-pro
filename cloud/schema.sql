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
