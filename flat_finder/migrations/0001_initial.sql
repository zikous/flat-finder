-- Initial schema for Flat Finder.
CREATE TABLE IF NOT EXISTS searches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  brief TEXT NOT NULL DEFAULT '',
  draft TEXT NOT NULL,
  criteria TEXT,
  version INTEGER NOT NULL DEFAULT 0,
  threshold INTEGER NOT NULL DEFAULT 70,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS listings(
  key TEXT PRIMARY KEY,
  portal TEXT NOT NULL,
  source_id TEXT NOT NULL,
  data TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS price_history(
  listing_key TEXT NOT NULL,
  price INTEGER NOT NULL,
  seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_price ON price_history(listing_key, seen_at);
CREATE TABLE IF NOT EXISTS sightings(
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  removed_at TEXT,
  verdict TEXT,
  score REAL,
  detail TEXT,
  eval_key TEXT,
  notified TEXT,
  PRIMARY KEY(search_id, listing_key)
);
CREATE TABLE IF NOT EXISTS feedback(
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'none',
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY(search_id, listing_key)
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  trigger TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  progress TEXT NOT NULL DEFAULT '{}',
  error TEXT
);
CREATE TABLE IF NOT EXISTS watches(
  search_id INTEGER PRIMARY KEY REFERENCES searches(id) ON DELETE CASCADE,
  interval_minutes INTEGER NOT NULL,
  active_start TEXT,
  active_end TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  baseline_done INTEGER NOT NULL DEFAULT 0,
  last_run TEXT,
  next_run TEXT
);
CREATE TABLE IF NOT EXISTS geocache(
  query TEXT PRIMARY KEY, lat REAL, lon REAL, status TEXT NOT NULL, ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_cache(
  key TEXT PRIMARY KEY, value TEXT NOT NULL, ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL,
  listing_key TEXT,
  kind TEXT NOT NULL,
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);
