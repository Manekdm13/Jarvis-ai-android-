-- Short-lived, bearer-link CSV artifacts for approved income research deliverables.
-- Links are high-entropy, single-purpose capabilities and expire after seven days.
CREATE TABLE IF NOT EXISTS income_artifacts (
  artifact_id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  content_type TEXT NOT NULL CHECK (content_type = 'text/csv; charset=utf-8'),
  content TEXT NOT NULL,
  content_sha256 TEXT NOT NULL,
  access_token_sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_income_artifacts_expiry
  ON income_artifacts(expires_at);
