# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""`ActionStatus` and `indicators_for`: the mark, arrow and slice of each list item."""

from typing import TYPE_CHECKING

import pytest
from gui_testkit.app import wait_for_state
from gui_testkit.situations import store_unappliable_props

from fibsem_maestro.action.registry import ACTION_REGISTRY
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.ui.app.action_problems import (
    ActionProblem,
    ActionProblems,
    ProblemSeverity,
    problems_of,
)
from fibsem_maestro.ui.app.action_status import (
    ActionIndicator,
    ActionMark,
    ActionStatus,
    indicators_for,
)
from fibsem_maestro.ui.app.run_controller import RunController
from fibsem_maestro.ui.app.run_state import AppState
from fibsem_maestro.workflow.workflow import Workflow

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from gui_testkit.app import Services
    from pytestqt.qtbot import QtBot

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.session import WorkflowSession

TIMEOUT_MS = 30_000


@pytest.fixture
def actions(add_action: Callable[..., Action]) -> tuple[Action, Action]:
    """Two prepared actions."""
    return (
        add_action("adjust_props", "first", prepare=True),
        add_action("adjust_props", "second", prepare=True),
    )


def arrows(services: Services, actions: tuple[Action, ...]) -> list[bool]:
    return [services.status.indicator(action).next_to_run for action in actions]


ERROR = ActionProblem(ProblemSeverity.ERROR, "broken")
WARNING = ActionProblem(ProblemSeverity.WARNING, "doubtful")


def indicators(
    actions: Sequence[Action],
    problems: dict[Action, list[ActionProblem]] | None = None,
    current_or_next: Action | None = None,
    state: AppState = AppState.EDITING,
) -> dict[Action, ActionIndicator]:
    return indicators_for(actions, current_or_next, state, problems or {})


def test_indicators_mark_follows_props_without_problems(
    add_action: Callable[..., Action],
) -> None:
    raw = add_action("adjust_props", "raw")
    prepared = add_action("adjust_props", "prepared", prepare=True)
    marks = indicators([raw, prepared])
    assert marks[raw] == ActionIndicator(
        mark=ActionMark.NONE, problems=(), next_to_run=False, slice=0
    )
    assert marks[prepared].mark is ActionMark.PREPARED


@pytest.mark.parametrize("prepare", [False, True], ids=["unprepared", "prepared"])
def test_indicators_mark_shows_the_most_serious_problem(
    add_action: Callable[..., Action], prepare: bool
) -> None:
    action = add_action("adjust_props", "action", prepare=prepare)

    assert indicators([action], {action: [WARNING]})[action].mark is ActionMark.WARNING
    assert (
        indicators([action], {action: [WARNING, ERROR]})[action].mark
        is ActionMark.ERROR
    )


def test_indicators_list_errors_before_warnings(
    add_action: Callable[..., Action],
) -> None:
    action = add_action("adjust_props", "action")

    lines = indicators([action], {action: [WARNING, ERROR]})[action].problems

    assert len(lines) == 2
    assert "broken" in lines[0]
    assert "doubtful" in lines[1]


def test_indicators_mark_an_action_with_preparation_issues_as_error(
    add_action: Callable[..., Action],
) -> None:
    # any registered action that needs more than its props to run will do
    for key in ACTION_REGISTRY:
        action = add_action(key, f"{key} action")
        if action.preparation_issues():
            break
    else:
        pytest.skip("no registered action reports preparation issues")
    action.write_properties(action.collect_properties())

    problems = {action: problems_of(action, [], False, False)}
    assert indicators([action], problems)[action].mark is ActionMark.ERROR


def test_indicators_arrow_only_outside_editing(
    actions: tuple[Action, Action],
) -> None:
    first, second = actions
    for state in AppState:
        shown = indicators(actions, current_or_next=second, state=state)
        assert shown[second].next_to_run is (state is not AppState.EDITING), state
        assert not shown[first].next_to_run


def test_status_arrow_after_a_reload_marks_the_next_action_to_run(
    services: Services, session: WorkflowSession, actions: tuple[Action, Action]
) -> None:
    first, second = actions
    # stopped after the first action of slice 3, then the application restarted
    session.workflow.ctx.set_slice(3)
    first.ctx.set_slice(4)
    second.ctx.set_slice(3)
    run = RunController(session, services.tasks)
    assert run.state is AppState.RELOADED

    problems = ActionProblems(
        session, run, services.tasks, services.validity, services.audit
    )
    status = ActionStatus(session, run, problems)

    assert not status.indicator(first).next_to_run
    assert status.indicator(second).next_to_run


def test_status_arrow_follows_interruptions_and_pauses(
    qtbot: QtBot, services: Services, actions: tuple[Action, Action]
) -> None:
    first, second = actions
    run = services.run
    store_unappliable_props(first)
    assert arrows(services, actions) == [False, False]

    run.start()
    wait_for_state(qtbot, run, AppState.INTERRUPTED)
    assert arrows(services, actions) == [True, False]

    run.skip_and_pause()
    wait_for_state(qtbot, run, AppState.PAUSED)
    # D5: the action after the pause point, from the slice counters
    assert arrows(services, actions) == [False, True]
    assert services.status.indicator(first).slice == 2

    store_unappliable_props(second)
    run.resume()
    wait_for_state(qtbot, run, AppState.INTERRUPTED)
    assert arrows(services, actions) == [False, True]

    run.skip_and_pause()
    wait_for_state(qtbot, run, AppState.PAUSED)
    # paused after the last action of a slice: the first action runs next
    assert arrows(services, actions) == [True, False]


def test_status_follows_finished_run(
    qtbot: QtBot,
    services: Services,
    actions: tuple[Action, Action],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Workflow, "MAX_SLICE", 2)
    changes: list[None] = []
    services.status.changed.connect(lambda: changes.append(None))

    services.run.start()
    wait_for_state(qtbot, services.run, AppState.FINISHED)

    assert changes
    assert services.status.indicator(actions[0]) == ActionIndicator(
        mark=ActionMark.PREPARED, problems=(), next_to_run=True, slice=3
    )


def test_status_hides_arrow_after_reset(
    qtbot: QtBot, services: Services, actions: tuple[Action, Action]
) -> None:
    store_unappliable_props(actions[0])
    services.run.start()
    wait_for_state(qtbot, services.run, AppState.INTERRUPTED)

    services.commands.reset_workflow()

    assert arrows(services, actions) == [False, False]
    assert services.status.indicator(actions[0]).mark is ActionMark.NONE


def test_status_emits_only_on_change(
    qtbot: QtBot, services: Services, session: WorkflowSession
) -> None:
    with qtbot.waitSignal(services.status.changed):
        action = session.add_action("adjust_props", "action")
    with qtbot.assertNotEmitted(services.status.changed):
        session.commit_settings(action)
    action.prepare()
    with qtbot.waitSignal(services.status.changed):
        session.props_changed(action)
    assert services.status.indicator(action).mark is ActionMark.PREPARED


def test_status_marks_an_action_whose_collection_changed_since_preparing(
    qtbot: QtBot, services: Services, session: WorkflowSession
) -> None:
    action = session.add_action("adjust_props", "action")
    action.prepare()
    session.props_changed(action)

    action.settings.properties_to_collect = PropertyNames(
        electron_beam=["working_distance"]
    )
    with qtbot.waitSignal(services.status.changed):
        session.commit_settings(action)
    indicator = services.status.indicator(action)
    assert indicator.mark is ActionMark.ERROR
    assert any("working_distance" in line for line in indicator.problems)

    action.prepare()
    with qtbot.waitSignal(services.status.changed):
        session.props_changed(action)
    assert services.status.indicator(action).mark is ActionMark.PREPARED
