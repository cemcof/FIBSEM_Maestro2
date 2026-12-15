# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""
The panel showing one action: a header with the tools, and the action's pages.

The pages are Snapshot (the properties to collect), Settings (the rest of the
settings and any extra sections) and Propagations (the rules), each shown only
if the action has it. Until the action has started, a line describes the page
and a footer guides through the pages: Prepare while the snapshot is missing or
outdated, then Next.
"""

import contextlib
from typing import TYPE_CHECKING

from PyQt6.QtWidgets import (
    QListWidget,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fibsem_maestro.ui.actions_ui.default_tools import PREPARE_TOOL
from fibsem_maestro.ui.actions_ui.spec import (
    SectionContext,
    ToolContext,
    tools_for,
    ui_spec_for,
)
from fibsem_maestro.ui.app.action_problems import ProblemArea
from fibsem_maestro.ui.forms.builder import DEFAULT_GROUP
from fibsem_maestro.ui.forms.editors.checklist import fit_checklist
from fibsem_maestro.ui.forms.editors.group import GroupWrapper
from fibsem_maestro.ui.forms.editors.object import ObjectWidget
from fibsem_maestro.ui.forms.issues import FieldIssue, Severity
from fibsem_maestro.ui.views.action_panel.header import (
    ActionHeader,
    ActionHeaderViewData,
    action_header_view,
)
from fibsem_maestro.ui.views.action_panel.pages import (
    GuideFooter,
    HelpBox,
    Page,
    PageSwitcher,
)
from fibsem_maestro.ui.views.action_panel.propagations import PropagationsEditor
from fibsem_maestro.ui.widgets.busy import while_blocked
from fibsem_maestro.ui.widgets.form_style import FORM_STYLESHEET

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtCore import pyqtBoundSignal

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.actions_ui.spec import ToolSpec
    from fibsem_maestro.ui.app.action_status import ActionStatus
    from fibsem_maestro.ui.app.commands import AppCommands
    from fibsem_maestro.ui.app.edit_policy import EditPolicy, Permissions
    from fibsem_maestro.ui.app.form_validity import FormValidity
    from fibsem_maestro.ui.app.run_controller import RunController
    from fibsem_maestro.ui.app.session import WorkflowSession
    from fibsem_maestro.ui.composition import FormContexts
    from fibsem_maestro.ui.forms.builder import Form, FormBuilder
    from fibsem_maestro.ui.forms.editors.collapsible_box import CollapsibleGroupBox


PROPERTIES_TO_COLLECT = "properties_to_collect"
"""Path of the settings field the collection issues are shown below."""

COLLECTION_ISSUE = "collection"
"""Source key of the collection issues on that field."""

SNAPSHOT_GROUP = Page.SNAPSHOT.value
"""The form group holding the properties to collect, shown on the Snapshot page."""

_GROUP_OF_PAGE = {Page.SNAPSHOT: SNAPSHOT_GROUP, Page.SETTINGS: DEFAULT_GROUP}
"""The settings form group each page shows."""

_AREA_OF_PAGE = {
    Page.SNAPSHOT: ProblemArea.SNAPSHOT,
    Page.SETTINGS: ProblemArea.SETTINGS,
    Page.PROPAGATIONS: ProblemArea.RULES,
}
"""The area of the problems whose errors mark each page."""


class ActionPanel(QWidget):
    """
    A panel editing a single action, on pages that each scroll.

    The settings form edits the live settings and reports every commit and its
    validity; the header's tools, the propagation rules and any extra sections
    act through `AppCommands`. Read-only states and enabled tools follow the
    `EditPolicy`. Pages can be switched at any time.

    A new panel shows the Snapshot page if the action has no snapshot yet, the
    Settings page otherwise.

    Args:
        action: The action shown.
        session: The workflow session, for queries.
        run: The run controller (for extra sections).
        commands: Every user intent.
        policy: The permissions.
        status: The per-action indicators.
        validity: Receives whether the settings form shows an error.
        form_builder: Builds the forms.
        form_contexts: The environments of the forms.
        parent: Parent widget.
    """

    def __init__(
        self,
        action: Action,
        session: WorkflowSession,
        run: RunController,
        commands: AppCommands,
        policy: EditPolicy,
        status: ActionStatus,
        validity: FormValidity,
        form_builder: FormBuilder,
        form_contexts: FormContexts,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._action = action
        self._session = session
        self._run = run
        self._commands = commands
        self._policy = policy
        self._status = status
        self._validity = validity
        self._form_builder = form_builder
        self._form_contexts = form_contexts

        ui_spec = ui_spec_for(action)
        self._tools: dict[str, ToolSpec] = {
            tool.key: tool for tool in tools_for(action)
        }
        self._reset_note = ui_spec.reset_note

        # settings; overlays may be drawn from the action's internal state
        settings_context = form_contexts.for_action_settings(action)
        self._form: Form = form_builder.build_live(
            action.settings,
            settings_context,
            on_commit=self._on_settings_committed,
            groups={PROPERTIES_TO_COLLECT: SNAPSHOT_GROUP},
        )

        section_context = SectionContext(
            action=action,
            commands=commands,
            session=session,
            run=run,
            status=status,
            policy=policy,
            form_builder=form_builder,
            form_context=settings_context,
        )
        after_settings = [
            section.build(section_context)
            for section in ui_spec.sections
            if section.position == "after_settings"
        ]

        # propagations
        self._propagations: PropagationsEditor | None = None
        if action.PROPAGATION_RULES_ALLOWED:
            self._propagations = PropagationsEditor(
                action=action,
                session=session,
                commands=commands,
                form_builder=form_builder,
                form_context=form_contexts.for_rules(),
            )
        after_propagations = [
            section.build(section_context)
            for section in ui_spec.sections
            if section.position == "after_propagations"
        ]

        contents: dict[Page, list[QWidget]] = {}
        if SNAPSHOT_GROUP in self._form.groups:
            snapshot = self._form.widget_for(SNAPSHOT_GROUP)
            if (card := snapshot.field_card(PROPERTIES_TO_COLLECT)) is not None:
                _show_in_columns(card)
            contents[Page.SNAPSHOT] = [snapshot]
        contents[Page.SETTINGS] = [self._form.widget, *after_settings]
        if self._propagations is not None:
            # the page's name is the section's title
            self._propagations.show_bare()
            contents[Page.PROPAGATIONS] = [self._propagations, *after_propagations]
        else:
            contents[Page.SETTINGS].extend(after_propagations)

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        self._switcher: PageSwitcher | None = None
        if len(contents) > 1:
            self._switcher = PageSwitcher(list(contents))
            self._switcher.page_selected.connect(self.show_page)

        self._header = ActionHeader(
            tuple(self._tools.values()),
            self._header_data(),
            pages=self._switcher,
            parent=self,
        )
        self._header.tool_clicked.connect(self._on_tool_clicked)
        self._header.reset_clicked.connect(self._on_reset_clicked)

        top = QWidget()
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(8, 8, 8, 0)
        top_layout.setSpacing(12)
        top_layout.addWidget(self._header.frame)
        self._help = HelpBox()
        top_layout.addWidget(self._help)
        outer_layout.addWidget(top)

        self._stack = QStackedWidget()
        self._pages: dict[Page, QScrollArea] = {}
        for page, widgets in contents.items():
            scroll = _page(widgets)
            self._stack.addWidget(scroll)
            self._pages[page] = scroll
        outer_layout.addWidget(self._stack, 1)

        self._footer = GuideFooter()
        self._footer.prepare_clicked.connect(self._on_footer_prepare)
        self._footer.next_clicked.connect(self._on_footer_next)
        outer_layout.addWidget(self._footer)

        self._page = (
            Page.SNAPSHOT
            if Page.SNAPSHOT in self._pages and not action.has_stored_properties()
            else Page.SETTINGS
        )
        self.show_page(self._page)

        # a fresh form may already show an error
        validity.set_has_errors(action, self._form.has_errors())
        self._show_collection_issues()
        self._on_permissions_changed(policy.permissions)

        # the header also follows the slice (status, reset) and the run state,
        # since the props file of the current slice decides Edit and Apply, and
        # the state decides Reset state and the overlays drawn from it
        for signal, slot in self._service_connections():
            signal.connect(slot)

    @property
    def action(self) -> Action:
        """The action shown."""
        return self._action

    @property
    def form(self) -> Form:
        """The settings form."""
        return self._form

    @property
    def header(self) -> ActionHeader:
        """The header with the tool buttons."""
        return self._header

    @property
    def propagations(self) -> PropagationsEditor | None:
        """The propagation rules editor; None if the action takes no part in propagation."""
        return self._propagations

    @property
    def pages(self) -> tuple[Page, ...]:
        """The panel's pages, in order."""
        return tuple(self._pages)

    @property
    def current_page(self) -> Page:
        """The page shown."""
        return self._page

    @property
    def switcher(self) -> PageSwitcher | None:
        """The page switcher in the header; None if the panel has a single page."""
        return self._switcher

    @property
    def footer(self) -> GuideFooter:
        """The footer guiding through the pages (hidden once the action has started)."""
        return self._footer

    @property
    def help_box(self) -> HelpBox:
        """The box describing the page shown (hidden once the action has started)."""
        return self._help

    def page_widget(self, page: Page) -> QScrollArea:
        """
        The scroll area of a page.

        Args:
            page: One of `pages`.

        Returns:
            The page's scroll area.
        """
        return self._pages[page]

    def show_page(self, page: Page) -> None:
        """
        Show one of the panel's pages.

        Args:
            page: One of `pages`.
        """
        self._page = page
        self._stack.setCurrentWidget(self._pages[page])
        if self._switcher is not None:
            self._switcher.set_current(page)
        self._render_guide(self._header_data())

    def dispose(self) -> None:
        """
        Detach the panel from the services and make its settings form inert.

        Called when the panel is discarded: between this and its deferred
        deletion, no service change reaches the panel and nothing it shows
        writes to the action or reports validity. Idempotent.
        """
        self._form.dispose()
        for signal, slot in self._service_connections():
            # already disconnected (a second dispose)
            with contextlib.suppress(TypeError):
                signal.disconnect(slot)

    def _service_connections(
        self,
    ) -> tuple[tuple[pyqtBoundSignal, Callable[..., None]], ...]:
        """The (signal, bound method) pairs connecting this panel to long-lived objects."""
        return (
            (self._form.validity_changed, self._on_validity_changed),
            (self._policy.changed, self._on_permissions_changed),
            (self._session.action_renamed, self._on_action_event),
            (self._session.action_settings_changed, self._on_action_event),
            # dynamic defaults may be computed from any action's settings, and
            # from stored properties, also of another action (a refocus uses
            # its imaging's), which change with Prepare, Edit and every run
            (self._session.action_settings_changed, self._refresh_defaults),
            (self._session.action_props_changed, self._refresh_defaults),
            (self._run.action_finished, self._refresh_defaults),
            (self._session.structure_changed, self._form.refresh_defaults),
            (self._session.action_props_changed, self._on_action_event),
            (self._session.action_state_changed, self._on_action_event),
            (self._run.action_finished, self._on_action_event),
            (self._session.workflow_reset, self._on_workflow_reset),
            (self._run.state_changed, self._render_header),
            (self._status.changed, self._render_header),
            # the indicators change with the action's problems, which include
            # its collection issues
            (self._status.changed, self._show_collection_issues),
        )

    def _header_data(self) -> ActionHeaderViewData:
        return action_header_view(
            self._action,
            self._policy.permissions,
            self._action.has_stored_properties(),
            tuple(self._tools.values()),
        )

    def _show_collection_issues(self, *_: object) -> None:
        """
        Show the action's collection issues below its properties to collect.

        Drawn as a warning: the value is valid and saved, and an error would
        count as an invalid form. The action's mark and the run readiness
        report the issues as errors.
        """
        issues = self._action.collection_issues()
        self._form.set_field_issue(
            PROPERTIES_TO_COLLECT,
            COLLECTION_ISSUE,
            FieldIssue(Severity.WARNING, "\n".join(issues)) if issues else None,
        )

    def _render_header(self, *_: object) -> None:
        data = self._header_data()
        self._header.render_data(data)
        self._render_guide(data)
        self._render_page_issues()

    def _render_guide(self, data: ActionHeaderViewData) -> None:
        """
        Describe the page and offer the next step, until the action has started.

        Args:
            data: What the header shows, for whether Prepare is enabled.
        """
        guided = not self._session.has_started(self._action)
        self._help.set_page(self._page)
        self._help.setVisible(guided)

        pages = list(self._pages)
        position = pages.index(self._page)
        footer = guided and position < len(pages) - 1
        if footer:
            if (
                self._page is Page.SNAPSHOT
                and PREPARE_TOOL.key in self._tools
                and self._action.needs_prepare()
            ):
                self._footer.show_prepare(data.tools_enabled[PREPARE_TOOL.key])
            else:
                self._footer.show_next(pages[position + 1])
        self._footer.setVisible(footer)

    def _render_page_issues(self) -> None:
        """Mark each page with an error: one of the action's problems, or a field of its form."""
        if self._switcher is None:
            return
        areas = self._status.indicator(self._action).error_areas
        for page in self._pages:
            group = _GROUP_OF_PAGE.get(page)
            self._switcher.set_issue(
                page,
                _AREA_OF_PAGE[page] in areas
                or (group is not None and self._form.has_errors(group)),
            )

    def _on_footer_prepare(self) -> None:
        self._on_tool_clicked(PREPARE_TOOL.key)

    def _on_footer_next(self) -> None:
        pages = list(self._pages)
        self.show_page(pages[pages.index(self._page) + 1])

    def _on_action_event(self, action: object, *_: object) -> None:
        if action is self._action:
            self._render_header()
            # its state may have changed: it ran, was reset, or its settings or
            # props changed what it keeps
            self._form.refresh_overlays()

    def _on_workflow_reset(self) -> None:
        self._render_header()
        self._form.refresh_overlays()
        self._form.refresh_defaults()

    def _refresh_defaults(self, *_: object) -> None:
        self._form.refresh_defaults()

    def _on_reset_clicked(self) -> None:
        answer = QMessageBox.question(
            self,
            "Reset state",
            f"Reset the internal state of '{self._action.name}'?\n\n"
            "This discards the current progress of the action. The settings and the stored "
            "properties are kept."
            + (f"\n\n{self._reset_note}" if self._reset_note else ""),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self._commands.reset_action_state(self._action)
        except OSError as e:
            QMessageBox.critical(self, "Error", f"Could not store the reset state: {e}")

    def _on_permissions_changed(self, permissions: Permissions) -> None:
        # danger mode unlocks the settings and the tools usable in danger mode;
        # propagations and the other tools follow the state
        self._form.set_read_only(not permissions.settings_editable)
        if self._propagations is not None:
            self._propagations.set_read_only(not permissions.rules_editable)
        if not permissions.task_busy:
            self._header.set_running(None)
        self._render_header()

    def _on_settings_committed(self, path: str) -> None:
        _ = path
        self._commands.settings_committed(self._action)

    def _on_validity_changed(self, has_errors: bool) -> None:
        self._validity.set_has_errors(self._action, has_errors)
        self._render_page_issues()

    def _on_tool_clicked(self, key: str) -> None:
        tool = self._tools[key]
        button = self._header.button(key)
        task_was_busy = self._policy.permissions.task_busy
        # the tool may work on this thread for a while, e.g. building a dialog
        with while_blocked(button.show_blocked_frame, button.end_blocked_frames):
            tool.invoke(
                ToolContext(
                    action=self._action,
                    commands=self._commands,
                    session=self._session,
                    form_builder=self._form_builder,
                    form_context=self._form_contexts.for_properties(self._action),
                    parent=self,
                    refresh=self._render_header,
                    policy=self._policy,
                )
            )
            # a task submitted by the tool makes the policy busy before invoke returns
            if not task_was_busy and self._policy.permissions.task_busy:
                self._header.set_running(key)


def _page(widgets: list[QWidget]) -> QScrollArea:
    """
    A page of the panel: the widgets one below another, scrolling.

    Args:
        widgets: The page's content, top to bottom.

    Returns:
        The page's scroll area.
    """
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    # the page is not boxed in: only its cards are
    scroll.setStyleSheet(FORM_STYLESHEET + "QScrollArea { border: none; }")

    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(12, 14, 12, 12)
    layout.setSpacing(12)
    for widget in widgets:
        layout.addWidget(widget)
    # the spare height goes below the content, not into its cards
    layout.addStretch(1)
    scroll.setWidget(container)
    return scroll


def _show_in_columns(card: CollapsibleGroupBox) -> None:
    """
    Show a group field's card bare, its fields side by side with their whole checklists.

    Args:
        card: The card of the group field.
    """
    card.show_bare()
    if not isinstance(card, GroupWrapper) or not isinstance(card.inner, ObjectWidget):
        return
    card.inner.arrange_in_columns()
    for checklist in card.inner.findChildren(QListWidget):
        fit_checklist(checklist, max_rows=None, fill_width=True)
