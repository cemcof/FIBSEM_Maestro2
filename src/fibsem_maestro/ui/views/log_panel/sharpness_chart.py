# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The sharpness side of the bottom panel: an imaging's sharpness over the slices."""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QLabel, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from fibsem_maestro.criterion.sharpness import Better

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from matplotlib.axes import Axes
    from matplotlib.backend_bases import Event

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
"""Colors of the autofunctions, in the order they first appear."""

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


def _short_reason(run: AutofunctionRun) -> str:
    """The reason as written next to the line."""
    if run.reason.startswith("sharpness"):
        return "sharpness"
    return run.reason


def draw_history(ax: Axes, history: SharpnessHistory) -> list[ChartTarget]:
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

    colors = _action_colors(history)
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
                mec=colors[action],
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
        sharp_end, blurred_end = (
            (high + pad, low - pad)
            if history.better is Better.HIGHER
            else (low - pad, high + pad)
        )
        ax.set_ylim(blurred_end, sharp_end)
    blurred_end, sharp_end = ax.get_ylim()

    for limit in history.limits:
        color = colors[limit.action]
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
        color = FAILURE_COLOR if run.failure is not None else colors[run.action]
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
            ax.text(
                started,
                sharp_end,
                f" {run.action}: {_short_reason(run)} ",
                rotation=90,
                va="top",
                ha="right" if side == 0 else "left",
                color=color,
                fontsize=7,
                clip_on=True,
            )
        if run.failure is not None or run.sweeps > 1:
            marker = "x" if run.failure is not None else "v"
            ax.plot(
                started,
                sharp_end,
                marker,
                color=color,
                ms=7,
                mew=2,
                clip_on=False,
                zorder=5,
            )
            targets.append(ChartTarget(TargetKind.MARKER, started, sharp_end, text))

    for slice_index, name in history.refocuses:
        ax.plot(
            slice_index,
            blurred_end,
            "|",
            color=REFOCUS_COLOR,
            ms=10,
            mew=1.5,
            clip_on=False,
            zorder=5,
        )

        targets.append(
            ChartTarget(
                TargetKind.MARKER,
                slice_index,
                blurred_end,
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


def _style(ax: Axes) -> None:
    ax.set_facecolor(BACKGROUND)
    for side in ax.spines.values():
        side.set_color(AXES_COLOR)
    ax.tick_params(colors=TEXT_COLOR, labelsize=8)
    ax.grid(color=GRID_COLOR, lw=0.6)
    ax.set_axisbelow(True)


def _action_colors(history: SharpnessHistory) -> dict[str, str]:
    """A colour per autofunction, in the order they first appear."""
    names = [limit.action for limit in history.limits]
    names += [run.action for run in history.runs]
    names += [action for _, action in history.trial_slices]
    unique = list(dict.fromkeys(names))
    return {
        name: ACTION_COLORS[i % len(ACTION_COLORS)] for i, name in enumerate(unique)
    }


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
        self._targets: list[ChartTarget] = []
        self._auto_limits: tuple[tuple[float, float], tuple[float, float]] | None = None

        self._figure = Figure(facecolor=BACKGROUND)
        self._canvas = FigureCanvasQTAgg(self._figure)
        self._canvas.mpl_connect("motion_notify_event", self._on_motion)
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

    def show_history(self, history: SharpnessHistory) -> None:
        """
        Draw a history; does nothing if it is the one drawn.

        Args:
            history: The history.
        """
        self._stack.setCurrentIndex(0)
        if history == self._history:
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
        self._axes.clear()
        self._targets = draw_history(self._axes, history)
        self._figure.subplots_adjust(left=0.07, right=0.98, top=0.93, bottom=0.14)
        self._auto_limits = (self._axes.get_xlim(), self._axes.get_ylim())

        if user_limits is not None:
            self._axes.set_xlim(user_limits[0])
            self._axes.set_ylim(user_limits[1])
        self._toolbar.update()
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
