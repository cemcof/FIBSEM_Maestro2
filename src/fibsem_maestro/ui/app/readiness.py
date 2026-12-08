# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Whether the workflow may run (start, resume, continue), and why not."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal

from fibsem_maestro.ui.app.action_problems import ProblemSeverity
from fibsem_maestro.workflow.workflow import Workflow

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.action_problems import ActionProblem, ActionProblems
    from fibsem_maestro.ui.app.session import WorkflowSession


@dataclass(frozen=True)
class ReadinessReport:
    """
    Every reason the workflow cannot run.

    Attributes:
        reasons: Human-readable reasons, in a fixed order; empty iff ready.
    """

    reasons: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        """True if nothing prevents running."""
        return not self.reasons


def assess_readiness(
    actions: Sequence[Action],
    workflow_slice: int,
    problems: Mapping[Action, Sequence[ActionProblem]],
) -> ReadinessReport:
    """
    Collect every reason the workflow cannot run, in this order.

    1. "The workflow has no actions."
    2. "All 9999 slices have been acquired." once the workflow slice passed
       `Workflow.MAX_SLICE`.
    3. "'<name>' is not prepared for slice <n>." for every action without
       stored props (n is the action's own slice counter).
    4. Every error of every action, in action order, as "'<name>': <message>".
       Warnings do not prevent running.

    Args:
        actions: The workflow's actions, in order.
        workflow_slice: The workflow's slice counter.
        problems: The problems of each action (`ActionProblems.all()`); an
            action missing from it has none.

    Returns:
        The report.
    """
    reasons: list[str] = []
    if not actions:
        reasons.append("The workflow has no actions.")
    if workflow_slice > Workflow.MAX_SLICE:
        reasons.append(f"All {Workflow.MAX_SLICE} slices have been acquired.")
    reasons.extend(
        f"'{action.name}' is not prepared for slice {action.ctx.slice}."
        for action in actions
        if not action.has_stored_properties()
    )
    reasons.extend(
        f"'{action.name}': {problem.message}"
        for action in actions
        for problem in problems.get(action, ())
        if problem.severity is ProblemSeverity.ERROR
    )
    return ReadinessReport(tuple(reasons))


def readiness_tooltip(reasons: Sequence[str], heading: str, limit: int = 12) -> str:
    """
    Format reasons for a tooltip.

    Args:
        reasons: The reasons, in order.
        heading: First line, e.g. "Cannot start:".
        limit: Most reasons listed; the rest are summarised in one more line.

    Returns:
        "" if there are no reasons; otherwise `heading`, then one "• <reason>"
        line per reason up to `limit`, then "• … and <k> more" if any were left out.
    """
    if not reasons:
        return ""
    lines = [heading, *(f"• {reason}" for reason in reasons[:limit])]
    if len(reasons) > limit:
        lines.append(f"• … and {len(reasons) - limit} more")
    return "\n".join(lines)


class Readiness(QObject):
    """
    The current `ReadinessReport`, recomputed whenever an input may have changed.

    Args:
        session: The workflow session.
        problems: The problems of every action; their changes cover every
            other input (run state, props, settings, forms).
        parent: Optional Qt parent.
    """

    changed = pyqtSignal(object)
    """The new `ReadinessReport`, emitted only when it differs."""

    def __init__(
        self,
        session: WorkflowSession,
        problems: ActionProblems,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._problems = problems
        self._report = self._assess()
        problems.changed.connect(self._recompute)

    @property
    def report(self) -> ReadinessReport:
        """The current report."""
        return self._report

    def _assess(self) -> ReadinessReport:
        return assess_readiness(
            actions=self._session.actions,
            workflow_slice=self._session.workflow.ctx.slice,
            problems=self._problems.all(),
        )

    def _recompute(self, *_: object) -> None:
        report = self._assess()
        if report != self._report:
            self._report = report
            self.changed.emit(report)
