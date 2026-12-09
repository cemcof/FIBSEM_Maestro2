# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF


from collections import defaultdict
from typing import TYPE_CHECKING

from fibsem_maestro.autofunction import SWEEPING_STRATEGIES
from fibsem_maestro.autofunction.evaluation import DiscardedStep
from fibsem_maestro.autofunction.sweep_space import (
    SweepSpace,
    make_sweep_space,
    preview_sweep_space,
    sweep_attributes,
)
from fibsem_maestro.autofunction.sweep_step import SweepPoint, SweepStep
from fibsem_maestro.criterion.sharpness import mean_of

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fibsem_maestro.autofunction.evaluation import SweepEvaluation
    from fibsem_maestro.autofunction.result import AutofunctionResult
    from fibsem_maestro.logging.text.text_logger import TextLogger
    from fibsem_maestro.microscope.abstract_control.beam_control import BeamControl
    from fibsem_maestro.settings.dynamic_default import DefaultContext
    from fibsem_maestro.settings.sweeping_settings import SweepingSettings


class Sweeping:
    """
    Controller for parameter sweeping on a microscope beam.

    Sweeps one (1D) or two (2D) scalar beam attributes. The sweep space places
    the candidates around the current values, the sweeping strategy orders them
    for each cycle and chooses the best one. Only values within the beam's
    hardware limits are yielded; out-of-range values are logged and skipped.
    Discarded cycles are swept like the others, but their results are left
    out when the best value is chosen.

    Args:
        beam: The beam control whose attributes will be swept.
        settings: Sweeping configuration: the swept attributes and their
            geometry, the number of cycles, and the strategy.
        txt_log: Logger for sweep-related status and warning messages.
        defaults: What a range following its default is computed from; it is
            computed anew at the start of every sweep, so it follows e.g. the
            field width of the action's stored properties.
    """

    def __init__(
        self,
        beam: BeamControl,
        settings: SweepingSettings,
        txt_log: TextLogger,
        defaults: DefaultContext,
    ):
        self._beam = beam
        self._txt_log = txt_log
        self._settings = settings
        self._defaults = defaults
        self._cycles = settings.cycles
        # 0-based, like `SweepStep.repetition`
        self._discarded = frozenset(c - 1 for c in settings.discarded_cycles)
        self._attributes = sweep_attributes(settings)
        # the geometry of the current sweep; built when it starts
        self._space: SweepSpace | None = None
        self._sweeping_strategy = SWEEPING_STRATEGIES.get(settings.strategy.type)(
            settings.strategy
        )

    @property
    def attributes(self) -> tuple[str, ...]:
        """Names of the swept beam attributes, in the order of a sweep point's values."""
        return self._attributes

    @property
    def space(self) -> SweepSpace:
        """
        Geometry of the current sweep, fixed when it started.

        Built now if no sweep started yet (e.g. a sweep restored after an interrupt).

        Raises:
            DefaultUnavailableError: If it has to be built and its range follows
                a default that cannot be computed.
        """
        if self._space is None:
            self._space = make_sweep_space(self._settings, self._defaults)
        return self._space

    def sweep(self) -> Iterator[SweepStep]:
        """
        Iterate over all sweep steps across all configured cycles.

        Reads the current attribute values once before the sweep begins and
        uses them as the base for all generated values. Each yielded step
        carries its repetition index, value, and global step index.

        Yields:
            SweepStep: The next valid sweep step in sequence.
        """
        # the range may follow a default, e.g. of the current field width
        self._space = make_sweep_space(self._settings, self._defaults)
        base = self.get_attribute_value()

        steps = (
            (rep, s)
            for rep in range(self._cycles)
            for s in self._sweep_inner(rep, base)
        )

        for index, (repetition, value) in enumerate(steps):
            self._txt_log.info(f"Sweep cycle {repetition + 1}/{self._cycles}.")
            yield SweepStep(repetition, value, index)

    def get_attribute_value(self) -> SweepPoint:
        """
        Return the current values of the swept attributes.

        Returns:
            One value per swept attribute, read from the beam.
        """
        return tuple(float(getattr(self._beam, name)) for name in self.attributes)

    def set_attribute_value(self, value: SweepPoint) -> None:
        """
        Set the swept attributes on the beam.

        Args:
            value: One value per swept attribute.
        """
        for name, component in zip(self.attributes, value, strict=True):
            setattr(self._beam, name, component)

    def describe(self, value: SweepPoint) -> str:
        """
        Return a readable `name=value` listing of a sweep point, for log messages.

        Args:
            value: One value per swept attribute.
        """
        return ", ".join(
            f"{name}={component:g}"
            for name, component in zip(self.attributes, value, strict=True)
        )

    def evaluate(self, results: list[AutofunctionResult]) -> SweepEvaluation:
        """
        Choose the best value from the results of the kept cycles.

        Delegates to the configured sweeping strategy, which sees the results
        as if the discarded cycles had not been swept.

        Args:
            results: Autofunction results collected during the sweep, one per submitted job.

        Returns:
            The strategy's evaluation; its `best` is the value to apply.

        Raises:
            AutofunctionError: If no result of a kept cycle is provided.
        """
        if self._discarded:
            listed = ", ".join(str(c + 1) for c in sorted(self._discarded))
            self._txt_log.info(f"Sweep cycle(s) {listed} left out of the evaluation.")
        return self._sweeping_strategy.evaluate(
            [r for r in results if r.sweep.repetition not in self._discarded]
        )

    def discarded_steps(self, results: list[AutofunctionResult]) -> list[DiscardedStep]:
        """
        Summarize the steps of the discarded cycles, for the chart.

        Args:
            results: Autofunction results collected during the sweep; several
                may share a step (line mode).

        Returns:
            Every step of a discarded cycle with a result, with its mean
            sharpness, in measurement order.
        """
        by_step: dict[int, list[AutofunctionResult]] = defaultdict(list)
        for r in results:
            if r.sweep.repetition in self._discarded:
                by_step[r.sweep.index].append(r)

        return [
            DiscardedStep(
                step=index,
                repetition=by_step[index][0].sweep.repetition,
                value=by_step[index][0].sweep.value,
                sharpness=mean_of(r.sharpness for r in by_step[index]),
            )
            for index in sorted(by_step)
        ]

    def _sweep_inner(self, repetition: int, base: SweepPoint) -> Iterator[SweepPoint]:
        """
        Generate valid sweep values for a single repetition cycle.

        Produces values via the sweeping strategy and filters out any with a
        component outside the beam's hardware limits. Out-of-range values are
        logged as warnings and skipped.

        Args:
            repetition: Index of the current sweep cycle, passed to the strategy.
            base: The attribute values at the start of the sweep.

        Yields:
            Valid sweep values that lie within the beam's hardware limits.
        """
        limits = {name: self._beam.limits(name) for name in self.attributes}

        for value in self._sweeping_strategy.generate(self.space, base, repetition):
            out_of_range = [
                f"'{name}' = {component} is out of range [{limits[name][0]} - {limits[name][1]}]"
                for name, component in zip(self.attributes, value, strict=True)
                if not limits[name][0] <= component <= limits[name][1]
            ]

            if out_of_range:
                self._txt_log.warning(
                    f"Skipping sweep value: {'; '.join(out_of_range)}."
                )
                continue
            yield value


def values_per_sweep(
    settings: SweepingSettings, defaults: DefaultContext
) -> int | None:
    """
    Count the values one sweep measures, over all its cycles.

    Values outside the beam's limits, which a sweep skips, are counted too.

    Args:
        settings: One- or two-dimensional sweeping settings.
        defaults: What a range following its default is computed from.

    Returns:
        The number of values, or None if the range follows a default that
        cannot be computed now.
    """
    space = preview_sweep_space(settings, defaults)
    if space is None:
        return None

    strategy = SWEEPING_STRATEGIES.get(settings.strategy.type)(settings.strategy)
    # the count does not depend on where the sweep starts
    base = tuple(0.0 for _ in space.attributes)
    return sum(
        len(strategy.generate(space, base, repetition))
        for repetition in range(settings.cycles)
    )
