# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The image side of the bottom panel: finding and reading images, and browsing them."""

import os
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import pytest
import tifffile
from PIL import Image as PilImage
from PyQt6.QtGui import QDesktopServices

from fibsem_maestro.ui.views.log_panel.images import (
    FRAME_KEY,
    ImageReadError,
    find_images,
    read_image,
)
from fibsem_maestro.ui.views.log_panel.reader import WORKFLOW_SOURCE, LogReader

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

    from fibsem_maestro.ui.composition import Composition
    from fibsem_maestro.ui.views.log_panel.image_browser import ImageBrowser
    from fibsem_maestro.ui.views.log_panel.view import LogPanel

POLL_TIMEOUT_MS = 5_000
"""Comfortably more than the panel's one-second poll."""


def write_tif(path: Path, data: np.ndarray, pixel_size: float | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if pixel_size is None:
        tifffile.imwrite(path, data)
    else:
        tifffile.imwrite(path, data, imagej=True, metadata={"pixel_size": pixel_size})
    return path


def write_png(path: Path, size: int = 8) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    PilImage.new("RGBA", (size, size), (10, 20, 30, 255)).save(path)
    return path


def set_age(path: Path, seconds: int) -> None:
    """Make `path` older the larger `seconds` is."""
    stamp = 1_700_000_000 - seconds
    os.utime(path, (stamp, stamp))


GRAY = np.arange(64, dtype=np.uint8).reshape(8, 8)


# ------------------------------------------------------------- finding images


def test_find_images_lists_the_slice_images_and_the_frame_oldest_first(
    tmp_path: Path,
) -> None:
    source_dir = tmp_path / "imaging"
    plot = write_png(source_dir / "slice_0003" / "sweep_1.png")
    template = write_tif(source_dir / "slice_0003" / "template_0.tif", GRAY)
    frame = write_tif(source_dir / "frames" / "slice_0003.tif", GRAY)
    (source_dir / "slice_0003" / "run.log").write_text("not an image")
    write_png(source_dir / "slice_0004" / "sweep_1.png")
    write_tif(source_dir / "frames" / "slice_0004.tif", GRAY)
    set_age(frame, 30)
    set_age(template, 20)
    set_age(plot, 10)

    entries = find_images(source_dir, "imaging", 3)

    assert [e.path for e in entries] == [frame, template, plot]
    assert [e.key for e in entries] == [FRAME_KEY, "template_0.tif", "sweep_1.png"]
    assert {e.source for e in entries} == {"imaging"}


def test_find_images_names_every_frame_alike(tmp_path: Path) -> None:
    source_dir = tmp_path / "imaging"
    for index in (1, 2):
        write_tif(source_dir / "frames" / f"slice_{index:04d}.tif", GRAY)

    keys = [find_images(source_dir, "imaging", i)[0].key for i in (1, 2)]

    assert keys == [FRAME_KEY, FRAME_KEY]


def test_find_images_of_a_slice_without_images_is_empty(tmp_path: Path) -> None:
    assert find_images(tmp_path / "missing", "missing", 0) == []


# -------------------------------------------------------------- reading images


def test_read_image_stretches_a_deep_grayscale_image_and_reads_its_pixel_size(
    tmp_path: Path,
) -> None:
    data = np.linspace(1000, 3000, 100 * 100).reshape(100, 100).astype(np.uint16)
    path = write_tif(tmp_path / "frame.tif", data, pixel_size=2.5)

    image = read_image(path)

    assert image.pixels.dtype == np.uint8
    assert (image.width, image.height, image.bits) == (100, 100, 16)
    assert image.pixel_size_nm == pytest.approx(2.5)
    # the darkest and brightest values span the 8-bit range, in order
    pixels = image.pixels.ravel().astype(int)
    assert (pixels[0], pixels[-1]) == (0, 255)
    assert np.all(np.diff(pixels) >= 0)


def test_read_image_keeps_an_8bit_image_as_it_is(tmp_path: Path) -> None:
    image = read_image(write_tif(tmp_path / "template.tif", GRAY))

    assert np.array_equal(image.pixels, GRAY)
    assert image.pixel_size_nm is None


def test_read_image_reads_a_colour_png(tmp_path: Path) -> None:
    image = read_image(write_png(tmp_path / "plot.png"))

    assert image.pixels.shape == (8, 8, 4)
    assert image.bits == 8


def test_read_image_subsamples_a_large_image_and_reports_its_full_size(
    tmp_path: Path,
) -> None:
    path = write_tif(tmp_path / "large.tif", np.zeros((300, 5000), np.uint8))

    image = read_image(path, max_side=1000)

    assert max(image.pixels.shape) <= 1000
    assert (image.width, image.height) == (5000, 300)


def test_read_image_of_an_incomplete_file_fails(tmp_path: Path) -> None:
    path = write_tif(tmp_path / "frame.tif", np.zeros((64, 64), np.uint16))
    # as if it were still being written
    path.write_bytes(path.read_bytes()[:40])

    with pytest.raises(ImageReadError):
        read_image(path)


# ----------------------------------------------------------------- the panel


def source_dir(app: Composition, source: str) -> Path:
    return LogReader(app.session.workflow_dir).source_dir(source)


def show_images(panel: LogPanel) -> ImageBrowser:
    panel.images_button.click()
    return panel.image_browser


def listed(browser: ImageBrowser) -> list[str]:
    widget = browser.image_list
    return [
        item.text().strip()
        for i in range(widget.count())
        if (item := widget.item(i)) is not None
    ]


def shown_key(browser: ImageBrowser) -> str | None:
    return browser.shown.key if browser.shown is not None else None


def read_done(browser: ImageBrowser) -> bool:
    return browser.shown_pixmap is not None


def test_log_panel_switches_between_logs_and_images(app: Composition) -> None:
    panel = app.window.log_panel
    assert not panel.showing_images

    panel.images_button.click()
    assert panel.showing_images
    # the level filters log lines only
    assert panel.level_combo.isHidden()

    panel.logs_button.click()
    assert not panel.showing_images
    assert not panel.level_combo.isHidden()


def test_image_browser_lists_the_images_by_source_and_shows_the_newest(
    qtbot: QtBot, app: Composition
) -> None:
    app.commands.add_action("imaging", "a")
    older = write_tif(source_dir(app, "a") / "frames" / "slice_0000.tif", GRAY)
    set_age(older, 10)
    write_png(source_dir(app, WORKFLOW_SOURCE) / "slice_0000" / "overview.png")

    browser = show_images(app.window.log_panel)

    assert listed(browser) == ["a", "frame", WORKFLOW_SOURCE, "overview.png"]
    assert shown_key(browser) == "overview.png"
    qtbot.waitUntil(lambda: read_done(browser), timeout=POLL_TIMEOUT_MS)


def test_image_browser_follows_new_images_until_an_older_one_is_chosen(
    qtbot: QtBot, app: Composition
) -> None:
    app.commands.add_action("imaging", "a")
    slice_dir = source_dir(app, "a") / "slice_0000"
    set_age(write_png(slice_dir / "first.png"), 20)
    browser = show_images(app.window.log_panel)
    assert shown_key(browser) == "first.png"

    set_age(write_png(slice_dir / "second.png"), 10)
    qtbot.waitUntil(lambda: shown_key(browser) == "second.png", timeout=POLL_TIMEOUT_MS)

    # choosing an older image stops following
    browser.image_list.setCurrentRow(listed(browser).index("first.png"))
    assert not browser.following
    write_png(slice_dir / "third.png")
    qtbot.waitUntil(lambda: "third.png" in listed(browser), timeout=POLL_TIMEOUT_MS)
    assert shown_key(browser) == "first.png"

    # choosing the newest follows again
    browser.image_list.setCurrentRow(listed(browser).index("third.png"))
    assert browser.following


def test_image_browser_steps_through_slices_keeping_the_image(
    qtbot: QtBot, app: Composition
) -> None:
    app.commands.add_action("imaging", "a")
    for index in (1, 2):
        slice_dir = source_dir(app, "a") / f"slice_{index:04d}"
        set_age(
            write_tif(source_dir(app, "a") / "frames" / f"slice_{index:04d}.tif", GRAY),
            20,
        )
        set_age(write_png(slice_dir / "sweep_1.png"), 10)
    panel = app.window.log_panel
    qtbot.waitUntil(
        lambda: panel.slice_combo.findText("2") >= 0, timeout=POLL_TIMEOUT_MS
    )
    browser = show_images(panel)
    panel.slice_combo.setCurrentText("1")
    browser.image_list.setCurrentRow(listed(browser).index("frame"))

    browser.next_button.click()

    assert panel.slice_combo.currentText() == "2"
    assert shown_key(browser) == FRAME_KEY
    assert browser.shown is not None and browser.shown.path.name == "slice_0002.tif"
    assert not browser.next_button.isEnabled()

    browser.previous_button.click()
    assert panel.slice_combo.currentText() == "1"
    assert shown_key(browser) == FRAME_KEY


def test_image_browser_retries_an_image_that_could_not_be_read(
    qtbot: QtBot, app: Composition
) -> None:
    app.commands.add_action("imaging", "a")
    path = source_dir(app, "a") / "frames" / "slice_0000.tif"
    write_tif(path, GRAY)
    complete = path.read_bytes()
    # still being written when listed
    path.write_bytes(complete[:40])
    stamp = path.stat().st_mtime_ns
    browser = show_images(app.window.log_panel)
    qtbot.waitUntil(lambda: "Cannot" in browser.canvas.text(), timeout=POLL_TIMEOUT_MS)

    # finished, with the same time stamp: only a retry can show it
    path.write_bytes(complete)
    os.utime(path, ns=(stamp, stamp))

    qtbot.waitUntil(lambda: read_done(browser), timeout=POLL_TIMEOUT_MS)


def test_image_browser_opens_the_folder_of_the_image(
    app: Composition, monkeypatch: pytest.MonkeyPatch
) -> None:
    app.commands.add_action("imaging", "a")
    path = write_png(source_dir(app, "a") / "slice_0000" / "plot.png")
    opened: list[str] = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())
    )
    browser = show_images(app.window.log_panel)

    browser.open_button.click()

    # Qt gives the path with forward slashes on Windows
    assert [Path(folder) for folder in opened] == [path.parent]


def test_image_browser_without_images_offers_no_folder(app: Composition) -> None:
    app.commands.add_action("imaging", "a")

    browser = show_images(app.window.log_panel)

    assert listed(browser) == []
    assert not browser.open_button.isEnabled()
