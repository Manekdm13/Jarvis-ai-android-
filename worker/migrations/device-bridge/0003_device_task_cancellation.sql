-- Extend the durable device queue with a terminal cancellation state.
-- Rebuild preserves all existing rows and their claim/result metadata.
PRAGMA foreign_keys=OFF;
ALTER TABLE device_tasks RENAME TO device_tasks_before_cancellation;
CREATE TABLE device_tasks (
  id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  action TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'claimed', 'completed', 'failed', 'cancelled')),
  created_at TEXT NOT NULL,
  claimed_at TEXT,
  claim_token TEXT,
  completed_at TEXT,
  result_json TEXT,
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);
INSERT INTO device_tasks (id, device_id, action, payload_json, status, created_at, claimed_at, claim_token, completed_at, result_json)
SELECT id, device_id, action, payload_json, status, created_at, claimed_at, claim_token, completed_at, result_json
FROM device_tasks_before_cancellation;
DROP TABLE device_tasks_before_cancellation;
CREATE INDEX IF NOT EXISTS idx_device_tasks_claim
  ON device_tasks(device_id, status, created_at, id);
PRAGMA foreign_keys=ON;
