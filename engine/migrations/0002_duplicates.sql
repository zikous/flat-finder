-- Finding the same home listed twice (on two portals, or relisted under a new id).
--
-- `listing_blocks` is a small index of what two listings must share to be worth comparing at all: the same number
-- of bedrooms, a close rent, and a nearby spot (a grid cell). It keeps comparisons to a handful per listing.
CREATE TABLE listing_blocks(
  listing_key TEXT PRIMARY KEY,
  bedrooms INTEGER,
  rent_pcm INTEGER,
  cell_x INTEGER NOT NULL,
  cell_y INTEGER NOT NULL,
  analysed_hash TEXT  -- the content hash this listing was last compared at; NULL = not compared yet
);
CREATE INDEX ix_listing_blocks ON listing_blocks(cell_x, cell_y, bedrooms);

-- A listing that is a copy of an earlier one points at the original, never at another copy.
CREATE TABLE listing_matches(
  listing_key TEXT PRIMARY KEY,
  original_key TEXT NOT NULL,
  score REAL NOT NULL,
  matched_at TEXT NOT NULL
);
CREATE INDEX ix_listing_matches_original ON listing_matches(original_key);
