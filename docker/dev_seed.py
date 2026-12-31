"""A made-up person and job search for local development, run once by docker/dev-start.sh."""

from datetime import UTC, datetime, timedelta

from shortlist import paths, profiles
from shortlist.cli import config_init
from shortlist.models import RawJob
from shortlist.store import db

JOBS = [
    ("Staff Backend Engineer", "Example Health", "Remote (US)", True, 91),
    ("Senior Platform Engineer", "Sample Freight", "Atlanta, GA", False, 82),
    ("Full-Stack Developer", "Demo Studios", "Austin, TX", False, 67),
    ("Python Engineer", "Placeholder Bank", "New York, NY", False, 58),
    ("Support Engineer", "Test Kitchen Co.", "Remote", True, 34),
]
# Wide enough to show most of the jobs above
PREFS = {"titles": ["Engineer", "Developer"], "seniority": [], "locations": ["Atlanta", "Austin"]}
RESUME = """# Local Person

Software engineer with ten years of experience. A made-up resume for local development.

## Experience

- Example Company, senior software engineer: Python and TypeScript services, databases, CI.
- Sample Company, software engineer: web applications, accessibility and testing.

## Skills

Python, TypeScript, SQL, Docker, FastAPI, Vue
"""


def main() -> None:
    done = paths.data_dir() / ".seeded"
    if done.exists():  # only ever once, so that what you delete stays deleted
        return
    config_init()
    found = [p for p in profiles.list_profiles() if p.slug == "local"]
    person = found[0] if found else profiles.create("local", "Local Person", prefs_overrides=PREFS)
    person.resume_path.write_text(RESUME)
    now = datetime.now(UTC)
    for i, (title, company, location, remote, score) in enumerate(JOBS, start=1):
        job = db.upsert_job(
            person.db_path,
            RawJob(
                source="sample",
                external_id=str(i),
                company=company,
                title=title,
                url=f"https://example.com/jobs/{i}",  # type: ignore[arg-type]
                posted_at=now - timedelta(days=i),
                location=location,
                remote=remote,
                description_md=f"{title} at {company}. A made-up posting.",
            ),
        )
        db.update_score(
            person.db_path, job.id, score=score, reason="A made-up score.", model="sample"
        )
    done.touch()


if __name__ == "__main__":
    main()
