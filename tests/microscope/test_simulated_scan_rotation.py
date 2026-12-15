# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The simulated microscope at a scan rotation: the beam shift follows the scan, the stage the chamber."""

from typing import TYPE_CHECKING

import cv2
import numpy as np
import pytest

from fibsem_maestro.core.beam_shift import BeamShift
from fibsem_maestro.core.scan_rotation import stage_move_for_beam_shift
from fibsem_maestro.microscope.positioning_outcome import PositioningOutcome
from fibsem_maestro.properties.beam_properties import BeamProperties
from fibsem_maestro.properties.global_properties import GlobalProperties

if TYPE_CHECKING:
    from fibsem_maestro.core.image import Image
    from fibsem_maestro.microscope.microscope import Microscope

FIELD_WIDTH = 20_000.0  # nm

SUBPIXEL = 0.25
"""How far the measured content shift may be off, in pixels: what phase correlation resolves."""


def _content_shift(before: Image, after: Image) -> tuple[float, float]:
    """How far the content moved from `before` to `after`, in nm: x right, y up."""
    (dx, dy), _ = cv2.phaseCorrelate(
        np.asarray(before, dtype=np.float64), np.asarray(after, dtype=np.float64)
    )
    return dx * before.pixel_size, -dy * before.pixel_size


@pytest.fixture
def microscope(simulated_microscope: Microscope) -> Microscope:
    simulated_microscope.electron_beam.horizontal_field_width = FIELD_WIDTH
    return simulated_microscope


@pytest.mark.parametrize("scan_rotation", [0.0, 30.0, 90.0])
def test_beam_shift_moves_the_content_the_same_way_at_any_scan_rotation(
    microscope: Microscope, scan_rotation: float
) -> None:
    beam = microscope.electron_beam
    beam.scan_rotation = scan_rotation
    before = beam.grab_frame()

    beam.beam_shift = BeamShift(150.0, 100.0)

    assert _content_shift(before, beam.grab_frame()) == pytest.approx(
        (150.0, 100.0), abs=SUBPIXEL * beam.pixel_size
    )


@pytest.mark.parametrize("scan_rotation", [30.0, 90.0])
def test_stage_move_for_a_beam_shift_matches_the_beam_shift(
    microscope: Microscope, scan_rotation: float
) -> None:
    beam = microscope.electron_beam
    beam.scan_rotation = scan_rotation
    before = beam.grab_frame()
    shift = BeamShift(150.0, 100.0)

    microscope.move_stage_position_with_verification(
        stage_move_for_beam_shift(shift, scan_rotation, (-1.0, -1.0))
    )

    assert _content_shift(before, beam.grab_frame()) == pytest.approx(
        shift.to_tuple(), abs=SUBPIXEL * beam.pixel_size
    )


def test_out_of_range_beam_shift_moves_the_stage_along_the_rotated_scan(
    microscope: Microscope,
) -> None:
    # without the scan rotation, the stage moved the content up instead of right
    beam = microscope.electron_beam
    beam.scan_rotation = 90.0
    before = beam.grab_frame()

    outcome = microscope.set_beam_shift_with_verification(BeamShift(800.0, 0.0), beam)

    assert outcome is PositioningOutcome.STAGE_MOVED
    assert _content_shift(before, beam.grab_frame()) == pytest.approx(
        (800.0, 0.0), abs=SUBPIXEL * beam.pixel_size
    )


def test_stored_scan_rotation_is_applied_before_the_beam_shift_falls_back(
    microscope: Microscope,
) -> None:
    # the fallback stage move is computed in the stored scan's coordinates,
    # not in those the microscope happened to have
    beam = microscope.electron_beam
    beam.scan_rotation = 90.0
    reference = beam.grab_frame()
    beam.scan_rotation = 0.0

    microscope.set_properties(
        GlobalProperties(
            electron_beam=BeamProperties(
                scan_rotation=90.0, beam_shift=BeamShift(800.0, 0.0)
            )
        ),
        None,
    )

    assert beam.scan_rotation == 90.0
    assert _content_shift(reference, beam.grab_frame()) == pytest.approx(
        (800.0, 0.0), abs=SUBPIXEL * beam.pixel_size
    )
