-- The Flat Finder database.

-- A saved search. `draft` is the wishlist being edited; `wishlist` is the last one that could be hunted with.
CREATE TABLE searches(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  brief TEXT NOT NULL DEFAULT '',
  draft TEXT NOT NULL,
  wishlist TEXT,
  questions TEXT NOT NULL DEFAULT '[]',
  summary TEXT NOT NULL DEFAULT '',
  threshold INTEGER NOT NULL DEFAULT 70,
  version INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- A home on a portal, shared by every search that sees it. `content_hash` changes when what it says changes.
CREATE TABLE listings(
  key TEXT PRIMARY KEY,
  data TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL
);

CREATE TABLE price_history(
  listing_key TEXT NOT NULL,
  rent INTEGER NOT NULL,
  seen_at TEXT NOT NULL
);
CREATE INDEX ix_price_history ON price_history(listing_key, seen_at);

-- Something learned about a listing (its position, commute, what its photos show...).
-- Keyed by what it was learned from, so it is reused until the listing or the way we learn it changes.
CREATE TABLE facts(
  listing_hash TEXT NOT NULL,
  fact TEXT NOT NULL,
  version TEXT NOT NULL,
  data TEXT NOT NULL,
  learned_at TEXT NOT NULL,
  PRIMARY KEY(listing_hash, fact, version)
);

-- How one search judged one listing.
CREATE TABLE appraisals(
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT NOT NULL,
  verdict TEXT NOT NULL,
  score REAL NOT NULL,
  data TEXT NOT NULL,
  eval_key TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL,
  removed_at TEXT,
  PRIMARY KEY(search_id, listing_key)
);
CREATE INDEX ix_appraisals_rank ON appraisals(search_id, verdict, score DESC);

-- The renter's own choices: saved or dismissed, and a note.
CREATE TABLE feedback(
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'none',
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY(search_id, listing_key)
);

-- Work waiting, running or done. Survives restarts.
CREATE TABLE jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  dedupe_key TEXT,
  priority INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  trigger TEXT NOT NULL DEFAULT 'user',
  progress TEXT NOT NULL DEFAULT '{}',
  result TEXT,
  error TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX ix_jobs_queue ON jobs(status, priority DESC, id);
CREATE INDEX ix_jobs_dedupe ON jobs(dedupe_key, status);

-- A search that is hunted again on a schedule.
CREATE TABLE watches(
  search_id INTEGER PRIMARY KEY REFERENCES searches(id) ON DELETE CASCADE,
  interval_minutes INTEGER NOT NULL,
  active_start TEXT,
  active_end TEXT,
  baseline_done INTEGER NOT NULL DEFAULT 0,
  last_run TEXT,
  next_run TEXT
);

-- Something a watch found, shown in the web app.
CREATE TABLE alerts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT,
  kind TEXT NOT NULL,
  message TEXT NOT NULL,
  seen INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE INDEX ix_alerts_unseen ON alerts(seen, search_id);

-- Map lookups and small settings.
CREATE TABLE geocache(
  query TEXT PRIMARY KEY,
  data TEXT NOT NULL,
  ts TEXT NOT NULL
);

CREATE TABLE settings(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
