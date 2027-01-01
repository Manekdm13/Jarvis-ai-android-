-- Add OpenAI to provider health tracking without discarding existing cooldown state.
-- The table has no dependent foreign keys or secondary indexes.
CREATE TABLE gateway_provider_health_new (
  provider TEXT PRIMARY KEY CHECK (provider IN ('gemini', 'openrouter', 'groq', 'openai', 'workers_ai', 'grok')),
  config_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('healthy', 'cooldown', 'disabled')),
  failure_count INTEGER NOT NULL DEFAULT 0,
  cooldown_until_ms INTEGER,
  last_error_class TEXT,
  last_latency_ms INTEGER,
  last_success_at_ms INTEGER,
  updated_at_ms INTEGER NOT NULL
);

INSERT INTO gateway_provider_health_new (
  provider, config_fingerprint, status, failure_count, cooldown_until_ms,
  last_error_class, last_latency_ms, last_success_at_ms, updated_at_ms
)
SELECT
  provider, config_fingerprint, status, failure_count, cooldown_until_ms,
  last_error_class, last_latency_ms, last_success_at_ms, updated_at_ms
FROM gateway_provider_health;

DROP TABLE gateway_provider_health;
ALTER TABLE gateway_provider_health_new RENAME TO gateway_provider_health;
