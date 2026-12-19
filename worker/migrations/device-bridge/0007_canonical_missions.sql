-- Canonical mission, task, event, attempt and capability ledgers.
-- Additive only; applying this migration to production requires separate owner approval.
CREATE TABLE IF NOT EXISTS jarvis_missions (
  mission_id TEXT PRIMARY KEY,
  owner_device_id TEXT NOT NULL,
  objective TEXT NOT NULL,
  objective_sha256 TEXT NOT NULL CHECK(length(objective_sha256) = 64),
  contract_sha256 TEXT NOT NULL CHECK(length(contract_sha256) = 64),
  state TEXT NOT NULL CHECK(state IN ('created','planning','awaiting_approval','host_qualification','dispatching','running','validating','recovering','completed','failed','blocked','cancelled')),
  revision INTEGER NOT NULL CHECK(revision >= 1),
  plan_json TEXT NOT NULL,
  capability_requirements_json TEXT NOT NULL,
  resource_limits_json TEXT NOT NULL,
  allowed_paths_json TEXT NOT NULL,
  retry_budget INTEGER NOT NULL CHECK(retry_budget BETWEEN 0 AND 5),
  checkpoint_json TEXT,
  approval_reference TEXT,
  approval_expires_at_ms INTEGER,
  workflow_instance_id TEXT NOT NULL UNIQUE,
  current_task_id TEXT,
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jarvis_mission_tasks (
  mission_id TEXT NOT NULL REFERENCES jarvis_missions(mission_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  specialist_id TEXT NOT NULL,
  depends_on_json TEXT NOT NULL,
  input_schema_json TEXT NOT NULL,
  postcondition TEXT NOT NULL,
  risk TEXT NOT NULL CHECK(risk IN ('low','medium','high','critical')),
  state TEXT NOT NULL CHECK(state IN ('pending','ready','assigned','running','validating','completed','failed','blocked','cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts >= 0),
  checkpoint_json TEXT,
  output_reference TEXT,
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (mission_id, task_id)
);
CREATE TABLE IF NOT EXISTS jarvis_mission_events (
  mission_id TEXT NOT NULL REFERENCES jarvis_missions(mission_id) ON DELETE CASCADE,
  sequence INTEGER NOT NULL,
  event_type TEXT NOT NULL,
  from_state TEXT,
  to_state TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  PRIMARY KEY (mission_id, sequence)
);
CREATE TABLE IF NOT EXISTS jarvis_mission_attempts (
  attempt_id TEXT PRIMARY KEY,
  mission_id TEXT NOT NULL,
  task_id TEXT NOT NULL,
  dispatch_id TEXT NOT NULL UNIQUE,
  fencing_token TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL CHECK(status IN ('issued','running','succeeded','failed','expired','cancelled','quarantined')),
  lease_expires_at_ms INTEGER NOT NULL,
  receipt_sha256 TEXT,
  artifact_sha256 TEXT,
  observer_attestation_sha256 TEXT,
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL,
  FOREIGN KEY (mission_id, task_id) REFERENCES jarvis_mission_tasks(mission_id, task_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS jarvis_capabilities (
  capability_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  version TEXT NOT NULL,
  artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256) = 64),
  provenance_json TEXT NOT NULL,
  research_json TEXT,
  tools_json TEXT NOT NULL,
  permissions_json TEXT NOT NULL,
  validation_json TEXT,
  attestation_reference TEXT,
  owner_approval_reference TEXT,
  state TEXT NOT NULL CHECK(state IN ('proposed','researched','implemented','isolated_validation','independently_attested','approved','promoted','rolled_back')),
  previous_version TEXT,
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL,
  UNIQUE(name, version)
);
CREATE INDEX IF NOT EXISTS idx_jarvis_missions_state_updated ON jarvis_missions(state, updated_at_ms);
CREATE INDEX IF NOT EXISTS idx_jarvis_tasks_state ON jarvis_mission_tasks(mission_id, state);
CREATE INDEX IF NOT EXISTS idx_jarvis_attempts_lease ON jarvis_mission_attempts(status, lease_expires_at_ms);


-- Exact approval scope and execution provenance are separate from the mission's
-- mutable checkpoint. These columns are additive and remain unused until a
-- hardware-backed Android approval verifier and independent host authority exist.
ALTER TABLE jarvis_missions ADD COLUMN approval_scope_json TEXT;
ALTER TABLE jarvis_missions ADD COLUMN approval_scope_sha256 TEXT;
ALTER TABLE jarvis_missions ADD COLUMN approval_signature_sha256 TEXT;
ALTER TABLE jarvis_missions ADD COLUMN approval_consumed_at_ms INTEGER;

ALTER TABLE jarvis_mission_attempts ADD COLUMN owner_device_id TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN mission_revision INTEGER;
ALTER TABLE jarvis_mission_attempts ADD COLUMN workspace_sha256 TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN command_profile TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN allowed_paths_json TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN resource_limits_json TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN owner_approval_sha256 TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN host_identity TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN guest_image_sha256 TEXT;
ALTER TABLE jarvis_mission_attempts ADD COLUMN execution_receipt_json TEXT;

-- Explicit specialist assignment/handoff history, not just a mutable current task.
CREATE TABLE IF NOT EXISTS jarvis_mission_handoffs (
  handoff_id TEXT PRIMARY KEY,
  mission_id TEXT NOT NULL REFERENCES jarvis_missions(mission_id) ON DELETE CASCADE,
  task_id TEXT NOT NULL,
  from_specialist_id TEXT,
  to_specialist_id TEXT NOT NULL,
  input_reference TEXT,
  output_reference TEXT,
  input_sha256 TEXT,
  output_sha256 TEXT,
  postcondition_result TEXT NOT NULL CHECK(postcondition_result IN ('pending','passed','failed')),
  evidence_json TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  FOREIGN KEY (mission_id, task_id) REFERENCES jarvis_mission_tasks(mission_id, task_id) ON DELETE CASCADE
);

-- Capability evidence is mission-linked and version/digest pinned. Registry
-- promotion still requires independent attestation and a separate owner approval.
CREATE TABLE IF NOT EXISTS jarvis_mission_capability_evidence (
  mission_id TEXT NOT NULL REFERENCES jarvis_missions(mission_id) ON DELETE CASCADE,
  capability_id TEXT NOT NULL,
  capability_version TEXT NOT NULL,
  artifact_sha256 TEXT NOT NULL CHECK(length(artifact_sha256) = 64),
  provenance_json TEXT NOT NULL,
  research_references_json TEXT NOT NULL,
  test_evidence_json TEXT NOT NULL,
  isolated_validation_sha256 TEXT,
  independent_attestation_sha256 TEXT,
  owner_approval_reference TEXT,
  trust_state TEXT NOT NULL CHECK(trust_state IN ('proposed','researched','implemented','isolated_validation','independently_attested','approved','promoted','rolled_back')),
  created_at_ms INTEGER NOT NULL,
  updated_at_ms INTEGER NOT NULL,
  PRIMARY KEY (mission_id, capability_id, capability_version, artifact_sha256)
);

CREATE INDEX IF NOT EXISTS idx_jarvis_handoffs_mission_task ON jarvis_mission_handoffs(mission_id, task_id, created_at_ms);
CREATE INDEX IF NOT EXISTS idx_jarvis_capability_evidence_mission ON jarvis_mission_capability_evidence(mission_id, trust_state);
