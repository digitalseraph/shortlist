from datetime import UTC, datetime
from pathlib import Path

import pytest

from shortlist.models import Job, RawJob
from shortlist.store.db import (
    connect,
    current_version,
    list_jobs,
    mark_source_fetched,
    migrate,
    source_last_fetched,
    upsert_job,
)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "shortlist.sqlite"


def test_migrate_from_zero_to_latest(db_path: Path):
    migrate(db_path)
    assert current_version(db_path) == 9


def test_migrate_is_idempotent(db_path: Path):
    migrate(db_path)
    migrate(db_path)
    migrate(db_path)
    assert current_version(db_path) == 9


def test_migrate_creates_jobs_table(db_path: Path):
    migrate(db_path)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
    names = {r[0] for r in rows}
    assert {"jobs", "sources", "events", "_schema_version"} <= names


def test_jobs_unique_constraint(db_path: Path):
    import sqlite3

    migrate(db_path)
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO jobs (source, external_id, company, title, url, "
            "posted_at, discovered_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "greenhouse",
                "gh_1",
                "Acme",
                "Eng",
                "https://x",
                "2026-04-25T09:00:00Z",
                "2026-04-28T12:00:00Z",
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO jobs (source, external_id, company, title, url, "
                "posted_at, discovered_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "greenhouse",
                    "gh_1",
                    "Acme",
                    "Eng",
                    "https://x",
                    "2026-04-25T09:00:00Z",
                    "2026-04-28T12:00:00Z",
                ),
            )


def _raw(external_id: str = "gh_1", *, title: str = "Senior Backend Engineer") -> RawJob:
    return RawJob(
        source="greenhouse",
        external_id=external_id,
        company="Acme",
        title=title,
        url="https://example.com/jobs/" + external_id,
        posted_at=datetime(2026, 4, 25, 9, 0, tzinfo=UTC),
        location="Remote - US",
        remote=True,
    )


def test_upsert_inserts_new_job(db_path):
    migrate(db_path)
    job = upsert_job(db_path, _raw())
    assert isinstance(job, Job)
    assert job.id > 0
    assert job.title == "Senior Backend Engineer"
    assert job.status == "new"


def test_upsert_updates_existing_job(db_path):
    migrate(db_path)
    a = upsert_job(db_path, _raw(title="Old Title"))
    b = upsert_job(db_path, _raw(title="New Title"))
    assert a.id == b.id
    assert b.title == "New Title"


def test_refetch_never_moves_posted_at_later(db_path):
    """Dateless sources stamp each fetch with now; the job must still age."""
    migrate(db_path)
    first = upsert_job(db_path, _raw())
    later = _raw().model_copy(update={"posted_at": datetime(2026, 5, 9, tzinfo=UTC)})
    assert upsert_job(db_path, later).posted_at == first.posted_at
    earlier = _raw().model_copy(update={"posted_at": datetime(2026, 4, 1, tzinfo=UTC)})
    assert upsert_job(db_path, earlier).posted_at == datetime(2026, 4, 1, tzinfo=UTC)


def test_list_jobs_returns_all(db_path):
    migrate(db_path)
    upsert_job(db_path, _raw("gh_1"))
    upsert_job(db_path, _raw("gh_2"))
    jobs = list_jobs(db_path)
    assert len(jobs) == 2


def test_list_jobs_filters_by_status(db_path):
    migrate(db_path)
    upsert_job(db_path, _raw("gh_1"))
    upsert_job(db_path, _raw("gh_2"))
    jobs = list_jobs(db_path, status="new")
    assert len(jobs) == 2
    jobs = list_jobs(db_path, status="applied")
    assert jobs == []


def test_source_fetched_marker(db_path):
    migrate(db_path)
    assert source_last_fetched(db_path, "greenhouse") is None
    when = datetime(2026, 4, 28, 12, 0, tzinfo=UTC)
    mark_source_fetched(db_path, "greenhouse", when)
    got = source_last_fetched(db_path, "greenhouse")
    assert got == when


def test_update_score(db_path):
    migrate(db_path)
    job = upsert_job(db_path, _raw())
    from shortlist.store.db import update_score

    update_score(db_path, job.id, score=42, reason="hard filter pass", model="hard_filter")
    out = list_jobs(db_path)[0]
    assert out.score == 42
    assert out.score_reason == "hard filter pass"
    assert out.scored_with_model == "hard_filter"


def test_migrate_to_v2_creates_embeddings_tables(db_path: Path):
    migrate(db_path)
    assert current_version(db_path) == 9
    with connect(db_path) as conn:
        names = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','virtual')"
            )
        }
    assert "job_embeddings" in names
    assert "resume_embeddings" in names
    assert "scoring_runs" in names


def test_sqlite_vec_extension_loads(db_path: Path):
    migrate(db_path)
    with connect(db_path) as conn:
        row = conn.execute("SELECT vec_version()").fetchone()
    assert row is not None


def test_upsert_embedding_round_trips(db_path: Path):
    import numpy as np

    from shortlist.store.db import get_embedding, upsert_embedding

    migrate(db_path)
    job = upsert_job(db_path, _raw())
    vec = np.arange(384, dtype=np.float32) / 384.0
    upsert_embedding(db_path, job.id, vec)
    out = get_embedding(db_path, job.id)
    assert out is not None
    np.testing.assert_allclose(out, vec, atol=1e-6)


def test_cosine_top_k_returns_ordered_job_ids(db_path: Path):
    import numpy as np

    from shortlist.store.db import cosine_top_k, upsert_embedding

    migrate(db_path)
    j1 = upsert_job(db_path, _raw("gh_1", title="Senior Backend Engineer"))
    j2 = upsert_job(db_path, _raw("gh_2", title="Frontend Engineer"))
    j3 = upsert_job(db_path, _raw("gh_3", title="ML Engineer"))

    rng = np.random.default_rng(0)
    target = rng.standard_normal(384).astype("float32")
    target /= np.linalg.norm(target)

    near = target + rng.standard_normal(384).astype("float32") * 0.01
    near /= np.linalg.norm(near)
    far = -target

    upsert_embedding(db_path, j1.id, near)
    upsert_embedding(db_path, j2.id, target)
    upsert_embedding(db_path, j3.id, far)

    top = cosine_top_k(db_path, target, k=2)
    assert [j for (j, _d) in top] == [j2.id, j1.id]


def test_cosine_top_k_falls_back_to_full_scan_above_knn_limit(db_path: Path):
    """sqlite-vec MATCH caps k at 4096; verify full-scan path matches MATCH ranking."""
    import numpy as np

    from shortlist.store.db import _VEC_KNN_LIMIT, cosine_top_k, upsert_embedding

    migrate(db_path)
    rng = np.random.default_rng(42)
    target = rng.standard_normal(384).astype("float32")
    target /= np.linalg.norm(target)

    for i in range(8):
        job = upsert_job(db_path, _raw(f"gh_{i}", title=f"Job {i}"))
        vec = target + rng.standard_normal(384).astype("float32") * (0.01 * (i + 1))
        vec /= np.linalg.norm(vec)
        upsert_embedding(db_path, job.id, vec)

    knn = cosine_top_k(db_path, target, k=8)
    huge = cosine_top_k(db_path, target, k=_VEC_KNN_LIMIT + 100)
    assert [j for (j, _d) in huge] == [j for (j, _d) in knn]
    for (_, dk), (_, dh) in zip(knn, huge, strict=True):
        assert abs(dk - dh) < 1e-4


def test_migrate_to_v3_creates_applications_and_contacts(db_path: Path):
    migrate(db_path)
    assert current_version(db_path) == 9
    with connect(db_path) as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "applications" in names
    assert "contacts" in names
    assert "tailor_outputs" in names


def test_contacts_cascade_delete_with_application(db_path: Path):
    migrate(db_path)
    job = upsert_job(db_path, _raw())
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO applications (job_id, applied_at) VALUES (?, ?)",
            (job.id, "2026-04-28T12:00:00Z"),
        )
        conn.execute(
            "INSERT INTO contacts (application_id, name, created_at) VALUES (?, ?, ?)",
            (job.id, "Jane Doe", "2026-04-28T12:00:00Z"),
        )
    with connect(db_path) as conn:
        conn.execute("DELETE FROM applications WHERE job_id = ?", (job.id,))
    with connect(db_path) as conn:
        rows = conn.execute("SELECT COUNT(*) FROM contacts").fetchone()
    assert rows[0] == 0


def test_source_urls_lists_stored_urls_for_one_source(tmp_path):
    from datetime import UTC, datetime

    from shortlist.models import RawJob
    from shortlist.store import db as store_db

    db = tmp_path / "db.sqlite"
    store_db.migrate(db)
    for source, eid in (("workday", "a"), ("workday", "b"), ("lever", "c")):
        store_db.upsert_job(
            db,
            RawJob(
                source=source,
                external_id=eid,
                company="Acme",
                title="Analyst",
                url=f"https://example.com/{eid}",
                posted_at=datetime(2026, 12, 1, tzinfo=UTC),
            ),
        )
    assert store_db.source_urls(db, "workday") == {"https://example.com/a", "https://example.com/b"}
