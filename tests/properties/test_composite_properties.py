# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Composite beam properties and their components: `stigmator` and `stigmator_x`, `stigmator_y`."""

import pytest

from fibsem_maestro.core.lens_alignment import LensAlignment
from fibsem_maestro.core.stigmator import Stigmator
from fibsem_maestro.properties.beam_properties import BeamProperties, covers
from fibsem_maestro.properties.global_properties import GlobalProperties
from fibsem_maestro.settings.property_names import PropertyNames


@pytest.mark.parametrize(
    ("collected", "name", "expected"),
    [
        (["stigmator"], "stigmator_x", True),
        (["stigmator"], "stigmator_y", True),
        (["stigmator_x", "stigmator_y"], "stigmator", True),
        # one component is only part of the composite
        (["stigmator_x"], "stigmator", False),
        (["stigmator_x"], "stigmator_y", False),
        (["lens_alignment"], "lens_alignment_y", True),
        (["stigmator"], "lens_alignment_x", False),
        (["working_distance"], "working_distance", True),
    ],
)
def test_collecting_covers_a_property_in_any_of_its_forms(
    collected: list[str], name: str, expected: bool
) -> None:
    assert covers(collected, name) is expected


def _electron(**values: object) -> GlobalProperties:
    return GlobalProperties(electron_beam=BeamProperties.model_validate(values))


def test_selecting_takes_a_property_from_its_stored_form() -> None:
    composite = _electron(stigmator=Stigmator(0.1, 0.2))
    components = _electron(stigmator_x=0.3, stigmator_y=0.4)

    from_composite = composite.select(PropertyNames(electron_beam=["stigmator_y"]))
    from_components = components.select(PropertyNames(electron_beam=["stigmator"]))

    assert from_composite.electron_beam == BeamProperties(stigmator_y=0.2)
    assert from_components.electron_beam == BeamProperties(
        stigmator=Stigmator(0.3, 0.4)
    )


def test_selecting_a_composite_needs_both_components() -> None:
    with pytest.raises(KeyError):
        _electron(stigmator_x=0.3).select(PropertyNames(electron_beam=["stigmator"]))


def test_patching_a_component_updates_the_stored_composite_without_a_new_name() -> None:
    # a new name would no longer match what the action collects
    props = _electron(stigmator=Stigmator(0.1, 0.2), working_distance=4e6)

    props.apply_patch(_electron(stigmator_x=0.5))

    assert props.electron_beam is not None
    assert props.electron_beam.stigmator == Stigmator(0.5, 0.2)
    assert props.get_property_names().electron_beam == [
        "stigmator",
        "working_distance",
    ]


def test_patching_a_composite_updates_the_stored_components() -> None:
    # left stale, the components were applied after the composite and undid it
    props = _electron(stigmator_x=0.1, stigmator_y=0.2)

    props.apply_patch(_electron(stigmator=Stigmator(0.5, 0.6)))

    assert props.electron_beam == BeamProperties(stigmator_x=0.5, stigmator_y=0.6)


def test_patching_updates_every_stored_form() -> None:
    props = _electron(
        lens_alignment=LensAlignment(1.0, 2.0),
        lens_alignment_x=1.0,
        lens_alignment_y=2.0,
    )

    props.apply_patch(_electron(lens_alignment_y=7.0))

    assert props.electron_beam == BeamProperties(
        lens_alignment=LensAlignment(1.0, 7.0),
        lens_alignment_x=1.0,
        lens_alignment_y=7.0,
    )


def test_patching_a_property_stored_in_no_form_sets_it() -> None:
    props = _electron(working_distance=4e6)

    props.apply_patch(_electron(stigmator_x=0.5, dwell_time=100.0))

    assert props.electron_beam == BeamProperties(
        working_distance=4e6, stigmator_x=0.5, dwell_time=100.0
    )


def test_patching_beams_not_stored_creates_them() -> None:
    props = GlobalProperties()

    props.apply_patch(GlobalProperties(ion_beam=BeamProperties(stigmator_x=0.5)))

    assert props.ion_beam == BeamProperties(stigmator_x=0.5)
