# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The image side of the bottom panel: the images of a slice, and the selected one."""

from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING

from PyQt6.QtCore import QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QImage, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from fibsem_maestro.ui.views.log_panel.images import (
    FRAME_KEY,
    ImageEntry,
    ImageReadError,
    ReadImage,
    read_image,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from PyQt6.QtGui import QResizeEvent

MUTED_COLOR = "#8a96a3"
"""Colour of the source headers and of the path and size of the shown image."""

CANVAS_STYLE = "background: #111418; color: #8a96a3;"
"""The area the image is drawn in."""

NO_IMAGES_TEXT = "No images for this slice."
NOTHING_SELECTED_TEXT = "Select an image."
LOADING_TEXT = "Loading…"

_LOAD_CHECK_MS = 30
"""How often a pending read is checked for completion."""

_ENTRY_ROLE = Qt.ItemDataRole.UserRole


def _entry_label(entry: ImageEntry) -> str:
    """How an image is named in the list."""
    return "frame" if entry.key == FRAME_KEY else entry.key


def _identity(entry: ImageEntry) -> tuple[str, str]:
    """What an image is, the same for every slice: its source and key."""
    return entry.source, entry.key


def _qimage(image: ReadImage) -> QImage:
    """The pixels as a QImage owning a copy of them."""
    pixels = image.pixels
    height, width = pixels.shape[:2]
    if pixels.ndim == 2:
        fmt, channels = QImage.Format.Format_Grayscale8, 1
    elif pixels.shape[2] == 3:
        fmt, channels = QImage.Format.Format_RGB888, 3
    else:
        fmt, channels = QImage.Format.Format_RGBA8888, 4
    data = pixels.tobytes()
    # the QImage only refers to `data`; the copy owns its pixels
    return QImage(data, width, height, width * channels, fmt).copy()


def _size_text(image: ReadImage) -> str:
    """E.g. "1536 × 1024 px · 16-bit · 5.00 nm/px"."""
    parts = [f"{image.width} × {image.height} px", f"{image.bits}-bit"]
    if image.pixel_size_nm is not None:
        parts.append(f"{image.pixel_size_nm:.3g} nm/px")
    return "  ·  ".join(parts)


class ImageBrowser(QWidget):
    """
    Lists the images of a slice, grouped by source, and shows the selected one.

    The owner passes the images with `show_images` whenever the slice, the
    sources or the files change. While following, the newest image is selected
    as it appears; selecting an older image stops following, selecting the
    newest resumes it. Otherwise the selection keeps the same image (the same
    source and name, or the frame) across slices. Files are read on a worker
    thread, so a large frame does not block the window.

    Args:
        workflow_dir: Directory the shown paths are relative to.
        parent: Parent widget.
    """

    slice_step_requested = pyqtSignal(int)
    """The user asked for the previous (-1) or next (+1) slice."""

    def __init__(self, workflow_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._workflow_dir = workflow_dir
        self._entries: tuple[ImageEntry, ...] = ()
        self._shown: ImageEntry | None = None
        self._pixmap: QPixmap | None = None
        self._following = True
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._pending: tuple[ImageEntry, Future[ReadImage]] | None = None
        self._failed: ImageEntry | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        self._list = QListWidget()
        self._list.setMinimumWidth(220)
        self._list.currentItemChanged.connect(self._on_current_item_changed)
        splitter.addWidget(self._list)

        preview = QWidget()
        column = QVBoxLayout(preview)
        column.setContentsMargins(8, 0, 0, 0)
        column.setSpacing(4)

        header = QHBoxLayout()
        self._title = QLabel()
        font = self._title.font()
        font.setBold(True)
        self._title.setFont(font)
        header.addWidget(self._title)
        self._path_label = QLabel()
        self._path_label.setStyleSheet(f"color: {MUTED_COLOR};")
        header.addWidget(self._path_label)
        header.addStretch()
        self._size_label = QLabel()
        self._size_label.setStyleSheet(f"color: {MUTED_COLOR};")
        header.addWidget(self._size_label)
        column.addLayout(header)

        self._canvas = QLabel()
        self._canvas.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._canvas.setStyleSheet(CANVAS_STYLE)
        self._canvas.setMinimumSize(QSize(120, 80))
        self._canvas.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        column.addWidget(self._canvas, 1)

        buttons = QHBoxLayout()
        self._previous_button = QPushButton("◀ Previous slice")
        self._previous_button.clicked.connect(self._on_previous_clicked)
        buttons.addWidget(self._previous_button)
        self._next_button = QPushButton("Next slice ▶")
        self._next_button.clicked.connect(self._on_next_clicked)
        buttons.addWidget(self._next_button)
        buttons.addStretch()
        self._open_button = QPushButton("Open folder")
        self._open_button.clicked.connect(self._on_open_clicked)
        buttons.addWidget(self._open_button)
        column.addLayout(buttons)

        splitter.addWidget(preview)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 1000])

        self._load_timer = QTimer(self)
        self._load_timer.setInterval(_LOAD_CHECK_MS)
        self._load_timer.timeout.connect(self._on_load_check)

        self._show_nothing(NO_IMAGES_TEXT)

    @property
    def image_list(self) -> QListWidget:
        """The list of images, with a header row per source."""
        return self._list

    @property
    def canvas(self) -> QLabel:
        """The label the selected image is drawn in."""
        return self._canvas

    @property
    def previous_button(self) -> QPushButton:
        """Steps to the previous slice."""
        return self._previous_button

    @property
    def next_button(self) -> QPushButton:
        """Steps to the next slice."""
        return self._next_button

    @property
    def open_button(self) -> QPushButton:
        """Opens the folder of the shown image."""
        return self._open_button

    @property
    def shown(self) -> ImageEntry | None:
        """The image selected, whether or not it has been read yet."""
        return self._shown

    @property
    def shown_pixmap(self) -> QPixmap | None:
        """The selected image as read, unscaled; None until it is read."""
        return self._pixmap

    @property
    def following(self) -> bool:
        """Whether the newest image is selected as it appears."""
        return self._following

    def set_workflow_dir(self, workflow_dir: Path) -> None:
        """
        Show paths relative to another workflow directory.

        Args:
            workflow_dir: The new workflow directory.
        """
        self._workflow_dir = workflow_dir

    def set_slice_steps(self, previous: bool, next_: bool) -> None:
        """
        Enable the slice buttons.

        Args:
            previous: Whether there is a previous slice.
            next_: Whether there is a next slice.
        """
        self._previous_button.setEnabled(previous)
        self._next_button.setEnabled(next_)

    def show_images(self, entries: Sequence[ImageEntry], follow: bool) -> None:
        """
        List the images of a slice, and select one.

        Does nothing if the images are unchanged, except retrying an image
        that could not be read (e.g. it was still being written).

        Args:
            entries: The images, grouped by source in source order, oldest
                first within a source.
            follow: Whether the newest image may be selected as it appears
                (the slice shown follows the workflow).
        """
        entries = tuple(entries)
        if entries == self._entries:
            if self._failed is not None and self._failed == self._shown:
                self._start_reading(self._failed)
            return

        self._entries = entries
        target = self._target(follow)
        self._rebuild_list(target)
        if target is None:
            self._show_nothing(NOTHING_SELECTED_TEXT if entries else NO_IMAGES_TEXT)
        elif target != self._shown:
            self._select(target)

    def _target(self, follow: bool) -> ImageEntry | None:
        """The image to select among the new entries."""
        if not self._entries:
            return None
        if follow and self._following:
            return self._newest()
        if self._shown is not None:
            identity = _identity(self._shown)
            for entry in self._entries:
                if _identity(entry) == identity:
                    return entry
        return None

    def _newest(self) -> ImageEntry | None:
        return max(self._entries, key=lambda e: e.modified_ns, default=None)

    def _rebuild_list(self, target: ImageEntry | None) -> None:
        self._list.blockSignals(True)
        self._list.clear()
        current_source: str | None = None
        for entry in self._entries:
            if entry.source != current_source:
                current_source = entry.source
                header = QListWidgetItem(entry.source)
                font = QFont()
                font.setBold(True)
                header.setFont(font)
                header.setForeground(QColor(MUTED_COLOR))
                header.setFlags(Qt.ItemFlag.NoItemFlags)
                self._list.addItem(header)
            item = QListWidgetItem(f"   {_entry_label(entry)}")
            item.setData(_ENTRY_ROLE, entry)
            item.setToolTip(str(entry.path))
            self._list.addItem(item)
            if entry == target:
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)

    def _on_current_item_changed(
        self, current: QListWidgetItem | None, _: QListWidgetItem | None
    ) -> None:
        entry = current.data(_ENTRY_ROLE) if current is not None else None
        if not isinstance(entry, ImageEntry):
            return
        # the user chose: follow again only from the newest image
        self._following = entry == self._newest()
        self._select(entry)

    def _select(self, entry: ImageEntry) -> None:
        self._shown = entry
        self._title.setText(f"{entry.source} · {_entry_label(entry)}")
        self._path_label.setText(self._relative(entry.path))
        self._open_button.setEnabled(True)
        self._start_reading(entry)

    def _start_reading(self, entry: ImageEntry) -> None:
        self._failed = None
        self._pixmap = None
        self._size_label.clear()
        self._canvas.clear()
        self._canvas.setText(LOADING_TEXT)
        future = self._executor.submit(read_image, entry.path)
        self._pending = (entry, future)
        self._load_timer.start()

    def _on_load_check(self) -> None:
        if self._pending is None:
            self._load_timer.stop()
            return
        entry, future = self._pending
        if not future.done():
            return
        self._pending = None
        self._load_timer.stop()
        # another image was selected meanwhile; its own read is pending
        if entry != self._shown:
            return
        try:
            image = future.result()
        except ImageReadError as e:
            self._failed = entry
            self._canvas.setText(f"Cannot show this image yet.\n{e}")
            return
        self._pixmap = QPixmap.fromImage(_qimage(image))
        self._size_label.setText(_size_text(image))
        self._draw()

    def _show_nothing(self, text: str) -> None:
        self._shown = None
        self._pixmap = None
        self._failed = None
        self._pending = None
        self._load_timer.stop()
        self._title.clear()
        self._path_label.clear()
        self._size_label.clear()
        self._canvas.clear()
        self._canvas.setText(text)
        self._open_button.setEnabled(False)

    def _draw(self) -> None:
        if self._pixmap is None:
            return
        self._canvas.setPixmap(
            self._pixmap.scaled(
                self._canvas.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """Fit the image to the new size."""
        super().resizeEvent(a0)
        self._draw()

    def _relative(self, path: Path) -> str:
        try:
            return str(path.relative_to(self._workflow_dir))
        except ValueError:
            return str(path)

    def _on_previous_clicked(self) -> None:
        self.slice_step_requested.emit(-1)

    def _on_next_clicked(self) -> None:
        self.slice_step_requested.emit(1)

    def _on_open_clicked(self) -> None:
        if self._shown is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._shown.path.parent)))
