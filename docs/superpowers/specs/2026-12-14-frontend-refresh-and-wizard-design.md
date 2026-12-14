# Frontend refresh and getting-started wizard

Date: 2026-12-14
Status: proposed

## Problem

The web UI works, but it was built for its operator. The people who use it day to
day (an MRI technologist, a French teacher) meet engineering words ("Rank All",
"cosine", "LLM rerank", "embedding"), a sources page that reads like a config
file, and no guidance on what to do first. A new person is seeded with the
engineering template (titles "Senior Backend Engineer", a $180,000 pay floor,
seniority "senior/staff"), so their first fetch hides almost every job that
actually fits them, and nothing on screen says why.

Visually the app is a thin Bootstrap-like default: 14 px text, several helper
classes that are used but never defined, a global reset that strips spacing from
fieldsets and lists, no mobile layout, and a few WCAG 2.1 AA failures.

This spec covers:

1. Findings ranked by impact, with file references.
2. A visual direction, design tokens and component specs, all in plain CSS.
3. A "Getting started" checklist per person, with progress derived from real state.
4. Page-by-page changes.
5. A phased implementation plan with test notes.

Constraints: FastAPI + Jinja2 + HTMX, server-rendered, no JS framework, no web
fonts (the app runs locally and should work offline), no new runtime services.

## How this was reviewed

- Read every template in `shortlist_web/templates/`, `static/style.css`,
  `static/kanban.js`, `static/settings.js`, every module in `shortlist_web/routes/`,
  plus `shortlist/profiles.py`, `shortlist/config.py` (seed prefs),
  `shortlist/sources/catalog.py`, `shortlist/store/db.py`, `shortlist/store/runs.py`
  and `shortlist_tui/workers.py` / `data.py`.
- Ran the app on a throwaway config and data dir (port 8791) with two seeded
  people and four jobs, and viewed Jobs, Sources, Settings and Job detail at
  1280 px and 390 px wide with Playwright. Checked the job description HTML,
  ARIA attributes and landmarks in the live DOM.
- Computed WCAG contrast ratios for every current and proposed color pair (numbers below).

## Findings ranked by impact

Severity uses the repo's review scale: CRITICAL, HIGH, MEDIUM, LOW.

### CRITICAL

**F1. Job descriptions are rendered as raw HTML (stored XSS from job feeds).**
`templates/job_detail.html:30` renders `{{ job.description_md | safe }}`. Remotive
and RemoteOK store the feed's `description` field unchanged
(`shortlist/sources/curated/remotive.py:57`, `remoteok.py:37`), and that field is
HTML written by whoever posted the job. Verified live: a description of
`<b>Bold</b>` came out as a real `<b>` element. Any `<img onerror>` or `<a href="javascript:">`
in a third-party posting runs in the Shortlist origin, which can post to every
`/p/{slug}/...` endpoint (delete jobs, overwrite prefs, start paid tailoring).
Fix: drop `| safe`. The block is already `white-space: pre-wrap`, so plain text
is what it was designed to show. If formatted descriptions are wanted later,
convert to text at ingest (as Greenhouse, Ashby and Workday already do with
`_strip_html` / `_html_to_text`), never by trusting the markup at render time.

### HIGH

**F2. New people start with someone else's job search.** `profiles.create`
writes `DEFAULT_PREFS_YAML` (`shortlist/config.py:32`): titles "Senior Backend
Engineer" and "Staff Engineer", `comp_floor_usd: 180000`, seniority `senior`,
`staff`. The job list hides non-fitting jobs by default
(`routes/jobs.py:655-657`), so an MRI technologist's first fetch shows only
software jobs, or nothing. Seen in the live run: with seed prefs, three of four
MRI jobs were hidden and the one visible job was "Senior Backend Engineer".
Fix: ask for titles, place and pay floor when the person is created (see the
wizard section), and treat unchanged seed titles as "not done" in the checklist.

**F3. No guided path; the order of steps is invisible.** The person lands on an
empty Jobs table that says "Click Fetch" (`_joblist_table.html:37`). Fetch then
does nothing useful without a resume, real prefs and at least one source with
something to search. None of that is explained. Fix: the Getting started
checklist.

**F4. Long-running work gives little or misleading feedback.**
- The header buttons (`base.html:42-49`) fire and forget. The only feedback is
  a one-line toast ("fetch started") plus a monospace log list
  (`#status-feed`, `base.html:53`) built from an in-memory list
  (`routes/actions.py:238-246`) that is lost on restart and never says "done"
  in plain words.
- `#status-feed` polls `/status` every 2 seconds on every page, forever, even
  when nothing is running.
- Nothing stops a double click. A second Fetch starts a second fetch;
  `runs._close_stale_and_prune` then marks the first run "interrupted" while it
  is still running (`shortlist/store/runs.py:93-104`), so the Logs page lies.
- Tailoring has no completion signal on the page that started it.
Fix: an activity panel driven by the existing `task_runs` table, buttons that
disable while their run is active, and a server-side guard (see components and
phase 0).

**F5. Errors from plain (non-HTMX) forms replace the whole page with a toast fragment.**
`toast()` returns a bare `<div class="toast">`. These routes use it as the full
response to a normal form post or link:
`routes/profiles.py:535,539` (create person), `routes/profiles.py:554,556`
(delete person), `routes/resume.py:68` (upload), `routes/resume.py:93,95`
(export download), `routes/jobs.py:727,729` (Track). The person sees a blank
page with one colored line and no navigation. Fix: re-render the page with an
inline error (pattern already used by Settings and Sources).

**F6. Fetch can 500 or silently do nothing.** `routes/actions.py:371` calls
`load_prefs` without a guard (a broken `prefs.yaml` is a 500), and Fetch starts
even when no source is switched on, then reports nothing useful. Fix: check
prefs and `catalog.is_enabled` first and answer with a toast that links to
Settings or Sources.

**F7. Mobile layout is broken.** At 390 px the header nav overflows, the person
switcher and the Fetch / Rank / Purge buttons are pushed off screen, the
toolbar wraps into a jumble and the table scrolls the whole page sideways
(live screenshot). `style.css:28-44` has no wrap and no breakpoint. Fix: header
and table responsive rules in the component specs.

**F8. WCAG 2.1 AA failures.**

| Issue | Where | Criterion |
|---|---|---|
| Muted text `#6c757d` on page bg `#f8f9fa` is 4.45:1 | `style.css:12`, used by `.dim` everywhere | 1.4.3 |
| Links `#0d6efd` on page bg are 4.27:1 | `style.css:13,228` | 1.4.3 |
| Withdrawn badge `#6c757d` on `#e2e3e5` is 3.65:1 | `style.css:148` | 1.4.3 |
| Input and button borders `#dee2e6` on white are 1.3:1, so field edges are not perceivable | `style.css:10,52` | 1.4.11 |
| Kanban moves are drag-only; no keyboard path | `applications.html`, `kanban.js` | 2.1.1 |
| Person switcher `<select>` has no label | `base.html:33` | 1.3.1, 4.1.2 |
| Toast and status regions are not live regions, so screen readers never hear "fetch started" or errors | `base.html:52-53` | 4.1.3 |
| Row checkboxes and "select all" have no accessible name beyond a title | `_job_row.html:2`, `_joblist_table.html:21` | 1.3.1, 4.1.2 |
| Field hints and errors are not tied to inputs (`aria-describedby`, `aria-invalid`) | `settings.html:6-40`, `sources.html:40-43` | 1.3.1, 3.3.1 |
| Sortable headers do not expose sort state (`aria-sort`) and use `href="#"` | `_joblist_table.html:6-13` | 1.3.1 |
| "Open" links open a new tab without saying so; link text is ambiguous next to the title link | `_job_row.html:14`, `job_detail.html:11` | 2.4.4, 3.2.5 (advisory) |
| Badges and table text at 0.75 x 14 px = 10.5 px | `style.css:21,136` | readability, not a strict AA fail |

### MEDIUM

**F9. Jargon in the main controls.** "Rank All" (title "cosine score every job
- free"), "Rank Selected (LLM)" ("costs $$"), "Score", "Tailor", "Purge
Untailored", "board tokens", "Company ATS API", "Embedding model", "Rerank
model", "Jobs sent to the rerank model" (`base.html:42-49`,
`job_list.html:62-67`, `settings.html:85-90`, `catalog.py`). Proposed plain
labels are in the copy table below.

**F10. Destructive action in the global header.** "Purge Untailored" sits next to
Fetch on every page (`base.html:45-49`). It deletes every untailored job for the
person. One confirm dialog is the only guard. Move it out of the header into a
"Clean up" section at the bottom of the Jobs page (or Settings), worded as
"Delete jobs you haven't tailored".

**F11. Sources page reads as a config dump.** Live screenshot: every card's
checkbox is ticked even though none has anything to search, so "on" and
"running" disagree and the only clue is an absent "· running" span
(`sources.html:20-29`). Labels, textareas and help text run together on one
line because `.small` and `.source-card` are never defined in CSS and the global
reset removed fieldset padding. Twenty cards in one long form, with planned
("Not built yet") sources mixed in.

**F12. Settings mixes one person's preferences with shared, operator-only config.**
`settings.html:46-98`. A job seeker editing their pay floor scrolls past API
key variable names and model IDs. Shared config belongs behind a disclosure for
the operator.

**F13. Job detail cannot start tailoring.** It says "Click Tailor on the jobs
list to generate" (`job_detail.html:53`), so the person has to go back, find the
row and press a button with no confirmation of cost. Materials appear as raw
markdown in `<pre>` blocks with no copy or download.

**F14. Empty and filtered states mislead.** When every job is hidden by the fit
filter, the page says "No jobs found. Click Fetch" (`_joblist_table.html:36-38`)
even though `unfit_count` is known. Applications shows a bare dash character per empty
column (`applications.html:21`). Costs says "No ranking runs yet." for the
by-model table, which also lists tailoring.

**F15. Undefined CSS and a heavy reset.** Classes used but never styled:
`.small`, `.source-card`, `.inline-form`, `.profile-list`, `.field` outside
`.settings-form`, `.track-form label`. `style.css:3` resets margin and padding on
every element, which is why fieldsets, lists and paragraphs on Sources, Logs and
People have no breathing room.

**F16. People pages are dead ends.** `profiles_list.html` and `profiles_new.html`
extend `base_plain.html`, which has no header. There is no way back to a
person's jobs except a name link, and no Cancel on "Add a person".
"Short name" (slug) is a technical concept shown to non-technical people.

**F17. HTMX loads from a CDN without integrity.** `base.html:8` pulls
`https://unpkg.com/htmx.org@2.0.4` with no `integrity` attribute. The app is
local, so this adds a third-party dependency, breaks offline use, and lets the
CDN run code in the app. Vendor `htmx.min.js` into `static/`.

**F18. Inconsistent titles and headings.** Some titles use a spaced hyphen
("Logs - Maria") and others an em dash with "Shortlist" in place of the person
(costs, settings, applications, job detail pages).
Pick one pattern: `{Page} - {Person} - Shortlist`. Headings: "Cost dashboard"
vs "Costs" in nav. UI copy also uses em dashes; the house style is spaced
hyphens.

### LOW

**F19. No active nav state.** Nothing shows which page you are on. Add
`aria-current="page"` and style it.

**F20. Job list toolbar repeats `hx-include` five times** (`job_list.html`).
Wrap the filters in one `<form>` with one `hx-get` and `hx-trigger`, which also
gives Enter-to-submit and a no-JS fallback.

**F21. Costs page shows four-decimal dollars and token counts** first. For the
operator that is fine; for a job seeker it is noise. Lead with "This month" in
two decimals, keep detail below.

**F22. Missing favicon** (404 on every page load). Add a small SVG.

**F23. The person switcher navigates on `change`**, so arrow-keying through the
`<select>` with some browsers jumps pages. Wrap it in a form with a "Go" button,
or keep `onchange` but only for pointer input. Low because Chrome and Firefox
only fire `change` on commit for closed selects.

## Visual direction: "Calm ledger"

A quiet, paper-like workspace that feels like a well-kept notebook, not a
dashboard. Job hunting is stressful; the UI should lower the temperature:

- Warm off-white page, white cards, one deep spruce-green accent. Green reads as
  "go, steady" without the alarm of red or the corporate blue of every SaaS app.
- A serif for page titles only (system serif stack, no downloads), a clean
  system sans for everything else at 16 px. The serif gives warmth and makes
  each page's title feel like a heading in a document.
- Generous spacing, few borders, no heavy shadows. Color is reserved for
  meaning: status badges, the one primary action per screen, and errors.
- Numbers (match, pay, dates) use tabular figures so columns line up.

### Design tokens

Replace the `:root` block in `static/style.css`. All text pairs were measured.

```css
:root {
  /* Type */
  --font-sans: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-serif: "Iowan Old Style", "Palatino Linotype", Charter, "Bitstream Charter", Georgia, serif;
  --font-mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --text-xs: 0.8125rem;   /* 13px, meta only, never below */
  --text-sm: 0.875rem;    /* 14px, hints, table meta */
  --text-md: 1rem;        /* 16px, body */
  --text-lg: 1.25rem;     /* 20px, section titles */
  --text-xl: 1.75rem;     /* 28px, page titles (serif) */
  --leading: 1.55;

  /* Color: surfaces */
  --bg: #f6f4ef;          /* warm paper */
  --surface: #ffffff;
  --surface-sunk: #eceae4;
  --line: #dcdad3;        /* decorative dividers only */
  --line-strong: #7a8580; /* input and button borders, 3.82:1 on white */

  /* Color: text */
  --text: #1f2a2e;        /* 13.37:1 on --bg */
  --text-muted: #5b6763;  /* 5.36:1 on --bg, 5.89:1 on white */

  /* Color: accent and states */
  --accent: #2f6f62;        /* links, focus; 5.35:1 on --bg, 5.88:1 on white */
  --accent-strong: #256054; /* primary button bg; white text 7.29:1 */
  --accent-tint: #e3f0ea;   /* success / done tint; --accent-strong on it 6.22:1 */
  --info: #1f5c8f;   --info-tint: #e6f0f8;     /* 6.09:1 */
  --warn: #946200;   --warn-tint: #fdf3dc;     /* 4.75:1 */
  --danger: #a8362a; --danger-tint: #f9e6e3;   /* 6.51:1 on white, 5.41:1 on tint */
  --neutral: #4d5753; --neutral-tint: #eceae4; /* 6.23:1 */

  /* Space (4px base) */
  --space-1: 0.25rem; --space-2: 0.5rem; --space-3: 0.75rem;
  --space-4: 1rem;    --space-5: 1.5rem; --space-6: 2rem; --space-7: 3rem;

  /* Shape and depth */
  --radius-sm: 6px; --radius: 10px; --radius-pill: 999px;
  --shadow: 0 1px 2px rgb(31 42 46 / 6%), 0 1px 1px rgb(31 42 46 / 4%);
  --focus: 0 0 0 3px var(--surface), 0 0 0 5px var(--accent);

  /* Layout */
  --page-max: 1200px;
  --form-max: 46rem;
  --control-h: 2.5rem;    /* 40px targets */
}
```

Contrast check (WCAG 2.1, computed):

| Pair | Ratio | Use |
|---|---|---|
| `--text` on `--bg` | 13.37 | body |
| `--text-muted` on `--bg` / white | 5.36 / 5.89 | hints, meta |
| `--accent` on `--bg` / white | 5.35 / 5.88 | links, focus ring |
| white on `--accent-strong` | 7.29 | primary button |
| `--danger` on white | 6.51 | errors, danger button |
| `--line-strong` on white | 3.82 | input borders (1.4.11 needs 3) |
| status text on its tint | 4.75 to 6.23 | badges, toasts |

No dark mode in this pass. Tokens are named so a `prefers-color-scheme: dark`
block can be added later by overriding the same variables.

### Base rules

- Replace the global `* { margin: 0; padding: 0 }` with `box-sizing` only, plus
  targeted resets (`body`, headings, `p`, `ul.plain`). This restores fieldset,
  list and paragraph spacing that F11 and F15 lost.
- `body { font: var(--text-md)/var(--leading) var(--font-sans); }`
- `h1 { font-family: var(--font-serif); font-size: var(--text-xl); font-weight: 600; }`
  `h2 { font-size: var(--text-lg); }` `h3 { font-size: var(--text-md); }`
- `:focus-visible { outline: none; box-shadow: var(--focus); border-radius: var(--radius-sm); }`
  on every interactive element. Never remove focus without this replacement.
- `.visually-hidden` utility for screen-reader-only text.
- `@media (prefers-reduced-motion: reduce)` disables the spinner animation and transitions.
- Define every helper class in use: `.muted` (replaces `.dim`, keep `.dim` as an
  alias during migration), `.hint`, `.small` (alias of `.hint`), `.error-text`.

### Components

Each component is a class set in `style.css`. No component needs JavaScript.

**App header (`base.html`).**
- Row 1: wordmark "Shortlist" (links to the person's Jobs), person switcher
  (labelled "Person", visible label on wide screens, `aria-label` always),
  activity indicator (see below).
- Row 2: primary nav as tabs: Getting started (only while incomplete, with
  "3 of 6" count), Jobs, Applications, Resume, Preferences, Sources. A "More"
  `<details>` menu holds Costs, Logs, People, Shared settings.
- The current page link gets `aria-current="page"` and a 3 px `--accent` underline.
- Fetch and Rank leave the header. They move to the Jobs page action bar and the
  checklist, where their context (what they do, when last run) can be shown.
- Under 720 px: nav becomes a horizontally scrollable tab strip
  (`overflow-x: auto; scrollbar-width: thin`), switcher stays visible, "More"
  collapses into the same strip.

**Buttons.**

| Class | Look | Use |
|---|---|---|
| `.btn` | white bg, `--line-strong` border, `--text` | secondary actions |
| `.btn.btn-primary` | `--accent-strong` bg, white text, no border | the one main action per view |
| `.btn.btn-quiet` | no border, `--accent` text, underline on hover | tertiary (Cancel, Show more) |
| `.btn.btn-danger` | white bg, `--danger` border and text; filled on hover | destructive |
| `.btn[aria-busy="true"]`, `.htmx-request.btn` | spinner before label, `cursor: progress`, 70% opacity | while running |
| `.btn:disabled` | `--surface-sunk` bg, `--text-muted` text | |

Min height `var(--control-h)`, padding `0 var(--space-4)`, radius `--radius-sm`,
weight 600 for primary. Every HTMX button that starts work gets
`hx-disabled-elt="this"`.

**Cards.** `.card` = white, 1 px `--line`, `--radius`, `--shadow`, padding
`--space-5`. `.card-header` (title + optional actions, flex, wrap),
`.card-footer` (muted, small). Rename the kanban's `.card` to `.app-card` to
free the name.

**Badges.** `.badge` pill, `--text-xs`, weight 600, padding `2px 10px`. Tones:
`.tone-neutral`, `.tone-info`, `.tone-success`, `.tone-warn`, `.tone-danger`.
Status map: new = neutral, tailored = info, applied = info, screen = warn,
interview = success, offer = success with a leading check glyph, rejected =
danger, withdrawn = neutral. Status text is shown capitalised ("Interview").
Badges never carry meaning by color alone; the word is always there.

**Match pill** (replaces the bare score number). `.match` shows the 0 to 100
score with a short label: 80+ "Strong match", 60 to 79 "Good match", 40 to 59
"Possible", below 40 "Weak", none "Not scored yet". Thresholds live in one
Python helper so the list, detail page and tests agree.

**Tables (`.table`).** Full width inside a `.table-wrap` with `overflow-x: auto`
so only the table scrolls on small screens, never the page. Header row
`--surface-sunk`, `--text-sm`, weight 600. Rows 1 px `--line`, hover
`--bg`. Numeric columns `.num` right aligned with `font-variant-numeric:
tabular-nums`. Sortable headers are `<button>`s inside `<th aria-sort="...">`.
Under 720 px the job table drops Location, Posted and the checkbox column
(`.hide-sm`) and stacks company under title.

**Forms.**
- `.field` = label above control, hint below, error below hint, gap `--space-1`,
  max width `--form-max`.
- Controls: min height `--control-h`, padding `--space-2 --space-3`, 1 px
  `--line-strong`, `--radius-sm`, white bg, inherit font. Textareas use the
  sans font, not monospace, except the YAML editors.
- Hint: `<p class="hint" id="{name}-hint">`, referenced by the control's
  `aria-describedby`.
- Error: `<p class="error-text" id="{name}-error">` with a leading "Error:" in
  `.visually-hidden`; the control gets `aria-invalid="true"` and the error id in
  `aria-describedby`. A form-level error summary `role="alert"` lists the fields
  and links to them.
- Fieldsets: `--radius`, 1 px `--line`, padding `--space-4 --space-5`, legend
  weight 600.
- Toggle row (`.toggle`): checkbox + label + one-line description, for source
  on/off and booleans.

**Toasts.** One container in `base.html`:
`<div id="toast" class="toast-region" role="status" aria-live="polite" aria-atomic="true">`.
`_toast.html` renders `.toast.tone-{info|success|error}` with an icon glyph,
the message, an optional link (`link_href`, `link_text`), and a close button.
Errors use a second region `#toast-alert` with `role="alert"`, or set
`role="alert"` on the error toast element. Position: top of the content column,
sticky under the header, not floating over content. Info toasts fade after 8
seconds via CSS animation (`animation-delay`), errors stay until closed.
Severity names: add `success`; keep `info` and `error`.

**Activity panel** (replaces `#status-feed`). A single line under the header:
- Idle: hidden, or "Last search: today 10:42 - 132 jobs found. View log" in muted text.
- Running: spinner + plain sentence ("Finding jobs for Maria... 3 of 9 sources
  done") + "Details" disclosure with the last 5 progress lines + "View log".
- Finished since last poll: success or error toast tone, with a link to the
  relevant page ("See new jobs", "See log").
Data: `runs.list_runs(db, limit=5)` and `runs.lines(db, run_id)` for the running
run. Polling is conditional: the partial renders `hx-trigger="every 2s"` only
while a run has `status == "running"`; otherwise it renders without a trigger,
and the action buttons re-arm it by returning `HX-Trigger: run-started`
(the panel listens with `hx-trigger="run-started from:body"`). When a run
finishes, the panel response sets `HX-Trigger: run-finished`, and the Jobs table
and checklist listen for it to refresh themselves. Route:
`GET /p/{slug}/activity` (keep `/status` as an alias until tests move).

**Empty states.** `.empty-state`: an inline SVG line icon (decorative,
`aria-hidden`), one sentence saying why it is empty, and one button for the next
step. Never a lone dash character.

**Disclosure (`details`).** Keep native `<details>`. Summary gets a rotating
chevron via `::before`, `--control-h` min height, focus ring.

## Plain-language copy

Applies across the app. Engineering terms stay available in hints and on the
operator-only pages.

| Today | Proposed | Note |
|---|---|---|
| Fetch | Find new jobs | button |
| Rank All | Score matches | hint: "Compares each job to your resume. Free." |
| Rank Selected (LLM) | Double-check with AI | hint: "Asks Claude to re-read the jobs you ticked. Small cost." |
| Score | Match | column and detail |
| Tailor | Tailor resume | hint: "Writes a resume and cover letter for this job. Small cost." |
| Open | Posting | plus `.visually-hidden` "(opens in a new tab)" and an external-link glyph |
| show N that don't fit | Show N hidden jobs | hint: "Jobs that miss your titles, places or pay floor" |
| min score | Minimum match | |
| Purge Untailored | Delete jobs you haven't tailored | moved to Clean up |
| Settings (nav) | Preferences | person-specific; shared config moves under More |
| Short name | Web address name | hint: "Used in links, like /p/maria. Lowercase letters, numbers and dashes." Auto-filled from the name. |
| Company ATS API / Job search API / Feed / Scraped | Employer career sites / Job search sites / Job feeds / Public listings | `access` shown as a group heading, not a label per card |
| Companies (board tokens) | Companies | hint keeps the boards.greenhouse.io example |
| Embedding model, Rerank model, Jobs sent to the rerank model | unchanged | operator-only section |
| move to / Track | Update status / Save | job detail |
| rank started (cosine only) | Scoring your matches. This takes a minute or two. | toast |
| fetch started | Finding new jobs. You can keep working. | toast |
| tailoring job 12... | Writing a tailored resume for {company}. About a minute. | toast |

## Getting started wizard

### Decision: checklist plus guided pages, not a multi-step form

A multi-step form would duplicate the Settings, Sources and Resume forms and
drift from them. Every step already has a page that validates and saves. What
is missing is order, a clear "done" signal and a way back. So:

- A per-person **Getting started** page with a checklist whose state is derived
  from real data on every view. No stored progress except a "dismissed" flag.
- Each step links into the existing page with `?from=start`. That page shows a
  slim "Step 3 of 6" banner with a one-line instruction and "Back to getting
  started", and after a successful save redirects back to the checklist.
- One exception: **Add a person** gains three fields (titles, where, pay floor),
  because the seed prefs actively hurt results (F2) and asking up front is
  cheaper than detecting and repairing later.

### Where it lives

| Surface | Behaviour |
|---|---|
| `GET /p/{slug}/start` | Full checklist page. New people are redirected here after creation (`routes/profiles.py:541`). |
| Jobs page (`job_list.html`) | Compact card above the toolbar showing the next undone step and "3 of 6 done", while required steps remain and not dismissed. |
| Header nav | "Getting started (3 of 6)" tab while incomplete and not dismissed. |
| More menu | "Getting started" link always, so a dismissed checklist is reachable later. |

### Steps, done-checks and copy

Data source module: `shortlist/onboarding.py` (domain layer, so the TUI could
reuse it). One function:

```python
def progress(profile: Profile, config_path: Path) -> Checklist: ...
```

It returns frozen dataclasses: `Checklist(steps: tuple[Step, ...], done: int,
required: int, next_step: Step | None, running: str | None)` and
`Step(key, title, why, state, detail, href, action_label, required)` where
`state` is one of `todo`, `done`, `attention`, `running`, `locked`. All checks
are cheap (one file stat, one prefs load, four `SELECT ... LIMIT 1` or `COUNT`
queries), so it runs on every view without caching.

New store helpers in `shortlist/store/db.py` (one query each, tested):
`count_jobs(path)`, `count_scored(path)` (`score IS NOT NULL`),
`count_tailored(path)` (`tailor_outputs`), `count_in_status(path, statuses)`.

| # | Key | Title (shown) | Why line | Done when | Attention when | Links to |
|---|---|---|---|---|---|---|
| 1 | `person` | Add {name} | "Each person gets their own resume, jobs and board." | always (the page exists) | | People |
| 2 | `resume` | Add your resume | "Shortlist compares every job to it, so this comes first." | `resume_path` exists and its stripped text is at least 200 characters | file exists but under 200 characters ("Your resume looks very short. Paste the full text.") | `/resume?from=start` |
| 3 | `prefs` | Say what you want and where | "Job titles, places and the lowest pay you'd take. Jobs that miss these are hidden." | prefs load, and `titles` differ from the seed titles `["Senior Backend Engineer", "Staff Engineer"]` | prefs fail to load (link to Advanced); or titles changed but `locations` empty and `remote_ok` false ("No places set, so every location passes.") | `/settings?from=start#what` |
| 4 | `sources` | Choose where to look | "Pick the job sites and employers to search." | at least one `catalog.built()` source where `catalog.is_enabled(prefs, info)` | an enabled source has `missing_env` ("LinkedIn needs a key that isn't set. Ask whoever set up Shortlist."); or a search-type source is on and `search_locations` is empty | `/sources?from=start` |
| 5 | `ai_key` | Connect AI (optional) | "Needed to tailor resumes and double-check matches. Matching works without it." | `config_path` exists and `os.environ.get(cfg.anthropic.key_env_var)` is non-empty | `config.yaml` missing | `/settings?from=start#shared` (operator section). Copy says "This step is for whoever set up Shortlist." |
| 6 | `fetch` | Find your first jobs | "Searches the sources you picked. Takes a few minutes." | `count_jobs > 0` | last `fetch` run has `status == "error"` (show its summary, link to Logs); or last fetch `ok` with 0 jobs ("No jobs found. Try more sources or broader titles.") | button "Find new jobs" (hx-post `/fetch`) inline in the step |
| 7 | `rank` | Score your matches | "Puts the jobs most like your resume at the top." | `count_scored > 0` | last `rank` run `error` | button "Score matches" (hx-post `/rank?mode=no-llm`) |
| 8 | `tailor` | Tailor a resume for one job (optional) | "Pick a job you like and get a resume and cover letter written for it." | `count_tailored > 0` | step 5 not done: state `locked`, text "Connect AI first" | Jobs page sorted by match |
| 9 | `apply` | Track an application (optional) | "When you apply, mark it so Applications keeps your place." | `count_in_status(applied, screen, interview, offer, rejected) > 0` | | Applications |

Step dependencies: 6 is `locked` until 2, 3 and 4 are done (button disabled
with the reason in text, not only a tooltip). 7 is `locked` until 2 and 6 are
done. 8 is `locked` until 5 and 7 are done. Required steps: 1, 2, 3, 4, 6, 7
(the count "3 of 6" counts only these six). Optional steps 5, 8 and 9 are listed
separately under "When you're ready" and never block "set up".

`running`: if a `fetch` or `rank` run is `running` (from `runs.list_runs`), that
step shows `running` with the activity sentence, and the checklist partial polls
every 3 seconds until it is not running. When nothing is running, it does not poll.

### Page layout (`getting_started.html`)

- H1 (serif): "Getting started, {name}".
- Lead: "Six steps. Most people finish in about 15 minutes, plus waiting for the first search."
- Progress: `<progress value="3" max="6">` with visible text "3 of 6 done"
  (native element, labelled via `aria-labelledby`).
- Ordered list `<ol class="steps">`. Each `<li>` has a state icon
  (check / number / warning / spinner, all `aria-hidden`), the title as an
  `<h2>`, the why line, the state as text (`.visually-hidden` "Done" /
  "Not started" / "Needs attention" / "Running" / "Locked: {reason}"), the
  detail line for attention, and the action. Done steps collapse to one line with
  "Change" as a quiet link.
- The next undone step is visually emphasised (accent left border, primary
  button). Only that step's button is primary.
- Footer: "Hide this checklist" (quiet button, POST `/start/dismiss`) and
  "You can open it again from More."
- When all required steps are done: replace the list header with "You're set
  up. New jobs will appear on your Jobs page." and a primary "Go to jobs". After
  that first completion view, the nav tab and Jobs card disappear on their own
  (no dismiss needed).

### Dismiss and restore

- `POST /p/{slug}/start/dismiss` writes `getting_started_dismissed: true` into
  the person's `profile.yaml` (data root, already per-person and read only for
  `display_name`; `load()` ignores unknown keys). Returns a redirect to Jobs.
- `POST /p/{slug}/start/restore` removes the key. Linked from the More menu
  entry when dismissed.
- Not stored in `prefs.yaml`: `Prefs` is `extra="forbid"` and prefs is the
  person's search, not UI state.

### Guided page behaviour (`?from=start`)

- `page_context` gains `from_start: bool` and `step: Step | None`.
- A shared partial `_step_banner.html` renders at the top of Resume, Preferences
  and Sources when `from_start`: "Step 3 of 6: Say what you want and where.
  Fill in the What and Where boxes, then press Save." plus "Back to getting started".
- The save forms carry `<input type="hidden" name="next" value="start">`. On a
  successful save the routes redirect to `/p/{slug}/start` instead of
  `?saved=1`. Validate `next` against an allowlist (`{"start"}`), never redirect
  to a free-form URL.
- Preferences with `from_start` collapses Shared configuration and Advanced.
- Sources with `from_start` shows a short "Where most people start" note above
  the cards: "Hospitals and clinics: Workday or iCIMS career sites. Schools:
  AppliTrack districts. Anything else: LinkedIn or Indeed searches." This is
  grounded in the catalog's own `targets` text.

### Add a person (changed form)

`profiles_new.html` becomes a short single form (not multi-step):

1. Name (required). "Web address name" auto-filled from the name with a tiny
   inline script (lowercase, dashes), still editable, shown in a disclosure
   "Change the web address" so non-technical people can ignore it.
2. "What jobs are you looking for?" textarea, one per line, required, hint
   "For example: MRI Technologist".
3. "Where?" one location input with the existing `place-options` autocomplete,
   plus "Remote is OK" checkbox.
4. "Lowest yearly pay you'd accept" (optional, number, default empty = 0).

On submit, `profiles.create` gets an optional `prefs_overrides: dict` that is
merged into the seed and validated with `Prefs.model_validate` before anything
is written. Seniority is set to `[]` when the person typed their own titles
(seed "senior/staff" makes no sense for most people). On error, re-render the
form with inline errors (fixes F5 for this route). On success, redirect to
`/p/{slug}/start`.

## Page-by-page changes

### base.html and base_plain.html
- Merge into one base with an optional header (`{% if active %}`), so People
  pages get the header, a "Back to {name}'s jobs" link and the same toast region.
- Vendor HTMX to `static/htmx.min.js` (F17). Keep the 4xx swap handler.
- Header per the component spec; remove Fetch, Rank and Purge buttons.
- `<a class="skip-link" href="#main">Skip to content</a>`; `<main id="main">`.
- Title block pattern `{Page} - {Person} - Shortlist`.
- Favicon `static/favicon.svg` (F22).

### Jobs (`job_list.html`, `_joblist_table.html`, `_job_row.html`)
- Page header: H1 "Jobs for {name}", subline "Last searched {relative time}. {N} shown, {M} hidden."
- Action bar (right of H1): primary "Find new jobs", secondary "Score matches",
  both with `hx-disabled-elt` and the activity triggers.
- Filters in one `<form id="job-filters" hx-get hx-target="#joblist-wrap"
  hx-trigger="input changed delay:300ms from:[type=search], change"
  hx-push-url="true">` (F20). Labels visible: Search, Minimum match, Posted
  within, Remote only, Show hidden jobs.
- "Double-check with AI" moves next to the select-all checkbox as a bulk
  action, enabled only when at least one row is ticked (small inline script or
  `hx-include` check server side, which already returns "no jobs selected").
- Columns: Match (pill), Job (title link on line 1, company muted on line 2),
  Location, Pay, Posted, Status, Actions ("Tailor resume" button, "Posting" link).
- Row checkbox `aria-label="Select {title} at {company}"`; select-all
  `aria-label="Select all shown jobs"`.
- Sortable headers as `<button>` with `aria-sort` (F8).
- Empty states (F14):
  - No jobs at all and checklist incomplete: "No jobs yet. Finish getting started
    to run your first search." + "Getting started".
  - No jobs at all and checklist done: "No jobs yet. Find new jobs to search your
    sources." + primary button.
  - All hidden by fit: "All {M} jobs are hidden because they don't match your
    preferences." + "Show hidden jobs" and "Edit preferences".
  - Filters exclude everything: "No jobs match these filters." + "Clear filters".
- Hidden (unfit) rows, when shown, get a muted style and a "Hidden: {reason}"
  note if the hard filter can return a reason cheaply; otherwise just "Doesn't
  match your preferences".
- "Clean up" `<details>` at the bottom: "Delete jobs you haven't tailored"
  (danger button, existing confirm) (F10).

### Job detail (`job_detail.html`)
- Back link "Back to jobs" preserving filters (use `HX-Current-URL` or `Referer`
  when it is same-origin and under `/p/{slug}/`).
- Header: title (H1, serif), company, location, pay, posted, match pill, status
  badge; "View posting" external link.
- Action card: if not tailored, primary "Tailor resume" (hx-post `/tailor/{id}`;
  disabled with the reason when no AI key). If tailoring is running for this job,
  spinner text and poll the materials section (`hx-get` on a `_materials.html`
  partial, every 3s only while running).
- Status card: "Update status" select with human labels + "Save" (fixes copy;
  error re-renders inline, F5).
- Description: escaped text (F1) in the sans font, `max-width: 70ch`.
- Materials: each as a card with "Copy" (tiny clipboard script with a text
  fallback) and, when the tailor output folder holds `resume.pdf` /
  `cover.pdf` / `.docx`, download links through a new
  `GET /p/{slug}/job/{id}/file/{name}` route with a strict allowlist of names.

### Applications (`applications.html`, `kanban.js`)
- Columns as cards with counts; empty column: "Nothing here yet".
- Each card gets a "Move to" `<select>` + "Move" button in a small form posting
  to `/applications/move/{id}` (keyboard path, F8 2.1.1). With JS, `kanban.js`
  intercepts the form submit and reuses its existing fetch-and-move code, so
  drag and select share one path. Without JS, the route redirects back.
- Show only allowed targets in the select (from the existing `allowed` graph).
- Lead copy: "Move a card when something changes. Drag it, or use Move to."
- Under 720 px: columns stack vertically.

### Resume (`resume.html`)
- Two-card layout: "Upload a file" (PDF, Word, text) and "Edit your resume".
- Upload error re-renders the page with an inline error (F5).
- After upload: info banner "We pulled this text out of your file. Check it,
  fix anything that looks jumbled, then press Save." (existing note, clearer).
- Textarea gets a label ("Resume text, in Markdown"), `aria-describedby` hint
  with a two-line Markdown cheat sheet (headings, bullets).
- Unsaved-changes guard: `beforeunload` only when the textarea is dirty.
- Downloads card: "Download PDF" / "Download Word" as buttons; disabled with
  "Save your resume first" when no `resume.md`. Export errors re-render the page
  with an inline error instead of a bare toast (F5). Keep the page-count note.

### Preferences (`settings.html`, renamed in nav only; URL stays `/settings`)
- Top: "Search preferences for {name}" form, fieldsets "What" (`id="what"`) and
  "Where" (`id="where"`), with hints and errors wired per the form spec.
- Pay floor field: label "Lowest yearly pay you'd accept (USD)", hint "Leave
  0 to see every job. Jobs that list a lower top salary are hidden."
- Shared configuration moves into `<details id="shared">` titled "Shared
  settings (for whoever set up Shortlist)" with a note "These apply to everyone."
  Keep Advanced YAML inside the same operator area (F12).
- After save: success toast-style banner "Saved. Hidden and shown jobs update
  right away; scores update on the next Score matches."

### Sources (`sources.html`)
- Group cards by `access` with group headings (Employer career sites, Job
  search sites, Job feeds, Public listings). Planned sources move to a collapsed
  "Coming later" group at the bottom.
- Each card: `.toggle` row with the switch labelled "Use {label}", a state
  badge with text: "On" (success, runs on next search), "Needs setup" (warn:
  switched on but its list is empty, so it idles; or env key missing), "Off"
  (neutral). This resolves the checked-but-idle confusion (F11) using the same
  `card.on`, `card.switched_on` and `missing_env` the route already computes.
- Settings inside the card as `.field`s with labels above and hints below,
  wired with `aria-describedby`.
- Footer line: "{n} jobs stored. Last searched {relative}." Cooldown as a warn
  badge "Paused until 14:30 after being blocked".
- Sticky save bar at the bottom of the viewport ("Save sources"), since the form
  is long.

### Costs and Logs
- Move into the More menu (operator pages).
- Costs: top cards "This month", "All time", "Per person"; dollars to 2
  decimals in the cards, keep 4 decimals in the detail tables. Fix empty-state
  copy per table (F14). Rename H1 to "Costs".
- Logs: each run summary as a row with a status badge (ok = success, error =
  danger, interrupted = warn, running = info with spinner), kind in plain words
  ("Job search", "Scoring", "AI double-check", "Tailoring"), local time with the
  UTC note. Log lines stay monospace.

### People (`profiles_list.html`, `profiles_new.html`)
- List as cards: name, "Open", and a "Delete" disclosure containing the typed
  confirmation (unchanged safety), so the destructive control is not always visible.
- Add a person: the form described in the wizard section, with Cancel.
- Errors inline (F5).

## Implementation plan

Other agents are editing templates now. Phases are ordered so each lands as
its own PR and keeps the app working. Phase 0 is independent of the visual work
and should go first.

### Phase 0: safety and correctness (small, no visual change)
1. Remove `| safe` in `job_detail.html` (F1).
2. Vendor HTMX into `static/` (F17).
3. `role="status"`/`aria-live` on `#toast`, `aria-label` on the person switcher (F8 subset).
4. Fetch guard: catch prefs load errors, refuse when no source is enabled, with
   toasts that link to the fix (F6).
5. Run guard: `fetch`, `rank` and `tailor` refuse with 409 and a toast when a run
   of the same kind is `running` for this person; add `hx-disabled-elt="this"`
   to the buttons (F4).
6. Inline error re-render for create person, upload, export and Track (F5).

Tests (`tests/integration/test_web_*.py`, TestClient style already used):
- A job whose `description_md` is `<img src=x onerror=alert(1)>` renders
  escaped on `/job/{id}` (assert `&lt;img` present, `<img` absent).
- `GET /static/htmx.min.js` is 200 and `base.html` has no `unpkg.com`.
- Fetch with broken prefs returns 400 toast, not 500; fetch with no enabled
  source returns 400 toast mentioning Sources.
- Second fetch while a `task_runs` row is `running` returns 409.
- Duplicate person create returns 400 with the form re-rendered (assert a
  form field is present in the body).

### Phase 1: tokens, base and components
1. Replace `:root`, the reset and base rules; add component classes from this
   spec; define every currently-undefined class (F15). Keep old class names as
   aliases (`.dim`, `.job-table`, `.toast.info`) so templates still render while
   phase 3 migrates them.
2. New header and nav with `aria-current`, More menu, skip link, merged base
   template, responsive header and `.table-wrap` (F7, F19).
3. Activity panel and `/activity` route on top of `task_runs`; conditional
   polling; `run-started` / `run-finished` triggers (F4). Remove the in-memory
   `task_log` once `/status` callers are gone.

Tests:
- Every page renders 200 for a seeded person (a parametrised smoke test over
  all routes in `_BARE_PATHS` plus job detail).
- `aria-current="page"` appears exactly once per page, on the right link.
- `/activity` with a `running` run contains `hx-trigger="every 2s"`; with none
  running it contains no `every`.
- Manual check, then optional automated: Playwright (already a dependency) at
  390 px asserts `document.documentElement.scrollWidth <= 390` on Jobs, Sources,
  Settings.

### Phase 2: getting started
1. `shortlist/onboarding.py` with `progress()`, plus the four store helpers.
2. `/start`, `/start/dismiss`, `/start/restore`, `getting_started.html`,
   `_checklist_card.html`, `_step_banner.html`; `from_start` in `page_context`;
   `next=start` redirect with allowlist.
3. Add-a-person form with titles, place, pay floor; `profiles.create(...,
   prefs_overrides=...)`; redirect to `/start` (F2, F3).

Tests:
- Unit tests for `progress()` per step and state, building a tmp profile with
  `SHORTLIST_CONFIG_HOME` / `SHORTLIST_DATA_HOME` (existing fixture pattern):
  fresh person (only step 1 done, step 6 locked); resume of 50 chars is
  `attention`; seed titles is `todo`, custom titles is `done`; enabled source
  with missing env is `attention`; one job makes `fetch` done; one scored job
  makes `rank` done; a `tailor_outputs` row makes `tailor` done; a `running`
  fetch run sets `running`; failed last fetch is `attention` with its summary.
- `progress()` makes no more than the planned queries (guard against N+1 by
  counting `connect` calls with a monkeypatch).
- Integration: create person posts titles and lands on `/start`; the stored
  prefs have those titles and `seniority == []`; invalid place re-renders with
  an inline error and writes nothing (assert profile dir absent).
- Dismiss writes the flag and hides the nav tab and Jobs card; restore brings
  them back; `next=https://evil.example` is ignored.

### Phase 3: page-by-page
Jobs, Job detail, Applications, Resume, Preferences, Sources, Costs, Logs,
People, in that order (highest-traffic first). Each page is one PR with its
copy changes from the copy table.

Tests per page:
- Jobs: all-hidden empty state shows the hidden count and both links; filters
  form round-trips through `hx-push-url` query params; `aria-sort` matches
  `sort`/`dir`.
- Job detail: Tailor button present when untailored and key set; disabled with
  reason when key missing; file route rejects names outside the allowlist and
  path traversal (`../`).
- Applications: non-JS move form posts and redirects; disallowed target 400s
  (existing route behaviour).
- Sources: a switched-on source with an empty list shows "Needs setup", not "On".
- Preferences: `from_start` collapses shared settings; save with `next=start`
  redirects to `/start`.
- Update existing assertions that match old copy ("Rank All", "Fetch",
  "fetch started", "Cost dashboard"); grep `tests/integration/test_web_*.py`
  for each string before changing it.

### Phase 4: accessibility and copy verification
- Keyboard pass on every page: tab order, visible focus, every action reachable,
  no traps in the More menu.
- Screen reader spot check (Orca on CachyOS, NVDA on Windows) for toasts,
  activity panel and checklist states.
- Optional automated audit with axe-core injected by Playwright, run locally,
  not in CI until stable.
- Re-run the contrast table if any token changes.

## Out of scope
- Dark mode (tokens are ready for it).
- Changing how ranking or tailoring work, or their costs.
- Per-person API keys; the key stays an operator concern in shared config.
- A JS framework or build step.

## Open questions
1. Should step 8 (tailor) count toward "set up"? This spec says no (optional),
   because it needs the operator's API key.
2. Is 200 characters the right "real resume" threshold, or should it be a word
   count (for example 80 words)?
3. Should "Score matches" run automatically after a successful first fetch?
   It is free (cosine only), which would remove one step, at the cost of a
   longer first wait.

## Decisions (2026-12-14)

- Tailoring is an optional checklist step; a person counts as set up after resume, preferences, sources, first fetch and rank.
- After a fetch finishes, the app runs the free cosine rank automatically (not the paid LLM rerank).
- "Add a person" asks for job titles, place and pay floor; the engineering seed values go away.
- Add an Origin/Host check that rejects state-changing requests from other sites.
- Enforce the daily and monthly budget: refuse paid AI calls (rerank, tailor, study list) once the limit is spent, with a clear message.
- The job description XSS (finding 1) is already fixed with an nh3 allowlist (commit 302a86e).

## Visual direction: Highlighter (chosen 2026-12-14, replaces "Calm ledger")

"Calm ledger" (warm paper ground, serif titles, single green accent) is the most common generated-UI look and was dropped. The chosen direction comes from the app's job: narrowing many postings down to the few worth applying to, the way people mark up printed job listings with a highlighter.

### Tokens

| Token | Hex | Use |
|---|---|---|
| `--ground` | #F4F6F8 | page background (cool, not cream) |
| `--surface` | #FFFFFF | panels, table body, forms |
| `--ink` | #1C2430 | text, icons |
| `--muted` | #556070 | secondary text (check 4.5:1 on both ground and surface) |
| `--line` | #D6DCE2 | borders, rules; inputs need a darker border that meets 3:1 |
| `--action` | #5A2D52 | primary buttons, links, focus ring (aubergine) |
| `--highlight` | #F2B53A | the highlighter: only on jobs that fit and are strong matches |

Status colors for badges (applied, interview, offer, rejected) and flag tones (caution, info) are derived quietly from ink/action/muted; only the highlighter is loud. Verify every text/background pair for WCAG 2.1 AA and list the ratios in a comment at the top of style.css.

### Type

- Atkinson Hyperlegible Next (OFL), self-hosted woff2 in shortlist_web/static/fonts/ (regular, semibold/bold, italic), with a system-ui fallback. Chosen for readability by non-technical users; one family for everything.
- Scale (1.25): 14 / 16 (body) / 20 / 25 / 31. Page titles 31 bold, tight tracking. Body line-height 1.5, measure under 75ch for prose (job descriptions, study lists, help text).
- Numbers in tables and scores use tabular figures (font-variant-numeric: tabular-nums).
- No all-caps labels, no eyebrow labels above headings, no middle-dot meta strings, no arrows appended to buttons.

### The one memorable thing

The highlighter. On the jobs list and job detail, the score of a job that fits and scores in the top band sits on a marigold stroke drawn like a highlighter pen (slightly irregular edge via a CSS mask or skewed pseudo-element, not a pill). It is used nowhere else, so it always means "look at this one". Everything around it stays quiet: no card shadows, no gradients, one modest radius (6px) for inputs and buttons, tables are rows not cards.

### Layout

```
+------------+------------------------------------------+
| Samantha v |  Jobs that fit you            12 of 161  |
|            |                                          |
| Jobs       |  [##88##] Epic Radiant Analyst           |
| Resume     |           Piedmont  Atlanta   On-call    |
| Sources    |  [##81##] PACS Administrator             |
| Preferences|           Wellstar  Marietta  Hybrid     |
| Applied    |   74     Imaging Analyst                 |
|            |           Emory     Remote               |
| Setup 5/6  |                                          |
| [=====-]   |                                          |
+------------+------------------------------------------+
```

- Left sidebar (about 220px): person switcher at top, page links, and the getting-started progress at the bottom until setup is done. Collapses to a top bar with a menu button under 760px; nothing scrolls sideways at 390px.
- Main content left-aligned, max width about 1100px. Page title plus one plain-language line saying what the page is for and what to do next.
- Jobs list rows: score column, title (link) with employer, place and flag badges on a second line. Actions (fetch, rank) live at the top of the Jobs page as named buttons ("Find new jobs", "Score jobs"), not in a global header.
- Motion: none on load. Only responses to actions (a row updating after a status change, the activity panel opening).

### Quality floor

Visible focus ring (2px action color with offset), prefers-reduced-motion respected, keyboard reachable everything, labels tied to inputs, live-region toasts, responsive to 390px. Take Playwright screenshots of each page at 1280px and 390px while building and critique them; remove one decoration before finishing.

## Costs page additions (Phase 3, added 2026-12-14)

The Costs page showed nothing because no paid call had run (all ranking so far was the free cosine mode, and no tailoring or study list had been made). An empty page reads as broken. In Phase 3:

- Empty state: "No paid AI calls yet." plus a short list of what costs money (scoring jobs with AI, tailoring a resume, study lists) and what is free (finding jobs, free scoring).
- Show whether the API key named in config (`anthropic.key_env_var`) is found in the server's environment, without ever showing the key. If missing, say which variable to set.
- Show budget left today and this month against `budget.daily_usd` / `monthly_usd` (0 means no limit), using `shortlist/budget.py` so the numbers match enforcement.
- Per person and per feature (scoring, tailoring, study lists), including $0 rows, so free activity is visible.
