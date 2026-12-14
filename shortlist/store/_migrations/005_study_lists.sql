-- One study list per job: what the resume already covers, what to say
-- differently, and what to learn. Redoing a list replaces the row.
CREATE TABLE IF NOT EXISTS study_lists (
    job_id      INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    items_json  TEXT NOT NULL,              -- JSON array of {requirement, status, evidence, study}
    model       TEXT NOT NULL,
    resume_hash TEXT NOT NULL,              -- sha256 of the resume text used
    created_at  TEXT NOT NULL               -- ISO 8601 UTC
);
