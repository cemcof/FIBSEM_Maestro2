# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The problems of each action: errors that block the run, and warnings that do not."""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal

from fibsem_maestro.ui.app.audit import RULE_WHERE
from fibsem_maestro.ui.app.run_state import AppState

if TYPE_CHECKING:
    from collections.abc import Sequence

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.audit import AuditIssue, SettingsAudit
    from fibsem_maestro.ui.app.form_validity import FormValidity
    from fibsem_maestro.ui.app.microscope_tasks import MicroscopeTasks
    from fibsem_maestro.ui.app.run_controller import RunController
    from fibsem_maestro.ui.app.session import WorkflowSession

INVALID_FORM_MESSAGE = "the settings form shows an invalid value."
"""The problem of an action whose open form shows an error the audit does not find."""


class ProblemArea(Enum):
    """What part of an action's setup a problem is about, i.e. where the user fixes it."""

    SNAPSHOT = "snapshot"
    """The microscope properties the action keeps in its snapshot."""

    SETTINGS = "settings"
    """The rest of the action's settings."""

    RULES = "rules"
    """The propagation rules."""


class ProblemSeverity(Enum):
    """How serious an action's problem is."""

    ERROR = "error"
    """The workflow cannot run until it is fixed."""

    WARNING = "warning"
    """The workflow can run, but the user should look at it."""


@dataclass(frozen=True)
class ActionProblem:
    """
    One problem of an action.

    Attributes:
        severity: How serious it is.
        message: What is wrong, without the action's name.
        area: Where it is fixed; None if not in one area (e.g. a finished milling).
    """

    severity: ProblemSeverity
    message: str
    area: ProblemArea | None = None


def problems_of(
    action: Action, audit: Sequence[AuditIssue], form_has_errors: bool, paused: bool
) -> list[ActionProblem]:
    """
    Collect the problems of one action, in this order.

    1. Every preparation issue (`Action.preparation_issues`).
    2. Every collection issue (`Action.collection_issues`).
    3. The completion reason, unless `paused`: a paused run is inside a slice,
       and the workflow checks completion only at the next slice boundary.
    4. Every audit issue of the action, as "<where>: <message>".
    5. `INVALID_FORM_MESSAGE` if its form shows an error and the audit found none.

    All of them are errors. That the action is not prepared is not a problem
    here; `assess_readiness` reports it. Collection issues are about the
    snapshot, rule issues about the rules, the completion reason and the
    invalid form about no single area (which field of the form shows the
    error is not known here), and the rest about the settings.

    Args:
        action: The action.
        audit: The audit issues of every action (`SettingsAudit.issues()`).
        form_has_errors: Whether the action's open form shows an error.
        paused: Whether the run state is PAUSED.

    Returns:
        The problems; empty if there are none.
    """
    found: list[tuple[str, ProblemArea | None]] = [
        *((issue, ProblemArea.SETTINGS) for issue in action.preparation_issues()),
        *((issue, ProblemArea.SNAPSHOT) for issue in action.collection_issues()),
    ]
    if not paused and (reason := action.completion_reason()) is not None:
        found.append((reason, None))

    own = [issue for issue in audit if issue.action is action]
    found.extend(
        (
            f"{issue.where}: {issue.message}",
            ProblemArea.RULES if issue.where == RULE_WHERE else ProblemArea.SETTINGS,
        )
        for issue in own
    )
    if form_has_errors and not own:
        found.append((INVALID_FORM_MESSAGE, None))
    return [
        ActionProblem(ProblemSeverity.ERROR, message, area) for message, area in found
    ]


class ActionProblems(QObject):
    """
    The problems of every action, computed on demand.

    Args:
        session: The workflow session.
        run: The run controller.
        tasks: The microscope task runner (a failed Prepare can leave props on
            disk without any session signal).
        validity: Which open forms show errors.
        audit: The settings audit.
        parent: Optional Qt parent.
    """

    changed = pyqtSignal()
    """Some problem may have changed."""

    def __init__(
        self,
        session: WorkflowSession,
        run: RunController,
        tasks: MicroscopeTasks,
        validity: FormValidity,
        audit: SettingsAudit,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._run = run
        self._validity = validity
        self._audit = audit

        for signal in (
            session.structure_changed,
            session.action_settings_changed,
            session.action_props_changed,
            session.action_state_changed,
            session.rules_changed,
            session.workflow_reset,
            session.workflow_replaced,
            validity.changed,
            run.state_changed,
            run.slice_finished,
            run.action_finished,
            tasks.busy_changed,
        ):
            signal.connect(self._emit_changed)

    def all(self) -> dict[Action, list[ActionProblem]]:
        """
        The problems of every action of the workflow.

        Returns:
            Each action's problems, in workflow order.
        """
        audit = self._audit.issues()
        with_errors = self._validity.owners_with_errors()
        paused = self._run.state is AppState.PAUSED
        return {
            action: problems_of(action, audit, action in with_errors, paused)
            for action in self._session.actions
        }

    def of(self, action: Action) -> list[ActionProblem]:
        """
        The problems of one action.

        Args:
            action: An action of the workflow.

        Returns:
            Its problems; empty if there are none.
        """
        return problems_of(
            action,
            self._audit.issues(),
            action in self._validity.owners_with_errors(),
            self._run.state is AppState.PAUSED,
        )

    def _emit_changed(self, *_: object) -> None:
        self.changed.emit()
