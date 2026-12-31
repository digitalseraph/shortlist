# Shortlist

Personal job-search assistant. Discovers postings from ATS APIs, scraped boards, curated sources,
and RSS feeds; ranks them against your resume and preferences; generates a tailored resume, cover
letter, and notes for each target role; and tracks the full application lifecycle. **You apply
manually** — Shortlist surfaces and prepares; it never auto-submits.

**Status: v0.1.0 — feature-complete.**

| Plan | What shipped |
|------|-------------|
| 1 | Greenhouse ATS, SQLite store, hard filter, Typer CLI |
| 2 | Lever / Ashby / Workable / SmartRecruiters; sentence-transformers embeddings; Haiku rerank |
| 3 | Sonnet tailoring → Markdown + PDF; status state machine; contacts CRUD |
| 4 | Textual TUI — job list, detail, applications board, settings |
| 5 | Scraped aggregators (Indeed, LinkedIn, Glassdoor) via Playwright; 24 h auto-cooldown |
| 6 | Curated boards (HN, RemoteOK), Wellfound, Otta, generic RSS; tag-driven GitHub Release |
| 7 | Multi-person profiles - `shortlist profile`, `--profile`, `/p/<slug>/` web UI, combined costs |

---

## Quick install

```bash
git clone https://github.com/digitalseraph/shortlist
cd shortlist
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium  # only needed for scraped sources
```

## Try it or develop in containers

With Docker or Podman you need nothing else installed:

```bash
docker compose up               # http://localhost:8765, with a made-up person and jobs
docker compose run --rm test    # style, types and all tests
```

It has its own data and no API keys, and restarts by itself when you edit the code. The top of
[`compose.yaml`](compose.yaml) has the other commands and how to add your own keys.

## First run

One-time setup, then a golden-path session:

```bash
shortlist config init                          # write shared config.yaml to ~/.config/shortlist/
shortlist profile create david --name "David"  # create your profile (also runs db init)
$EDITOR ~/.config/shortlist/profiles/david/prefs.yaml   # company lists, job title prefs, location

shortlist fetch                                # pull jobs, then a free cosine rank (--no-rank skips it)
shortlist rank --no-llm                        # re-run the free pass: hard filter + cosine similarity
shortlist list                                 # inspect results

cp .env.example .env && $EDITOR .env          # add ANTHROPIC_API_KEY and source keys
shortlist rank                                 # full pipeline: adds Haiku rerank (Prefs key)
shortlist tailor <job_id>                      # Sonnet: resume.md + cover.md + notes.md → PDF
shortlist track <job_id> --status applied --applied-via "company website"
shortlist resume list                          # saved resumes; * marks the one in use
shortlist resume use v2                        # rank and tailor with resume.v2.md (then re-rank)
shortlist resume export -f pdf --resume v2     # formatted PDF of any saved resume
shortlist contacts add <job_id> --name "Jane Doe" --email jane@acme.com --role recruiter
shortlist tui                                  # browse everything in the TUI
shortlist web                                  # launch browser UI at http://127.0.0.1:8765
```

## Environment variables

Shortlist reads API keys and settings from the environment. Put them in a `.env` file instead of exporting them in every shell:

- `.env` in the folder you run `shortlist` from (for example this repo), or
- `~/.config/shortlist/.env` to use them from anywhere.

Copy `.env.example` to start; it lists every variable Shortlist reads from `.env`. Only those (and any `*_API_KEY`) are taken from the files; anything else, such as `ANTHROPIC_BASE_URL`, proxies or the config/data path overrides, is ignored with a warning, so a `.env` in some other project can't redirect your API key. Variables already set in your shell win, then the project `.env`, then the config dir's `.env`. `.env` is in `.gitignore`, so keys stay out of git. Tests never load `.env` (they set `SHORTLIST_NO_DOTENV=1`).

## Web UI

`shortlist web` launches a server-rendered browser interface (FastAPI + HTMX) on
`http://127.0.0.1:8765` by default. No Node, no build step — just `pip install` and go.

```bash
shortlist web                        # default: 127.0.0.1:8765
shortlist web --port 9000            # custom port
shortlist web --host 0.0.0.0         # expose on LAN: turn on logins first (below)
                                     # also set SHORTLIST_ALLOWED_HOSTS=<this machine's LAN name or IP>
```

### Logins

Until you add a login, anyone who can open Shortlist can see and change everyone's data.
Before sharing it, open **Logins** in the sidebar on the computer Shortlist runs on and create
your admin login. From then on everyone signs in:

- An **admin** sees every person, the People and Logins pages, and the shared settings.
- A **person's** login sees only the profile it's tied to. They can fetch, rank, tailor and edit
  their own resume and preferences; paid AI calls still count against the shared budget.

Logins live in `accounts.json` in the config dir (scrypt hashes, mode 600) and the session
signing key in `session.key` beside it. Setting a new password signs that login out everywhere.
Locked out of the only admin login? Delete `accounts.json`, then create the admin login again.
Create the first login before starting a tunnel (such as Cloudflare Tunnel): a tunnel's requests
arrive from this computer, so it could reach the first-login form.

Every page is scoped to a person at `/p/<slug>/...`, with a header dropdown to switch and an
"add a new person" link alongside it. Pages mirror the TUI:

| Page | URL | What it shows |
|------|-----|---------------|
| Jobs | `/p/<slug>/` | Scored job table with live search filter and per-row Tailor button |
| Job detail | `/p/<slug>/job/{id}` | Full JD, tailored resume/cover/notes previews, status tracker |
| Applications | `/p/<slug>/applications` | Kanban columns by status (tailored → offer / rejected) |
| Costs | `/p/<slug>/costs` | This person's spend, plus the combined total across everyone |
| Resume | `/p/<slug>/resume` | Keep several resumes, pick the one used for ranking and tailoring, upload, edit, download PDF or Word |
| Settings | `/p/<slug>/settings` | Editable, validated YAML editor for config.yaml and prefs.yaml |

Old pre-multi-person bookmarks (`/`, `/applications`, `/costs`, `/settings`, `/resume`) still
work - they redirect to the active profile's version. A bookmarked `/job/{id}` link does not:
it 404s and needs the `/p/<slug>/` prefix. See
[docs/usage.md](docs/usage.md#multiple-people) for `profile create`/`list`/`delete` and
`--profile`.

Global **Fetch** and **Rank** buttons in the header dispatch background tasks and report
results in a polling status strip at the top of every page. The `shortlist web` command
is a thin wrapper — all job logic runs through the same `shortlist_tui.workers` path
used by the TUI.

## Sources

| Source | Type | Default | Prefs key |
|--------|------|---------|-----------|
| Greenhouse | ATS API | enabled | `greenhouse_companies` |
| Lever | ATS API | enabled | `lever_companies` |
| Ashby | ATS API | enabled | `ashby_companies` |
| Workable | ATS API | enabled | `workable_companies` |
| SmartRecruiters | ATS API | enabled | `smartrecruiters_companies` |
| Indeed | Scraped | **disabled** | `indeed_queries` |
| LinkedIn | Scraped | **disabled** | `linkedin_queries` |
| Glassdoor | Scraped | **disabled** | `glassdoor_queries` |
| Wellfound | Scraped | enabled | `wellfound_queries` |
| Otta | Scraped | enabled | `otta_queries` |
| HN Who is Hiring? | Curated | enabled | `hn_enabled: true` |
| RemoteOK | Curated | enabled | `remoteok_enabled: true` |
| Working Nomads | Curated | **disabled** | `workingnomads_enabled: true` |
| PowerToFly | Curated | **disabled** | `powertofly_enabled: true` |
| Work at a Startup | Scraped | **disabled** | `workatastartup_enabled: true` |
| We Work Remotely | RSS | **disabled** | `weworkremotely_enabled: true` |
| Jobspresso | RSS | **disabled** | `jobspresso_enabled: true` |
| Virtual Vocations | RSS | **disabled** | `virtualvocations_enabled: true` |
| RSS feeds | RSS | enabled | `rss_urls` |

ATS APIs are the recommended primary path — public JSON, no scraping risk. Scraped sources are
best-effort and may trigger cooldowns. See [docs/troubleshooting.md](docs/troubleshooting.md).

## Cost guide

| Operation | Model | Typical cost |
|-----------|-------|-------------|
| `rank` (30 jobs) | Haiku 4.5 | $0.01 – $0.05 |
| `tailor` (1 job) | Sonnet 4.6 | $0.10 – $0.30 |
| `--no-llm` path | none | $0.00 |

Set `budget.daily_usd` and `budget.monthly_usd` in `~/.config/shortlist/config.yaml` to cap
spending. The tool will stop calling the API when a cap is reached.

## System dependencies

PDF rendering requires `pandoc` and `pdflatex` on PATH:

- Arch / CachyOS: `sudo pacman -S pandoc texlive-core texlive-latex`
- macOS: `brew install pandoc basictex`

Without them, `shortlist tailor` still writes Markdown — only the PDF step is skipped.

## Docs

| Document | Purpose |
|----------|---------|
| [docs/tutorial.md](docs/tutorial.md) | Zero-to-tailored walkthrough |
| [docs/architecture.md](docs/architecture.md) | Module map, data flow, schema |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Scraped source bans, PDF issues, API errors |
| [docs/usage.md](docs/usage.md) | TUI key bindings and CLI reference |
| [docs/presentation.md](docs/presentation.md) | Marp slide deck for meetup / portfolio |
| [docs/spec.md](docs/spec.md) | Original design spec |
| [docs/plans/](docs/plans/) | Per-plan implementation notes |

## Testing

```bash
pytest -m "not browser and not live"            # unit + integration (CI default)
RUN_LIVE=1 pytest -m live                       # opt-in: network smoke tests
RUN_LIVE=1 pytest -m "browser and live"         # opt-in: live scrape smoke
```

Coverage target: 80%. Current: 82%.

## License

MIT.

Place names for search-location autocomplete come from [GeoNames](https://www.geonames.org/) (CC BY 4.0).
