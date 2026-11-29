-- The Flat Finder database.

-- A saved search. `draft` is whatever the renter last typed; `criteria` is the last valid version of it.
CREATE TABLE searches(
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

-- A listing from a portal, shared by every search that sees it.
CREATE TABLE listings(
  key TEXT PRIMARY KEY,
  portal TEXT NOT NULL,
  source_id TEXT NOT NULL,
  data TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  first_seen TEXT NOT NULL,
  last_seen TEXT NOT NULL
);

CREATE TABLE price_history(
  listing_key TEXT NOT NULL,
  price INTEGER NOT NULL,
  seen_at TEXT NOT NULL
);
CREATE INDEX ix_price_history ON price_history(listing_key, seen_at);

-- A listing as seen by one search, with how it was judged there.
CREATE TABLE sightings(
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

-- The renter's choices: saved or dismissed, and a note.
CREATE TABLE feedback(
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'none',
  note TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  PRIMARY KEY(search_id, listing_key)
);

CREATE TABLE runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  trigger TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  progress TEXT NOT NULL DEFAULT '{}',
  error TEXT
);

-- A search that is re-run on a schedule.
CREATE TABLE watches(
  search_id INTEGER PRIMARY KEY REFERENCES searches(id) ON DELETE CASCADE,
  interval_minutes INTEGER NOT NULL,
  active_start TEXT,
  active_end TEXT,
  baseline_done INTEGER NOT NULL DEFAULT 0,
  last_run TEXT,
  next_run TEXT
);

-- What a watch found that the web app shows as an alert.
CREATE TABLE notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
  listing_key TEXT,
  kind TEXT NOT NULL,
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- Things remembered between runs: map lookups (`precision` is "exact" for a full postcode, else "area"),
-- the assistant's answers, and small settings such as which assistant is selected.
CREATE TABLE geocache(
  query TEXT PRIMARY KEY,
  lat REAL,
  lon REAL,
  status TEXT NOT NULL,
  precision TEXT NOT NULL DEFAULT 'area',
  ts TEXT NOT NULL
);

CREATE TABLE llm_cache(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  ts TEXT NOT NULL
);

CREATE TABLE settings(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
