-- Remember how precise a cached position is: a full postcode ("exact") or only an area ("area").
ALTER TABLE geocache ADD COLUMN precision TEXT NOT NULL DEFAULT 'area';
