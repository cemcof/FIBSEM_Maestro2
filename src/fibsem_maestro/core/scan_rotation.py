# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

from typing import TYPE_CHECKING

from fibsem_maestro.core.stage_position import StagePosition

if TYPE_CHECKING:
    from fibsem_maestro.core.beam_shift import BeamShift


def stage_move_for_beam_shift(
    shift: BeamShift, scan_rotation: float, factors: tuple[float, float]
) -> StagePosition:
    """
    The stage move that changes the image as a beam shift would.

    `s = diag(factors) · R(scan_rotation) · shift`, with R rotating
    counterclockwise. At scan rotation 0 it is the per-axis `factors` alone.

    Args:
        shift: The beam shift, in nm.
        scan_rotation: The beam's scan rotation, in degrees.
        factors: Stage move per nm of beam shift along each stage axis, at
            scan rotation 0.

    Returns:
        The relative stage move, in nm; only x and y are set.
    """
    turned = shift.rotated(scan_rotation)
    return StagePosition(x=factors[0] * turned.x, y=factors[1] * turned.y)


def beam_shift_between_scans(
    shift: BeamShift, from_rotation: float, to_rotation: float
) -> BeamShift:
    """
    The beam shift that, at `to_rotation`, moves the view across the sample as `shift` does at `from_rotation`.

    Args:
        shift: The beam shift at `from_rotation`, in nm.
        from_rotation: The scan rotation `shift` is given at, in degrees.
        to_rotation: The scan rotation to give it at, in degrees.

    Returns:
        The beam shift at `to_rotation`, in nm.
    """
    return shift.rotated(from_rotation - to_rotation)
