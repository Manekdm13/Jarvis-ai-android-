-- One-time local pairing and replay protection for Android-authorized JARVIS missions.
CREATE TABLE IF NOT EXISTS device_pairing_challenges (
  device_id TEXT PRIMARY KEY,
  challenge_hash TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);

CREATE TABLE IF NOT EXISTS device_app_keys (
  device_id TEXT PRIMARY KEY,
  public_key_jwk TEXT NOT NULL,
  paired_at TEXT NOT NULL,
  revoked_at TEXT,
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);

CREATE TABLE IF NOT EXISTS device_dispatch_nonces (
  device_id TEXT NOT NULL,
  nonce TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (device_id, nonce),
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);

CREATE INDEX IF NOT EXISTS idx_device_dispatch_nonces_created
  ON device_dispatch_nonces(created_at);
