-- Extend provider health state for the optional OpenAI Responses API provider.
-- Rebuild the table to preserve every existing provider state while widening
-- the CHECK constraint; no credentials, prompts, or model outputs are stored.
ALTER TABLE gateway_provider_health RENAME TO gateway_provider_health_before_openai;

CREATE TABLE gateway_provider_health (
  provider TEXT PRIMARY KEY CHECK (provider IN ('openai', 'gemini', 'openrouter', 'groq', 'workers_ai', 'grok')),
  config_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('healthy', 'cooldown', 'disabled')),
  failure_count INTEGER NOT NULL DEFAULT 0,
  cooldown_until_ms INTEGER,
  last_error_class TEXT,
  last_latency_ms INTEGER,
  last_success_at_ms INTEGER,
  updated_at_ms INTEGER NOT NULL
);

INSERT INTO gateway_provider_health (
  provider, config_fingerprint, status, failure_count, cooldown_until_ms,
  last_error_class, last_latency_ms, last_success_at_ms, updated_at_ms
)
SELECT
  provider, config_fingerprint, status, failure_count, cooldown_until_ms,
  last_error_class, last_latency_ms, last_success_at_ms, updated_at_ms
FROM gateway_provider_health_before_openai;

DROP TABLE gateway_provider_health_before_openai;
