-- History of fetch / rank / tailor runs, so past logs survive a restart.
CREATE TABLE IF NOT EXISTS task_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,              -- fetch | rank | rerank | tailor
    started_at  TEXT NOT NULL,              -- ISO 8601 UTC
    finished_at TEXT,
    status      TEXT NOT NULL,              -- running | ok | error | interrupted
    summary     TEXT
);

CREATE TABLE IF NOT EXISTS task_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id  INTEGER NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
    at      TEXT NOT NULL,
    level   TEXT NOT NULL,                  -- info | warning | error
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_log_run_id ON task_log (run_id);
