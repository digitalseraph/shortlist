"""Shortlist TUI main app."""

from __future__ import annotations

import os

from textual import work
from textual.app import App

from shortlist import budget, paths, profiles
from shortlist.config import load_config, load_prefs
from shortlist.profiles import Profile
from shortlist.store.runs import RunCancelled
from shortlist_tui.screens.job_list import JobListScreen
from shortlist_tui.workers import auto_rank, fetch_all, rank_all, tailor_one


class ShortlistApp(App[None]):
    TITLE = "Shortlist"
    SUB_TITLE = "Personal job-search assistant"
    CSS_PATH = "styles.tcss"
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("a", "push_applications", "Applications"),
        ("s", "push_settings", "Settings"),
        ("f", "fetch", "Fetch"),
        ("R", "rank", "Rank"),
    ]

    def __init__(self, profile: Profile | None = None) -> None:
        super().__init__()
        self.profile = profile if profile is not None else profiles.resolve()
        self.sub_title = f"{self.SUB_TITLE} — {self.profile.display_name}"

    def on_mount(self) -> None:
        self.push_screen(JobListScreen(self.profile.db_path))

    def action_push_applications(self) -> None:
        from shortlist_tui.screens.applications import ApplicationsBoardScreen

        self.push_screen(ApplicationsBoardScreen(self.profile.db_path))

    def action_push_settings(self) -> None:
        from shortlist_tui.screens.settings import SettingsScreen

        self.push_screen(SettingsScreen(self.profile))

    @work(thread=True, exclusive=True, group="fetch")
    def _fetch_worker(self) -> None:
        prefs = load_prefs(self.profile.prefs_path)
        try:
            msg = fetch_all(self.profile.db_path, prefs)
        except RunCancelled as e:  # Stop pressed in the web app: no auto-rank
            self.notify(f"fetch stopped: {e}", severity="warning")
            return
        self.notify(msg, severity="information")
        try:
            # The free cosine rank, so new jobs arrive scored.
            ranked = auto_rank(self.profile.db_path, prefs, self.profile.resume_path)
            self.notify(ranked, severity="information")
        except Exception as e:  # noqa: BLE001 - surface in TUI
            self.notify(f"auto-rank failed: {e}", severity="error", timeout=10)
        screen = self.screen_stack[-1]
        if hasattr(screen, "_reload"):
            self.call_from_thread(screen._reload)

    @work(thread=True, exclusive=True, group="rank")
    def _rank_worker(self) -> None:
        try:
            cfg = load_config(paths.config_path())
            prefs = load_prefs(self.profile.prefs_path)
            resume = self.profile.resume_path
            if not resume.exists():
                self.notify(f"resume not found at {resume}", severity="error", timeout=8)
                return
            key = os.environ.get(cfg.anthropic.key_env_var, "")
            over = budget.over_budget(cfg.budget)
            if not key:
                self.notify(
                    "ANTHROPIC_API_KEY not set — skipping LLM rerank",
                    severity="warning",
                )
                client = None
            elif over:
                # Free cosine ranking still runs; only the paid rerank is skipped.
                self.notify(f"{over} Ranking without the AI rerank.", severity="warning")
                client = None
            else:
                from anthropic import Anthropic

                client = Anthropic(api_key=key)
            msg = rank_all(
                self.profile.db_path,
                cfg=cfg,
                prefs=prefs,
                resume_path=resume,
                anthropic_client=client,
            )
            self.notify(msg, severity="information")
            screen = self.screen_stack[-1]
            if hasattr(screen, "_reload"):
                self.call_from_thread(screen._reload)
        except RunCancelled as e:
            self.notify(f"rank stopped: {e}", severity="warning")
        except Exception as e:  # noqa: BLE001 — surface in TUI
            self.notify(f"rank failed: {e}", severity="error", timeout=10)

    @work(thread=True, exclusive=True, group="tailor")
    def _tailor_worker(self, job_id: int) -> None:
        try:
            cfg = load_config(paths.config_path())
            prefs = load_prefs(self.profile.prefs_path)
            resume = self.profile.resume_path
            if not resume.exists():
                self.notify(f"resume not found at {resume}", severity="error", timeout=8)
                return
            key = os.environ.get(cfg.anthropic.key_env_var, "")
            if not key:
                self.notify(f"{cfg.anthropic.key_env_var} not set", severity="error", timeout=8)
                return
            over = budget.over_budget(cfg.budget)
            if over:
                self.notify(over, severity="error", timeout=10)
                return
            from anthropic import Anthropic

            msg = tailor_one(
                self.profile.db_path,
                job_id,
                cfg=cfg,
                prefs=prefs,
                resume_path=resume,
                output_root=self.profile.output_dir,
                anthropic_client=Anthropic(api_key=key),
            )
            self.notify(msg, severity="information")
            screen = self.screen_stack[-1]
            if hasattr(screen, "_reload"):
                self.call_from_thread(screen._reload)
        except RunCancelled as e:
            self.notify(f"tailor stopped: {e}", severity="warning")
        except Exception as e:  # noqa: BLE001 — surface in TUI
            self.notify(f"tailor failed: {e}", severity="error", timeout=10)

    def action_fetch(self) -> None:
        self.notify("fetching…")
        self._fetch_worker()

    def action_rank(self) -> None:
        self.notify("ranking…")
        self._rank_worker()


def run_tui(profile: Profile | None = None) -> None:
    ShortlistApp(profile=profile).run()
