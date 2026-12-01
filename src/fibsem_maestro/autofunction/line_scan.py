# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from fibsem_maestro.autofunction.error import AutofunctionError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from numpy.typing import NDArray

DARK_FRACTION = 0.3
"""A line is dark if its mean is below this fraction of the bright lines' mean."""

BRIGHT_PERCENTILE = 90
"""Percentile of the line means taken as the brightness of the scanned lines."""

MIN_DARK_LINES = 3
"""Fewest consecutive dark lines that form a dark band."""

EDGE_LINES = 2
"""Lines next to a dark band that are not scored; they may be partly dark."""

MIN_LINES_SCORED = 5
"""Fewest lines a value must get for the frame to be used."""

MIN_LINE_TIME_RATIO = 0.98
"""A line may not be measurably shorter than its nominal time; 2 % allows for rounding."""

MAX_LINE_TIME_RATIO = 3.0
"""A line may take at most this many times its nominal time ..."""

MAX_LINE_TIME_SLACK_MS = 5.0
"""... plus this much [ms], for the fixed time each line adds."""


class LineScanError(AutofunctionError):
    """Raised when a line-mode frame cannot be read reliably."""


@dataclass(frozen=True)
class LineScanTiming:
    """
    When the calls shaping a line-mode frame were made.

    All times in seconds, on one monotonic clock (`time.perf_counter`).

    Attributes:
        unblank: When the unblank call after the start of the scan began.
        changes: The middle of each call setting the second, third, ... value.
        blank: When the final blank call began.
    """

    unblank: float
    changes: Sequence[float]
    blank: float


@dataclass(frozen=True)
class LineAssignment:
    """
    Which lines of a line-mode frame were scanned at which value.

    Attributes:
        lines: Per scored line, its row in the frame and the index of its
            value in the sweep.
        line_time_ms: The real time of one line, measured from the frame.
        top_band: First and last row of the dark band at the top.
        bottom_band: First and last row of the dark band from the final blank.
        counts: Number of scored lines per value, in sweep order.
    """

    lines: list[tuple[int, int]]
    line_time_ms: float
    top_band: tuple[int, int]
    bottom_band: tuple[int, int]
    counts: list[int]


def dark_bands(image: NDArray[np.generic]) -> list[tuple[int, int]]:
    """
    Find the runs of dark lines in a frame.

    A line is dark if its mean is below `DARK_FRACTION` of the brightness of
    the scanned lines; at least `MIN_DARK_LINES` dark lines in a row form a band.

    Args:
        image: The frame.

    Returns:
        First and last row of each band, from the top.
    """
    means = np.asarray(image, dtype=np.float64).mean(axis=1)
    dark = means < DARK_FRACTION * np.percentile(means, BRIGHT_PERCENTILE)
    bands: list[tuple[int, int]] = []
    row = 0
    while row < len(dark):
        if not dark[row]:
            row += 1
            continue
        first = row
        while row < len(dark) and dark[row]:
            row += 1
        if row - first >= MIN_DARK_LINES:
            bands.append((first, row - 1))
    return bands


def assign_lines(
    image: NDArray[np.generic],
    timing: LineScanTiming,
    nominal_line_time_ms: float,
    final_dark_s: float,
) -> LineAssignment:
    """
    Work out at which value each line of a line-mode frame was scanned.

    Args:
        image: The frame, cropped to the scanned area.
        timing: When the unblank, the value changes and the final blank were made.
        nominal_line_time_ms: Dwell time x pixels per line x line integration,
            in ms; the real line time is never shorter.
        final_dark_s: How long the beam stayed blanked before the scan
            stopped, at least, in s.

    Returns:
        The value of every scored line, and how the frame was read.

    Raises:
        LineScanError: If either dark band is missing, the measured line time
            is implausible, or a value gets fewer than `MIN_LINES_SCORED` lines.
    """
    bands = dark_bands(image)
    if not bands or bands[0][0] != 0:
        raise LineScanError(
            "The line-mode image has no dark band at the top, so the lines cannot be matched to the sweep values."
        )

    top = bands[0]
    first_lit = top[1] + 1
    lit_s = timing.blank - timing.unblank
    longest_line_ms = _longest_line_ms(nominal_line_time_ms)
    # the final band lasts at least this many lines, however long a line takes
    min_final_lines = max(
        MIN_DARK_LINES, int(0.8 * final_dark_s * 1000.0 / longest_line_ms)
    )
    last_row = len(image) - 1

    bottom = next(
        (
            band
            for band in bands[1:]
            if (band[1] - band[0] + 1 >= min_final_lines or band[1] == last_row)
            and _plausible(lit_s * 1000.0 / (band[0] - first_lit), nominal_line_time_ms)
        ),
        None,
    )
    if bottom is None:
        raise LineScanError(
            "The line-mode image has no dark band at the end of the sweep. "
            "The sweep probably did not fit into the image: scan more lines or sweep fewer values. "
        )

    line_time_s = lit_s / (bottom[0] - first_lit)
    changes = sorted(timing.changes)
    counts = [0] * (len(changes) + 1)
    lines: list[tuple[int, int]] = []
    for row in range(first_lit + EDGE_LINES, bottom[0] - EDGE_LINES):
        # the middle of the line
        scanned = timing.unblank + (row - first_lit + 0.5) * line_time_s
        value = int(np.searchsorted(changes, scanned, side="right"))
        lines.append((row, value))
        counts[value] += 1

    if (fewest := min(counts)) < MIN_LINES_SCORED:
        value = counts.index(fewest)
        raise LineScanError(
            f"Sweep value {value + 1} got only {fewest} line(s) of the image; "
            f"at least {MIN_LINES_SCORED} are needed. Increase the lines per value."
        )

    return LineAssignment(lines, line_time_s * 1000.0, top, bottom, counts)


def _longest_line_ms(nominal_ms: float) -> float:
    """The longest plausible line time, in ms."""
    return MAX_LINE_TIME_RATIO * nominal_ms + MAX_LINE_TIME_SLACK_MS


def _plausible(measured_ms: float, nominal_ms: float) -> bool:
    """Whether a steady scan can take `measured_ms` per line."""
    return (
        MIN_LINE_TIME_RATIO * nominal_ms <= measured_ms <= _longest_line_ms(nominal_ms)
    )


def nominal_line_time_ms(
    dwell_time_ns: float, columns: int, line_integration: int
) -> float:
    """
    The time a line takes without any overhead.

    Args:
        dwell_time_ns: Dwell time per pixel, in ns.
        columns: Pixels per scanned line.
        line_integration: Times each line is scanned.

    Returns:
        The time in ms.
    """
    return dwell_time_ns * columns * line_integration * 1e-6


@dataclass(frozen=True)
class ScanKey:
    """
    The imaging settings a line time holds for.

    Attributes:
        dwell_time_ns: Dwell time per pixel, in ns.
        columns: Pixels per scanned line.
        line_integration: Times each line is scanned.
    """

    dwell_time_ns: float
    columns: int
    line_integration: int


class LineTimes:
    """
    The line times measured by line-mode sweeps, per imaging settings.

    Used to plan the next sweep with the same settings, so that it scans
    close to the requested number of lines per value.
    """

    def __init__(self) -> None:
        self._measured: dict[ScanKey, float] = {}

    def planned_ms(self, key: ScanKey) -> float:
        """
        The line time to plan a sweep with.

        Args:
            key: The imaging settings.

        Returns:
            The last time measured with these settings, in ms; without one,
            the nominal time, which can only make the sweep shorter than planned.
        """
        nominal = nominal_line_time_ms(
            key.dwell_time_ns, key.columns, key.line_integration
        )
        return self._measured.get(key, nominal)

    def remember(self, key: ScanKey, measured_ms: float) -> None:
        """
        Keep a measured line time for the next sweep with the same settings.

        Args:
            key: The imaging settings.
            measured_ms: The measured time, in ms.
        """
        if math.isfinite(measured_ms):
            self._measured[key] = measured_ms
