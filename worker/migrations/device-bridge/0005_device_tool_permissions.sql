-- Permissions are granted/revoked by trusted app-side approval flows only.
-- No rows are created by pairing; a newly paired device has zero elevated scopes.
CREATE TABLE IF NOT EXISTS device_tool_permissions (
  device_id TEXT NOT NULL,
  scope TEXT NOT NULL,
  granted_at TEXT NOT NULL,
  revoked_at TEXT,
  PRIMARY KEY (device_id, scope),
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);

CREATE INDEX IF NOT EXISTS idx_device_tool_permissions_active
  ON device_tool_permissions(device_id, revoked_at);
