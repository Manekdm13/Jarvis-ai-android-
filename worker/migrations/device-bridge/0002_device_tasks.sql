CREATE TABLE IF NOT EXISTS device_tasks (
  id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  action TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'claimed', 'completed', 'failed')),
  created_at TEXT NOT NULL,
  claimed_at TEXT,
  claim_token TEXT,
  completed_at TEXT,
  result_json TEXT,
  FOREIGN KEY (device_id) REFERENCES devices(device_id)
);

CREATE INDEX IF NOT EXISTS idx_device_tasks_claim
  ON device_tasks(device_id, status, created_at, id);
