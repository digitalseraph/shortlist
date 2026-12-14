-- The process that started a run. A server restart kills its threads but
-- leaves the row 'running'; with the pid we can tell the run is gone, show it
-- as interrupted and let Stop close it at once. NULL for runs from before.
ALTER TABLE task_runs ADD COLUMN pid INTEGER;
