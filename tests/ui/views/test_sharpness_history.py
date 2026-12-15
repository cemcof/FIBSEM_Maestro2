# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The sharpness history: what is read from the run logs, and how often."""

import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from gui_testkit.run_logs import RunLogs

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
from fibsem_maestro.ui.views.log_panel.sharpness_history import (
    RECENT_SLICES,
    ChartSubject,
    HistoryWorker,
    LinkedAutofunction,
    SharpnessHistory,
    SharpnessHistoryReader,
    SharpnessLimit,
    SharpnessPoint,
    chart_subject,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.app.session import WorkflowSession

CRITERION = CriterionSettings(
    sharpness_metric=BandpassMetric(detail=DetailBand(5.0, 30.0))
)


@pytest.fixture
def logs(tmp_path: Path) -> RunLogs:
    return RunLogs(tmp_path)


def subject(
    *autofunctions: LinkedAutofunction, refocuses: tuple[str, ...] = ()
) -> ChartSubject:
    return ChartSubject("imaging", "frc", "nm", Better.LOWER, autofunctions, refocuses)


FOCUS = LinkedAutofunction("focus", limit=6.0, step_mode=False, before_imaging=False)
STIGMATOR = LinkedAutofunction("stig", limit=None, step_mode=True, before_imaging=False)


def history_of(
    logs: RunLogs, *autofunctions: LinkedAutofunction, **kwargs: tuple[str, ...]
) -> SharpnessHistory:
    return SharpnessHistoryReader(logs.reader).history(
        subject(*autofunctions, **kwargs)
    )


def test_history_takes_the_last_sharpness_of_each_slice_in_the_criterion_s_unit(
    logs: RunLogs,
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


def test_history_reads_a_run_triggered_by_the_execution_frequency(
    logs: RunLogs,
) -> None:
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


def test_history_reads_a_run_that_waited_for_the_queue(logs: RunLogs) -> None:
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
    logs: RunLogs,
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


def test_history_trial_frames_of_an_autofunction_before_the_imaging(
    logs: RunLogs,
) -> None:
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
def test_history_reads_a_failed_run(logs: RunLogs, message: str, level: str) -> None:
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


def test_history_shows_a_request_still_waiting(logs: RunLogs) -> None:
    logs.write(
        "focus",
        7,
        "'focus' triggered: slice 7 matches execution frequency (every 7 slices).",
    )

    (run,) = history_of(logs, FOCUS).runs

    assert run.triggered == 7
    assert run.slices == ()
    assert not run.finished


def test_history_lists_the_refocus_runs_and_the_limits(logs: RunLogs) -> None:
    logs.started("refocus", 3)
    logs.started("refocus", 4)
    logs.write(
        "refocus", 5, "Skipping 'refocus' for slice 5: execution conditions not met."
    )

    history = history_of(logs, FOCUS, refocuses=("refocus",))

    assert history.refocuses == ((3, "refocus"), (4, "refocus"))
    assert history.limits == (SharpnessLimit("focus", 6.0),)


def test_history_follows_lines_written_after_the_last_read(logs: RunLogs) -> None:
    reader = SharpnessHistoryReader(logs.reader)
    logs.sharpness(1, "5.1 nm")
    assert len(reader.history(subject()).points) == 1

    logs.sharpness(2, "5.3 nm")
    logs.sharpness(1, "5.0 nm")

    assert reader.history(subject()).points == (
        SharpnessPoint(1, 5.0),
        SharpnessPoint(2, 5.3),
    )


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


def test_history_of_a_renamed_autofunction_keeps_its_past_runs(logs: RunLogs) -> None:
    # logged under its old name; renaming moved its logs to its new directory
    logs.write(
        "focus",
        2,
        "'old name' triggered: slice 2 matches execution frequency (every 2 slices).",
    )
    logs.write("focus", 2, "Started 'old name' for slice 2.")
    logs.write("focus", 2, "Best sweep value: working_distance=4.0e+06.")

    (run,) = history_of(logs, FOCUS).runs

    assert (run.triggered, run.slices, run.finished) == (2, (2,), True)


@pytest.fixture
def looked_at(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Every log file statted, in order."""
    paths: list[Path] = []
    stat = Path.stat

    def recording(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path.name == "run.log":
            paths.append(path)
        return stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", recording)
    return paths


def slices_looked_at(paths: list[Path], source: str) -> set[int]:
    return {
        int(p.parent.name.split("_")[1])
        for p in paths
        if p.parent.parent.name == source
    }


def test_history_looks_again_only_at_the_newest_slices(
    logs: RunLogs, looked_at: list[Path]
) -> None:
    for slice_index in range(1, 21):
        logs.sharpness(slice_index, "5.0 nm")
    reader = SharpnessHistoryReader(logs.reader)
    reader.history(subject())
    looked_at.clear()

    reader.history(subject())

    # with hundreds of slices, every log was statted every second
    newest = set(range(21 - RECENT_SLICES, 21))
    assert slices_looked_at(looked_at, "imaging") == newest


def test_history_counts_the_newest_slices_of_all_its_sources_together(
    logs: RunLogs, looked_at: list[Path]
) -> None:
    # the autofunction last logged long ago; its own newest slices are final
    logs.started("focus", 2)
    for slice_index in range(1, 21):
        logs.sharpness(slice_index, "5.0 nm")
    reader = SharpnessHistoryReader(logs.reader)
    reader.history(subject(FOCUS))
    looked_at.clear()

    reader.history(subject(FOCUS))

    assert slices_looked_at(looked_at, "focus") == set()


def test_history_reads_what_a_slice_got_while_the_chart_was_away(
    logs: RunLogs,
) -> None:
    reader = SharpnessHistoryReader(logs.reader)
    logs.sharpness(3, "5.0 nm")
    logs.write(
        "focus",
        3,
        "'focus' triggered: slice 3 matches execution frequency (every 3 slices).",
    )
    logs.started("focus", 3)
    (run,) = reader.history(subject(FOCUS)).runs
    assert not run.finished

    # the run ends after the last read, then many slices pass unread
    logs.write("focus", 3, "Best sweep value: working_distance=4.0e+06.")
    for slice_index in range(4, 31):
        logs.sharpness(slice_index, "5.1 nm")

    history = reader.history(subject(FOCUS))

    (run,) = history.runs
    assert run.finished and run.best is not None
    # the slices never read before are read too
    assert [p.slice for p in history.points] == list(range(3, 31))


def test_history_after_clearing_shows_slices_written_anew(logs: RunLogs) -> None:
    reader = SharpnessHistoryReader(logs.reader)
    for slice_index in range(1, 21):
        logs.sharpness(slice_index, "5.0 nm")
    reader.history(subject())

    # starting over deletes the slices and writes them anew
    shutil.rmtree(logs.reader.source_dir("imaging"))
    logs.sharpness(1, "7.0 nm")
    reader.clear()

    assert reader.history(subject()).points == (SharpnessPoint(1, 7.0),)


class _GatedReader:
    """Builds the given histories in turn, each only when let through; counts the clears."""

    def __init__(self, *histories: SharpnessHistory) -> None:
        self.gate = threading.Event()
        self.clears = 0
        self._histories = list(histories)

    def history(self, _: ChartSubject) -> SharpnessHistory:
        self.gate.wait(timeout=5)
        return self._histories.pop(0)

    def clear(self) -> None:
        self.clears += 1


def _collect(worker: HistoryWorker) -> list[SharpnessHistory]:
    collected: list[SharpnessHistory] = []
    for _ in range(500):
        if (history := worker.collect()) is not None:
            collected.append(history)
        if not worker.busy:
            return collected
        threading.Event().wait(0.01)
    raise AssertionError("the worker never finished")


def test_worker_drops_a_history_built_before_clearing(logs: RunLogs) -> None:
    logs.sharpness(1, "5.0 nm")
    stale = SharpnessHistoryReader(logs.reader).history(subject())
    logs.sharpness(2, "5.2 nm")
    fresh = SharpnessHistoryReader(logs.reader).history(subject())
    reader = _GatedReader(stale, fresh)
    worker = HistoryWorker(cast("SharpnessHistoryReader", reader))

    worker.request(subject())
    worker.clear()
    reader.gate.set()
    collected = _collect(worker)
    worker.shutdown()

    # the one built before the clear was dropped, and built again after it
    assert collected == [fresh]
    assert reader.clears == 1


def test_worker_hands_out_only_the_subject_requested_last(logs: RunLogs) -> None:
    logs.sharpness(1, "5.0 nm")
    worker = HistoryWorker(SharpnessHistoryReader(logs.reader))
    other = ChartSubject("other", "frc", "nm", Better.LOWER, (), ())

    worker.request(other)
    worker.request(subject())
    collected = _collect(worker)
    worker.shutdown()

    assert [h.imaging for h in collected] == ["imaging"]
