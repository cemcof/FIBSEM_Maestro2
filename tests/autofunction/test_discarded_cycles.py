# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Discarded cycles: swept, shown as ghosts in the chart, left out when choosing the best value."""

from typing import TYPE_CHECKING, Any

import pytest
from pydantic import ValidationError

from fibsem_maestro.action.defaults import ActionDefaults
from fibsem_maestro.action_context.memory import MemoryActionContext
from fibsem_maestro.autofunction.af_chart import af_chart
from fibsem_maestro.autofunction.autofunction import Autofunction
from fibsem_maestro.autofunction.result import AutofunctionResult
from fibsem_maestro.autofunction.sweeping import Sweeping
from fibsem_maestro.core.detail_band import DetailBand
from fibsem_maestro.criterion.sharpness import Better, Sharpness
from fibsem_maestro.logging.image.plot_element import Bars, Curve, Points
from fibsem_maestro.logging.image.plot_renderer import render_plot
from fibsem_maestro.logging.text.memory import MemoryTextLogger
from fibsem_maestro.settings.autofunction_settings import (
    AutofunctionSettings,
    BasicMode,
)
from fibsem_maestro.settings.criterion_settings import BandpassMetric, CriterionSettings
from fibsem_maestro.settings.sweeping_settings import (
    CircularSweeping,
    InterleavedStrategy,
    LinearSweeping,
    SweepingSettings,
)
from fibsem_maestro.workflow.actions import Actions

if TYPE_CHECKING:
    from fibsem_maestro.autofunction.sweep_step import SweepPoint
    from fibsem_maestro.logging.image.plot import Plot
    from fibsem_maestro.microscope.microscope import Microscope


class _FakeBeam:
    def __init__(self) -> None:
        self.working_distance = 0.0
        self.stigmator_x = 0.0
        self.stigmator_y = 0.0

    def limits(self, name: str) -> tuple[float, float]:
        _ = name
        return (-100.0, 100.0)


def _sweeping(settings: SweepingSettings) -> Sweeping:
    no_defaults = ActionDefaults(None, (), lambda: None)
    return Sweeping(_FakeBeam(), settings, MemoryTextLogger(lambda: 0), no_defaults)  # ty: ignore[invalid-argument-type]


def _swept(sweeping: Sweeping, sharpness: Any) -> list[AutofunctionResult]:
    """Results of a whole sweep, scored by `sharpness(cycle, value)` (cycle from 1)."""
    return [
        AutofunctionResult(
            Sharpness(sharpness(step.repetition + 1, step.value), Better.HIGHER), step
        )
        for step in sweeping.sweep()
    ]


def _linear(**fields: Any) -> LinearSweeping:
    fields.setdefault("steps", 5)
    return LinearSweeping(range=(-2.0, 2.0), **fields)


def _first_cycle_sharpest_at_minus_two(cycle: int, value: SweepPoint) -> float:
    # cycle 1 is off (e.g. the lens still settling) and very sharp at -2;
    # the later cycles are sharpest at +1
    if cycle == 1:
        return 100.0 if value == (-2.0,) else 0.0
    return -abs(value[0] - 1.0)


@pytest.mark.parametrize(
    "discarded",
    [[0], [4], [2, 2], [1, 2, 3]],
    ids=["zero", "past the last cycle", "twice", "every cycle"],
)
@pytest.mark.parametrize("settings", [LinearSweeping, CircularSweeping])
def test_discarded_cycles_are_rejected_unless_they_leave_a_cycle_to_evaluate(
    settings: type[SweepingSettings], discarded: list[int]
) -> None:
    with pytest.raises(ValidationError):
        settings(cycles=3, discarded_cycles=discarded)


def test_discarded_cycles_are_numbered_from_one() -> None:
    # the last of three cycles is 3, as in the log and the chart legend
    assert _linear(cycles=3, discarded_cycles=[1, 3]).discarded_cycles == [1, 3]


def test_discarded_cycle_does_not_decide_the_best_value() -> None:
    kept = _sweeping(_linear(cycles=3))
    evaluation = kept.evaluate(_swept(kept, _first_cycle_sharpest_at_minus_two))
    # the test is not trivial: the first cycle alone pulls the best value to -2
    assert evaluation.best == (-2.0,)

    sweeping = _sweeping(_linear(cycles=3, discarded_cycles=[1]))
    evaluation = sweeping.evaluate(_swept(sweeping, _first_cycle_sharpest_at_minus_two))

    assert evaluation.best == (1.0,)


def test_interleaved_does_not_compare_with_a_base_of_a_discarded_cycle() -> None:
    def sharpness(cycle: int, value: SweepPoint) -> float:
        # the base of cycle 2 is far off; next to it, the last candidate of
        # cycle 1 would look clearly sharper than its base
        if value == (0.0,):
            return -10.0 if cycle == 2 else 1.0
        return 1.0

    strategy = InterleavedStrategy(min_diff=1.0)
    kept = _sweeping(_linear(cycles=2, strategy=strategy))
    assert kept.evaluate(_swept(kept, sharpness)).best != (0.0,)

    sweeping = _sweeping(_linear(cycles=2, discarded_cycles=[2], strategy=strategy))

    assert sweeping.evaluate(_swept(sweeping, sharpness)).best == (0.0,)


def test_discarded_steps_hold_the_mean_of_every_step_of_the_discarded_cycles() -> None:
    sweeping = _sweeping(_linear(steps=2, cycles=2, discarded_cycles=[1]))
    steps = list(sweeping.sweep())
    # line mode: several lines per step
    results = [
        AutofunctionResult(Sharpness(s, Better.HIGHER), step)
        for step in steps
        for s in (step.index, step.index + 2.0)
    ]

    discarded = sweeping.discarded_steps(results)

    assert [(d.step, d.repetition, d.sharpness.value) for d in discarded] == [
        (0, 0, 1.0),
        (1, 0, 2.0),
    ]


def _ghosts(plot: Plot, panel: str) -> list[Curve | Points]:
    return [
        e
        for e in plot.panels[panel].elements
        if isinstance(e, (Curve, Points)) and not e.filled
        if e.color == "#a8a7a1"
    ]


def _chart(settings: SweepingSettings, sharpness: Any) -> Plot:
    sweeping = _sweeping(settings)
    results = _swept(sweeping, sharpness)
    return af_chart(
        sweeping.evaluate(results),
        sweeping.space,
        sweeping.get_attribute_value(),
        sweeping.discarded_steps(results),
    )


def test_line_chart_draws_a_discarded_cycle_as_a_dotted_ghost() -> None:
    plot = _chart(
        _linear(cycles=3, discarded_cycles=[1]), _first_cycle_sharpest_at_minus_two
    )

    (ghost,) = _ghosts(plot, "main")
    assert isinstance(ghost, Curve)
    assert ghost.linestyle == "dotted"
    assert ghost.label is not None and "1" in ghost.label
    assert max(ghost.y) == 100.0
    # the two kept cycles are drawn as usual
    curves = [e for e in plot.panels["main"].elements if isinstance(e, Curve)]
    assert len(curves) == 3


def test_circle_profile_draws_a_discarded_cycle_as_a_ghost() -> None:
    settings = CircularSweeping(radius=1.0, steps=4, cycles=2, discarded_cycles=[2])

    plot = _chart(settings, lambda cycle, _value: float(cycle))

    (ghost,) = _ghosts(plot, "profile")
    assert set(ghost.y) == {2.0}
    # the plane is colored by the kept cycle only
    (colored,) = [
        e
        for e in plot.panels["plane"].elements
        if isinstance(e, Points) and e.values is not None
    ]
    assert set(colored.values or ()) == {1.0}
    render_plot(plot)


def test_interleaved_chart_shows_discarded_steps_without_gains() -> None:
    settings = _linear(cycles=2, discarded_cycles=[1], strategy=InterleavedStrategy())

    plot = _chart(settings, lambda cycle, value: -abs(value[0] - 1.0) - cycle)

    ghosts = _ghosts(plot, "sharpness")
    ghost_steps = sorted(x for g in ghosts for x in (g.x or []))
    # cycle 1: four bases and four candidates (the middle value is the base)
    assert ghost_steps == list(range(8))
    gain_steps = {
        x for e in plot.panels["gain"].elements if isinstance(e, Bars) for x in e.x
    }
    assert gain_steps.isdisjoint(ghost_steps)
    render_plot(plot)


def test_ghost_curve_is_rendered_dotted_with_hollow_markers() -> None:
    plot = _chart(
        _linear(cycles=2, discarded_cycles=[1]), _first_cycle_sharpest_at_minus_two
    )

    (ax,) = render_plot(plot).axes

    (ghost,) = [line for line in ax.get_lines() if "discarded" in str(line.get_label())]
    assert ghost.get_linestyle() == ":"
    assert ghost.get_markerfacecolor() == "none"


def test_autofunction_logs_the_discarded_cycle_in_its_chart(
    simulated_microscope: Microscope,
) -> None:
    settings = AutofunctionSettings(
        mode=BasicMode(
            sweeping=CircularSweeping(
                radius=0.01, steps=4, cycles=2, discarded_cycles=[1]
            ),
            # set: the test runs unprepared, without a stored pixel size
            criterion=CriterionSettings(
                sharpness_metric=BandpassMetric(detail=DetailBand(low=1.0, high=1.0))
            ),
        )
    )
    ctx = MemoryActionContext("af")
    autofunction = Autofunction("af", simulated_microscope, settings, ctx, Actions())

    autofunction.test()

    (saved,) = [p for plots in ctx.image_logger.plots.values() for p in plots]  # ty: ignore[missing-attribute]
    (ghost,) = _ghosts(saved.plot, "profile")
    assert ghost.label is not None and "1" in ghost.label
