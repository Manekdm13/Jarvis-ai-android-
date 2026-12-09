-- Stable idempotency keys for approved Android-to-Termux self-improvement missions.
CREATE TABLE IF NOT EXISTS device_mission_dispatches (
  device_id TEXT NOT NULL,
  dispatch_id TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  task_id TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  PRIMARY KEY (device_id, dispatch_id),
  FOREIGN KEY (device_id) REFERENCES devices(device_id),
  FOREIGN KEY (task_id) REFERENCES device_tasks(id)
);

CREATE INDEX IF NOT EXISTS idx_device_mission_dispatches_task
  ON device_mission_dispatches(device_id, task_id);
