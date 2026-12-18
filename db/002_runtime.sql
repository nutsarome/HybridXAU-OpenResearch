CREATE TABLE IF NOT EXISTS binding (
    id INTEGER PRIMARY KEY CHECK(id=1), fingerprint TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS predictions (
    model_id TEXT NOT NULL REFERENCES models, bar_close TEXT NOT NULL,
    regime TEXT NOT NULL, confidence REAL NOT NULL CHECK(confidence BETWEEN 0 AND 1),
    PRIMARY KEY(model_id,bar_close)
) STRICT;
CREATE TABLE IF NOT EXISTS gates (
    model_id TEXT PRIMARY KEY REFERENCES models, incumbent TEXT REFERENCES models,
    passed INTEGER NOT NULL CHECK(passed IN (0,1)), evidence TEXT NOT NULL CHECK(json_valid(evidence))
) STRICT;
PRAGMA user_version=2;
