# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Beam shifts against stage moves and the sample, at any scan rotation."""

import math

import pytest

from fibsem_maestro.core.beam_shift import BeamShift
from fibsem_maestro.core.scan_rotation import (
    beam_shift_between_scans,
    stage_move_for_beam_shift,
)

FACTORS = (-1.0, -1.0)


def _stage_matrix(scan_rotation: float) -> list[list[float]]:
    """Stage move per nm of beam shift: columns for beam shift x and y."""
    x = stage_move_for_beam_shift(BeamShift(1.0, 0.0), scan_rotation, FACTORS)
    y = stage_move_for_beam_shift(BeamShift(0.0, 1.0), scan_rotation, FACTORS)
    return [[x.x, y.x], [x.y, y.y]]


def test_stage_move_at_scan_rotation_zero_is_the_per_axis_factors() -> None:
    # what the fallback did before scan rotation was taken into account
    move = stage_move_for_beam_shift(BeamShift(300.0, -200.0), 0.0, (-1.0, -0.5))

    assert move.to_xy() == pytest.approx((-300.0, 100.0))


def test_stage_move_turns_with_a_positive_scan_rotation_clockwise_on_screen() -> None:
    # -R(30°): stage directions turn clockwise on screen as the scan rotation
    # grows; turning the other way gives the transpose
    expected = [[-math.sqrt(3) / 2, 0.5], [-0.5, -math.sqrt(3) / 2]]

    matrix = _stage_matrix(30.0)

    for row, expected_row in zip(matrix, expected, strict=True):
        assert row == pytest.approx(expected_row)


@pytest.mark.parametrize(
    ("from_rotation", "to_rotation"), [(0.0, 30.0), (90.0, 0.0), (45.0, -135.0)]
)
def test_shift_between_scans_is_the_same_stage_move_in_both(
    from_rotation: float, to_rotation: float
) -> None:
    shift = BeamShift(0.0, 250.0)

    turned = beam_shift_between_scans(shift, from_rotation, to_rotation)

    move = stage_move_for_beam_shift(turned, to_rotation, FACTORS)
    assert move.to_xy() == pytest.approx(
        stage_move_for_beam_shift(shift, from_rotation, FACTORS).to_xy()
    )
