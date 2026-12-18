-- v1. One database per demo account reference and exact broker symbol.
-- Run once on a new database. Every writer must also enable foreign keys.
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
BEGIN IMMEDIATE;

CREATE TABLE models (
    model_id TEXT PRIMARY KEY,
    created_utc TEXT NOT NULL,
    feature_version TEXT NOT NULL,
    dataset_hash TEXT NOT NULL,
    artifact_path TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('CANDIDATE','SHADOW','CHAMPION','RETIRED','REJECTED')),
    metadata_json TEXT NOT NULL CHECK (json_valid(metadata_json))
) STRICT;
CREATE UNIQUE INDEX one_champion ON models(stage) WHERE stage = 'CHAMPION';

CREATE TABLE validation_folds (
    evaluation_id TEXT NOT NULL,
    model_id TEXT NOT NULL REFERENCES models,
    train_start TEXT NOT NULL,
    train_end TEXT NOT NULL,
    test_start TEXT NOT NULL,
    test_end TEXT NOT NULL,
    trades INTEGER NOT NULL CHECK (trades >= 0),
    sharpe REAL,
    max_dd_pct REAL CHECK (max_dd_pct >= 0),
    net_pnl REAL NOT NULL,
    PRIMARY KEY (evaluation_id, model_id, test_start),
    CHECK (train_start < train_end AND train_end <= test_start AND test_start < test_end)
) STRICT;

CREATE TABLE ml_reports (
    ts TEXT PRIMARY KEY,
    model_id TEXT NOT NULL REFERENCES models,
    valid_until TEXT NOT NULL CHECK (valid_until > ts),
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    CHECK (json_extract(payload,'$.timestamp_utc') IS ts
       AND json_extract(payload,'$.model_id') IS model_id
       AND json_extract(payload,'$.valid_until_utc') IS valid_until)
) STRICT;
CREATE TABLE desk_reports (
    ts TEXT PRIMARY KEY,
    valid_until TEXT NOT NULL CHECK (valid_until > ts),
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    CHECK (json_extract(payload,'$.timestamp_utc') IS ts
       AND json_extract(payload,'$.valid_until_utc') IS valid_until)
) STRICT;

-- One publication per second at most. Store the exact outbound document.
CREATE TABLE signals (
    ts TEXT PRIMARY KEY,
    ml_ts TEXT NOT NULL REFERENCES ml_reports,
    desk_ts TEXT NOT NULL REFERENCES desk_reports,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    CHECK (ml_ts <= ts AND desk_ts <= ts AND json_extract(payload,'$.timestamp_utc') IS ts)
) STRICT;

-- An outbound heartbeat may shorten the source lifetime, never extend it.
CREATE TRIGGER validate_signal BEFORE INSERT ON signals
WHEN NOT EXISTS (
    SELECT 1 FROM ml_reports AS m, desk_reports AS d
    WHERE m.ts = NEW.ml_ts AND d.ts = NEW.desk_ts
      AND json_extract(NEW.payload,'$.symbol') = json_extract(m.payload,'$.symbol')
      AND json_extract(NEW.payload,'$.symbol') = json_extract(d.payload,'$.symbol')
      AND json_type(NEW.payload,'$.ttl_seconds') = 'integer'
      AND json_extract(NEW.payload,'$.ttl_seconds') BETWEEN 1 AND 300
      AND unixepoch(NEW.ts) + json_extract(NEW.payload,'$.ttl_seconds')
          <= min(unixepoch(m.valid_until), unixepoch(d.valid_until))
)
BEGIN
    SELECT RAISE(ABORT, 'missing, mismatched or expired signal source');
END;

CREATE TABLE controls (
    revision INTEGER PRIMARY KEY CHECK (revision >= 1),
    request_id TEXT NOT NULL UNIQUE,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('VETO','RESUME')),
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    published_utc TEXT,
    ack_utc TEXT,
    CHECK (json_extract(payload,'$.request_id') IS request_id
       AND json_extract(payload,'$.timestamp_utc') IS ts
       AND json_extract(payload,'$.revision') IS revision
       AND json_extract(payload,'$.action') IS action),
    CHECK (published_utc IS NULL OR published_utc >= ts),
    CHECK (ack_utc IS NULL OR (published_utc IS NOT NULL AND ack_utc >= published_utc))
) STRICT;

-- Full snapshots include positions and the EA's own acknowledgement fields.
CREATE TABLE account_snapshots (
    ts TEXT PRIMARY KEY,
    payload TEXT NOT NULL CHECK (json_valid(payload)),
    CHECK (json_extract(payload,'$.timestamp_utc') IS ts
       AND json_extract(payload,'$.account_mode') IS 'DEMO')
) STRICT;

-- Never mix an observed demo account with hypothetical shadow or OOS P&L.
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    comparison_id TEXT NOT NULL,
    arm TEXT NOT NULL CHECK (arm IN ('EA_ONLY','EA_ML','EA_ML_AGENT')),
    mode TEXT NOT NULL CHECK (mode IN ('DEMO','SHADOW','OOS')),
    symbol TEXT NOT NULL,
    currency TEXT NOT NULL,
    start_utc TEXT NOT NULL,
    end_utc TEXT CHECK (end_utc > start_utc),
    initial_equity REAL NOT NULL CHECK (initial_equity > 0),
    config_json TEXT NOT NULL CHECK (json_valid(config_json)),
    UNIQUE (comparison_id, mode, arm)
) STRICT;
CREATE TABLE equity_samples (
    run_id TEXT NOT NULL REFERENCES runs,
    ts TEXT NOT NULL,
    equity REAL NOT NULL,
    PRIMARY KEY (run_id, ts)
) STRICT;
CREATE TABLE closed_trades (
    run_id TEXT NOT NULL REFERENCES runs,
    trade_id TEXT NOT NULL,
    opened_utc TEXT NOT NULL,
    closed_utc TEXT NOT NULL CHECK (closed_utc >= opened_utc),
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    lots REAL NOT NULL CHECK (lots > 0),
    entry_price REAL NOT NULL CHECK (entry_price > 0),
    exit_price REAL NOT NULL CHECK (exit_price > 0),
    net_pnl REAL NOT NULL,
    signal_timestamp_utc TEXT CHECK (signal_timestamp_utc <= opened_utc),
    PRIMARY KEY (run_id, trade_id)
) STRICT;
CREATE INDEX trades_by_close ON closed_trades(run_id, closed_utc);

CREATE TABLE audit_log (
    event_id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('EA','ML','DESK','BRIDGE','CONTROL','TRAINER')),
    event TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (length(trim(reason)) BETWEEN 1 AND 512),
    run_id TEXT REFERENCES runs,
    details_json TEXT CHECK (json_valid(details_json))
) STRICT;
CREATE INDEX audit_recent ON audit_log(ts DESC, event_id DESC);

PRAGMA user_version = 1;
COMMIT;
