-- Permit bounded, short-lived plain-text writing deliverables while preserving existing CSV rows.
-- Bearer hashes and content hashes remain required; no public upload or mutable update path is added.
DROP INDEX IF EXISTS idx_income_artifacts_expiry;
ALTER TABLE income_artifacts RENAME TO income_artifacts_csv_v1;

CREATE TABLE income_artifacts (
  artifact_id TEXT PRIMARY KEY,
  filename TEXT NOT NULL,
  content_type TEXT NOT NULL CHECK (content_type IN (
    'text/csv; charset=utf-8',
    'text/plain; charset=utf-8'
  )),
  content TEXT NOT NULL,
  content_sha256 TEXT NOT NULL,
  access_token_sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

INSERT INTO income_artifacts (
  artifact_id, filename, content_type, content, content_sha256,
  access_token_sha256, created_at, expires_at
)
SELECT
  artifact_id, filename, content_type, content, content_sha256,
  access_token_sha256, created_at, expires_at
FROM income_artifacts_csv_v1;

DROP TABLE income_artifacts_csv_v1;
CREATE INDEX idx_income_artifacts_expiry ON income_artifacts(expires_at);
