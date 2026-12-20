"""Guided walkthroughs: one per page, plus a full tour that visits them in order.

Each step points at part of a page with a CSS selector, and `static/tour.js`
highlights it with a note beside it. A step whose part isn't on the page right
now (an empty list, a narrow screen, an admin-only section) is skipped, so
steps marked `optional` are the ones that depend on what the page holds.
Wording follows the help page: button and field names match the pages.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    title: str
    body: str
    target: str = ""  # CSS selector; empty shows the note in the middle of the page
    optional: bool = False  # only on the page in some states
    admin: bool = False  # explains something only admins see, so only admins get it


@dataclass(frozen=True)
class Tour:
    key: str
    title: str
    summary: str  # for the list on the help page
    path: str | None  # under /p/<slug>, or from the site root for /profiles and /logins
    steps: tuple[Step, ...]


_PAGE_HELP = Step(
    "Help on every page",
    "Help with this page opens the help for the page you're on. "
    "Show me how starts its walkthrough.",
    ".page-help",
)

_TOURS = (
    Tour(
        "start",
        "Getting started",
        "The setup checklist and the menu",
        "/start",
        (
            Step(
                "Your progress",
                "How many of the setup steps are done.",
                ".progress-line",
                optional=True,
            ),
            Step(
                "Setup steps",
                "Do these in order. Each step says why it matters, and its button takes you "
                "to the right page. Done steps get a tick, and Change takes you back to one.",
                "#checklist ol.steps",
            ),
            Step(
                "Your next step",
                "The highlighted step is the one to do now.",
                ".step.is-next",
                optional=True,
            ),
            Step(
                "When you're ready",
                "Steps you can do any time. Setup doesn't wait for them.",
                "#checklist ul.steps",
            ),
            Step(
                "Hide the checklist",
                "Hides it from the sidebar and the Jobs page. Open it again from "
                "Getting started in the sidebar.",
                ".steps-footer",
                optional=True,
            ),
            Step(
                "Person",
                "Each person has their own resume, preferences, sources and jobs. "
                "Switch between the people you can see here.",
                ".person-switch",
            ),
            Step(
                "The main pages",
                "Jobs, Applications, Resume, Sources and Preferences. The number beside "
                "Jobs is how many jobs fit you, and the one beside Applications is how many "
                "are in progress.",
                'nav[aria-label="Pages"]',
            ),
            Step(
                "Help and records",
                "Getting started, Help, what the AI has cost, and a log of every run.",
                ".nav-more",
            ),
            Step(
                "Setup card",
                "Shows how far setup has got and the next step. Click it to come back here.",
                ".setup-card",
                optional=True,
            ),
            Step("Sign out", "Signs you out of Shortlist.", ".sign-out", optional=True),
            _PAGE_HELP,
        ),
    ),
    Tour(
        "jobs",
        "Jobs",
        "Finding, filtering, sorting and opening jobs",
        "/",
        (
            Step(
                "Find new jobs",
                "Searches your sources for new postings, then scores them. It takes a few "
                "minutes, and you can keep working while it runs.",
                '.page-actions [hx-post$="/fetch"]',
            ),
            Step(
                "Score jobs",
                "Compares jobs with your resume again. Use it after you change your resume. Free.",
                '.page-actions [hx-post*="/rank"]',
            ),
            Step(
                "Add a job",
                "Adds a job you found somewhere else. Paste its link and Shortlist reads "
                "the details from the posting.",
                '.page-actions a[href$="/jobs/new"]',
            ),
            Step(
                "At a glance",
                "How many jobs fit you, how many were posted this week, and how many "
                "applications are in progress. Click the last one to open the board.",
                ".stats",
                optional=True,
            ),
            Step(
                "Your next setup step",
                "Until setup is done, the next step waits here.",
                ".next-step",
                optional=True,
            ),
            Step(
                "Progress",
                "While something is running, its progress shows here. Open Details to "
                "follow along, or stop a run that's taking too long.",
                "#activity",
                optional=True,
            ),
            Step(
                "Search",
                "Words in the job title, company, location or description, like a scanner "
                "model or a skill. The list updates as you type.",
                ".field-search",
            ),
            Step("Lowest match", "Only jobs scoring at least this much.", ".field:has(#f-min)"),
            Step("Posted within", "How recent a posting must be.", ".field:has(#f-age)"),
            Step(
                "Pay at least",
                "Only jobs that list at least this much pay. Jobs that don't list pay stay "
                "unless Pay listed is ticked.",
                ".field:has(#f-pay)",
            ),
            Step(
                "Found on",
                "Only jobs from one source.",
                ".field:has(#f-source)",
                optional=True,
            ),
            Step(
                "Remote, pay and hidden jobs",
                "Remote only shows only remote jobs. Pay listed shows only jobs that say "
                "what they pay. Show hidden jobs also shows jobs that miss your "
                "preferences, greyed out.",
                ".filter-checks",
            ),
            Step(
                "Status",
                "Click a status to show only those jobs. The number is how many jobs have it.",
                '.chip-group:has([name="status"])',
            ),
            Step(
                "Hide jobs that mention",
                "Hides jobs that ask for things like travel, on-call, nights or weekends, "
                "or working onsite only.",
                '.chip-group:has([name="hide"])',
            ),
            Step(
                "Filters you've set",
                "Click a chip to remove that filter, or Clear all to remove every one.",
                ".active-filters",
                optional=True,
            ),
            Step(
                "How many",
                "How many jobs match, and how many are hidden because they don't match "
                "your preferences.",
                ".bulk-count",
                optional=True,
            ),
            Step(
                "Jobs a page",
                "How many jobs show on a page: 25, 50, 100, 200, 500 or 1000.",
                ".per-page",
                optional=True,
            ),
            Step(
                "What the marks mean",
                "Opens a key to every score, label and status in the table.",
                "#legend",
                optional=True,
            ),
            Step(
                "Sort",
                "Click a column heading to sort by it, and again to reverse the order. "
                "Sorting covers every job that matches your filters, not only this page.",
                ".job-table thead",
                optional=True,
            ),
            Step(
                "Match score",
                "How closely the job fits your resume, out of 100. A highlighted score "
                "is a strong match that fits your preferences.",
                "#job-tbody tr:first-child .score",
                optional=True,
            ),
            Step(
                "A job",
                "Click its title, or anywhere on its row, to open it. Under the title are "
                "the company, the place and labels: some are worth checking before you "
                "apply, like travel, and some are good to know, like hybrid.",
                "#job-tbody tr:first-child td:has(.job-title)",
                optional=True,
            ),
            Step(
                "Status",
                "Where the job is: New until you act on it, then Tailored, Applied and so on.",
                "#job-tbody tr:first-child .badge",
                optional=True,
            ),
            Step(
                "Tailor and Posting",
                "Tailor writes a resume and cover letter for this job, at a small cost. "
                "Posting opens the original on the employer's site.",
                "#job-tbody tr:first-child .actions-cell",
                optional=True,
            ),
            Step(
                "Double-check with AI",
                "Tick jobs in the first column, or Select all on this page, then press this. "
                "The AI reads each job and your resume and updates the score. Costs a little.",
                "#rerank-selected",
                optional=True,
            ),
            Step("Pages", "Move between pages of jobs.", ".pager", optional=True),
            Step(
                "No jobs to show",
                "When the list is empty, this says why and what to do next.",
                ".empty-state",
                optional=True,
            ),
            Step(
                "Clean up",
                "Deletes every job you haven't tailored a resume for, except jobs you added "
                "yourself. Tailored jobs and your applications stay. This can't be undone.",
                ".clean-up",
            ),
        ),
    ),
    Tour(
        "job",
        "A job's page",
        "Tailoring, the study list and tracking one job",
        None,  # a job's own page: the help page links to one
        (
            Step("Back to jobs", "Returns to the Jobs list.", ".back-link"),
            Step(
                "Match score",
                "How closely this job fits your resume, out of 100.",
                ".score-big",
            ),
            Step(
                "The job",
                "Its title, company, place, pay and when it was posted.",
                ".job-head .meta",
            ),
            Step(
                "Labels",
                "Things worth checking before you apply, like travel, and things good "
                "to know, like hybrid.",
                ".job-head .flags",
                optional=True,
            ),
            Step(
                "Hidden from the list",
                "This job misses your preferences, so the Jobs list hides it.",
                ".job-main > .step-note",
                optional=True,
            ),
            Step(
                "Tailored resume",
                "Tailor resume writes a resume and a cover letter for this job, starting "
                "from your resume, plus notes for you. It takes about a minute. Costs a little.",
                "#materials",
            ),
            Step(
                "Download or copy",
                "Download the tailored resume and cover letter as files, or press Copy "
                "to copy the text.",
                "#materials .downloads",
                optional=True,
            ),
            Step(
                "Job description",
                "The full posting.",
                'section[aria-labelledby="jd-title"]',
            ),
            Step(
                "Study list",
                "Shows which requirements you already meet, which to describe differently, "
                "and what to read up on before a screening. Redo makes it again, and it "
                "says when your resume changed since. Costs a little.",
                "#study",
            ),
            Step(
                "Track this job",
                "Shows the status now. Pick a new one under Move to and press Save status. "
                "The job then shows on the Applications board.",
                ".track-form",
            ),
            Step(
                "View posting",
                "Opens the original posting on the employer's site, in a new tab.",
                '.job-actions a[target="_blank"]',
            ),
            _PAGE_HELP,
        ),
    ),
    Tour(
        "add_job",
        "Add a job",
        "Adding a job you found somewhere else",
        "/jobs/new",
        (
            Step(
                "Link to the posting",
                "The only thing you must fill in. Copy it from your browser's address bar. "
                "Adding the same link again updates the job.",
                ".field:has(#f-url)",
            ),
            Step(
                "Job title",
                "Leave it empty and Shortlist reads it from the link.",
                ".field:has(#f-title)",
            ),
            Step(
                "Company",
                "Leave it empty and Shortlist reads it from the link.",
                ".field:has(#f-company)",
            ),
            Step(
                "Location",
                "Where the job is. Tick Remote job if it's remote.",
                ".field:has(#f-location)",
            ),
            Step(
                "Yearly pay",
                "Like 85000, $85,000 or 85k. Leave it empty and Shortlist reads the pay "
                "from the description, if it's there.",
                '[aria-labelledby="pay-label"]',
            ),
            Step(
                "Job description",
                "Paste the whole posting. The match score, tailoring and study list all "
                "read it, so the more it has, the better they work.",
                ".field:has(#f-description)",
            ),
            Step(
                "Add job",
                "Saves the job and opens its page. It's scored against your resume, and "
                "your preferences never hide it. If Shortlist can't read the link, it says "
                "so and you fill in the rest. Cancel goes back to Jobs.",
                ".add-job-form .form-actions",
            ),
        ),
    ),
    Tour(
        "applications",
        "Applications",
        "Following each application on the board",
        "/applications",
        (
            Step(
                "The board",
                "A column for each status, from Tailored to Withdrawn. A job shows up here "
                "once you tailor a resume for it or set its status.",
                ".kanban",
            ),
            Step(
                "A column",
                "The number is how many jobs are in it.",
                ".kanban-col h2",
            ),
            Step(
                "A card",
                "One job. Click its title to open it. When something changes, drag the "
                "card to its new column.",
                ".app-card",
                optional=True,
            ),
            Step(
                "Move to",
                "Or pick the new status here and press Move. Only the moves that make "
                "sense are listed.",
                ".move-form",
                optional=True,
            ),
            _PAGE_HELP,
        ),
    ),
    Tour(
        "resume",
        "Resume",
        "Uploading, editing and choosing your resume",
        "/resume",
        (
            Step(
                "Your resumes",
                "Every resume you've saved. In use marks the one jobs are compared with, "
                "and tailoring starts from it. Click a name to edit it.",
                ".resume-list",
            ),
            Step(
                "Use, download or delete",
                "Use this one makes that resume the one in use. PDF and Word download a "
                "formatted copy. Delete removes a resume that isn't in use.",
                ".resume-item-actions",
                optional=True,
            ),
            Step(
                "Upload a file",
                "PDF, Word, Markdown or text, up to 2 MB. Give it a new name to make a new "
                "resume, or leave the name empty to load it into the one you're editing. "
                "Nothing is saved until you check the text and press Save.",
                ".upload-row",
            ),
            Step(
                "Resume text",
                "Start a heading with # and a bullet with -. Leave a blank line between sections.",
                ".field:has(#resume-text)",
            ),
            Step(
                "Save",
                "Saves your changes. If you try to leave with unsaved changes, your "
                "browser asks first.",
                "#resume-form > .form-actions",
            ),
            Step(
                "Save as a new copy",
                "Keeps the original and saves your changes under a new name, for example "
                "one resume per kind of job.",
                ".save-copy",
            ),
            Step(
                "Formatted copy",
                "Download PDF or Word of the last saved version, so save first.",
                ".resume-downloads",
            ),
        ),
    ),
    Tour(
        "sources",
        "Sources",
        "Choosing where Find new jobs looks",
        "/sources",
        (
            Step(
                "Kinds of source",
                "Sources are grouped by kind: job boards, company career sites and feeds.",
                ".source-group",
            ),
            Step(
                "A source",
                "Its badge says whether it's On, Needs setup or Off, and the text says "
                "what it searches.",
                ".source-card",
            ),
            Step(
                "Switch it on",
                "A source runs when it's on and has something to search. Switching one "
                "off keeps what you typed in it.",
                ".source-card .toggle",
            ),
            Step(
                "Settings",
                "What to search there, such as company names or search terms, one per line.",
                ".source-settings",
                optional=True,
            ),
            Step(
                "Jobs found",
                "How many jobs it has stored and when it last searched.",
                ".source-footer",
                optional=True,
            ),
            Step(
                "Paused until",
                "That site asked Shortlist to slow down, so it waits before searching "
                "there again. Try now ends the pause, so the next search tries it.",
                ".source-pauses",
                optional=True,
            ),
            Step(
                "Coming later",
                "Sources Shortlist can't search yet.",
                ".coming-later",
                optional=True,
            ),
            Step(
                "Save sources",
                "Saves every source on the page. Changes apply on the next search.",
                ".sources-form .save-bar",
            ),
        ),
    ),
    Tour(
        "preferences",
        "Preferences",
        "Telling Shortlist what you want and where",
        "/settings",
        (
            Step(
                "What",
                "The jobs you want. Jobs that miss these are hidden on the Jobs page. "
                "Put one item per line.",
                "#what legend",
            ),
            Step(
                "Job titles",
                "A job is kept when its title contains one of these.",
                ".field:has(#f-titles)",
            ),
            Step(
                "Also keep jobs whose description mentions",
                "For employers that use generic titles.",
                ".field:has(#f-description_keywords)",
            ),
            Step(
                "Seniority words",
                "Words like senior or lead. Leave it empty to skip this check.",
                ".field:has(#f-seniority)",
            ),
            Step(
                "Exclude jobs mentioning",
                "Hides jobs that use any of these words.",
                ".field:has(#f-exclude_keywords)",
            ),
            Step(
                "Lowest yearly pay",
                "Hides jobs whose top listed salary is lower. Leave 0 to see every job.",
                ".field:has(#f-comp_floor_usd)",
            ),
            Step(
                "Search in",
                "Where the job sites are searched. Pick a suggestion, or Remote. Add a "
                "place adds a row, and the cross removes one.",
                '.field:has([name="search_locations"])',
            ),
            Step(
                "Remote jobs are OK",
                "Keeps remote jobs as well as the places below.",
                '#where .check:has([name="remote_ok"])',
            ),
            Step(
                "Keep jobs located in",
                "A state like GA or a town name both work.",
                '.field:has([name="locations"])',
            ),
            Step(
                "Never keep jobs located in",
                "Beats everything above.",
                ".field:has(#f-exclude_locations)",
            ),
            Step(
                "Save preferences",
                "Saves what you changed above.",
                ".settings-form .save-bar",
            ),
            Step(
                "Suggested titles",
                "Titles from jobs you acted on. Add one to match it by title from then on.",
                ".suggested-titles",
                optional=True,
            ),
            Step(
                "Shared settings",
                "For whoever set up Shortlist: the AI key's variable name, the daily and "
                "monthly budgets, and the models. They apply to everyone.",
                "#shared",
                optional=True,
                admin=True,
            ),
            Step(
                "Advanced: edit YAML",
                "The same settings as a text file, for people who are comfortable with YAML.",
                "details:has(#yaml-prefs)",
            ),
        ),
    ),
    Tour(
        "costs",
        "Costs",
        "What the paid AI features have cost",
        "/costs",
        (
            Step(
                "Left today",
                "How much of today's budget is left. Everyone shares one budget, and paid "
                "features pause until tomorrow once it's used up.",
                ".cost-summary .cost-card:nth-child(1)",
            ),
            Step(
                "Left this month",
                "The same for the month. Paid features pause until next month once it's used up.",
                ".cost-summary .cost-card:nth-child(2)",
            ),
            Step(
                "AI key",
                "Whether the AI key is set where Shortlist runs. "
                "Paid features stay off without it.",
                ".cost-summary .cost-card:nth-child(3)",
            ),
            Step(
                "Your spending",
                "How often you used each feature and what it cost. Finding and scoring "
                "jobs are always free.",
                "#spending + *",
            ),
            Step(
                "Everyone",
                "What each person has spent. The budget above counts all of it.",
                "#everyone ~ .table-wrap",
                optional=True,
                admin=True,
            ),
            Step(
                "Run by run",
                "Each scoring and tailoring run with its model, cost and tokens, for "
                "whoever set up Shortlist.",
                ".cost-details",
                optional=True,
            ),
        ),
    ),
    Tour(
        "logs",
        "Logs",
        "Every run and each of its steps",
        "/logs",
        (
            Step(
                "Every run",
                "Every job search, scoring and tailoring run, newest first.",
                ".log-list",
                optional=True,
            ),
            Step(
                "A run",
                "What kind of run, how it ended, when, and a short summary. Open it to see "
                "each step, which helps when a search finds fewer jobs than expected.",
                ".log-list li:first-child summary",
                optional=True,
            ),
            Step(
                "Stop",
                "Stops a run that's still going.",
                ".log-actions",
                optional=True,
            ),
            Step(
                "No runs yet",
                "Runs are listed here once you search for, score or tailor jobs.",
                ".empty-state",
                optional=True,
            ),
            Step(
                "Progress on every page",
                "While something is running, a bar at the top of each page shows its "
                "progress. Open Details on it to follow along, or stop a run that's "
                "taking too long.",
            ),
        ),
    ),
    Tour(
        "help",
        "Help",
        "Finding answers and walkthroughs",
        "/help",
        (
            Step("On this page", "Jump to the help for any page.", ".help-toc"),
            Step(
                "Walkthroughs",
                "Start the full tour again, or the walkthrough for one page.",
                "#walkthroughs",
            ),
            Step(
                "Common questions",
                "Answers to what people ask most, like why the Jobs page is empty. Click "
                "a question to open it.",
                "#questions",
            ),
            Step(
                "Open the page",
                "Each section has a button that opens the page it explains.",
                ".help-section-head .btn",
            ),
        ),
    ),
    Tour(
        "people",
        "People",
        "Adding and removing people",
        "/profiles",
        (
            Step(
                "Add a person",
                "Each person gets their own resume, preferences, sources and jobs.",
                '.page-actions a[href="/profiles/new"]',
            ),
            Step(
                "Everyone",
                "Click a name or Open jobs to switch to that person.",
                ".profile-list",
            ),
            Step(
                "Delete",
                "Deletes that person's jobs, resume, preferences, cost history and "
                "backups. Type their name to confirm. This can't be undone.",
                ".profile-delete",
            ),
        ),
    ),
    Tour(
        "logins",
        "Logins",
        "Who can sign in and what they see",
        "/logins",
        (
            Step(
                "Logins",
                "Everyone who can sign in, and what each one sees.",
                ".profile-list",
                optional=True,
            ),
            Step(
                "Set a new password",
                "Changes that login's password and signs it out everywhere.",
                ".login-password",
                optional=True,
            ),
            Step(
                "Remove",
                "That person can't sign in any more. Their jobs and resume stay.",
                ".profile-delete",
                optional=True,
            ),
            Step(
                "Add a login",
                "A username, a password, and what they can see: one person's jobs and "
                "resume, or everyone (admin). The first login is your own admin login, "
                "and adding it turns logins on.",
                "form.form-panel",
            ),
        ),
    ),
)

TOURS = {t.key: t for t in _TOURS}
ADMIN_ONLY = frozenset({"people", "logins"})
# The full tour, start to finish. Admin pages have their own walkthroughs only.
FULL_TOUR = tuple(t.key for t in _TOURS if t.key not in ADMIN_ONLY)

INTRO = Step(
    "Welcome to Shortlist",
    "Shortlist finds jobs on the sites you choose, scores each one against your resume, "
    "and hides the ones that miss your preferences. This tour visits each page in order "
    "and shows what every part does. Press Next or the right arrow key to go on, and "
    "Escape to stop.",
)
OFFER = Step(
    "New to Shortlist?",
    "Take a tour of every page, start to finish. You can start it again any time from Help.",
)


def page_href(tour: Tour, base: str) -> str | None:
    """Where a tour's page is, or None for a job's page (it needs a job)."""
    if tour.path is None:
        return None
    return tour.path if tour.key in ADMIN_ONLY else base + tour.path


def _step(step: Step) -> dict[str, str]:
    return {"title": step.title, "body": step.body, "target": step.target}


def payload(tour: Tour, base: str, is_admin: bool) -> dict[str, object]:
    """What tour.js needs on a page: this page's steps, and the full tour's stops."""
    return {
        "key": tour.key,
        "title": tour.title,
        "steps": [_step(s) for s in tour.steps if is_admin or not s.admin],
        "intro": _step(INTRO),
        "offer": _step(OFFER),
        "full": [
            {"key": k, "title": TOURS[k].title, "href": page_href(TOURS[k], base)}
            for k in FULL_TOUR
        ],
    }
