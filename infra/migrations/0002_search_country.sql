-- Each search belongs to the country it was made for. Everything made so far was for the UK.
ALTER TABLE searches ADD COLUMN country TEXT NOT NULL DEFAULT 'gb';
