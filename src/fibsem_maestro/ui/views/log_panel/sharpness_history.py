# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""
The sharpness history of an imaging, read from the run logs.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from fibsem_maestro.autofunction.autofunction import Autofunction
from fibsem_maestro.autofunction.refocus import Refocus
from fibsem_maestro.criterion.functions import CRITERION_METRICS
from fibsem_maestro.imaging.imaging import Imaging
from fibsem_maestro.ui.views.log_panel.parsing import parse_line

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.criterion.sharpness import Better
    from fibsem_maestro.ui.views.log_panel.parsing import LogLine
    from fibsem_maestro.ui.views.log_panel.reader import LogReader

IMAGE_SHARPNESS = re.compile(r"^Image sharpness: (?P<value>\S+?)(?: (?P<unit>\S+))?\.$")
"""Imaging, in the log of the frame's slice: `Image sharpness: 4.21 nm.`"""

ACTION_STARTED = re.compile(r"^Started '(?P<name>.+)' for slice (?P<slice>\d+)\.$")
"""Every action, when it runs on a slice."""

TRIGGERED_BY_FREQUENCY = re.compile(
    r"^'(?P<name>.+)' triggered: slice \d+ matches execution frequency \((?P<frequency>.+)\)\.$"
)
"""Autofunction, when its execution frequency requests a run."""

TRIGGERED_BY_SHARPNESS = re.compile(
    r"^'(?P<name>.+)' triggered: image sharpness \((?P<sharpness>.+)\) "
    r"is worse than the limit \((?P<limit>.+)\)\.$"
)
"""Autofunction, when the last frame is less sharp than its limit."""

SWEEP_AGAIN = re.compile(r"^Best value lies at the edge of the swept region\.")
"""Sweep runner, when the best value is at the edge and another sweep follows."""

BEST_SWEEP_VALUE = re.compile(r"^Best sweep value: (?P<value>.+)\.$")
"""Sweep runner, when a sweep ends and its best value is applied."""

FAILED_AND_CONTINUING = re.compile(
    r"^'(?P<name>.+)' failed: (?P<reason>.+)\. Continuing"
)
"""Autofunction, when a run fails and stop at failure is off (a warning)."""

ACTION_FAILED = re.compile(r"^Action '(?P<name>.+)' failed: (?P<reason>.+)$")
"""Workflow, in the action's log, when the action fails (an error)."""


@dataclass(frozen=True)
class SharpnessPoint:
    """
    The sharpness of one frame.

    Attributes:
        slice: The slice of the frame.
        value: The sharpness, in the criterion's unit.
    """

    slice: int
    value: float


@dataclass(frozen=True)
class AutofunctionRun:
    """
    One run of an autofunction, from its trigger to its result.

    Attributes:
        action: The autofunction's name.
        triggered: Slice of the request; None if no request was logged (e.g. a
            run resumed from a stored state).
        reason: Why it was requested, e.g. "every 20 slices" or
            "sharpness 6.12 nm worse than 6 nm"; "" if unknown.
        slices: The slices it ran on, ascending; empty while the request waits.
        sweeps: Number of sweeps.
        best: The best value applied last, as logged; None if none was.
        failure: Why it failed; None if it did not.
        finished: Whether the run ended (with a result or a failure).
        step_mode: Whether it is a step-mode run, whose sweep frames are the
            imaging's frames.
    """

    action: str
    triggered: int | None
    reason: str
    slices: tuple[int, ...]
    sweeps: int
    best: str | None
    failure: str | None
    finished: bool
    step_mode: bool

    @property
    def started(self) -> int | None:
        """The first slice it ran on; None while the request waits."""
        return self.slices[0] if self.slices else None

    @property
    def first_slice(self) -> int:
        """The first slice of the run: where it started, else where it was requested."""
        if self.slices:
            return self.slices[0]
        assert self.triggered is not None
        return self.triggered


@dataclass(frozen=True)
class SharpnessLimit:
    """
    The sharpness limit of an autofunction.

    Attributes:
        action: The autofunction's name.
        value: The limit, in the criterion's unit.
    """

    action: str
    value: float


@dataclass(frozen=True)
class SharpnessHistory:
    """
    Everything the sharpness chart of one imaging shows.

    Attributes:
        imaging: The imaging's name.
        metric: The criterion's metric, e.g. "frc".
        unit: Unit of the sharpness values; None for a unitless metric.
        better: Whether higher or lower values are sharper.
        points: Sharpness of each frame, by ascending slice.
        other_unit_points: Number of logged values in another unit (from
            another criterion), which are left out.
        limits: Sharpness limits of the linked autofunctions.
        runs: Runs of the linked autofunctions, in the order they started.
        trial_slices: Slices of the frames taken at step-mode trial values,
            with the autofunction that took them.
        refocuses: Slices a linked refocus ran on, with its name.
    """

    imaging: str
    metric: str
    unit: str | None
    better: Better
    points: tuple[SharpnessPoint, ...]
    other_unit_points: int
    limits: tuple[SharpnessLimit, ...]
    runs: tuple[AutofunctionRun, ...]
    trial_slices: tuple[tuple[int, str], ...]
    refocuses: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class LinkedAutofunction:
    """
    An autofunction linked to the charted imaging.

    Attributes:
        name: Its name.
        limit: Its sharpness limit; None if it has none.
        step_mode: Whether it runs in step mode.
        before_imaging: Whether it comes before the imaging in the workflow,
            so its trial values reach the frame of the same slice.
    """

    name: str
    limit: float | None
    step_mode: bool
    before_imaging: bool


@dataclass(frozen=True)
class ChartSubject:
    """
    An imaging with a criterion, and the actions linked to it.

    Attributes:
        imaging: The imaging's name.
        metric: The criterion's metric, e.g. "frc".
        unit: Unit of its sharpness; None for a unitless metric.
        better: Whether higher or lower values are sharper.
        autofunctions: The linked autofunctions.
        refocuses: Names of the linked refocuses.
    """

    imaging: str
    metric: str
    unit: str | None
    better: Better
    autofunctions: tuple[LinkedAutofunction, ...]
    refocuses: tuple[str, ...]


def chart_subject(source: str, actions: Sequence[Action]) -> ChartSubject | None:
    """
    The subject of the chart for a source.

    Args:
        source: The chosen source.
        actions: The workflow's actions, in order.

    Returns:
        The subject if the source is an imaging with a criterion; else None.
    """
    imaging = next((a for a in actions if a.name == source), None)
    if (
        not isinstance(imaging, Imaging)
        or (criterion := imaging.settings.criterion) is None
    ):
        return None

    metric_type = criterion.sharpness_metric.type
    metric = CRITERION_METRICS.get(metric_type)
    position = {id(action): i for i, action in enumerate(actions)}
    imaging_position = position[id(imaging)]

    autofunctions = tuple(
        LinkedAutofunction(
            name=action.name,
            limit=action.settings.sharpness_limit,
            step_mode=action.is_step_mode,
            before_imaging=position[id(action)] < imaging_position,
        )
        for action in actions
        if isinstance(action, Autofunction)
        and action.settings.linked_imaging == imaging.name
    )

    refocuses = tuple(
        action.name
        for action in actions
        if isinstance(action, Refocus)
        and action.settings.linked_imaging == imaging.name
    )

    return ChartSubject(
        imaging.name, metric_type, metric.unit, metric.better, autofunctions, refocuses
    )


class SharpnessHistoryReader:
    """
    Builds sharpness histories from the run logs, re-reading only changed files.

    Args:
        logs: Where the sources' logs are.
    """

    def __init__(self, logs: LogReader) -> None:
        self._logs = logs
        # path -> (size, modification time, parsed lines)
        self._files: dict[Path, tuple[int, int, list[LogLine]]] = {}

    def history(self, subject: ChartSubject) -> SharpnessHistory:
        """
        Read the history of an imaging.

        Args:
            subject: The imaging and the actions linked to it.

        Returns:
            The history, over every slice found on disk.
        """
        sources = [
            subject.imaging,
            *(af.name for af in subject.autofunctions),
            *subject.refocuses,
        ]
        slices = self._logs.slices(sources)

        points, other_unit = self._points(subject, slices)
        runs = tuple(
            run
            for autofunction in subject.autofunctions
            for run in self._runs(autofunction, slices)
        )
        refocuses = tuple(
            (slice_index, name)
            for name in subject.refocuses
            for slice_index in slices
            if any(
                (m := ACTION_STARTED.match(line.message)) and m["name"] == name
                for line in self._lines(name, slice_index)
            )
        )
        return SharpnessHistory(
            imaging=subject.imaging,
            metric=subject.metric,
            unit=subject.unit,
            better=subject.better,
            points=points,
            other_unit_points=other_unit,
            limits=tuple(
                SharpnessLimit(af.name, af.limit)
                for af in subject.autofunctions
                if af.limit is not None
            ),
            runs=tuple(sorted(runs, key=lambda run: (run.first_slice, run.action))),
            trial_slices=_trial_slices(runs, subject.autofunctions),
            refocuses=tuple(sorted(refocuses)),
        )

    def _points(
        self, subject: ChartSubject, slices: Sequence[int]
    ) -> tuple[tuple[SharpnessPoint, ...], int]:
        """The sharpness of each frame, and the number of values in another unit."""
        points: list[SharpnessPoint] = []
        other_unit = 0
        for slice_index in slices:
            value: float | None = None
            for line in self._lines(subject.imaging, slice_index):
                if (match := IMAGE_SHARPNESS.match(line.message)) is None:
                    continue
                if match["unit"] != subject.unit:
                    other_unit += 1
                    continue
                try:
                    value = float(match["value"])
                except ValueError:
                    continue

            # a restored workflow logs the sharpness again; the last one counts
            if value is not None:
                points.append(SharpnessPoint(slice_index, value))

        return tuple(points), other_unit

    def _runs(
        self, autofunction: LinkedAutofunction, slices: Sequence[int]
    ) -> list[AutofunctionRun]:
        """The runs of one autofunction, in order."""
        runs: list[AutofunctionRun] = []
        open_run: _RunDraft | None = None
        trigger: tuple[int, str] | None = None
        name = autofunction.name

        def close(run: _RunDraft) -> None:
            runs.append(run.freeze(name, autofunction.step_mode))

        for slice_index in slices:
            for line in self._lines(name, slice_index):
                message = line.message
                if (m := TRIGGERED_BY_FREQUENCY.match(message)) and m["name"] == name:
                    trigger = (slice_index, m["frequency"])
                elif (m := TRIGGERED_BY_SHARPNESS.match(message)) and m["name"] == name:
                    trigger = (
                        slice_index,
                        f"sharpness {m['sharpness']} worse than {m['limit']}",
                    )
                elif (m := ACTION_STARTED.match(message)) and m["name"] == name:
                    if open_run is not None and open_run.finished:
                        close(open_run)
                        open_run = None
                    if open_run is None:
                        open_run = _RunDraft(trigger)
                        trigger = None
                    open_run.ran_on(slice_index)
                elif open_run is None:
                    continue
                elif m := BEST_SWEEP_VALUE.match(message):
                    open_run.best = m["value"]
                    open_run.finished = True
                elif SWEEP_AGAIN.match(message):
                    open_run.sweeps += 1
                    open_run.finished = False
                elif (
                    (m := FAILED_AND_CONTINUING.match(message))
                    or (m := ACTION_FAILED.match(message))
                ) and m["name"] == name:
                    open_run.failure = m["reason"]
                    open_run.finished = True

        if open_run is not None:
            close(open_run)
        # a request still waiting for the queue
        if trigger is not None:
            waiting = _RunDraft(trigger)
            close(waiting)
        return runs

    def _lines(self, source: str, slice_index: int) -> list[LogLine]:
        """The parsed lines of a source's log for a slice; read again only if it changed."""
        path = self._logs.log_path(source, slice_index)
        try:
            stat = path.stat()
        except OSError:
            self._files.pop(path, None)
            return []

        cached = self._files.get(path)
        if cached is not None and cached[:2] == (stat.st_size, stat.st_mtime_ns):
            return cached[2]

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        # the last line may still be being written
        complete = text[: text.rfind("\n") + 1]
        lines = [parsed for raw in complete.splitlines() if (parsed := parse_line(raw))]
        self._files[path] = (stat.st_size, stat.st_mtime_ns, lines)
        return lines


class _RunDraft:
    """A run being read from the logs."""

    def __init__(self, trigger: tuple[int, str] | None) -> None:
        self.trigger = trigger
        self.slices: list[int] = []
        self.sweeps = 1
        self.best: str | None = None
        self.failure: str | None = None
        self.finished = False

    def ran_on(self, slice_index: int) -> None:
        if not self.slices or self.slices[-1] != slice_index:
            self.slices.append(slice_index)

    def freeze(self, action: str, step_mode: bool) -> AutofunctionRun:
        triggered, reason = self.trigger if self.trigger is not None else (None, "")
        return AutofunctionRun(
            action=action,
            triggered=triggered,
            reason=reason,
            slices=tuple(self.slices),
            sweeps=self.sweeps,
            best=self.best,
            failure=self.failure,
            finished=self.finished,
            step_mode=step_mode,
        )


def _trial_slices(
    runs: Sequence[AutofunctionRun], autofunctions: Sequence[LinkedAutofunction]
) -> tuple[tuple[int, str], ...]:
    """
    The slices of the frames taken at step-mode trial values.

    A step-mode run hands a trial value to the imaging on every slice it runs
    on, except the last, which scores the last trial frame and applies the
    result. The trial value reaches the frame of the same slice if the
    autofunction comes before the imaging, else of the next slice.
    """
    by_name = {af.name: af for af in autofunctions}
    trials: list[tuple[int, str]] = []
    for run in runs:
        if not run.step_mode or len(run.slices) < 2:
            continue
        offset = 0 if by_name[run.action].before_imaging else 1
        handed_out = run.slices[:-1] if run.finished else run.slices
        trials.extend((slice_index + offset, run.action) for slice_index in handed_out)
    return tuple(sorted(set(trials)))
