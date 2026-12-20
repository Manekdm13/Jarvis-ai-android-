CREATE TABLE IF NOT EXISTS owner_action_approvals (
  approval_id TEXT PRIMARY KEY,
  tool_name TEXT NOT NULL,
  input_sha256 TEXT NOT NULL CHECK (length(input_sha256) = 64),
  expires_at_ms INTEGER NOT NULL,
  consumed_at_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_owner_action_approvals_expiry
  ON owner_action_approvals(expires_at_ms);
