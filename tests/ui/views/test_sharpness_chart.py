# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The sharpness chart: its drawing, its colours, and the panel mode showing it."""

from typing import TYPE_CHECKING

import numpy as np
import pytest
from gui_testkit.run_logs import RunLogs
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from fibsem_maestro.criterion.sharpness import Better
from fibsem_maestro.settings.criterion_settings import CriterionSettings, FrcMetric
from fibsem_maestro.ui.views.log_panel.sharpness_chart import (
    ACTION_COLORS,
    FAILURE_COLOR,
    REFOCUS_COLOR,
    ChartTarget,
    ColorBook,
    TargetKind,
    draw_history,
    tooltip_at,
)
from fibsem_maestro.ui.views.log_panel.sharpness_history import (
    AutofunctionRun,
    SharpnessHistory,
    SharpnessLimit,
    SharpnessPoint,
)

if TYPE_CHECKING:
    from matplotlib.axes import Axes
    from pytestqt.qtbot import QtBot

    from fibsem_maestro.ui.composition import Composition

POLL_TIMEOUT_MS = 5_000
"""Comfortably more than the panel's one-second poll."""

COLORS = {"focus": ACTION_COLORS[0], "stig": ACTION_COLORS[1]}


def chart_history(**changes: object) -> SharpnessHistory:
    values: dict[str, object] = {
        "imaging": "imaging",
        "metric": "frc",
        "unit": "nm",
        "better": Better.LOWER,
        "points": (
            SharpnessPoint(1, 5.0),
            SharpnessPoint(2, 6.5),
            SharpnessPoint(3, 5.2),
        ),
        "other_unit_points": 0,
        "limits": (SharpnessLimit("focus", 6.0),),
        "runs": (
            AutofunctionRun(
                "focus", 2, "every 2 slices", (2,), 1, "WD", None, True, False
            ),
            AutofunctionRun(
                "stig", 2, "every 9 slices", (2, 3), 1, None, None, False, True
            ),
        ),
        "trial_slices": ((3, "stig"),),
        "refocuses": ((3, "refocus"),),
    }
    values.update(changes)
    return SharpnessHistory(**values)


def identity(x: float, y: float) -> tuple[float, float]:
    return x, y


def test_tooltip_prefers_a_point_to_a_line_and_joins_equal_lines() -> None:
    targets = [
        ChartTarget(TargetKind.VERTICAL, 10, 0, "first run"),
        ChartTarget(TargetKind.VERTICAL, 10, 0, "second run"),
        ChartTarget(TargetKind.POINT, 12, 50, "a frame"),
        ChartTarget(TargetKind.HORIZONTAL, 0, 80, "a limit"),
    ]

    assert tooltip_at(targets, (13, 51), identity) == "a frame"
    joined = tooltip_at(targets, (11, 0), identity)
    assert joined is not None and "first run" in joined and "second run" in joined
    assert tooltip_at(targets, (40, 81), identity) == "a limit"
    assert tooltip_at(targets, (40, 20), identity) is None


@pytest.mark.parametrize("better", [Better.LOWER, Better.HIGHER])
def test_chart_puts_sharper_up(better: Better) -> None:
    ax = Figure().add_subplot(111)

    draw_history(ax, chart_history(better=better), COLORS)

    bottom, top = ax.get_ylim()
    # lower values are sharper for FRC, so the axis runs from high to low
    assert bool(bottom > top) == (better is Better.LOWER)


def test_chart_gives_frames_limits_runs_and_refocuses_tooltips() -> None:
    ax = Figure().add_subplot(111)

    targets = draw_history(ax, chart_history(), COLORS)

    texts = "\n".join(t.text for t in targets)
    assert "slice 2\n6.5 nm" in texts
    assert "trial frame (stig)" in texts
    assert "focus limit: 6 nm" in texts
    assert "every 2 slices" in texts and "every 9 slices" in texts
    assert "refocus" in texts


def test_chart_without_data_shows_nothing_to_hover() -> None:
    ax = Figure().add_subplot(111)

    assert draw_history(ax, chart_history(points=(), runs=()), COLORS) == []


def add_charted_imaging(app: Composition) -> RunLogs:
    imaging = app.commands.add_action("imaging", "imaging")
    imaging.settings.criterion = CriterionSettings(sharpness_metric=FrcMetric())
    app.session.commit_settings(imaging)
    return RunLogs(app.session.workflow_dir)


def chart_points(app: Composition) -> tuple[SharpnessPoint, ...] | None:
    history = app.window.log_panel.sharpness_chart.history
    return None if history is None else history.points


def test_log_panel_sharpness_mode_charts_only_an_imaging_with_a_criterion(
    qtbot: QtBot, app: Composition
) -> None:
    logs = add_charted_imaging(app)
    app.commands.add_action("imaging", "plain")
    logs.sharpness(1, "5.2 nm")
    panel = app.window.log_panel

    panel.sharpness_button.click()
    # the chart spans every slice and every level
    assert panel.slice_combo.isHidden() and panel.level_combo.isHidden()

    panel.source_combo.setCurrentText("plain")
    chart = panel.sharpness_chart
    assert not chart.showing_chart
    assert "plain" in chart.hint.text()

    panel.source_combo.setCurrentText("imaging")
    # read in the background
    qtbot.waitUntil(lambda: chart.showing_chart, timeout=POLL_TIMEOUT_MS)
    assert chart_points(app) == (SharpnessPoint(1, 5.2),)

    panel.logs_button.click()
    assert not panel.slice_combo.isHidden() and not panel.level_combo.isHidden()


def test_log_panel_chart_follows_new_frames_and_keeps_a_zoom(
    qtbot: QtBot, app: Composition
) -> None:
    logs = add_charted_imaging(app)
    logs.sharpness(1, "5.2 nm")
    logs.sharpness(2, "5.4 nm")
    panel = app.window.log_panel
    panel.sharpness_button.click()
    panel.source_combo.setCurrentText("imaging")
    chart = panel.sharpness_chart
    qtbot.waitUntil(lambda: chart.showing_chart, timeout=POLL_TIMEOUT_MS)
    chart.axes.set_xlim(1.5, 2.5)

    logs.sharpness(3, "5.3 nm")
    qtbot.waitUntil(
        lambda: chart.history is not None and len(chart.history.points) == 3,
        timeout=POLL_TIMEOUT_MS,
    )

    assert chart.axes.get_xlim() == (1.5, 2.5)


def test_log_panel_chart_shows_a_frame_s_tooltip(
    qtbot: QtBot, app: Composition
) -> None:
    logs = add_charted_imaging(app)
    logs.sharpness(4, "5.25 nm")
    panel = app.window.log_panel
    panel.sharpness_button.click()
    panel.source_combo.setCurrentText("imaging")
    chart = panel.sharpness_chart
    qtbot.waitUntil(lambda: chart.showing_chart, timeout=POLL_TIMEOUT_MS)

    x, y = chart.axes.transData.transform((4, 5.25))

    text = chart.tooltip_at(float(x), float(y))
    assert text is not None and "slice 4" in text and "5.25 nm" in text


def sweeps_run(sweeps: int, failure: str | None = None) -> AutofunctionRun:
    return AutofunctionRun(
        "focus", 2, "every 2 slices", (2,), sweeps, "WD", failure, True, False
    )


def sweep_markers(ax: Axes) -> list[str]:
    """The markers at the top of the run lines, with the number drawn in each."""
    numbers = [t.get_text() for t in ax.texts if t.get_text().isdigit()]
    markers = [
        str(line.get_marker()) for line in ax.lines if line.get_marker() in ("v", "x")
    ]
    return markers + numbers


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        (sweeps_run(1), []),
        (sweeps_run(3), ["v", "3"]),
        # a failure shows as such, whatever the sweeps
        (sweeps_run(3, failure="did not converge"), ["x"]),
    ],
    ids=["one sweep", "three sweeps", "failed"],
)
def test_chart_shows_the_number_of_sweeps_only_when_there_were_several(
    run: AutofunctionRun, expected: list[str]
) -> None:
    ax = Figure().add_subplot(111)

    draw_history(ax, chart_history(runs=(run,)), COLORS)

    assert sweep_markers(ax) == expected


def test_color_book_keeps_a_color_while_others_are_linked_and_unlinked() -> None:
    book = ColorBook()
    first = book.colors("imaging", ["focus", "stig"])

    # focus unlinked; lens linked and placed first in the workflow
    later = book.colors("imaging", ["lens", "align", "stig"])

    # stig keeps its colour; the newly linked ones take the free ones
    assert later["stig"] == first["stig"]
    assert later["lens"] == first["focus"]
    assert len(set(later.values())) == 3


def test_color_book_colors_every_linked_autofunction_in_workflow_order() -> None:
    # even one that never ran and has no limit
    colors = ColorBook().colors("imaging", ["focus", "stig", "idle"])

    assert list(colors.values()) == list(ACTION_COLORS[:3])


def test_log_panel_chart_after_starting_over_shows_only_the_new_run(
    qtbot: QtBot, app: Composition
) -> None:
    logs = add_charted_imaging(app)
    for slice_index in range(1, 11):
        logs.sharpness(slice_index, "5.0 nm")
    panel = app.window.log_panel
    panel.sharpness_button.click()
    panel.source_combo.setCurrentText("imaging")
    qtbot.waitUntil(
        lambda: chart_points(app) is not None and len(chart_points(app) or ()) == 10,
        timeout=POLL_TIMEOUT_MS,
    )

    app.commands.reset_workflow()
    logs.sharpness(1, "7.0 nm")

    qtbot.waitUntil(
        lambda: chart_points(app) == (SharpnessPoint(1, 7.0),),
        timeout=POLL_TIMEOUT_MS,
    )


@pytest.mark.parametrize("better", [Better.LOWER, Better.HIGHER])
@pytest.mark.parametrize("height", [2.0, 4.0], ids=["short", "tall"])
def test_run_labels_cover_no_frame_and_no_limit(better: Better, height: float) -> None:
    figure = Figure(figsize=(8, height))
    FigureCanvasAgg(figure)
    ax = figure.add_subplot(111)
    # the frames right after the runs are the sharpest, where the labels start
    points = tuple(SharpnessPoint(i, 5.0 if i % 5 == 0 else 6.0) for i in range(1, 21))
    runs = tuple(
        AutofunctionRun("focus", i, "every 5 slices", (i,), 2, "WD", None, True, False)
        for i in (5, 10, 15, 20)
    )
    draw_history(ax, chart_history(better=better, points=points, runs=runs), COLORS)
    renderer = figure.canvas.get_renderer()  # ty: ignore[missing-attribute]

    labels = [
        text.get_window_extent(renderer)
        for text in ax.texts
        if text.get_text().strip() == "focus"
    ]
    assert len(labels) == 4
    for point in points:
        x, y = ax.transData.transform((point.slice, point.value))
        assert not any(label.contains(x, y) for label in labels), point
    for label in labels:
        _, limit_y = ax.transData.transform((0, 6.0))
        assert not label.y0 <= limit_y <= label.y1


def test_run_and_refocus_markers_are_hidden_when_panned_out_of_view() -> None:
    figure = Figure(figsize=(8, 3), dpi=100)
    canvas = FigureCanvasAgg(figure)
    ax = figure.add_subplot(111)
    # a wide empty margin left of the chart, where hidden markers would show
    figure.subplots_adjust(left=0.4)
    runs = (sweeps_run(3), sweeps_run(2, failure="did not converge"))
    history = chart_history(runs=runs, refocuses=((2, "refocus"),))
    draw_history(ax, history, COLORS)

    # the runs and the refocus are on slice 2
    ax.set_xlim(2.5, 3.5)
    canvas.draw()

    pixels = np.asarray(canvas.buffer_rgba())[:, :, :3].astype(int)
    left_of_chart = pixels[:, : int(ax.bbox.x0) - 2]
    for color in (ACTION_COLORS[0], FAILURE_COLOR, REFOCUS_COLOR):
        rgb = np.array([int(color[i : i + 2], 16) for i in (1, 3, 5)])
        near = np.abs(left_of_chart - rgb).sum(axis=2) < 30
        assert not near.any(), color
