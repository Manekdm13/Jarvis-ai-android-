-- Immutable attempt snapshots and verifier-backed host result hand-off.
-- This migration adds evidence storage only; it does not enable execution.
ALTER TABLE jarvis_mission_attempts ADD COLUMN attempt_snapshot_json TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN attempt_snapshot_sha256 TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN result_json TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN result_sha256 TEXT;

CREATE INDEX IF NOT EXISTS idx_jarvis_attempt_snapshot_digest
  ON jarvis_mission_attempts(attempt_snapshot_sha256);
