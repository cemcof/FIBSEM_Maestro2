# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Patches and checks across the forms of a composite property (`stigmator`, `stigmator_x`)."""

from typing import TYPE_CHECKING

from fibsem_maestro.core.stigmator import Stigmator
from fibsem_maestro.properties.beam_properties import BeamProperties
from fibsem_maestro.properties.global_properties import GlobalProperties
from fibsem_maestro.settings.autofunction_settings import CustomCriterion, StepMode
from fibsem_maestro.settings.criterion_settings import CriterionSettings
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.settings.sweeping_settings import CircularSweeping

if TYPE_CHECKING:
    from collections.abc import Callable

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.workflow.workflow import Workflow

COMPOSITE = PropertyNames(electron_beam=["stigmator"])
COMPONENTS = PropertyNames(electron_beam=["stigmator_x", "stigmator_y"])


def _stigmation(add_action: Callable[..., Action]) -> Action:
    """A step-mode autostigmation of `imaging`, sweeping `stigmator_x` and `stigmator_y`."""
    return add_action(
        "autofunction",
        "stig",
        linked_imaging="imaging",
        mode=StepMode(
            sweeping=CircularSweeping(),
            criterion=CustomCriterion(criterion=CriterionSettings()),
        ),
    )


def test_step_stigmation_accepts_an_imaging_collecting_the_whole_stigmator(
    add_action: Callable[..., Action],
) -> None:
    add_action("imaging", "imaging", properties_to_collect=COMPOSITE)
    stig = _stigmation(add_action)

    assert not [i for i in stig.preparation_issues() if "stigmator" in i]


def test_step_stigmation_still_needs_both_components(
    add_action: Callable[..., Action],
) -> None:
    add_action(
        "imaging",
        "imaging",
        properties_to_collect=PropertyNames(electron_beam=["stigmator_x"]),
    )
    stig = _stigmation(add_action)

    issues = [i for i in stig.preparation_issues() if "stigmator" in i]
    assert len(issues) == 1 and "stigmator_y" in issues[0]


def _patch(workflow: Workflow, target: str, **values: object) -> None:
    workflow.propagations.apply_patches(
        {target: GlobalProperties(electron_beam=BeamProperties.model_validate(values))},
        workflow.actions,
        workflow.ctx.text_logger,
    )


def test_component_patched_into_an_imaging_collecting_the_whole_keeps_it_prepared(
    workflow: Workflow, add_action: Callable[..., Action]
) -> None:
    imaging = add_action("imaging", "imaging", properties_to_collect=COMPOSITE)
    imaging.prepare()

    _patch(workflow, "imaging", stigmator_x=0.05)

    # a stigmator_x stored beside the stigmator needed a new Prepare
    assert imaging.collection_issues() == []
    stored = imaging.read_properties().electron_beam
    assert stored is not None and stored.stigmator is not None
    assert stored.stigmator.x == 0.05


def test_whole_stigmator_patched_into_an_imaging_collecting_its_components_is_applied(
    workflow: Workflow, add_action: Callable[..., Action]
) -> None:
    imaging = add_action("imaging", "imaging", properties_to_collect=COMPONENTS)
    imaging.prepare()

    _patch(workflow, "imaging", stigmator=Stigmator(0.05, -0.03))
    imaging.read_and_set_properties()

    # the old components were applied after the new stigmator and undid it
    assert workflow.microscope.electron_beam.stigmator == Stigmator(0.05, -0.03)
    assert imaging.collection_issues() == []
