-- Rate-limit pauses for one target of a source: a Workday site (host/site),
-- an iCIMS portal (host), or '' for a whole source (Jooble, Adzuna). Each 429
-- in a row adds a strike and a longer pause; a clean fetch deletes the row.
-- `label` is the name people know the target by ("Wellstar Health").
CREATE TABLE IF NOT EXISTS pauses (
    source  TEXT NOT NULL,
    target  TEXT NOT NULL,
    label   TEXT NOT NULL DEFAULT '',
    until   TEXT NOT NULL,
    strikes INTEGER NOT NULL DEFAULT 0,
    reason  TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (source, target)
);
