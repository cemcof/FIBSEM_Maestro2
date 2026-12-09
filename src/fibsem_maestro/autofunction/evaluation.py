# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF


from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from fibsem_maestro.autofunction.sweep_step import SweepPoint
    from fibsem_maestro.criterion.sharpness import Sharpness


@dataclass(frozen=True)
class BasicEvaluation:
    """
    Outcome of the basic strategy: the value with the sharpest mean.

    Attributes:
        best: The selected value.
        mean_sharpness: Mean sharpness of each swept value over all cycles.
        cycle_sharpness: Mean sharpness of each swept value, per cycle
            (repetition index -> value -> sharpness).
    """

    best: SweepPoint
    mean_sharpness: Mapping[SweepPoint, Sharpness]
    cycle_sharpness: Mapping[int, Mapping[SweepPoint, Sharpness]]


@dataclass(frozen=True)
class BaseMeasurement:
    """
    Sharpness of one step measured at the base value.

    Attributes:
        step: Global index of the sweep step.
        repetition: Cycle the step belongs to.
        sharpness: Mean sharpness of the step's results.
    """

    step: int
    repetition: int
    sharpness: Sharpness


@dataclass(frozen=True)
class CandidateComparison:
    """
    One candidate step compared with the base measured around it.

    Attributes:
        step: Global index of the sweep step.
        repetition: Cycle the step belongs to.
        value: The candidate value.
        sharpness: Mean sharpness of the step's results.
        baseline: Mean sharpness of the nearest base steps before and after.
        gain: How much sharper the candidate is than the baseline, in the
            metric's unit; negative if it is less sharp.
        counted: True if the gain exceeded `min_diff`, so it entered the selection.
    """

    step: int
    repetition: int
    value: SweepPoint
    sharpness: Sharpness
    baseline: Sharpness
    gain: float
    counted: bool


@dataclass(frozen=True)
class InterleavedEvaluation:
    """
    Outcome of the interleaved strategy.

    Attributes:
        best: The selected value: the candidate with the highest mean counted
            gain, or the base if no gain was counted.
        base: The base value.
        min_diff: Gain a candidate had to exceed to count (criterion units).
        base_measurements: Every base step, in measurement order.
        comparisons: Every candidate step that had a base step next to it,
            in measurement order.
    """

    best: SweepPoint
    base: SweepPoint
    min_diff: float
    base_measurements: tuple[BaseMeasurement, ...]
    comparisons: tuple[CandidateComparison, ...]


@dataclass(frozen=True)
class DiscardedStep:
    """
    One step of a discarded cycle: measured, but left out of the evaluation.

    Attributes:
        step: Global index of the sweep step.
        repetition: Cycle the step belongs to (0 = the first).
        value: The measured value.
        sharpness: Mean sharpness of the step's results.
    """

    step: int
    repetition: int
    value: SweepPoint
    sharpness: Sharpness


SweepEvaluation = BasicEvaluation | InterleavedEvaluation
"""Outcome of any sweeping strategy."""
