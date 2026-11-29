-- Small key/value settings (for example, which AI assistant is selected).
-- Databases created by an earlier build may still have an unused usage table; drop it.
DROP TABLE IF EXISTS llm_usage;
CREATE TABLE settings(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
