-- Set when someone asks a running fetch / rank / rerank / tailor to stop.
-- The run checks it between steps and ends with status 'cancelled'; any
-- process (web, TUI, CLI) can set it, since they all share this database.
ALTER TABLE task_runs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0;
