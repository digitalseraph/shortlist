# Plan: job sources from saved reels (2026-12-24)

Add the job boards David found in three saved reels. Access was researched on 2026-12-24 (feeds fetched, robots.txt and terms read).

## Phase 1: build

Each source follows the Remotive pattern: a module with pure `parse_*` functions and a `Source` subclass, a `<key>_enabled: bool = False` flag in `Prefs` (`shortlist/config.py`), wiring in `shortlist/fetching.py`, a `SourceInfo` entry in `shortlist/sources/catalog.py`, and unit tests on a trimmed real fixture under `tests/fixtures/`.

| Key | Board | Access | Notes |
|---|---|---|---|
| `weworkremotely` | We Work Remotely | RSS `https://weworkremotely.com/remote-jobs.rss` | feedparser |
| `jobspresso` | Jobspresso | RSS `https://jobspresso.co/feed/?post_type=job_listing` | feedparser; poll gently (robots `Disallow: /*?`) |
| `virtualvocations` | Virtual Vocations | RSS `https://www.virtualvocations.com/rss` | teaser only; full details paywalled; note in `caution` |
| `workingnomads` | Working Nomads | JSON `https://www.workingnomads.com/api/exposed_jobs/` | fields url, title, description, company_name, category_name, tags, location, pub_date |
| `powertofly` | PowerToFly | JSON `https://powertofly.com/jobs/rss/` (`{items, status}`) | only 3 items by default: find a paging or size parameter first; if none works, ship with a `caution` |
| `workatastartup` | Work at a Startup (YC) | HTML `https://www.workatastartup.com/jobs`, jobs as Inertia JSON in the `data-page` attribute (`props.jobs`) | send `Accept: text/html` (406 otherwise); no browser |

The three RSS boards share one small class that takes a key and a feed URL, so each keeps its own `source` name and flag. Reuse `_entry_to_rawjob` logic from `shortlist/sources/feeds/rss.py` rather than copying it; refactor it to take the source name if needed, keeping the generic `rss` source's behaviour and tests unchanged.

All Phase 1 sources: `remote=True`, comp via `shortlist.sources._comp.parse_comp_from_text` where a salary string exists, network errors logged and yielding nothing (as Remotive does), `User-Agent` like the existing sources.

## Phase 2: list as planned

`SourceInfo(..., built=False)` entries, shown but not switchable: Built In (server HTML), Dynamite Jobs (server HTML; blocks job-alert bots), Idealist (Algolia, needs Playwright), Career Hound (category gate, needs Playwright).

## Skipped (not in the catalog)

Dice (terms ban robots), SimplyHired (Indeed terms, Cloudflare), FlexJobs (paid, blocks bots), globalwork.ai and remotejobsfinder.co (paid aggregators; globalwork robots blocks), SkipTheDrive (robots blocks job paths), Tribaja (app, probably login), LoopCV (auto-applies; Shortlist never auto-submits), EuropeRemotely, Pangian, Outsourcely, CloudPeeps (defunct).

## Separate follow-up

`otta.com` now redirects to `welcometothejungle.com`; the Otta adapter is out of scope here and stays a task pane item.

## Done when

`uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .` and `uv run mypy` pass; `CHANGELOG.md` has an Unreleased entry; no live network calls in tests.
