# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The sharpness side of the bottom panel: an imaging's sharpness over the slices."""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from matplotlib.transforms import ScaledTranslation
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QLabel, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from fibsem_maestro.criterion.sharpness import Better

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from matplotlib.axes import Axes
    from matplotlib.backend_bases import Event
    from matplotlib.transforms import Transform

    from fibsem_maestro.ui.views.log_panel.sharpness_history import (
        AutofunctionRun,
        SharpnessHistory,
    )

BACKGROUND = "#111418"
"""Background of the chart, as the image canvas."""

AXES_COLOR = "#3a4552"
GRID_COLOR = "#26313c"
TEXT_COLOR = "#8a96a3"
SHARPNESS_COLOR = "#dfe6ee"
REFOCUS_COLOR = "#9b7fe0"
FAILURE_COLOR = "#e05252"

ACTION_COLORS = ("#4fa3e0", "#e0a030", "#5cc28a", "#e06fb0", "#b0d040", "#40c8d0")
"""Colors of the autofunctions, handed out as they are linked."""

SWEEP_MARKER_SIZE = 11.0
"""Size of the triangle holding a run's number of sweeps, in points."""

MARKER_DROP = SWEEP_MARKER_SIZE / 2 + 1
"""How far below the top a run's marker is centred, so it lies inside the chart, in points."""

LABEL_TOP_GAP = SWEEP_MARKER_SIZE + 3
"""How far below the top a run's label starts, clear of its marker, in points."""

REFOCUS_TICK_SIZE = 10.0
"""Length of a refocus tick along the bottom, in points."""

RUN_LABEL_SIZE = 7.0
"""Font size of a run's label, in points."""

MAX_BAND_SHARE = 0.6
"""Largest share of the chart's height the band of run labels may take."""

HIT_RADIUS_PX = 6.0
"""How close the pointer must be to a point or line to show its tooltip, in pixels."""

NO_DATA_TEXT = "No sharpness logged yet."


class TargetKind(Enum):
    """What a tooltip belongs to; also its priority, points first."""

    POINT = 0
    MARKER = 1
    HORIZONTAL = 2
    VERTICAL = 3


@dataclass(frozen=True)
class ChartTarget:
    """
    Something in the chart with a tooltip.

    Attributes:
        kind: What it is.
        x: Slice (points, markers, vertical lines); ignored for horizontal lines.
        y: Sharpness (points, markers, horizontal lines); ignored for vertical lines.
        text: The tooltip.
    """

    kind: TargetKind
    x: float
    y: float
    text: str


class ColorBook:
    """
    The colour of each autofunction linked to an imaging.

    An autofunction gets the first free colour when it is first seen linked,
    and keeps it while it stays linked; unlinking frees it. Autofunctions seen
    together get colours in workflow order.
    """

    def __init__(self) -> None:
        # imaging -> autofunction -> index into ACTION_COLORS (may exceed it)
        self._indices: dict[str, dict[str, int]] = {}

    def colors(self, imaging: str, autofunctions: Sequence[str]) -> dict[str, str]:
        """
        The colours of the autofunctions now linked to an imaging.

        Args:
            imaging: The imaging's name.
            autofunctions: The linked autofunctions' names, in workflow order.

        Returns:
            The colour of each linked autofunction.
        """
        indices = self._indices.setdefault(imaging, {})
        for name in [n for n in indices if n not in autofunctions]:
            del indices[name]
        for name in autofunctions:
            if name not in indices:
                used = set(indices.values())
                indices[name] = next(i for i in range(len(used) + 1) if i not in used)
        return {
            name: ACTION_COLORS[index % len(ACTION_COLORS)]
            for name, index in indices.items()
        }


def tooltip_at(
    targets: Sequence[ChartTarget],
    pointer: tuple[float, float],
    to_display: Callable[[float, float], tuple[float, float]],
    radius: float = HIT_RADIUS_PX,
) -> str | None:
    """
    The tooltip of the target under the pointer.

    Args:
        targets: What the chart shows.
        pointer: Position of the pointer, in display pixels.
        to_display: Converts a (slice, sharpness) position to display pixels.
        radius: Largest distance counted as under the pointer, in pixels.

    Returns:
        The tooltip of the nearest target within `radius`, points first, then
        markers, horizontal and vertical lines; the tooltips of several equally
        near targets of a kind are joined. None if there is none.
    """
    px, py = pointer
    hits: list[tuple[int, float, str]] = []
    for target in targets:
        tx, ty = to_display(target.x, target.y)
        match target.kind:
            case TargetKind.POINT | TargetKind.MARKER:
                distance = ((tx - px) ** 2 + (ty - py) ** 2) ** 0.5
            case TargetKind.HORIZONTAL:
                distance = abs(ty - py)
            case TargetKind.VERTICAL:
                distance = abs(tx - px)
        if distance <= radius:
            hits.append((target.kind.value, distance, target.text))

    if not hits:
        return None
    kind, distance, _ = min(hits, key=lambda hit: hit[:2])
    # e.g. two runs starting on the same slice: show both
    texts = [
        text
        for hit_kind, hit_distance, text in hits
        if hit_kind == kind and hit_distance - distance < 0.5
    ]
    return "\n\n".join(dict.fromkeys(texts))


def _unit_text(history: SharpnessHistory) -> str:
    return f" {history.unit}" if history.unit else ""


def _run_text(run: AutofunctionRun) -> str:
    """The tooltip of a run."""
    lines = [run.action]
    if run.triggered is not None:
        reason = f": {run.reason}" if run.reason else ""
        lines.append(f"requested on slice {run.triggered}{reason}")

    if not run.slices:
        lines.append("waiting to start")
        return "\n".join(lines)

    first, last = run.slices[0], run.slices[-1]
    lines.append(
        f"ran on slice {first}" if first == last else f"ran on slices {first}–{last}"
    )

    if run.sweeps > 1:
        lines.append(f"{run.sweeps} sweeps")
    if run.best is not None:
        lines.append(f"best value: {run.best}")
    if run.failure is not None:
        lines.append(f"failed: {run.failure}")
    elif not run.finished:
        lines.append("in progress")

    return "\n".join(lines)


def _band_share(ax: Axes, runs: Sequence[AutofunctionRun]) -> float:
    """
    The share of the axes' height the band of run markers and labels needs.

    Args:
        ax: The axes, at the size they are drawn at.
        runs: The runs drawn.

    Returns:
        The share, 0 if no run started.
    """
    names = [run.action for run in runs if run.started is not None]
    if not names:
        return 0.0
    # a rotated label is as tall as its text is long: about 0.6 em per character
    label_pt = max(len(f" {name} ") for name in names) * RUN_LABEL_SIZE * 0.6
    axes_pt = ax.bbox.height * 72.0 / ax.figure.dpi
    if axes_pt <= 0:
        return MAX_BAND_SHARE
    return min((LABEL_TOP_GAP + label_pt) / axes_pt, MAX_BAND_SHARE)


def draw_history(
    ax: Axes, history: SharpnessHistory, colors: Mapping[str, str]
) -> list[ChartTarget]:
    """
    Draw a sharpness history.

    Up is sharper: the axis is flipped for metrics where lower is sharper.

    Args:
        ax: Empty axes.
        history: The history.

    Returns:
        What has a tooltip.
    """
    _style(ax)
    unit = _unit_text(history)
    label_unit = f" ({history.unit})" if history.unit else ""
    ax.set_xlabel("slice", color=TEXT_COLOR, fontsize=8)
    ax.set_ylabel(
        f"sharpness: {history.metric}{label_unit}", color=TEXT_COLOR, fontsize=8
    )

    if not history.points and not history.runs:
        ax.text(
            0.5,
            0.5,
            NO_DATA_TEXT,
            transform=ax.transAxes,
            ha="center",
            color=TEXT_COLOR,
            fontsize=9,
        )
        ax.set_xticks([])
        ax.set_yticks([])
        return []

    def color_of(action: str) -> str:
        # an autofunction unlinked since the history was read
        return colors.get(action, TEXT_COLOR)

    targets: list[ChartTarget] = []
    trials = dict(history.trial_slices)

    # the frames
    xs = [p.slice for p in history.points]
    ys = [p.value for p in history.points]
    ax.plot(xs, ys, color=SHARPNESS_COLOR, lw=1, alpha=0.7, zorder=3)
    for point in history.points:
        text = f"slice {point.slice}\n{point.value:.4g}{unit}"
        if (action := trials.get(point.slice)) is not None:
            ax.plot(
                point.slice,
                point.value,
                "o",
                mfc="none",
                mec=color_of(action),
                ms=4,
                zorder=4,
            )
            text += f"\ntrial frame ({action})"
        else:
            ax.plot(
                point.slice, point.value, "o", color=SHARPNESS_COLOR, ms=3, zorder=4
            )
        targets.append(ChartTarget(TargetKind.POINT, point.slice, point.value, text))

    # fix the value range to the frames and limits before drawing markers at its edges
    values = ys + [limit.value for limit in history.limits]
    if values:
        low, high = min(values), max(values)
        pad = (high - low) * 0.15 or abs(high) * 0.1 or 1.0
        low, high = low - pad, high + pad
        # an empty band above the sharpest frame holds the runs' markers and
        # labels, so they never cover a frame or a limit
        share = _band_share(ax, history.runs)
        band = (high - low) * share / (1 - share)
        sharp_end, blurred_end = (
            (high + band, low)
            if history.better is Better.HIGHER
            else (low - band, high)
        )
        ax.set_ylim(blurred_end, sharp_end)
    blurred_end, sharp_end = ax.get_ylim()

    for limit in history.limits:
        color = color_of(limit.action)
        ax.axhline(limit.value, color=color, ls="--", lw=1, zorder=2)
        ax.text(
            0.998,
            limit.value,
            f"{limit.action} limit",
            transform=ax.get_yaxis_transform(),
            ha="right",
            va="bottom",
            color=color,
            fontsize=7,
        )
        targets.append(
            ChartTarget(
                TargetKind.HORIZONTAL,
                0,
                limit.value,
                f"{limit.action} limit: {limit.value:.4g}{unit}",
            )
        )

    labelled: dict[int, int] = {}
    for run in history.runs:
        color = FAILURE_COLOR if run.failure is not None else color_of(run.action)
        text = _run_text(run)
        if run.triggered is not None and run.triggered != run.started:
            ax.axvline(run.triggered, color=color, ls=":", lw=1, zorder=2)
            targets.append(ChartTarget(TargetKind.VERTICAL, run.triggered, 0, text))
        if (started := run.started) is None:
            continue
        if run.step_mode and len(run.slices) > 1:
            ax.axvspan(
                run.slices[0], run.slices[-1], color=color, alpha=0.12, lw=0, zorder=1
            )
        ax.axvline(started, color=color, ls="-", lw=1, zorder=2)
        targets.append(ChartTarget(TargetKind.VERTICAL, started, 0, text))

        # two runs starting on one slice: one label on each side of the line
        side = labelled.get(started, 0)
        labelled[started] = side + 1
        if side < 2:
            ax.annotate(
                f" {run.action} ",
                (started, sharp_end),
                xytext=(0, -LABEL_TOP_GAP),
                textcoords="offset points",
                rotation=90,
                va="top",
                ha="right" if side == 0 else "left",
                color=color,
                fontsize=RUN_LABEL_SIZE,
                clip_on=True,
            )
        # inside the chart, so they are hidden with their line when it is out of view
        marker_y = _shifted(ax, started, sharp_end, -MARKER_DROP)
        if run.failure is not None:
            ax.plot(
                started,
                sharp_end,
                "x",
                color=color,
                ms=7,
                mew=2,
                transform=_offset(ax, -MARKER_DROP),
                zorder=5,
            )
            targets.append(ChartTarget(TargetKind.MARKER, started, marker_y, text))
        elif run.sweeps > 1:
            _draw_sweep_count(ax, started, sharp_end, run.sweeps, color)
            targets.append(ChartTarget(TargetKind.MARKER, started, marker_y, text))

    # standing on the bottom edge, inside the chart
    tick_lift = REFOCUS_TICK_SIZE / 2
    for slice_index, name in history.refocuses:
        ax.plot(
            slice_index,
            blurred_end,
            "|",
            color=REFOCUS_COLOR,
            ms=REFOCUS_TICK_SIZE,
            mew=1.5,
            transform=_offset(ax, tick_lift),
            zorder=5,
        )

        targets.append(
            ChartTarget(
                TargetKind.MARKER,
                slice_index,
                _shifted(ax, slice_index, blurred_end, tick_lift),
                f"{name} · slice {slice_index}",
            )
        )

    if history.other_unit_points:
        ax.text(
            0.995,
            0.01,
            f"{history.other_unit_points} values of another criterion left out",
            transform=ax.transAxes,
            ha="right",
            va="bottom",
            color=TEXT_COLOR,
            fontsize=7,
        )
    ax.text(
        0.003,
        1.01,
        "↑ sharper",
        transform=ax.transAxes,
        color=TEXT_COLOR,
        fontsize=7,
        va="bottom",
    )
    return targets


def _draw_sweep_count(
    ax: Axes, slice_index: int, top: float, sweeps: int, color: str
) -> None:
    """A triangle just below the top of a run's line with the number of its sweeps inside."""
    ax.plot(
        slice_index,
        top,
        "v",
        color=color,
        ms=SWEEP_MARKER_SIZE,
        transform=_offset(ax, -MARKER_DROP),
        zorder=5,
    )
    # a downward triangle's area lies above its centre: lift the number into it
    ax.annotate(
        str(sweeps),
        (slice_index, top),
        xytext=(0, -MARKER_DROP + SWEEP_MARKER_SIZE / 6),
        textcoords="offset points",
        ha="center",
        va="center",
        color=BACKGROUND,
        # two digits fit only smaller
        fontsize=6 if sweeps < 10 else 4.5,
        fontweight="bold",
        clip_on=True,
        zorder=6,
    )


def _offset(ax: Axes, points: float) -> Transform:
    """The data transform of the axes, shifted vertically by some points (up if positive)."""
    return ax.transData + ScaledTranslation(0, points / 72.0, ax.figure.dpi_scale_trans)


def _shifted(ax: Axes, x: float, y: float, points: float) -> float:
    """The value a point shifted vertically by some points (up if positive) is at."""
    display_x, display_y = ax.transData.transform((x, y))
    shift = points * ax.figure.dpi / 72.0
    return float(ax.transData.inverted().transform((display_x, display_y + shift))[1])


def _style(ax: Axes) -> None:
    ax.set_facecolor(BACKGROUND)
    for side in ax.spines.values():
        side.set_color(AXES_COLOR)
    ax.tick_params(colors=TEXT_COLOR, labelsize=8)
    ax.grid(color=GRID_COLOR, lw=0.6)
    ax.set_axisbelow(True)


class SharpnessChart(QWidget):
    """
    Shows a sharpness history as a chart, or a hint instead.

    The chart is redrawn only when the history changes; a zoom or pan the user
    made is kept. Hovering over a frame, a limit or a run shows its details.

    Args:
        parent: Parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._history: SharpnessHistory | None = None
        self._colors: dict[str, str] = {}
        self._targets: list[ChartTarget] = []
        self._auto_limits: tuple[tuple[float, float], tuple[float, float]] | None = None

        self._figure = Figure(facecolor=BACKGROUND)
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._canvas.mpl_connect("motion_notify_event", self._on_motion)
        self._canvas.mpl_connect("resize_event", self._on_resize)
        self._axes = self._figure.add_subplot(111)

        chart_page = QWidget()
        column = QVBoxLayout(chart_page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self._toolbar = NavigationToolbar2QT(self._canvas, chart_page)
        column.addWidget(self._toolbar)
        column.addWidget(self._canvas, 1)

        self._hint = QLabel()
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(f"background: {BACKGROUND}; color: {TEXT_COLOR};")

        self._stack = QStackedWidget()
        self._stack.addWidget(chart_page)
        self._stack.addWidget(self._hint)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)

    @property
    def hint(self) -> QLabel:
        """The label shown instead of the chart."""
        return self._hint

    @property
    def showing_chart(self) -> bool:
        """Whether the chart is shown, not the hint."""
        return self._stack.currentIndex() == 0

    @property
    def history(self) -> SharpnessHistory | None:
        """The history drawn; None while the hint is shown."""
        return self._history

    @property
    def axes(self) -> Axes:
        """The axes the history is drawn in."""
        return self._axes

    def show_hint(self, text: str) -> None:
        """
        Show a hint instead of the chart.

        Args:
            text: The hint.
        """
        self._hint.setText(text)
        self._stack.setCurrentIndex(1)
        self._history = None
        self._targets = []

    def show_history(
        self, history: SharpnessHistory, colors: Mapping[str, str]
    ) -> None:
        """
        Draw a history; does nothing if it is the one drawn, in the same colours.

        Args:
            history: The history.
            colors: The colour of each linked autofunction.
        """
        self._stack.setCurrentIndex(0)
        if history == self._history and colors == self._colors:
            return

        same_imaging = (
            self._history is not None and self._history.imaging == history.imaging
        )
        user_limits = None
        if same_imaging and self._auto_limits is not None:
            current = (self._axes.get_xlim(), self._axes.get_ylim())
            if current != self._auto_limits:
                user_limits = current

        self._history = history
        self._colors = dict(colors)
        self._draw()

        if user_limits is not None:
            self._axes.set_xlim(user_limits[0])
            self._axes.set_ylim(user_limits[1])
        self._toolbar.update()
        self._canvas.draw_idle()

    def _draw(self) -> None:
        """Draw the history anew, at the current size."""
        assert self._history is not None
        self._axes.clear()
        self._figure.subplots_adjust(left=0.07, right=0.98, top=0.93, bottom=0.14)
        self._targets = draw_history(self._axes, self._history, self._colors)
        self._auto_limits = (self._axes.get_xlim(), self._axes.get_ylim())

    def _on_resize(self, _: Event) -> None:
        """Size the band of run labels to the new height, unless the user zoomed."""
        if self._history is None or self._auto_limits is None:
            return
        if (self._axes.get_xlim(), self._axes.get_ylim()) != self._auto_limits:
            return
        self._draw()
        self._canvas.draw_idle()

    def tooltip_at(self, x: float, y: float) -> str | None:
        """
        The tooltip under a position of the chart.

        Args:
            x: Display x, in pixels (matplotlib's: from the left).
            y: Display y, in pixels (matplotlib's: from the bottom).

        Returns:
            The tooltip, or None.
        """
        transform = self._axes.transData

        def to_display(slice_x: float, value: float) -> tuple[float, float]:
            px, py = transform.transform((slice_x, value))
            return float(px), float(py)

        return tooltip_at(self._targets, (x, y), to_display)

    def _on_motion(self, event: Event) -> None:
        x, y = getattr(event, "x", None), getattr(event, "y", None)
        if getattr(event, "inaxes", None) is not self._axes or x is None or y is None:
            QToolTip.hideText()
            return

        if (text := self.tooltip_at(x, y)) is None:
            QToolTip.hideText()
            return

        QToolTip.showText(QCursor.pos(), text, self._canvas)
