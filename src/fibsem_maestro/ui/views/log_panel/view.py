# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The bottom panel: the per-slice logs, or the images, of the selected sources."""

from typing import TYPE_CHECKING

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fibsem_maestro.ui.views.log_panel.image_browser import ImageBrowser
from fibsem_maestro.ui.views.log_panel.images import find_images
from fibsem_maestro.ui.views.log_panel.parsing import LEVEL_COLORS, LEVELS, level_value
from fibsem_maestro.ui.views.log_panel.reader import WORKFLOW_SOURCE, LogReader
from fibsem_maestro.ui.views.log_panel.sharpness_chart import ColorBook, SharpnessChart
from fibsem_maestro.ui.views.log_panel.sharpness_history import (
    HistoryWorker,
    SharpnessHistoryReader,
    chart_subject,
)

if TYPE_CHECKING:
    from fibsem_maestro.ui.app.run_controller import RunController
    from fibsem_maestro.ui.app.session import WorkflowSession
    from fibsem_maestro.ui.views.log_panel.parsing import LogLine
    from fibsem_maestro.ui.views.log_panel.sharpness_history import ChartSubject

CURRENT = "current"
"""Slice choice following the slice the workflow as a whole is in."""

ALL = "all"
"""Source choice merging every source."""

_MODE_BUTTON_STYLE = (
    "QToolButton { padding: 3px; }"
    "QToolButton:checked { background: #346792; color: white; font-weight: bold; }"
)
"""The Logs / Images switch: the chosen mode stands out."""

_LOGS_PAGE = 0
_IMAGES_PAGE = 1
_SHARPNESS_PAGE = 2

NO_CHART_HINT = (
    "'{source}' has no sharpness to chart. Choose an imaging with a criterion."
)
"""Shown instead of the chart for a source other than an imaging with a criterion."""

READING_HINT = "Reading logs…"
"""Shown instead of the chart until the chosen imaging's history is read."""


def _bold_label(text: str) -> QLabel:
    label = QLabel(text)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    return label


class LogPanel(QWidget):
    """
    Bottom panel showing the per-slice logs or the images of the selected sources.

    Controls:
        - Logs / Images / Sharpness: what the panel shows.
        - Slice selector (logs and images): the current slice or any slice
          found on disk.
        - Source selector: all sources, one action, or the workflow.
        - Level selector (logs only): minimum log level to display.

    The sharpness chart shows an imaging with a criterion over every slice,
    with the runs of the autofunctions and refocuses linked to it (see `SharpnessChart`).

    Log lines from all selected sources are merged and sorted by timestamp.
    Images are listed by source, and the selected one is shown. A timer polls
    the selected slice's files every second for new lines and images, whichever
    slice is selected; while the slice is "current", the newest image is
    selected as it appears (see `ImageBrowser`).

    Args:
        session: The workflow session (action names, directory, slice).
        run: The run controller (finished slices).
        parent: Parent widget.
    """

    _POLL_INTERVAL_MS = 1000
    _CHART_CHECK_MS = 100
    """How often a history being read in the background is checked for."""

    def __init__(
        self,
        session: WorkflowSession,
        run: RunController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._reader = LogReader(session.workflow_dir)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        controls = QHBoxLayout()
        controls.setSpacing(8)

        switch = QHBoxLayout()
        switch.setSpacing(0)
        self._mode_group = QButtonGroup(self)
        self._logs_button = QToolButton()
        self._logs_button.setText("Logs")
        self._images_button = QToolButton()
        self._images_button.setText("Images")
        self._sharpness_button = QToolButton()
        self._sharpness_button.setText("Sharpness")
        for page, button in (
            (_LOGS_PAGE, self._logs_button),
            (_IMAGES_PAGE, self._images_button),
            (_SHARPNESS_PAGE, self._sharpness_button),
        ):
            button.setCheckable(True)
            button.setFixedWidth(84)
            button.setStyleSheet(_MODE_BUTTON_STYLE)
            self._mode_group.addButton(button, page)
            switch.addWidget(button)
        self._logs_button.setChecked(True)
        self._mode_group.idClicked.connect(self._on_mode_chosen)
        controls.addLayout(switch)
        controls.addSpacing(12)

        self._slice_label = _bold_label("Slice")
        controls.addWidget(self._slice_label)
        self._slice_combo = QComboBox()
        self._slice_combo.setMinimumWidth(100)
        self._slice_combo.currentIndexChanged.connect(self._refresh)
        controls.addWidget(self._slice_combo)

        controls.addWidget(_bold_label("Source"))
        self._source_combo = QComboBox()
        self._source_combo.setMinimumWidth(200)
        self._source_combo.currentIndexChanged.connect(self._refresh)
        controls.addWidget(self._source_combo)

        self._level_label = _bold_label("Level")
        controls.addWidget(self._level_label)
        self._level_combo = QComboBox()
        for level in LEVELS:
            self._level_combo.addItem(level)
        self._level_combo.setFixedWidth(150)
        self._level_combo.setCurrentText("INFO")
        self._level_combo.currentIndexChanged.connect(self._refresh)
        controls.addWidget(self._level_combo)

        controls.addStretch()
        layout.addLayout(controls)

        self._log_view = QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setMaximumBlockCount(5000)
        self._log_view.setStyleSheet(
            "QPlainTextEdit { background: #1a1a1a; color: #cccccc; font-family: monospace; font-size: 11px; }"
        )

        self._image_browser = ImageBrowser(session.workflow_dir)
        self._image_browser.slice_step_requested.connect(self._on_slice_step)

        # the logs are read on the worker's thread, never while polling
        self._history_worker = HistoryWorker(SharpnessHistoryReader(self._reader))
        worker = self._history_worker
        self.destroyed.connect(lambda *_: worker.shutdown())
        self._chart_subject: ChartSubject | None = None
        self._colors = ColorBook()
        self._sharpness_chart = SharpnessChart()
        self._chart_timer = QTimer(self)
        self._chart_timer.setInterval(self._CHART_CHECK_MS)
        self._chart_timer.timeout.connect(self._on_chart_check)

        self._stack = QStackedWidget()
        self._stack.insertWidget(_LOGS_PAGE, self._log_view)
        self._stack.insertWidget(_IMAGES_PAGE, self._image_browser)
        self._stack.insertWidget(_SHARPNESS_PAGE, self._sharpness_chart)
        layout.addWidget(self._stack)

        self._rebuild_sources()
        self._rebuild_slices()

        self._timer = QTimer(self)
        self._timer.setInterval(self._POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._on_poll)
        self._timer.start()

        session.structure_changed.connect(self._on_sources_changed)
        session.action_renamed.connect(self._on_sources_changed)
        session.workflow_replaced.connect(self._on_workflow_replaced)
        session.workflow_reset.connect(self._on_slices_changed)
        # slices written anew, or logs moved: what the chart read is out of date
        session.workflow_reset.connect(self._on_logs_rewritten)
        session.action_renamed.connect(self._on_logs_rewritten)
        # the chart's direction, unit, limits and linked actions come from the settings
        session.action_settings_changed.connect(self._on_settings_changed)
        run.slice_finished.connect(self._on_slices_changed)

    @property
    def log_view(self) -> QPlainTextEdit:
        """The text view showing the lines."""
        return self._log_view

    @property
    def image_browser(self) -> ImageBrowser:
        """The image list and the selected image."""
        return self._image_browser

    @property
    def logs_button(self) -> QToolButton:
        """Shows the logs."""
        return self._logs_button

    @property
    def images_button(self) -> QToolButton:
        """Shows the images."""
        return self._images_button

    @property
    def sharpness_button(self) -> QToolButton:
        """Shows the sharpness chart."""
        return self._sharpness_button

    @property
    def sharpness_chart(self) -> SharpnessChart:
        """The sharpness chart of the chosen imaging."""
        return self._sharpness_chart

    @property
    def showing_sharpness(self) -> bool:
        """Whether the panel shows the sharpness chart."""
        return self._stack.currentIndex() == _SHARPNESS_PAGE

    @property
    def level_combo(self) -> QComboBox:
        """The level selector; shown with the logs only."""
        return self._level_combo

    @property
    def showing_images(self) -> bool:
        """Whether the panel shows the images instead of the logs."""
        return self._stack.currentIndex() == _IMAGES_PAGE

    @property
    def slice_combo(self) -> QComboBox:
        """The slice selector."""
        return self._slice_combo

    @property
    def source_combo(self) -> QComboBox:
        """The source selector."""
        return self._source_combo

    def _on_slices_changed(self, *_: object) -> None:
        self._rebuild_slices()
        # if user is watching "current", follow automatically
        if self._slice_combo.currentText() == CURRENT:
            self._refresh()

    def _on_sources_changed(self, *_: object) -> None:
        self._rebuild_sources()
        self._refresh()

    def _on_mode_chosen(self, page: int) -> None:
        self._stack.setCurrentIndex(page)
        logs = page == _LOGS_PAGE
        self._level_label.setVisible(logs)
        self._level_combo.setVisible(logs)
        # the chart spans every slice
        sliced = page != _SHARPNESS_PAGE
        self._slice_label.setVisible(sliced)
        self._slice_combo.setVisible(sliced)
        self._refresh_images()
        self._refresh_chart()

    def _on_settings_changed(self, *_: object) -> None:
        self._refresh_chart()

    def _on_logs_rewritten(self, *_: object) -> None:
        self._history_worker.clear()
        self._refresh_chart()

    def _on_workflow_replaced(self) -> None:
        self._reader.set_workflow_dir(self._session.workflow_dir)
        self._image_browser.set_workflow_dir(self._session.workflow_dir)
        self._history_worker.clear()
        self._rebuild_sources()
        self._rebuild_slices()
        self._refresh()

    def _source_names(self) -> list[str]:
        """All source names: action names + 'workflow'."""
        names = [action.name for action in self._session.actions]
        names.append(WORKFLOW_SOURCE)
        return names

    def _rebuild_sources(self) -> None:
        """Rebuild the source combo."""
        current = self._source_combo.currentText()
        self._source_combo.blockSignals(True)
        self._source_combo.clear()
        self._source_combo.addItem(ALL)
        for name in self._source_names():
            self._source_combo.addItem(name)
        restore_idx = self._source_combo.findText(current)
        self._source_combo.setCurrentIndex(max(0, restore_idx))
        self._source_combo.blockSignals(False)

    def _selected_sources(self) -> list[str]:
        if self._source_combo.currentText() == ALL:
            return self._source_names()
        return [self._source_combo.currentText()]

    def _rebuild_slices(self) -> None:
        """Rebuild the slice combo to include all slices found on disk."""
        current = self._slice_combo.currentText()
        self._slice_combo.blockSignals(True)
        self._slice_combo.clear()
        self._slice_combo.addItem(CURRENT)

        for idx in self._reader.slices(self._source_names()):
            self._slice_combo.addItem(str(idx))

        # restore selection
        restore_idx = self._slice_combo.findText(current)
        self._slice_combo.setCurrentIndex(max(0, restore_idx))
        self._slice_combo.blockSignals(False)

    def _selected_slice_index(self) -> int:
        """The slice shown: the workflow's for "current", else the chosen one."""
        text = self._slice_combo.currentText()
        if text == CURRENT:
            return self._session.slice
        try:
            return int(text)
        except ValueError:
            return self._session.slice

    def _selected_level_value(self) -> int:
        return level_value(self._level_combo.currentText())

    def _refresh(self, *_: object) -> None:
        """Reload all selected log files from scratch and redisplay, and refresh the images and the chart."""
        self._refresh_images()
        self._refresh_chart()
        self._log_view.clear()
        lines = self._reader.read(
            self._selected_slice_index(),
            self._selected_sources(),
            self._selected_level_value(),
        )
        for line in lines:
            self._append_line(line)

    def _on_poll(self) -> None:
        """Offer newly created slices, and append the selected slice's new lines."""
        if self._has_new_slice():
            self._rebuild_slices()

        # every slice is polled, not only "current": a slice chosen explicitly
        # (e.g. the next one while paused) may still be written to (D19)
        new_lines = self._reader.poll(
            self._selected_slice_index(),
            self._selected_sources(),
            self._selected_level_value(),
        )
        for line in new_lines:
            self._append_line(line)

        self._refresh_images()
        self._refresh_chart()

    def _refresh_chart(self) -> None:
        """Ask for the chosen imaging's sharpness history, if the chart is shown."""
        if not self.showing_sharpness:
            return
        source = self._source_combo.currentText()
        subject = chart_subject(source, list(self._session.actions))
        self._chart_subject = subject
        if subject is None:
            self._sharpness_chart.show_hint(NO_CHART_HINT.format(source=source))
            return

        self._history_worker.request(subject)
        shown = self._sharpness_chart.history
        if shown is None or shown.imaging != subject.imaging:
            self._sharpness_chart.show_hint(READING_HINT)
        self._chart_timer.start()

    def _on_chart_check(self) -> None:
        """Draw a history read in the background, once it is ready."""
        history = self._history_worker.collect()
        subject = self._chart_subject
        if (
            history is not None
            and subject is not None
            and history.imaging == subject.imaging
            and self.showing_sharpness
        ):
            colors = self._colors.colors(
                subject.imaging, [af.name for af in subject.autofunctions]
            )
            self._sharpness_chart.show_history(history, colors)
        if not self._history_worker.busy:
            self._chart_timer.stop()

    def _refresh_images(self) -> None:
        """List the images of the selected slice and sources, if they are shown."""
        if not self.showing_images:
            return
        slice_index = self._selected_slice_index()
        entries = [
            entry
            for source in self._selected_sources()
            for entry in find_images(
                self._reader.source_dir(source), source, slice_index
            )
        ]
        self._image_browser.show_images(
            entries, follow=self._slice_combo.currentText() == CURRENT
        )
        listed = self._listed_slices()
        self._image_browser.set_slice_steps(
            previous=any(i < slice_index for i in listed),
            next_=any(i > slice_index for i in listed),
        )

    def _on_slice_step(self, step: int) -> None:
        """Choose the listed slice before (-1) or after (+1) the one shown."""
        shown = self._selected_slice_index()
        listed = self._listed_slices()
        candidates = (
            [i for i in listed if i < shown]
            if step < 0
            else [i for i in listed if i > shown]
        )
        if not candidates:
            return
        target = max(candidates) if step < 0 else min(candidates)
        self._slice_combo.setCurrentIndex(self._slice_combo.findText(str(target)))

    def _listed_slices(self) -> list[int]:
        """The slices offered by the slice selector, besides "current"."""
        return [
            int(text)
            for i in range(self._slice_combo.count())
            if (text := self._slice_combo.itemText(i)).isdigit()
        ]

    def _has_new_slice(self) -> bool:
        """
        Check whether a slice directory beyond the listed ones has appeared.

        Actions advance their own slice counters, and a slice directory is
        created by the first file written into it, e.g. a log line written
        while the workflow is paused. Only the slice after the highest listed
        one is looked for, so the check costs one lookup per source.
        """
        listed = self._listed_slices()
        return self._reader.has_slice(self._source_names(), max(listed, default=-1) + 1)

    def _append_line(self, line: LogLine) -> None:
        color = LEVEL_COLORS.get(line.level, "#cccccc")
        html = (
            f'<span style="color:{color}">'
            f"{line.raw.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}"
            f"</span>"
        )
        self._log_view.appendHtml(html)
