# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""
Line mode: which lines of the frame are scored for which value.

The microscope is simulated on a virtual clock: every call takes time, and
the frame is scanned line by line meanwhile, so each line shows the beam
state and the working distance at the moment it was scanned.
"""

import contextlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from fibsem_maestro.action.defaults import ActionDefaults
from fibsem_maestro.autofunction import autofunction_mode
from fibsem_maestro.autofunction.autofunction_mode import (
    FINAL_DARK_NOMINAL_LINES,
    LineMode,
)
from fibsem_maestro.autofunction.line_scan import (
    LineScanError,
    LineScanTiming,
    LineTimes,
    assign_lines,
)
from fibsem_maestro.autofunction.sweep_step import SweepStep
from fibsem_maestro.core.area import RelativeArea
from fibsem_maestro.core.point import RelativePoint
from fibsem_maestro.core.resolution import Resolution
from fibsem_maestro.logging.text.memory import MemoryTextLogger
from fibsem_maestro.properties.beam_properties import BeamProperties
from fibsem_maestro.settings.autofunction_settings import (
    LINE_MODE_DEFAULT_FILL,
    LINE_MODE_MAX_FILL,
    LINE_MODE_MIN_LINES_PER_VALUE,
)
from fibsem_maestro.settings.autofunction_settings import LineMode as LineModeSettings
from fibsem_maestro.settings.dynamic_default import (
    effective_value,
    unavailable_defaults,
)
from fibsem_maestro.settings.sweeping_settings import (
    CircularSweeping,
    InterleavedStrategy,
    LinearSweeping,
)

DWELL_NS = 10000.0
WIDTH = 200
HEIGHT = 1200
NOMINAL_MS = DWELL_NS * WIDTH * 1e-6  # 2 ms per line at line integration 1
BRIGHT, DARK = 1000.0, 20.0
FINAL_DARK_S = FINAL_DARK_NOMINAL_LINES * NOMINAL_MS / 1000.0


class Clock:
    """A virtual `time` module: `sleep` advances `perf_counter`."""

    def __init__(self) -> None:
        self.now = 0.0

    def perf_counter(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.0)


@dataclass
class Timing:
    """How the simulated microscope behaves, in seconds."""

    set_call: float = 0.03
    blank_call: float = 0.37
    blank_effect: float = 0.02  # into the blank/unblank call
    start_call: float = 0.2
    # when line 0 is scanned, from the start of the start_acquisition call
    scan_start: float = 0.19
    overhead_ms: float = 0.3  # added to every line


@dataclass
class FakeBeam:
    """A beam scanning one frame line by line on the virtual clock."""

    clock: Clock
    timing: Timing
    dwell_time: float = DWELL_NS
    line_integration: int = 1
    resolution: Resolution = field(default_factory=lambda: Resolution(WIDTH, HEIGHT))
    scanning_area: RelativeArea = field(default_factory=RelativeArea.full)
    # (time, "blank" | "wd", value)
    events: list[tuple[float, str, Any]] = field(default_factory=list)
    calls: list[tuple[str, bool]] = field(default_factory=list)
    scan_start: float | None = None
    scan_stop: float | None = None
    blanked: bool = False
    wd: float = 0.0
    fail_on_value: float | None = None

    @property
    def line_s(self) -> float:
        return (NOMINAL_MS * self.line_integration + self.timing.overhead_ms) / 1000.0

    def _call(
        self, name: str, duration: float, effect: float, kind: str, value: Any
    ) -> None:
        start = self.clock.now
        self.calls.append((name, self.blanked))
        self.clock.sleep(duration)
        self.events.append((start + effect, kind, value))
        if kind == "blank":
            self.blanked = value

    def blank(self) -> None:
        self._call(
            "blank", self.timing.blank_call, self.timing.blank_effect, "blank", True
        )

    def unblank(self) -> None:
        self._call(
            "unblank", self.timing.blank_call, self.timing.blank_effect, "blank", False
        )

    @property
    def working_distance(self) -> float:
        return self.wd

    @working_distance.setter
    def working_distance(self, value: float) -> None:
        if value == self.fail_on_value:
            raise RuntimeError("the microscope refused the value")
        call = self.timing.set_call
        self._call("set", call, call / 2, "wd", value)
        self.wd = value

    def start_acquisition(self) -> None:
        self.calls.append(("start", self.blanked))
        self.scan_start = self.clock.now + self.timing.scan_start
        self.clock.sleep(self.timing.start_call)

    def stop_acquisition(self) -> None:
        self.calls.append(("stop", self.blanked))
        self.scan_stop = self.clock.now

    def state_at(self, t: float) -> tuple[bool, float]:
        blanked, wd = True, 0.0
        for when, kind, value in sorted(self.events, key=lambda e: e[0]):
            if when > t:
                break
            if kind == "blank":
                blanked = value
            else:
                wd = value
        return blanked, wd

    def _lines_scanned(self) -> int:
        assert self.scan_start is not None and self.scan_stop is not None
        return int((self.scan_stop - self.scan_start) / self.line_s)

    def truth(self) -> dict[int, float | None]:
        """Per scanned line, the working distance it was last scanned at; None if dark."""
        assert self.scan_start is not None
        result: dict[int, float | None] = {}
        for k in range(self._lines_scanned()):
            blanked, wd = self.state_at(self.scan_start + (k + 0.5) * self.line_s)
            result[k % HEIGHT] = None if blanked else wd
        return result

    def get_image(self, crop_to_scanning_area: bool = False) -> np.ndarray:
        _ = crop_to_scanning_area
        rows = np.full(HEIGHT, 0.9 * BRIGHT)  # left from an earlier scan
        for row, wd in self.truth().items():
            rows[row] = DARK if wd is None else BRIGHT
        noise = np.random.default_rng(0).normal(0, 10, (HEIGHT, WIDTH))
        return rows[:, None] + noise


VALUES = [-2.0, -1.0, 0.0, 1.0, 2.0]


def _steps(cycles: int = 2) -> list[SweepStep]:
    steps = []
    for repetition in range(cycles):
        values = VALUES if repetition % 2 == 0 else VALUES[::-1]
        for value in values:
            steps.append(SweepStep(repetition, (value,), len(steps)))
    return steps


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(autofunction_mode, "time", clock)
    return clock


def _context(
    beam: FakeBeam, per_value: int, line_times: LineTimes | None = None
) -> Any:
    """What `LineMode.execute` uses of the `AutofunctionContext`; scored lines are recorded."""
    scored: list[tuple[int, SweepStep]] = []
    steps = _steps()
    return SimpleNamespace(
        settings=SimpleNamespace(mode=LineModeSettings(lines_per_value=per_value)),
        sweeping=SimpleNamespace(
            sweep=lambda: iter(steps),
            set_attribute_value=lambda value: setattr(
                beam, "working_distance", value[0]
            ),
        ),
        microscope=SimpleNamespace(
            beam=beam, add_temporary_beam_shift=lambda _: contextlib.nullcontext()
        ),
        ctx=SimpleNamespace(text_logger=MemoryTextLogger(lambda: 0)),
        defaults=ActionDefaults(None, (), lambda: None),
        line_times=line_times or LineTimes(),
        line_focus_image=None,
        make_sharpness_job=lambda _line, step: scored.append((step.line_index, step)),
        scored=scored,
    )


def _run(ctx: Any) -> list[tuple[int, SweepStep]]:
    jobs = SimpleNamespace(submit=lambda job: job)
    for _ in LineMode().execute(ctx, cast("Any", jobs), None):
        pass
    return ctx.scored


def _wrong_share(beam: FakeBeam, scored: list[tuple[int, SweepStep]]) -> float:
    truth = beam.truth()
    wrong = sum(1 for row, step in scored if truth[row] != step.value[0])
    return wrong / len(scored)


@pytest.mark.parametrize(
    "timing",
    [
        Timing(),
        Timing(set_call=0.002, blank_call=0.01, blank_effect=0.005),
        # a microscope that starts scanning when the call begins, not when it returns
        Timing(scan_start=0.0, start_call=0.6),
        Timing(overhead_ms=1.0),
    ],
    ids=["measured", "fast calls", "scan starts early", "long lines"],
)
def test_line_mode_scores_each_line_for_the_value_it_was_scanned_at(
    clock: Clock, timing: Timing
) -> None:
    beam = FakeBeam(clock, timing)

    scored = _run(_context(beam, per_value=70))

    assert {step.index for _, step in scored} == set(range(len(_steps())))
    # lines are placed from when the unblank call starts; the beam comes on
    # 20 ms later (as measured), which shifts each change by ~9 of 70 lines.
    # Splitting each stripe equally among its values had half the lines wrong.
    assert _wrong_share(beam, scored) < 0.15


def test_line_mode_default_fill_leaves_room_for_the_blank_calls(clock: Clock) -> None:
    # blank calls a little slower than the 0.37 s measured on one microscope
    beam = FakeBeam(clock, Timing(blank_call=0.5))
    per_value = int(LINE_MODE_DEFAULT_FILL * HEIGHT / len(_steps()))

    scored = _run(_context(beam, per_value=per_value))

    # the blank call after the sweep ran past the end of the frame and blanked
    # the first lines of the next one, which made the lines be read wrong
    assert beam._lines_scanned() <= HEIGHT
    assert _wrong_share(beam, scored) < 0.15


def test_line_mode_finds_the_top_dark_band_with_long_lines(clock: Clock) -> None:
    # 32 ms per line: the unblank delay alone darkens only about one line
    beam = FakeBeam(clock, Timing(), line_integration=16)

    scored = _run(_context(beam, per_value=20))

    assert {step.index for _, step in scored} == set(range(len(_steps())))
    assert _wrong_share(beam, scored) < 0.15


def test_line_mode_final_blank_of_short_lines_stays_in_the_frame(clock: Clock) -> None:
    beam = FakeBeam(
        clock,
        Timing(set_call=0.002, blank_call=0.01, blank_effect=0.005, overhead_ms=0.02),
    )

    # 10 values x 117 lines in 1200 lines, with lines barely longer than nominal
    scored = _run(_context(beam, per_value=117))

    # a fixed 0.1 s blank is 50 lines here: it ran into the next frame and
    # darkened its first lines, so the top band was read too thick
    assert beam._lines_scanned() <= HEIGHT
    assert _wrong_share(beam, scored) < 0.15


def test_line_mode_finds_the_final_dark_band_with_long_lines(clock: Clock) -> None:
    # 32 ms per line: a fixed 0.1 s blank darkens only about three lines
    beam = FakeBeam(
        clock,
        Timing(set_call=0.002, blank_call=0.01, blank_effect=0.005),
        line_integration=16,
    )

    scored = _run(_context(beam, per_value=20))

    assert {step.index for _, step in scored} == set(range(len(_steps())))
    assert _wrong_share(beam, scored) < 0.15


def test_line_mode_stops_the_scan_with_the_beam_blanked(clock: Clock) -> None:
    beam = FakeBeam(clock, Timing())

    _run(_context(beam, per_value=70))

    # unblanking before the stop left a stripe of the last value below the sweep
    assert ("stop", True) in beam.calls


def test_line_mode_sets_the_first_value_while_blanked_before_the_scan(
    clock: Clock,
) -> None:
    beam = FakeBeam(clock, Timing())

    _run(_context(beam, per_value=70))

    names = [name for name, _ in beam.calls]
    first_set = names.index("set")
    assert first_set < names.index("start")
    assert beam.calls[first_set] == ("set", True)


def test_line_mode_refuses_a_sweep_that_does_not_fit_before_scanning(
    clock: Clock,
) -> None:
    beam = FakeBeam(clock, Timing())
    # one line per value more than fits into the scanned lines
    per_value = int(LINE_MODE_MAX_FILL * HEIGHT / len(_steps())) + 1

    with pytest.raises(LineScanError):
        _run(_context(beam, per_value=per_value))

    assert not beam.calls


def test_line_mode_fails_instead_of_scoring_a_frame_that_ran_past_its_end(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the sweep may fill the whole frame, so only the scan itself can overflow
    monkeypatch.setattr(autofunction_mode, "LINE_MODE_MAX_FILL", 1.0)
    # lines barely longer than nominal, a sweep filling 98 % of them, and the
    # dark bands: the scan runs past the end and starts over at the top
    beam = FakeBeam(clock, Timing(overhead_ms=0.02))

    with pytest.raises(LineScanError):
        _run(_context(beam, per_value=118))


def test_line_mode_plans_the_next_sweep_with_the_measured_line_time(
    clock: Clock,
) -> None:
    beam = FakeBeam(clock, Timing(overhead_ms=1.0))
    line_times = LineTimes()

    first = _run(_context(beam, per_value=60, line_times=line_times))
    second = _run(_context(FakeBeam(clock, Timing(overhead_ms=1.0)), 60, line_times))

    def middle_counts(scored: list[tuple[int, SweepStep]]) -> list[int]:
        counts = np.bincount([step.index for _, step in scored])
        return counts[1:-1].tolist()  # the first and last value absorb the blank calls

    # with lines 1.5x their nominal time, planning with the nominal time gives
    # two thirds of the lines; the measured time gives about the 60 asked for
    assert max(middle_counts(first)) < 45
    assert min(middle_counts(second)) >= 55


def test_line_mode_restores_the_beam_after_a_failure(clock: Clock) -> None:
    beam = FakeBeam(clock, Timing(), fail_on_value=VALUES[2])

    with pytest.raises(RuntimeError):
        _run(_context(beam, per_value=70))

    names = [name for name, _ in beam.calls]
    assert "stop" in names
    assert names[-1] == "unblank"


def _frame(
    top: int, bottom: tuple[int, int], dark_rows: tuple[int, ...] = ()
) -> np.ndarray:
    """A frame dark in rows [0, top) and in `bottom`, bright elsewhere."""
    rows = np.full(HEIGHT, BRIGHT)
    rows[:top] = DARK
    rows[bottom[0] : bottom[1] + 1] = DARK
    for row in dark_rows:
        rows[row] = DARK
    return np.repeat(rows[:, None], WIDTH, axis=1)


def _timing(lines: int, line_s: float, changes_at: list[int]) -> LineScanTiming:
    """The calls of a frame whose lit part has `lines` lines; changes at the given lines."""
    return LineScanTiming(
        unblank=10.0,
        changes=[10.0 + line * line_s for line in changes_at],
        blank=10.0 + lines * line_s,
    )


def test_assign_lines_reads_the_value_of_every_line_from_the_call_times() -> None:
    line_s = 2.5e-3
    frame = _frame(top=10, bottom=(610, 700))

    assignment = assign_lines(
        frame, _timing(600, line_s, [200, 400]), NOMINAL_MS, FINAL_DARK_S
    )

    assert assignment.line_time_ms == pytest.approx(2.5)
    values = dict(assignment.lines)
    assert values[10 + 199] == 0 and values[10 + 200] == 1
    assert values[10 + 399] == 1 and values[10 + 400] == 2
    # the lines next to the dark bands are not scored
    assert 10 not in values and 609 not in values


def test_assign_lines_fails_without_the_dark_band_at_the_top() -> None:
    with pytest.raises(LineScanError):
        assign_lines(
            _frame(top=0, bottom=(610, 700)),
            _timing(600, 2.5e-3, [300]),
            NOMINAL_MS,
            FINAL_DARK_S,
        )


def test_assign_lines_does_not_take_a_later_dark_band_for_the_top_one() -> None:
    # the top is bright: a dark stretch further down must not count as the unblank
    frame = _frame(top=0, bottom=(610, 700), dark_rows=tuple(range(200, 240)))

    with pytest.raises(LineScanError):
        assign_lines(frame, _timing(600, 2.5e-3, [300]), NOMINAL_MS, FINAL_DARK_S)


@pytest.mark.parametrize(
    "line_s", [1.5e-3, 1.5e-2], ids=["shorter than nominal", "far longer"]
)
def test_assign_lines_fails_when_the_line_time_is_impossible(line_s: float) -> None:
    # the calls say the lit part took this long, the frame says 600 lines
    frame = _frame(top=10, bottom=(610, 700))

    with pytest.raises(LineScanError):
        assign_lines(frame, _timing(600, line_s, [200, 400]), NOMINAL_MS, FINAL_DARK_S)


def test_assign_lines_fails_without_the_dark_band_of_the_final_blank() -> None:
    frame = _frame(top=10, bottom=(0, 0))
    frame[:10] = DARK
    frame[10:] = BRIGHT

    with pytest.raises(LineScanError):
        assign_lines(frame, _timing(600, 2.5e-3, [300]), NOMINAL_MS, FINAL_DARK_S)


def test_assign_lines_passes_over_dark_sample_between_the_bands() -> None:
    # a short dark stretch of sample would end the sweep early if taken for the
    # final blank; a 50 ms blank is about 10 of the lines it would imply
    frame = _frame(top=10, bottom=(610, 700), dark_rows=tuple(range(300, 306)))

    assignment = assign_lines(frame, _timing(600, 2.5e-3, [200, 400]), NOMINAL_MS, 0.05)

    assert assignment.bottom_band == (610, 700)
    assert assignment.line_time_ms == pytest.approx(2.5)


def test_assign_lines_fails_when_a_value_gets_too_few_lines() -> None:
    frame = _frame(top=10, bottom=(610, 700))

    with pytest.raises(LineScanError, match="value 2"):
        assign_lines(frame, _timing(600, 2.5e-3, [300, 302]), NOMINAL_MS, FINAL_DARK_S)


def _defaults(rows: int | None) -> ActionDefaults:
    props = BeamProperties(
        resolution=Resolution(WIDTH, rows) if rows is not None else None,
        horizontal_field_width=10_000.0,
    )
    return ActionDefaults(None, (), lambda: props)


def _mode(**sweeping: Any) -> LineModeSettings:
    return LineModeSettings(sweeping=LinearSweeping(range=(-1.0, 1.0), **sweeping))


def test_lines_per_value_fills_half_of_the_scanned_lines() -> None:
    mode = _mode(steps=5, cycles=2)

    # the rest is left for the blank and unblank calls, which take ~0.4 s each
    assert effective_value(mode, "lines_per_value", _defaults(1000)) == 50


def test_lines_per_value_counts_only_the_lines_of_the_scanning_area() -> None:
    mode = _mode(steps=5, cycles=2)
    mode.scanning_area = [
        RelativeArea(origin=RelativePoint(0.0, 0.25), width=1.0, height=0.5)
    ]

    assert effective_value(mode, "lines_per_value", _defaults(1000)) == 25


def test_lines_per_value_counts_the_base_values_of_an_interleaved_sweep() -> None:
    # [base, -1, base, +1] per cycle: the middle candidate is the base itself
    mode = _mode(steps=3, cycles=1, strategy=InterleavedStrategy())

    assert effective_value(mode, "lines_per_value", _defaults(1000)) == 125


def test_lines_per_value_counts_the_centre_of_a_circular_sweep() -> None:
    mode = LineModeSettings(sweeping=CircularSweeping(steps=8, cycles=1))

    # 8 points on the circle and its centre
    assert effective_value(mode, "lines_per_value", _defaults(900)) == 50


@pytest.mark.parametrize("rows", [None, 1])
def test_lines_per_value_without_a_usable_default_is_a_preparation_issue(
    rows: int | None,
) -> None:
    # no resolution stored, or too few lines for 10 values
    mode = _mode(steps=5, cycles=2)

    issues = unavailable_defaults(mode, _defaults(rows))

    assert "lines_per_value" in [path for path, _ in issues]


def test_lines_per_value_below_the_minimum_is_rejected() -> None:
    with pytest.raises(ValueError):
        LineModeSettings(lines_per_value=LINE_MODE_MIN_LINES_PER_VALUE - 1)
