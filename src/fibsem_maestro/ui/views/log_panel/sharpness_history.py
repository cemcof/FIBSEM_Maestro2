# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""
The sharpness history of an imaging, read from the run logs.
"""

import re
from concurrent.futures import Future, ThreadPoolExecutor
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


# ------------------------------------------------------------------- events


@dataclass(frozen=True)
class _Sharpness:
    value: float
    unit: str | None


@dataclass(frozen=True)
class _Triggered:
    reason: str


@dataclass(frozen=True)
class _Started:
    pass


@dataclass(frozen=True)
class _Best:
    value: str


@dataclass(frozen=True)
class _SweepAgain:
    pass


@dataclass(frozen=True)
class _Failed:
    reason: str


_Event = _Sharpness | _Triggered | _Started | _Best | _SweepAgain | _Failed
"""What the chart needs from one log line."""


def _event(message: str) -> _Event | None:
    """
    The event a message is, if the chart needs it.

    Only the action's own log is read, so the action's name in the message is
    not checked: a renamed action keeps its history.
    """
    if (m := IMAGE_SHARPNESS.match(message)) is not None:
        try:
            return _Sharpness(float(m["value"]), m["unit"])
        except ValueError:
            return None
    if (m := TRIGGERED_BY_FREQUENCY.match(message)) is not None:
        return _Triggered(m["frequency"])
    if (m := TRIGGERED_BY_SHARPNESS.match(message)) is not None:
        return _Triggered(f"sharpness {m['sharpness']} worse than {m['limit']}")
    if ACTION_STARTED.match(message) is not None:
        return _Started()
    if (m := BEST_SWEEP_VALUE.match(message)) is not None:
        return _Best(m["value"])
    if SWEEP_AGAIN.match(message) is not None:
        return _SweepAgain()
    if (m := FAILED_AND_CONTINUING.match(message)) is not None or (
        m := ACTION_FAILED.match(message)
    ) is not None:
        return _Failed(m["reason"])
    return None


@dataclass
class _FileEvents:
    """
    The events of one log file.

    Attributes:
        size: Size of the file when it was read, in bytes; -1 if it did not exist.
        modified: Its modification time then, in ns.
        events: Its events, in log order.
        final: Whether the file can no longer change; it is not looked at again.
    """

    size: int
    modified: int
    events: tuple[_Event, ...]
    final: bool


RECENT_SLICES = 5
"""Slices of a workflow that may still be written to: the newest ones."""


class SharpnessHistoryReader:
    """
    Builds sharpness histories from the run logs.

    Each log file is read in full and only the events the chart needs are
    kept. A file is looked at again only while its slice is among the
    `RECENT_SLICES` newest of the subject's sources; once it has been looked
    at while older, it is final. Not thread-safe: use it from one thread.

    Args:
        logs: Where the sources' logs are.
    """

    def __init__(self, logs: LogReader) -> None:
        self._logs = logs
        self._files: dict[Path, _FileEvents] = {}

    def clear(self) -> None:
        """Forget every file read, e.g. after the slices were deleted and are written anew."""
        self._files.clear()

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
        slices = {source: self._logs.slices([source]) for source in sources}
        newest = max((s[-1] for s in slices.values() if s), default=0)
        oldest_recent = newest - RECENT_SLICES + 1

        def events_of(source: str) -> list[tuple[int, tuple[_Event, ...]]]:
            return [
                (slice_index, self._events(source, slice_index, oldest_recent))
                for slice_index in slices[source]
            ]

        points, other_unit = _points(subject.unit, events_of(subject.imaging))
        runs = tuple(
            run
            for autofunction in subject.autofunctions
            for run in _runs(autofunction, events_of(autofunction.name))
        )
        refocuses = tuple(
            (slice_index, name)
            for name in subject.refocuses
            for slice_index, events in events_of(name)
            if any(isinstance(event, _Started) for event in events)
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

    def _events(
        self, source: str, slice_index: int, oldest_recent: int
    ) -> tuple[_Event, ...]:
        """
        The events of a source's log for a slice.

        Args:
            source: The source.
            slice_index: The slice.
            oldest_recent: The oldest slice that may still be written to.

        Returns:
            The events, in log order.
        """
        path = self._logs.log_path(source, slice_index)
        known = self._files.get(path)
        if known is not None and known.final:
            return known.events

        # looked at now while old: it cannot change any more
        final = slice_index < oldest_recent
        try:
            stat = path.stat()
        except OSError:
            self._files[path] = _FileEvents(-1, 0, (), final)
            return ()

        if known is not None and (known.size, known.modified) == (
            stat.st_size,
            stat.st_mtime_ns,
        ):
            known.final = final
            return known.events

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return known.events if known is not None else ()
        # the last line may still be being written
        complete = text[: text.rfind("\n") + 1]
        events = tuple(
            event
            for raw in complete.splitlines()
            if (line := parse_line(raw)) is not None
            and (event := _event(line.message)) is not None
        )
        self._files[path] = _FileEvents(stat.st_size, stat.st_mtime_ns, events, final)
        return events


class HistoryWorker:
    """
    Builds sharpness histories on a background thread, one at a time.

    Requests made while a history is being built are merged: only the
    subject requested last is built next. `clear` runs on the same thread, in
    order, and a history built before it is never handed out.

    Args:
        reader: The reader; used only on the worker's thread from now on.
    """

    def __init__(self, reader: SharpnessHistoryReader) -> None:
        self._reader = reader
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._wanted: ChartSubject | None = None
        self._generation = 0
        # the history being built: its subject, generation and future
        self._building: tuple[ChartSubject, int, Future[SharpnessHistory]] | None = None

    @property
    def busy(self) -> bool:
        """Whether a history is requested and not yet handed out."""
        return self._building is not None or self._wanted is not None

    def request(self, subject: ChartSubject) -> None:
        """
        Ask for the history of a subject; `collect` hands it out when built.

        Args:
            subject: The imaging and the actions linked to it.
        """
        self._wanted = subject
        self._start()

    def clear(self) -> None:
        """Forget every file read; histories built before are dropped."""
        self._generation += 1
        self._executor.submit(self._reader.clear)

    def collect(self) -> SharpnessHistory | None:
        """
        The history built for the latest request, if one is ready.

        Returns:
            The history, or None if none is ready (or the one built is out of
            date: of another subject, or from before a `clear`).
        """
        if self._building is None or not self._building[2].done():
            return None
        subject, generation, future = self._building
        self._building = None
        try:
            history = future.result()
        except Exception:
            # e.g. a log file removed while being read; the next request retries
            history = None

        current = generation == self._generation and subject == self._wanted
        if current:
            self._wanted = None
        self._start()
        return history if current else None

    def shutdown(self) -> None:
        """Stop the thread once the history being built is done."""
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _start(self) -> None:
        """Build the wanted history if nothing is being built."""
        if self._building is not None or self._wanted is None:
            return
        subject = self._wanted
        self._building = (
            subject,
            self._generation,
            self._executor.submit(self._reader.history, subject),
        )


def _points(
    unit: str | None, slices: Sequence[tuple[int, tuple[_Event, ...]]]
) -> tuple[tuple[SharpnessPoint, ...], int]:
    """The sharpness of each frame, and the number of values in another unit."""
    points: list[SharpnessPoint] = []
    other_unit = 0
    for slice_index, events in slices:
        value: float | None = None
        for event in events:
            if not isinstance(event, _Sharpness):
                continue
            if event.unit != unit:
                other_unit += 1
                continue
            value = event.value

        # a restored workflow logs the sharpness again; the last one counts
        if value is not None:
            points.append(SharpnessPoint(slice_index, value))

    return tuple(points), other_unit


def _runs(
    autofunction: LinkedAutofunction,
    slices: Sequence[tuple[int, tuple[_Event, ...]]],
) -> list[AutofunctionRun]:
    """The runs of one autofunction, in order."""
    runs: list[AutofunctionRun] = []
    open_run: _RunDraft | None = None
    trigger: tuple[int, str] | None = None

    def close(run: _RunDraft) -> None:
        runs.append(run.freeze(autofunction.name, autofunction.step_mode))

    for slice_index, events in slices:
        for event in events:
            match event:
                case _Triggered(reason=reason):
                    trigger = (slice_index, reason)
                case _Started():
                    if open_run is not None and open_run.finished:
                        close(open_run)
                        open_run = None
                    if open_run is None:
                        open_run = _RunDraft(trigger)
                        trigger = None
                    open_run.ran_on(slice_index)
                case _Best(value=value) if open_run is not None:
                    open_run.best = value
                    open_run.finished = True
                case _SweepAgain() if open_run is not None:
                    open_run.sweeps += 1
                    open_run.finished = False
                case _Failed(reason=reason) if open_run is not None:
                    open_run.failure = reason
                    open_run.finished = True
                case _:
                    pass

    if open_run is not None:
        close(open_run)
    # a request still waiting for the queue
    if trigger is not None:
        close(_RunDraft(trigger))
    return runs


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
