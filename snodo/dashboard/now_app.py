"""Now-first read-only terminal dashboard shell."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional
import threading

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Input, Static, TabbedContent, TabPane

from snodo.dashboard.browser_link import BrowserLink
from snodo.dashboard.help_overlay import HelpScreen
from snodo.dashboard.jump_screen import JumpScreen
from snodo.dashboard.now_view import NowView
from snodo.dashboard.snapshot import build_snapshot
from snodo.dashboard.task_detail import TaskDetailScreen
from snodo.dashboard.gate_detail import GateDetailScreen
from snodo.dashboard.recon_detail import ReconDetailScreen
from snodo.dashboard.widgets.recons import ReconsTable
from snodo.dashboard.widgets.outcomes import OutcomesTable
from snodo.dashboard.plan_intent import PlanIntentScreen
from snodo.dashboard.theme import register_themes, switch_theme
from snodo.dashboard.widgets.summary import PlansTable
from snodo.dashboard.widgets.gate_view import GateView, gate_row_key
from snodo.dashboard.widgets.tile import StateChip
from snodo.dashboard.widgets.delivery_view import DeliveryView
from snodo.dashboard.widgets.stats_view import StatsView
from snodo.dashboard.widgets.mail_view import MailView
from snodo.config_view import get_config_view
from snodo.dashboard.widgets.config_view import ConfigView
from snodo.dashboard import protocol_snapshot as protocol_snapshot_module
from snodo.dashboard.protocol_snapshot import protocol_snapshot
from snodo.dashboard.widgets.protocol_view import ProtocolView

_ORIGINAL_PROTOCOL_SNAPSHOT = protocol_snapshot


def _is_review_row(row: dict | None) -> bool:
    if not isinstance(row, dict):
        return False
    return row.get("kind") == "review" or str(row.get("id") or "").startswith("review_")


class FilterScreen(ModalScreen[str | None]):
    """Small filter prompt returning the entered query."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    FilterScreen { align: center middle; background: $background 80%; }
    #filter-dialog { width: 60; height: auto; padding: 1 2; border: round $primary; background: $surface; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="filter-dialog"):
            yield Static("Filter plans and outcomes")
            yield Input(placeholder="Type to filter…", id="dashboard-filter")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class NowApp(App[None]):
    """Live, read-only Now / Plans / Gate terminal dashboard."""

    TITLE = "Snodo"
    CSS = """
    Screen { layout: vertical; }
    #dashboard-header { height: 3; padding: 0 1; background: $surface; }
    #project-name { width: 1fr; height: 3; content-align: right middle; color: $text-muted; }
    TabbedContent { height: 1fr; }
    TabPane { padding: 0 1; }
    #plans-table { height: 1fr; }
    #history-view { height: 1fr; overflow-y: auto; }
    #dashboard-status { height: 1; padding: 0 1; color: $text-muted; background: $surface; }
    """
    BINDINGS = [
        Binding("1", "tab('now')", "Now", priority=True),
        Binding("2", "tab('plans')", "Plans", priority=True),
        Binding("3", "tab('delivery')", "Delivery", priority=True),
        Binding("4", "tab('gate')", "Gate", priority=True),
        Binding("a", "gate_all", "All send-backs", priority=True),
        Binding("5", "tab('stats')", "Stats", priority=True),
        Binding("6", "tab('config')", "Config", priority=True),
        Binding("7", "tab('protocol')", "Protocol", priority=True),
        Binding("8", "tab('mail')", "Mail", priority=True),
        Binding("w", "window", "Window", priority=True),
        Binding("p", "next_project", "Project", priority=True),
        Binding("o", "open_task", "Open", priority=True),
        Binding("s", "jump", "Jump to ID", priority=True),
        Binding("c", "recons", "Recons", priority=True),
        Binding("r", "refresh", "Refresh", priority=True),
        Binding("space", "freeze", "Freeze", priority=True),
        Binding("t", "theme", "Theme", priority=True),
        Binding("b", "browser", "Web", priority=True),
        Binding("/", "filter", "Filter", priority=True),
        Binding("?", "help", "Help", priority=True),
        Binding("q", "quit", "Quit", priority=True),
    ]

    def __init__(self, project_root: Optional[str] = None, project_roots: Optional[list[str]] = None, **kwargs):
        super().__init__(**kwargs)
        if project_roots is None:
            if project_root is None:
                from snodo.infrastructure.paths import resolve_project_root
                project_root = str(resolve_project_root() or Path.cwd())
            project_roots = [project_root]
        if not project_roots:
            raise ValueError("project_roots must contain at least one project root")
        self.project_roots = [str(root) for root in project_roots]
        self._active_project_index = 0
        self._snapshot_request_id = 0
        self.project_root = self.project_roots[0]
        self.browser_link = BrowserLink()
        self.snapshot: dict = {}
        self.frozen = False
        self._refreshing = False
        self._refreshing_project: str | None = None
        self._failure_notified = False
        self._filter_text = ""
        self._delivery_days = 7
        self._delivery_last_requested = 0.0
        self._delivery_request_id = 0
        self._delivery_data: dict | None = None
        self._stats_days = 7
        self._stats_last_requested = 0.0
        self._stats_request_id = 0
        self._stats_data: dict | None = None
        self._config_request_id = 0
        self._config_data: dict | None = None
        self._protocol_last_requested = 0.0
        self._protocol_request_id = 0
        self._protocol_data: dict | None = None
        self._mail_last_requested = 0.0
        self._mail_request_id = 0
        register_themes(self)

    def compose(self) -> ComposeResult:
        with Horizontal(id="dashboard-header"):
            yield StateChip(id="state-chip")
            yield Static(self._project_label(), id="project-name")
        with TabbedContent(initial="now", id="dashboard-tabs"):
            with TabPane("Now", id="now"):
                yield NowView()
            with TabPane("Plans", id="plans"):
                yield PlansTable(id="plans-table")
            with TabPane("Delivery", id="delivery"):
                yield DeliveryView(id="delivery-view")
            with TabPane("Gate", id="gate"):
                yield GateView(id="history-view")
            with TabPane("Stats", id="stats"):
                yield StatsView(id="stats-view")
            with TabPane("Config", id="config"):
                yield ConfigView(id="config-view")
            with TabPane("Protocol", id="protocol"):
                yield ProtocolView(id="protocol-view")
            with TabPane("Mail", id="mail"):
                yield MailView(id="mail-view")
        yield Static("Starting…", id="dashboard-status")
        yield Footer()

    def on_mount(self) -> None:
        self._request_snapshot()
        self.set_interval(2, self._request_snapshot)
        self.set_interval(1, self._maybe_request_delivery)
        self.set_interval(1, self._maybe_request_stats)
        self.set_interval(1, self._maybe_request_protocol)
        self.set_interval(1, self._maybe_request_mail)

    def _project_label(self) -> str:
        name = Path(self.project_root).name or self.project_root
        if len(self.project_roots) > 1:
            return f"{name} ({self._active_project_index + 1}/{len(self.project_roots)})"
        return name

    def action_next_project(self) -> None:
        if len(self.project_roots) < 2:
            return
        self._active_project_index = (self._active_project_index + 1) % len(self.project_roots)
        self.project_root = self.project_roots[self._active_project_index]
        self._snapshot_request_id += 1
        self.snapshot = {}
        self._delivery_data = None
        self._stats_data = None
        self._protocol_data = None
        self._delivery_request_id += 1
        self._stats_request_id += 1
        self._protocol_request_id += 1
        self._delivery_last_requested = 0.0
        self._stats_last_requested = 0.0
        self._protocol_last_requested = 0.0
        self._dashboard_query("#project-name", Static).update(self._project_label())
        self._apply_snapshot({})
        self._request_snapshot()
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "delivery":
            self._dashboard_query("#delivery-view", DeliveryView).update("Loading delivery…")
            self._maybe_request_delivery(force=True)
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "stats":
            self._dashboard_query("#stats-view", StatsView).update("Loading stats…")
            self._maybe_request_stats(force=True)
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "protocol":
            self._dashboard_query("#protocol-view", ProtocolView).update("Loading protocol…")
            self._maybe_request_protocol(force=True)

    def _request_snapshot(self) -> None:
        root = self.project_root
        if self._refreshing and self._refreshing_project == root:
            return
        self._refreshing = True
        self._refreshing_project = root
        self._snapshot_request_id += 1
        self._start_background_request(self._run_snapshot, self._snapshot_request_id, root)

    def _start_background_request(self, target, *args) -> threading.Thread:
        """Start a request independently of Textual's joined worker pool."""
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        return thread

    def _call_from_request_thread(self, callback, *args) -> None:
        if not self.is_running:
            return
        try:
            self.call_from_thread(callback, *args)
        except RuntimeError:
            # The app may stop after the running check but before scheduling.
            return

    def _run_snapshot(self, request_id: int, root: str) -> None:
        try:
            snapshot = build_snapshot(root)
        except Exception as exc:
            self._call_from_request_thread(self._snapshot_failed, request_id, exc)
        else:
            self._call_from_request_thread(self._snapshot_ready, request_id, snapshot)

    def _snapshot_failed(self, request_id: int | Exception, exc: Exception | None = None) -> None:
        if exc is None:
            exc = request_id
            request_id = self._snapshot_request_id
        if request_id == self._snapshot_request_id:
            self._refreshing = False
            self._refreshing_project = None
        if request_id != self._snapshot_request_id:
            return
        if not self._failure_notified:
            self.notify(f"Dashboard refresh failed: {exc}", severity="error")
            self._failure_notified = True

    def _snapshot_ready(self, request_id: int | dict, snapshot: dict | None = None) -> None:
        if snapshot is None:
            snapshot = request_id
            request_id = self._snapshot_request_id
        if request_id == self._snapshot_request_id:
            self._refreshing = False
            self._refreshing_project = None
        if request_id != self._snapshot_request_id:
            return
        self.snapshot = snapshot
        self._failure_notified = False
        if not self.frozen:
            self._apply_snapshot(snapshot)
        else:
            self._update_status()

    def _dashboard_query(self, selector: str | type, expect_type=None):
        """Query widgets on the dashboard even while a modal screen is open."""
        dashboard = self.screen_stack[0]
        if expect_type is None:
            return dashboard.query_one(selector)
        return dashboard.query_one(selector, expect_type)

    def _apply_snapshot(self, snapshot: dict) -> None:
        self._dashboard_query("#state-chip", StateChip).update(snapshot.get("header") or {})
        self._dashboard_query(NowView).apply(snapshot)
        plans = self._dashboard_query("#plans-table", PlansTable)
        plans.update(snapshot.get("plans") or [])
        plans.filter(self._filter_text)
        self._dashboard_query("#history-view", GateView).update(snapshot.get("history") or {})
        generated = snapshot.get("generated_at")
        age = "just now"
        if generated:
            try:
                seconds = max(0, int((datetime.now().astimezone() - datetime.fromisoformat(generated).astimezone()).total_seconds()))
                age = f"{seconds}s ago"
            except (TypeError, ValueError):
                pass
        state = " · frozen" if self.frozen else ""
        self._dashboard_query("#dashboard-status", Static).update(f"Updated {age}{state}  ·  1-8 tabs (8 Mail)  c recons  o open  s jump  r refresh  space freeze  ? help  q quit")
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "plans":
            self._schedule_tab_focus("plans")

    def _update_status(self) -> None:
        status = self._dashboard_query("#dashboard-status", Static)
        text = status.render().plain.replace(" · frozen", "")
        if self.frozen:
            text = text.replace("  ·  1-8 tabs", " · frozen  ·  1-8 tabs")
        status.update(text)

    def action_tab(self, tab_id: str) -> None:
        self.query_one("#dashboard-tabs", TabbedContent).active = tab_id
        self._schedule_tab_focus(tab_id)
        if tab_id == "delivery":
            self._maybe_request_delivery(force=self._delivery_data is None)
        elif tab_id == "stats":
            self._maybe_request_stats(force=self._stats_data is None)
        elif tab_id == "protocol":
            if self._protocol_data is None:
                self._dashboard_query("#protocol-view", ProtocolView).update("Loading protocol…")
            self._maybe_request_protocol(force=self._protocol_data is None)

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if event.tabbed_content.id == "dashboard-tabs":
            self._schedule_tab_focus(event.pane.id)
            if event.pane.id == "mail":
                self._maybe_request_mail()
            if event.pane.id == "config" and self._config_data is None:
                self._request_config()
            if event.pane.id == "protocol" and self._protocol_last_requested == 0.0:
                if self._protocol_data is None:
                    self._dashboard_query("#protocol-view", ProtocolView).update("Loading protocol…")
                self._maybe_request_protocol(force=True)

    def _schedule_tab_focus(self, tab_id: str) -> None:
        def focus_plans() -> None:
            if self.screen is not self.screen_stack[0]:
                return
            tabs = self._dashboard_query("#dashboard-tabs", TabbedContent)
            if tabs.active != tab_id or isinstance(self.focused, Input):
                return
            if tab_id == "plans":
                self._dashboard_query("#plans-table", PlansTable).focus()
            elif tab_id == "gate":
                self._dashboard_query("#gate-table").focus()

        self.call_after_refresh(focus_plans)

    def action_gate_all(self) -> None:
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "gate":
            self._dashboard_query("#history-view", GateView).toggle_all()

    def action_delivery_window(self) -> None:
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active != "delivery":
            return
        self._delivery_days = {7: 30, 30: 90, 90: 7}[self._delivery_days]
        self._delivery_data = None
        self._dashboard_query("#delivery-view", DeliveryView).update(f"Loading {self._delivery_days}d delivery…")
        self._maybe_request_delivery(force=True)

    def action_window(self) -> None:
        tab = self.query_one("#dashboard-tabs", TabbedContent).active
        if tab == "delivery":
            self.action_delivery_window()
        elif tab == "stats":
            self._stats_days = {7: 30, 30: 90, 90: 7}[self._stats_days]
            self._stats_data = None
            self._dashboard_query("#stats-view", StatsView).update(f"Loading {self._stats_days}d stats…")
            self._maybe_request_stats(force=True)

    def _maybe_request_stats(self, force: bool = False) -> None:
        import time
        if not self.is_running or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "stats":
            return
        now = time.monotonic()
        if not force and now - self._stats_last_requested < 10:
            return
        self._stats_last_requested = now
        self._stats_request_id += 1
        self._request_stats(self._stats_days, self._stats_request_id, self.project_root)

    def _request_stats(self, days: int, request_id: int, root: str) -> None:
        self._start_background_request(self._run_stats_request, days, request_id, root)

    def _run_stats_request(self, days: int, request_id: int, root: str) -> None:
        try:
            from snodo.dashboard.snapshot_stats import model_stats
            result = model_stats(root, days)
        except Exception as exc:
            self._call_from_request_thread(self._stats_failed, request_id, str(exc))
        else:
            self._call_from_request_thread(self._stats_ready, request_id, result)

    def _stats_ready(self, request_id: int, data: dict) -> None:
        if request_id != self._stats_request_id or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "stats":
            return
        self._stats_data = data
        self._dashboard_query("#stats-view", StatsView).update_data(data)

    def _stats_failed(self, request_id: int, message: str) -> None:
        if request_id == self._stats_request_id and self._dashboard_query("#dashboard-tabs", TabbedContent).active == "stats":
            self._dashboard_query("#stats-view", StatsView).update(f"Stats data unavailable: {message}")

    def _maybe_request_delivery(self, force: bool = False) -> None:
        import time
        if not self.is_running or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "delivery":
            return
        now = time.monotonic()
        if not force and now - self._delivery_last_requested < 10:
            return
        self._delivery_last_requested = now
        self._delivery_request_id += 1
        self._request_delivery(self._delivery_days, self._delivery_request_id, self.project_root)

    def _request_delivery(self, days: int, request_id: int, root: str) -> None:
        self._start_background_request(self._run_delivery_request, days, request_id, root)

    def _run_delivery_request(self, days: int, request_id: int, root: str) -> None:
        try:
            from snodo.web.projects import Project
            from snodo.web.routes_delivery import build_delivery
            from pathlib import Path
            result = build_delivery([Project(Path(root).name, Path(root))], days)
        except Exception as exc:
            self._call_from_request_thread(self._delivery_failed, request_id, str(exc))
        else:
            self._call_from_request_thread(self._delivery_ready, request_id, result)

    def _delivery_ready(self, request_id: int, data: dict) -> None:
        if request_id != self._delivery_request_id or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "delivery":
            return
        self._delivery_data = data
        self._dashboard_query("#delivery-view", DeliveryView).update_data(data)

    def _delivery_failed(self, request_id: int, message: str) -> None:
        if request_id == self._delivery_request_id and self._dashboard_query("#dashboard-tabs", TabbedContent).active == "delivery":
            self._dashboard_query("#delivery-view", DeliveryView).update(f"Delivery data unavailable: {message}")

    def _maybe_request_mail(self) -> None:
        import time
        if not self.is_running or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "mail":
            return
        now = time.monotonic()
        if self._mail_last_requested and now - self._mail_last_requested < 10:
            return
        self._mail_last_requested = now
        self._mail_request_id += 1
        self._start_background_request(self._run_mail_request, self._mail_request_id, tuple(self.project_roots))

    def _run_mail_request(self, request_id: int, roots: tuple[str, ...]) -> None:
        try:
            from snodo.web.mail import build_mail
            from snodo.web.projects import Project
            data = build_mail([Project(Path(root).name, Path(root)) for root in roots])
        except Exception:
            self._call_from_request_thread(self._mail_failed, request_id)
        else:
            self._call_from_request_thread(self._mail_ready, request_id, data)

    def _mail_ready(self, request_id: int, data: dict) -> None:
        if request_id == self._mail_request_id:
            self._dashboard_query("#mail-view", MailView).update(data)

    def _mail_failed(self, request_id: int) -> None:
        if request_id == self._mail_request_id:
            self._dashboard_query("#mail-view", MailView).update_message("Mail data unavailable.")

    def _maybe_request_protocol(self, force: bool = False) -> None:
        import time
        if not self.is_running or self._dashboard_query("#dashboard-tabs", TabbedContent).active != "protocol":
            return
        now = time.monotonic()
        if not force and now - self._protocol_last_requested < 10:
            return
        self._protocol_last_requested = now
        self._protocol_request_id += 1
        self._request_protocol(self._protocol_request_id, self.project_root)

    def _request_protocol(self, request_id: int, root: str) -> None:
        self._start_background_request(self._run_protocol_request, request_id, root)

    def _run_protocol_request(self, request_id: int, root: str) -> None:
        try:
            snapshotter = protocol_snapshot
            if snapshotter is _ORIGINAL_PROTOCOL_SNAPSHOT:
                snapshotter = protocol_snapshot_module.protocol_snapshot
            result = snapshotter(root)
        except Exception as exc:
            self._call_from_request_thread(self._protocol_failed, request_id, str(exc), root)
        else:
            self._call_from_request_thread(self._protocol_ready, request_id, result, root)

    def _protocol_ready(self, request_id: int, data: dict, root: str | None = None) -> None:
        if root is not None and root != self.project_root:
            return
        if request_id != self._protocol_request_id:
            return
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active != "protocol":
            return
        self._protocol_data = data
        self._dashboard_query("#protocol-view", ProtocolView).update_data(data)

    def _protocol_failed(self, request_id: int, message: str, root: str | None = None) -> None:
        if root is not None and root != self.project_root:
            return
        if request_id != self._protocol_request_id:
            return
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active != "protocol":
            return
        self._protocol_data = None
        self._dashboard_query("#protocol-view", ProtocolView).update(f"Protocol unavailable: {message}")

    def _request_config(self) -> None:
        self._config_request_id += 1
        self._start_background_request(self._run_config_request, self._config_request_id)

    def _run_config_request(self, request_id: int) -> None:
        try:
            data = get_config_view()
        except Exception:
            self._call_from_request_thread(self._config_failed, request_id)
        else:
            self._call_from_request_thread(self._config_ready, request_id, data)

    def _config_ready(self, request_id: int, data: dict) -> None:
        if request_id != self._config_request_id:
            return
        self._config_data = data
        self._dashboard_query("#config-view", ConfigView).update_data(data)

    def _config_failed(self, request_id: int) -> None:
        if request_id != self._config_request_id:
            return
        self._config_data = None
        self._dashboard_query("#config-view", ConfigView).update_data({"available": False})

    def action_recons(self) -> None:
        if self.query_one("#dashboard-tabs", TabbedContent).active != "now":
            return
        recons = self.query_one("#now-recons", ReconsTable)
        if not recons.row_count:
            self.query_one("#dashboard-status", Static).update("No recons to show")
            return
        if recons.has_focus:
            self.query_one("#now-flight").focus()
        else:
            recons.focus()

    def on_key(self, event) -> None:
        if event.key == "enter" and self.screen is self.screen_stack[0]:
            tabs = self._dashboard_query("#dashboard-tabs", TabbedContent)
            if tabs.active == "gate":
                event.stop()
                self.action_open_task()

    def action_open_task(self) -> None:
        if self.screen is not self.screen_stack[0]:
            return
        tabs = self.query_one("#dashboard-tabs", TabbedContent)
        if tabs.active == "plans":
            table = self.query_one("#plans-table", PlansTable)
            plan = table.selected_plan()
            if plan is None:
                self.query_one("#dashboard-status", Static).update("Select a plan row, then press o")
                return
            row_key = table.selected_key()
            self.push_screen(PlanIntentScreen(plan), lambda _: self._restore_plan_focus(row_key))
            return
        if tabs.active == "gate":
            view = self.query_one("#history-view", GateView)
            key = view.selected_key()
            priority = {"needs_action": 0, "pending": 1}
            records = sorted(view._records, key=lambda item: (priority.get(item.get("resolution"), 2), str(item.get("time") or "")))
            if not view._show_all:
                records = [item for item in records if item.get("resolution") in priority or not item.get("resolution")]
            record = next((item for index, item in enumerate(records) if gate_row_key(item, index) == key), None)
            if record is not None:
                self.push_screen(GateDetailScreen(self.project_root, record), lambda _: self._restore_gate_focus(key))
            return
        if tabs.active != "now":
            return
        outcomes = self.query_one("#now-outcomes", OutcomesTable)
        if outcomes.has_focus:
            outcome = outcomes.selected_outcome()
            if outcome is None:
                self._task_hint()
                return
            row_key = outcomes._row_locations.get_key(outcomes.cursor_row)
            task_id = str(outcome.get("task_id") or "")
            duration = outcome.get("duration_seconds")
            facts = {
                "status": str(outcome.get("outcome") or "—"),
                "wave": "—",
                "phase": "—",
                "elapsed": f"{duration:g}s" if isinstance(duration, (int, float)) else "—",
                "validator_summary": str(outcome.get("validator") or "—"),
            }
            if task_id:
                self.push_screen(
                    TaskDetailScreen(
                        "", task_id, facts["status"], facts["wave"], facts["phase"],
                        facts["elapsed"], facts["validator_summary"],
                        project_root=self.project_root,
                    ),
                    lambda _: self._restore_outcome_focus(row_key),
                )
            else:
                self._task_hint()
            return
        recons = self.query_one("#now-recons", ReconsTable)
        recon_id = recons.selected_recon_id
        if recon_id is not None and recons.has_focus:
            if _is_review_row(recons.selected_recon):
                self.query_one("#dashboard-status", Static).update("Reviews have no detail view")
                return
            row_key = recons._row_locations.get_key(recons.cursor_row)
            self.push_screen(ReconDetailScreen(recon_id, self.project_root), lambda _: self._restore_recon_focus(row_key))
            return
        tree = self.query_one("#now-flight")
        if tree.cursor_row is None:
            self._task_hint()
            return
        key = tree._row_locations.get_key(tree.cursor_row)
        selected = tree._task_ids.get(str(getattr(key, "value", key)))
        if not selected:
            self._task_hint()
            return
        plan, task_id, facts = selected
        self._open_task(plan, task_id, facts)

    def action_jump(self) -> None:
        if self.screen is not self.screen_stack[0]:
            return
        self.push_screen(JumpScreen(self.project_root), self._jump_result)

    def _jump_result(self, value: str | None) -> None:
        if value is None:
            return
        if value.startswith("j_"):
            self.push_screen(TaskDetailScreen(
                "", "", "", "", "", "", "", value,
                project_root=self.project_root,
            ))
        elif value.startswith("rec_"):
            self.push_screen(ReconDetailScreen(value, self.project_root))

    def _task_hint(self) -> None:
        self.query_one("#dashboard-status", Static).update("Select a task or recon row, then press o")

    def on_now_view_task_selected(self, message: NowView.TaskSelected) -> None:
        if self.query_one("#dashboard-tabs", TabbedContent).active == "now":
            self._open_task(message.plan, message.task_id, message.facts)

    def _open_task(self, plan: str, task_id: str, facts: dict) -> None:
        tree = self.query_one("#now-flight")
        row_key = tree._row_locations.get_key(tree.cursor_row) if tree.cursor_row is not None else None
        self.push_screen(TaskDetailScreen(
            plan, task_id, facts["status"], facts["wave"], facts["phase"],
            facts["elapsed"], facts["validator_summary"], facts.get("job_id"),
            project_root=self.project_root,
        ), lambda _: self._restore_flight_focus(row_key))

    def _restore_flight_focus(self, row_key) -> None:
        tree = self.query_one("#now-flight")
        if row_key is not None:
            key = str(getattr(row_key, "value", row_key))
            if key in tree._row_keys:
                tree.move_cursor(row=tree.get_row_index(tree._row_keys[key]), animate=False)
        tree.focus()

    def _restore_outcome_focus(self, row_key) -> None:
        table = self.query_one("#now-outcomes", OutcomesTable)
        if row_key is not None:
            key = str(getattr(row_key, "value", row_key))
            if key in table._row_keys:
                table.move_cursor(row=table.get_row_index(table._row_keys[key]), animate=False)
        table.focus()

    def _restore_recon_focus(self, row_key) -> None:
        table = self.query_one("#now-recons", ReconsTable)
        if row_key is not None and str(getattr(row_key, "value", row_key)) in table._row_keys:
            table.move_cursor(row=table.get_row_index(table._row_keys[str(getattr(row_key, "value", row_key))]), animate=False)
        table.focus()

    def _restore_plan_focus(self, row_key) -> None:
        table = self.query_one("#plans-table", PlansTable)
        if row_key is not None:
            key = str(getattr(row_key, "value", row_key))
            if key in table._keys:
                table.move_cursor(row=table.get_row_index(table._keys[key]), animate=False)
        table.focus()

    def _restore_gate_focus(self, row_key: str | None) -> None:
        table = self.query_one("#gate-table")
        if row_key is not None:
            for index in range(table.row_count):
                cell = table.coordinate_to_cell_key((index, 0))
                if cell is not None and str(getattr(cell.row_key, "value", cell.row_key)) == row_key:
                    table.move_cursor(row=index, animate=False)
                    break
        table.focus()

    def action_refresh(self) -> None:
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "config":
            self._request_config()
        if self._dashboard_query("#dashboard-tabs", TabbedContent).active == "protocol":
            self._maybe_request_protocol(force=True)
        self._request_snapshot()

    def action_freeze(self) -> None:
        self.frozen = not self.frozen
        if not self.frozen:
            self._apply_snapshot(self.snapshot)
        else:
            self._update_status()

    def action_theme(self) -> None:
        switch_theme(self)

    def action_browser(self) -> None:
        error = self.browser_link.open()
        if error:
            self.notify(error, severity="error")

    def action_filter(self) -> None:
        self.push_screen(FilterScreen(), self._filter_result)

    def _filter_result(self, value: str | None) -> None:
        if value is None:
            return
        self._filter_text = value
        self.query_one(NowView).set_filter(value)
        self.query_one("#plans-table", PlansTable).filter(value)

    def action_help(self) -> None:
        self.push_screen(HelpScreen())

    def action_quit(self) -> None:
        self.browser_link.stop()
        self.exit()
