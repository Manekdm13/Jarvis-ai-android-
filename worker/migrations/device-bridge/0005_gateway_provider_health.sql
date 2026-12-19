-- Provider health is operational metadata only; never store API keys, prompts, or model responses.
CREATE TABLE IF NOT EXISTS gateway_provider_health (
  provider TEXT PRIMARY KEY CHECK (provider IN ('gemini', 'openrouter', 'groq', 'workers_ai', 'grok')),
  config_fingerprint TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('healthy', 'cooldown', 'disabled')),
  failure_count INTEGER NOT NULL DEFAULT 0,
  cooldown_until_ms INTEGER,
  last_error_class TEXT,
  last_latency_ms INTEGER,
  last_success_at_ms INTEGER,
  updated_at_ms INTEGER NOT NULL
);
