# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The sharpness chart: the history read from the run logs, its drawing, and the panel mode."""

from typing import TYPE_CHECKING

import pytest
from matplotlib.figure import Figure

from fibsem_maestro.core.detail_band import DetailBand
from fibsem_maestro.core.frequency import Every
from fibsem_maestro.criterion.sharpness import Better
from fibsem_maestro.settings.autofunction_settings import (
    BasicMode,
    CustomCriterion,
    StepMode,
)
from fibsem_maestro.settings.criterion_settings import (
    BandpassMetric,
    CriterionSettings,
    FrcMetric,
)
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.settings.sweeping_settings import LinearSweeping
from fibsem_maestro.ui.views.log_panel.reader import WORKFLOW_SOURCE, LogReader
from fibsem_maestro.ui.views.log_panel.sharpness_chart import (
    ChartTarget,
    TargetKind,
    draw_history,
    tooltip_at,
)
from fibsem_maestro.ui.views.log_panel.sharpness_history import (
    AutofunctionRun,
    ChartSubject,
    LinkedAutofunction,
    SharpnessHistory,
    SharpnessHistoryReader,
    SharpnessLimit,
    SharpnessPoint,
    chart_subject,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytestqt.qtbot import QtBot

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.session import WorkflowSession
    from fibsem_maestro.ui.composition import Composition

POLL_TIMEOUT_MS = 5_000
"""Comfortably more than the panel's one-second poll."""

CRITERION = CriterionSettings(
    sharpness_metric=BandpassMetric(detail=DetailBand(5.0, 30.0))
)


class Logs:
    """Writes run-log lines as the actions do: one file per source and slice."""

    def __init__(self, workflow_dir: Path) -> None:
        self.reader = LogReader(workflow_dir)
        self._second = 0

    def write(
        self, source: str, slice_index: int, message: str, level: str = "INFO"
    ) -> None:
        self._second += 1
        minute, second = divmod(self._second, 60)
        path = self.reader.log_path(source, slice_index)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(
                f"2026-12-08 10:{minute:02d}:{second:02d},000 [{source}] {level}: {message}\n"
            )

    def sharpness(self, slice_index: int, text: str) -> None:
        self.write("imaging", slice_index, f"Image sharpness: {text}.")

    def started(self, source: str, slice_index: int) -> None:
        self.write(source, slice_index, f"Started '{source}' for slice {slice_index}.")


@pytest.fixture
def logs(tmp_path: Path) -> Logs:
    return Logs(tmp_path)


def subject(
    *autofunctions: LinkedAutofunction, refocuses: tuple[str, ...] = ()
) -> ChartSubject:
    return ChartSubject("imaging", "frc", "nm", Better.LOWER, autofunctions, refocuses)


FOCUS = LinkedAutofunction("focus", limit=6.0, step_mode=False, before_imaging=False)
STIGMATOR = LinkedAutofunction("stig", limit=None, step_mode=True, before_imaging=False)


def history_of(
    logs: Logs, *autofunctions: LinkedAutofunction, **kwargs: tuple[str, ...]
) -> SharpnessHistory:
    return SharpnessHistoryReader(logs.reader).history(
        subject(*autofunctions, **kwargs)
    )


# ------------------------------------------------------------- the history


def test_history_takes_the_last_sharpness_of_each_slice_in_the_criterion_s_unit(
    logs: Logs,
) -> None:
    logs.sharpness(1, "5.1 nm")
    logs.sharpness(2, "5.4 nm")
    # logged again when a workflow is restored
    logs.sharpness(2, "5.5 nm")
    # from another criterion
    logs.sharpness(3, "812.4")

    history = history_of(logs)

    assert history.points == (SharpnessPoint(1, 5.1), SharpnessPoint(2, 5.5))
    assert history.other_unit_points == 1


def test_history_reads_a_run_triggered_by_the_execution_frequency(logs: Logs) -> None:
    logs.write(
        "focus",
        4,
        "'focus' triggered: slice 4 matches execution frequency (every 4 slices).",
    )
    logs.started("focus", 4)
    logs.write("focus", 4, "Best sweep value: working_distance=4.002e+06.")

    (run,) = history_of(logs, FOCUS).runs

    assert (run.action, run.triggered, run.slices) == ("focus", 4, (4,))
    assert "every 4 slices" in run.reason
    assert run.best is not None and "4.002e+06" in run.best
    assert run.finished and run.failure is None and run.sweeps == 1


def test_history_reads_a_run_that_waited_for_the_queue(logs: Logs) -> None:
    logs.write(
        "focus",
        2,
        "'focus' triggered: image sharpness (6.4 nm) is worse than the limit (6 nm).",
    )
    logs.write(
        "focus",
        2,
        "'focus' waits: 'stig' has a step-mode run in progress on 'imaging'.",
    )
    logs.write(
        "focus",
        5,
        "'focus' starts the run requested on slice 2; autofunction queue of 'imaging' is free.",
    )
    logs.started("focus", 5)
    logs.write("focus", 5, "Best sweep value: working_distance=4.0e+06.")

    (run,) = history_of(logs, FOCUS).runs

    assert (run.triggered, run.slices) == (2, (5,))
    assert "6.4 nm" in run.reason and "6 nm" in run.reason


def test_history_reads_a_step_run_over_several_slices_and_its_trial_frames(
    logs: Logs,
) -> None:
    logs.write(
        "stig",
        1,
        "'stig' triggered: slice 1 matches execution frequency (every 50 slices).",
    )
    for slice_index in (1, 2, 3):
        logs.started("stig", slice_index)
    logs.write("stig", 3, "Best sweep value: stigmator_x=0.01.")
    logs.write(
        "stig",
        3,
        "Best value lies at the edge of the swept region. Starting sweep 2 of at most 3.",
    )
    for slice_index in (4, 5):
        logs.started("stig", slice_index)
    logs.write("stig", 5, "Best sweep value: stigmator_x=0.02.")

    history = history_of(logs, STIGMATOR)

    (run,) = history.runs
    assert run.slices == (1, 2, 3, 4, 5)
    assert run.sweeps == 2 and run.finished and run.step_mode
    assert run.best is not None and "0.02" in run.best
    # handed out on every slice but the last; the imaging comes first, so the
    # trial values reach the next slice's frames
    assert history.trial_slices == tuple((s, "stig") for s in (2, 3, 4, 5))


def test_history_trial_frames_of_an_autofunction_before_the_imaging(logs: Logs) -> None:
    for slice_index in (1, 2, 3):
        logs.started("stig", slice_index)
    logs.write("stig", 3, "Best sweep value: stigmator_x=0.01.")
    before = LinkedAutofunction("stig", None, step_mode=True, before_imaging=True)

    history = history_of(logs, before)

    assert history.trial_slices == ((1, "stig"), (2, "stig"))


@pytest.mark.parametrize(
    ("message", "level"),
    [
        (
            "'focus' failed: did not converge. Continuing, as stop at failure is not checked.",
            "WARNING",
        ),
        ("Action 'focus' failed: did not converge", "ERROR"),
    ],
    ids=["continuing", "stopping"],
)
def test_history_reads_a_failed_run(logs: Logs, message: str, level: str) -> None:
    logs.write(
        "focus",
        3,
        "'focus' triggered: slice 3 matches execution frequency (every 3 slices).",
    )
    logs.started("focus", 3)
    logs.write("focus", 3, message, level)

    (run,) = history_of(logs, FOCUS).runs

    assert run.failure is not None and "did not converge" in run.failure
    assert run.finished


def test_history_shows_a_request_still_waiting(logs: Logs) -> None:
    logs.write(
        "focus",
        7,
        "'focus' triggered: slice 7 matches execution frequency (every 7 slices).",
    )

    (run,) = history_of(logs, FOCUS).runs

    assert run.triggered == 7
    assert run.slices == ()
    assert not run.finished


def test_history_lists_the_refocus_runs_and_the_limits(logs: Logs) -> None:
    logs.started("refocus", 3)
    logs.started("refocus", 4)
    logs.write(
        "refocus", 5, "Skipping 'refocus' for slice 5: execution conditions not met."
    )

    history = history_of(logs, FOCUS, refocuses=("refocus",))

    assert history.refocuses == ((3, "refocus"), (4, "refocus"))
    assert history.limits == (SharpnessLimit("focus", 6.0),)


def test_history_follows_lines_written_after_the_last_read(logs: Logs) -> None:
    reader = SharpnessHistoryReader(logs.reader)
    logs.sharpness(1, "5.1 nm")
    assert len(reader.history(subject()).points) == 1

    logs.sharpness(2, "5.3 nm")
    logs.sharpness(1, "5.0 nm")

    assert reader.history(subject()).points == (
        SharpnessPoint(1, 5.0),
        SharpnessPoint(2, 5.3),
    )


# -------------------------------------------------------------- the subject


def test_chart_subject_is_an_imaging_with_a_criterion_and_its_linked_actions(
    session: WorkflowSession, add_action: Callable[..., Action]
) -> None:
    focus = add_action("autofunction", "focus")
    imaging = add_action("imaging", "imaging")
    stig = add_action("autofunction", "stig")
    refocus = add_action("refocus", "refocus")
    other = add_action("autofunction", "other")
    imaging.settings.criterion = CriterionSettings(sharpness_metric=FrcMetric())
    focus.settings.linked_imaging = "imaging"
    focus.settings.sharpness_limit = 6.0
    stig.settings.linked_imaging = "imaging"
    stig.settings.mode = StepMode(criterion=CustomCriterion(criterion=CRITERION))
    refocus.settings.linked_imaging = "imaging"
    other.settings.linked_imaging = ""

    found = chart_subject("imaging", list(session.actions))

    assert found is not None
    assert (found.unit, found.better) == ("nm", Better.LOWER)
    assert found.autofunctions == (
        LinkedAutofunction("focus", 6.0, step_mode=False, before_imaging=True),
        LinkedAutofunction("stig", None, step_mode=True, before_imaging=False),
    )
    assert found.refocuses == ("refocus",)


def test_chart_subject_is_none_without_an_imaging_with_a_criterion(
    session: WorkflowSession, add_action: Callable[..., Action]
) -> None:
    add_action("imaging", "plain")
    add_action("autofunction", "focus")
    actions = list(session.actions)

    for source in ("plain", "focus", "all", WORKFLOW_SOURCE, "missing"):
        assert chart_subject(source, actions) is None, source


# ------------------------------------------------- the messages of a real run


def test_history_reads_what_a_real_run_logs(
    session: WorkflowSession, add_action: Callable[..., Action]
) -> None:
    """Fails if a backend message the history reads was reworded without its pattern."""
    imaging = add_action("imaging", "imaging")
    imaging.settings.criterion = CRITERION
    imaging.settings.properties_to_collect = PropertyNames(
        electron_beam=["working_distance"]
    )
    focus = add_action("autofunction", "focus")
    focus.settings.linked_imaging = "imaging"
    focus.settings.execution_frequency = Every(n=4)
    # every frame is less sharp than this, so the limit triggers a run too
    focus.settings.sharpness_limit = 1e9
    focus.settings.mode = BasicMode(
        sweeping=LinearSweeping(
            target_attribute="working_distance", range=(-1000.0, 1000.0), steps=3
        ),
        criterion=CRITERION,
    )
    stig = add_action("autofunction", "stig")
    stig.settings.linked_imaging = "imaging"
    stig.settings.execution_frequency = Every(n=1000)
    stig.settings.mode = StepMode(
        sweeping=LinearSweeping(
            target_attribute="working_distance", range=(-1000.0, 1000.0), steps=3
        ),
        criterion=CustomCriterion(criterion=CRITERION),
    )
    for action in session.actions:
        action.prepare()

    session.workflow.run(last_slice=6)

    found = chart_subject("imaging", list(session.actions))
    assert found is not None
    history = SharpnessHistoryReader(LogReader(session.workflow_dir)).history(found)

    assert [p.slice for p in history.points] == [1, 2, 3, 4, 5, 6]
    focus_runs = [r for r in history.runs if r.action == "focus"]
    assert "every 4 slices" in focus_runs[0].reason
    assert any("worse than" in r.reason for r in focus_runs)
    assert all(r.best is not None and r.finished for r in focus_runs if r.slices)
    (stig_run,) = [r for r in history.runs if r.action == "stig"]
    assert len(stig_run.slices) > 1 and stig_run.finished
    assert history.trial_slices


# ---------------------------------------------------------------- the chart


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

    draw_history(ax, chart_history(better=better))

    bottom, top = ax.get_ylim()
    # lower values are sharper for FRC, so the axis runs from high to low
    assert bool(bottom > top) == (better is Better.LOWER)


def test_chart_gives_frames_limits_runs_and_refocuses_tooltips() -> None:
    ax = Figure().add_subplot(111)

    targets = draw_history(ax, chart_history())

    texts = "\n".join(t.text for t in targets)
    assert "slice 2\n6.5 nm" in texts
    assert "trial frame (stig)" in texts
    assert "focus limit: 6 nm" in texts
    assert "every 2 slices" in texts and "every 9 slices" in texts
    assert "refocus" in texts


def test_chart_without_data_shows_nothing_to_hover() -> None:
    ax = Figure().add_subplot(111)

    assert draw_history(ax, chart_history(points=(), runs=())) == []


# ---------------------------------------------------------------- the panel


def add_charted_imaging(app: Composition) -> Logs:
    imaging = app.commands.add_action("imaging", "imaging")
    imaging.settings.criterion = CriterionSettings(sharpness_metric=FrcMetric())
    app.session.commit_settings(imaging)
    return Logs(app.session.workflow_dir)


def test_log_panel_sharpness_mode_charts_only_an_imaging_with_a_criterion(
    app: Composition,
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
    assert chart.showing_chart
    assert chart.history is not None
    assert chart.history.points == (SharpnessPoint(1, 5.2),)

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
    chart.axes.set_xlim(1.5, 2.5)

    logs.sharpness(3, "5.3 nm")
    qtbot.waitUntil(
        lambda: chart.history is not None and len(chart.history.points) == 3,
        timeout=POLL_TIMEOUT_MS,
    )

    assert chart.axes.get_xlim() == (1.5, 2.5)


def test_log_panel_chart_shows_a_frame_s_tooltip(app: Composition) -> None:
    logs = add_charted_imaging(app)
    logs.sharpness(4, "5.25 nm")
    panel = app.window.log_panel
    panel.sharpness_button.click()
    panel.source_combo.setCurrentText("imaging")
    chart = panel.sharpness_chart

    x, y = chart.axes.transData.transform((4, 5.25))

    text = chart.tooltip_at(float(x), float(y))
    assert text is not None and "slice 4" in text and "5.25 nm" in text
