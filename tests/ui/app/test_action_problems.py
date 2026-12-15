# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""`problems_of` and `ActionProblems`: what is wrong with each action."""

from typing import TYPE_CHECKING

import pytest

from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.ui.app.action_problems import (
    ProblemArea,
    ProblemSeverity,
    problems_of,
)
from fibsem_maestro.ui.app.audit import RULE_WHERE, AuditIssue

if TYPE_CHECKING:
    from collections.abc import Callable

    from gui_testkit.app import Services
    from pytestqt.qtbot import QtBot

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.session import WorkflowSession

KEY = "adjust_props"


@pytest.fixture
def prepared(add_action: Callable[..., Action]) -> Action:
    return add_action(KEY, "prepared", prepare=True)


def messages(
    action: Action,
    audit: list[AuditIssue] | None = None,
    form_has_errors: bool = False,
    paused: bool = False,
) -> list[str]:
    problems = problems_of(action, audit or [], form_has_errors, paused)
    assert all(p.severity is ProblemSeverity.ERROR for p in problems)
    return [p.message for p in problems]


def test_problems_of_a_ready_action_are_none(prepared: Action) -> None:
    assert messages(prepared) == []


def test_problems_include_preparation_and_collection_issues(
    prepared: Action, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prepared, "preparation_issues", lambda: ["not set up"])
    prepared.settings.properties_to_collect = PropertyNames(
        electron_beam=["working_distance"]
    )

    found = messages(prepared)

    assert found[0] == "not set up"
    assert len(found) == 2
    assert "working_distance" in found[1]


def test_problems_include_the_completion_reason_unless_paused(
    prepared: Action, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prepared, "completion_reason", lambda: "used up")

    assert messages(prepared) == ["used up"]
    # a paused run is inside a slice, and completion is checked between slices
    assert messages(prepared, paused=True) == []


def test_problems_include_only_the_action_s_own_audit_issues(
    prepared: Action, add_action: Callable[..., Action]
) -> None:
    other = add_action(KEY, "other", prepare=True)
    audit = [
        AuditIssue(prepared, "pattern type", "A value is required."),
        AuditIssue(other, "elsewhere", "Not mine."),
    ]

    found = messages(prepared, audit)

    assert len(found) == 1
    assert "pattern type" in found[0]
    assert "A value is required." in found[0]


def test_problems_say_where_they_are_fixed(
    prepared: Action, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prepared, "preparation_issues", lambda: ["not set up"])
    monkeypatch.setattr(prepared, "completion_reason", lambda: "used up")
    prepared.settings.properties_to_collect = PropertyNames(
        electron_beam=["working_distance"]
    )
    audit = [
        AuditIssue(prepared, "pattern type", "A value is required."),
        AuditIssue(prepared, RULE_WHERE, "Not collected."),
    ]

    areas = [p.area for p in problems_of(prepared, audit, False, False)]

    assert sorted(areas, key=str) == sorted(
        [
            ProblemArea.SETTINGS,  # preparation issue
            ProblemArea.SNAPSHOT,  # collection issue
            None,  # completion reason
            ProblemArea.SETTINGS,  # settings audit issue
            ProblemArea.RULES,  # rule audit issue
        ],
        key=str,
    )


def test_form_error_is_a_problem_only_without_audit_issue(prepared: Action) -> None:
    issue = AuditIssue(prepared, "x", "y")

    assert len(messages(prepared, form_has_errors=True)) == 1
    assert len(messages(prepared, [issue], form_has_errors=True)) == 1


def test_action_problems_follow_settings_and_props(
    qtbot: QtBot, services: Services, session: WorkflowSession
) -> None:
    action = session.add_action(KEY, "action")
    action.prepare()
    session.props_changed(action)
    assert services.problems.of(action) == []

    action.settings.properties_to_collect = PropertyNames(
        electron_beam=["working_distance"]
    )
    with qtbot.waitSignal(services.problems.changed):
        session.commit_settings(action)
    assert services.problems.all()[action]
    assert services.problems.of(action)
