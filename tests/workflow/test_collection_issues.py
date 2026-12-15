# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""`Action.collection_issues`: stored properties must match the properties to collect."""

from typing import TYPE_CHECKING

import pytest

from fibsem_maestro.properties.beam_properties import BeamProperties
from fibsem_maestro.properties.global_properties import GlobalProperties
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.workflow.error import WorkflowError

if TYPE_CHECKING:
    from collections.abc import Callable

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.workflow.workflow import Workflow

KEY = "adjust_props"
WD = PropertyNames(electron_beam=["working_distance"])


def mentions(text: str, *parts: str) -> bool:
    """Whether a message contains every part, ignoring case."""
    lowered = text.lower()
    return all(part.lower() in lowered for part in parts)


@pytest.fixture
def prepared(add_action: Callable[..., Action]) -> Action:
    action = add_action(KEY, "action")
    action.prepare()
    return action


def test_unprepared_action_has_no_collection_issues(
    add_action: Callable[..., Action],
) -> None:
    action = add_action(KEY, "action", properties_to_collect=WD)

    assert action.collection_issues() == []


def test_action_prepared_with_its_properties_has_no_collection_issues(
    add_action: Callable[..., Action],
) -> None:
    action = add_action(KEY, "action", properties_to_collect=WD)
    action.prepare()

    assert action.collection_issues() == []


def test_property_added_after_preparing_needs_a_new_prepare(prepared: Action) -> None:
    prepared.settings.properties_to_collect = WD

    [issue] = prepared.collection_issues()
    assert mentions(issue, "working_distance", "prepare")

    prepared.prepare()
    assert prepared.collection_issues() == []


def test_property_removed_after_preparing_needs_a_new_prepare(
    add_action: Callable[..., Action],
) -> None:
    action = add_action(KEY, "action", properties_to_collect=WD)
    action.prepare()

    action.settings.properties_to_collect = PropertyNames()

    [issue] = action.collection_issues()
    assert mentions(issue, "working_distance", "prepare")

    action.prepare()
    assert action.collection_issues() == []


def test_stored_property_the_action_does_not_collect_is_an_issue(
    prepared: Action,
) -> None:
    # e.g. edited in, or received from an action it does not collect it from
    prepared.write_properties(
        GlobalProperties(electron_beam=BeamProperties(working_distance=4e6))
    )

    [issue] = prepared.collection_issues()
    assert "working_distance" in issue


def test_property_the_microscope_cannot_collect_is_reported_on_its_own(
    prepared: Action,
) -> None:
    prepared.settings.properties_to_collect = PropertyNames(
        microscope=["vendor.unknown"]
    )
    prepared.prepare()

    # preparing again cannot fix it, so it is not reported as a change
    [issue] = prepared.collection_issues()
    assert "vendor.unknown" in issue
    assert prepared.collection_issues() == [issue]


def test_workflow_does_not_run_with_a_changed_collection(
    workflow: Workflow, prepared: Action
) -> None:
    prepared.settings.properties_to_collect = WD

    with pytest.raises(WorkflowError) as raised:
        workflow.run(last_slice=1)
    assert mentions(str(raised.value), prepared.name, "working_distance")

    prepared.prepare()
    workflow.run(last_slice=1)


def test_running_keeps_stored_and_collected_properties_equal(
    workflow: Workflow, add_action: Callable[..., Action]
) -> None:
    action = add_action(KEY, "action", properties_to_collect=WD)
    action.prepare()

    workflow.run(last_slice=2)

    assert action.collection_issues() == []


def test_unprepared_action_needs_a_prepare(add_action: Callable[..., Action]) -> None:
    action = add_action(KEY, "action", properties_to_collect=WD)

    assert action.needs_prepare()


def test_prepared_action_needs_a_prepare_again_only_after_its_collection_changed(
    prepared: Action,
) -> None:
    assert not prepared.needs_prepare()

    prepared.settings.properties_to_collect = WD
    assert prepared.needs_prepare()

    prepared.prepare()
    assert not prepared.needs_prepare()


def test_property_the_microscope_cannot_collect_needs_no_prepare(
    prepared: Action,
) -> None:
    # no Prepare can store it, so a Prepare would change nothing
    prepared.settings.properties_to_collect = PropertyNames(
        microscope=["vendor.unknown"]
    )

    assert not prepared.needs_prepare()
