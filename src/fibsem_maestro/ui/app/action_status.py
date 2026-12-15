# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Per-action indicators of the action list: mark, arrow and slice."""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from PyQt6.QtCore import QObject, pyqtSignal

from fibsem_maestro.ui.app.action_problems import ProblemArea, ProblemSeverity
from fibsem_maestro.ui.app.run_state import AppState

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.action_problems import ActionProblem, ActionProblems
    from fibsem_maestro.ui.app.run_controller import RunController
    from fibsem_maestro.ui.app.session import WorkflowSession


class ActionMark(Enum):
    """The mark next to an action in the action list."""

    NONE = "none"
    """Not prepared, and no problems."""

    PREPARED = "prepared"
    """Green check mark: prepared, and no problems."""

    WARNING = "warning"
    """Orange mark: warnings only."""

    ERROR = "error"
    """Red mark: at least one error."""


@dataclass(frozen=True)
class ActionIndicator:
    """
    What the action list shows next to one action.

    Attributes:
        mark: The mark (`ActionMark`).
        problems: One line per problem, "Error: <message>" or
            "Warning: <message>", errors first; shown as the mark's tooltip.
        next_to_run: Blue arrow: the next action the workflow will execute.
        slice: The action's own slice counter (tooltip "slice number: N").
        error_areas: The areas of the action's errors (the panel marks their pages).
    """

    mark: ActionMark
    problems: tuple[str, ...]
    next_to_run: bool
    slice: int
    error_areas: frozenset[ProblemArea] = frozenset()


def mark_for(prepared: bool, problems: Sequence[ActionProblem]) -> ActionMark:
    """
    Decide an action's mark.

    Args:
        prepared: Whether props are stored for the action's current slice.
        problems: The action's problems.

    Returns:
        ERROR if any problem is an error, else WARNING if there is any problem,
        else PREPARED if prepared, else NONE.
    """
    severities = {problem.severity for problem in problems}
    if ProblemSeverity.ERROR in severities:
        return ActionMark.ERROR
    if ProblemSeverity.WARNING in severities:
        return ActionMark.WARNING
    return ActionMark.PREPARED if prepared else ActionMark.NONE


def _problem_lines(problems: Sequence[ActionProblem]) -> tuple[str, ...]:
    """The problems as tooltip lines, errors first."""
    labels = {ProblemSeverity.ERROR: "Error", ProblemSeverity.WARNING: "Warning"}
    ordered = sorted(problems, key=lambda p: p.severity is not ProblemSeverity.ERROR)
    return tuple(f"{labels[p.severity]}: {p.message}" for p in ordered)


def indicators_for(
    actions: Sequence[Action],
    current_or_next: Action | None,
    state: AppState,
    problems: Mapping[Action, Sequence[ActionProblem]],
) -> dict[Action, ActionIndicator]:
    """
    Compute the indicators of every action.

    Args:
        actions: The workflow's actions.
        current_or_next: The currently running action, the next action to run, or None.
        state: The run state; the arrow is shown except while EDITING.
        problems: The problems of each action; an action missing from it has none.

    Returns:
        The indicator of each action.
    """
    show_arrow = state is not AppState.EDITING
    indicators = {}
    for action in actions:
        own = problems.get(action, ())
        indicators[action] = ActionIndicator(
            mark=mark_for(action.has_stored_properties(), own),
            problems=_problem_lines(own),
            next_to_run=show_arrow and action is current_or_next,
            slice=action.ctx.slice,
            error_areas=frozenset(
                p.area
                for p in own
                if p.area is not None and p.severity is ProblemSeverity.ERROR
            ),
        )
    return indicators


class ActionStatus(QObject):
    """
    The current indicators of every action, recomputed whenever they may have changed.

    Args:
        session: The workflow session.
        run: The run controller.
        problems: The problems of every action; their changes cover every
            other input (run state, props, settings, forms).
        parent: Optional Qt parent.
    """

    changed = pyqtSignal()
    """Some indicator changed."""

    def __init__(
        self,
        session: WorkflowSession,
        run: RunController,
        problems: ActionProblems,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._run = run
        self._problems = problems
        self._indicators = self._compute()
        problems.changed.connect(self._recompute)

    def indicator(self, action: Action) -> ActionIndicator:
        """
        The indicator of an action.

        Args:
            action: An action of the workflow.

        Returns:
            Its current indicator (computed on the spot for an action not seen yet).
        """
        if (indicator := self._indicators.get(action)) is not None:
            return indicator
        return indicators_for(
            [action],
            self._next_action(),
            self._run.state,
            {action: self._problems.of(action)},
        )[action]

    def _next_action(self) -> Action | None:
        actions = self._session.actions
        # None between the last action of a slice and its end: the first runs next
        return self._session.workflow.next_pending_action() or (
            actions[0] if actions else None
        )

    def _compute(self) -> dict[Action, ActionIndicator]:
        return indicators_for(
            self._session.actions,
            self._next_action(),
            self._run.state,
            self._problems.all(),
        )

    def _recompute(self, *_: object) -> None:
        indicators = self._compute()
        if indicators != self._indicators:
            self._indicators = indicators
            self.changed.emit()
