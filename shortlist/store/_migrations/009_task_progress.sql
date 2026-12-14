-- Per-source progress of a fetch run, for the progress bars on the Jobs page.
-- One row per configured source, inserted as 'queued' when the run starts.
-- state: queued | running | done | skipped | failed | stopped
-- `total` is NULL while unknown (the bar is then indeterminate); `label` says
-- what the source is doing now, or why it was skipped or failed.
CREATE TABLE IF NOT EXISTS task_progress (
    run_id     INTEGER NOT NULL REFERENCES task_runs(id) ON DELETE CASCADE,
    source     TEXT NOT NULL,
    position   INTEGER NOT NULL,
    state      TEXT NOT NULL DEFAULT 'queued',
    done       INTEGER NOT NULL DEFAULT 0,
    total      INTEGER,
    label      TEXT NOT NULL DEFAULT '',
    jobs       INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, source)
);
