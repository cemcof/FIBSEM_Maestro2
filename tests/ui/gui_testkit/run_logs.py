# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Run logs written as the actions write them, for tests reading them back."""

from typing import TYPE_CHECKING

from fibsem_maestro.ui.views.log_panel.reader import LogReader

if TYPE_CHECKING:
    from pathlib import Path


class RunLogs:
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
                f"2026-12-08 10:{minute % 60:02d}:{second:02d},000 [{source}] {level}: {message}\n"
            )

    def sharpness(self, slice_index: int, text: str, source: str = "imaging") -> None:
        self.write(source, slice_index, f"Image sharpness: {text}.")

    def started(self, source: str, slice_index: int) -> None:
        self.write(source, slice_index, f"Started '{source}' for slice {slice_index}.")
