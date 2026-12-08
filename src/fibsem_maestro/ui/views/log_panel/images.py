# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Finding the images a source stored for a slice, and reading them for display."""

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image as PilImage
from PIL import UnidentifiedImageError
from tifffile import TiffFile, TiffFileError

if TYPE_CHECKING:
    from pathlib import Path

IMAGE_SUFFIXES = frozenset({".png", ".tif", ".tiff"})
"""Suffixes of the files shown, lower case."""

FRAMES_DIRECTORY = "frames"
"""Directory of a source holding its frames, one `slice_NNNN.tif` per slice."""

FRAME_KEY = "frame"
"""Key and label of a source's frame, the same for every slice."""

MAX_SIDE_PX = 2048
"""Longest side of an image as read for display; larger images are subsampled."""

CONTRAST_PERCENTILES = (0.5, 99.5)
"""Percentiles mapped to black and white when a deeper image is shown in 8 bits."""


class ImageReadError(Exception):
    """An image file cannot be read, e.g. because it is still being written."""


@dataclass(frozen=True)
class ImageEntry:
    """
    One image a source stored for a slice.

    Attributes:
        source: The source (an action name or the workflow).
        path: The image file.
        key: What the image is, the same for every slice: `FRAME_KEY` for the
            frame, else the file name.
        modified_ns: Modification time of the file, in nanoseconds.
    """

    source: str
    path: Path
    key: str
    modified_ns: int


@dataclass(frozen=True)
class ReadImage:
    """
    An image as read for display.

    Attributes:
        pixels: 8-bit pixels, C-contiguous: height × width (grayscale),
            height × width × 3 (RGB) or height × width × 4 (RGBA); subsampled
            if the image is larger than `MAX_SIDE_PX`.
        width: Width of the stored image, in pixels.
        height: Height of the stored image, in pixels.
        bits: Bits per sample of the stored image.
        pixel_size_nm: Pixel size in nanometres, if the file records it.
    """

    pixels: np.ndarray[Any, Any]
    width: int
    height: int
    bits: int
    pixel_size_nm: float | None


def find_images(source_dir: Path, source: str, slice_index: int) -> list[ImageEntry]:
    """
    Find the images a source stored for a slice.

    These are the image files in the slice's directory
    (`slice_NNNN/`, e.g. plots and templates) and the frame
    (`frames/slice_NNNN.tif`).

    Args:
        source_dir: The source's directory.
        source: The source's name.
        slice_index: The slice.

    Returns:
        The images, oldest first; empty if there are none.
    """
    stem = f"slice_{slice_index:04d}"
    candidates: list[tuple[Path, str]] = []

    slice_dir = source_dir / stem
    if slice_dir.is_dir():
        candidates.extend(
            (path, path.name)
            for path in slice_dir.iterdir()
            if path.suffix.lower() in IMAGE_SUFFIXES
        )
    candidates.append((source_dir / FRAMES_DIRECTORY / f"{stem}.tif", FRAME_KEY))

    entries: list[ImageEntry] = []
    for path, key in candidates:
        try:
            stat = path.stat()
        # absent, or removed since it was listed
        except OSError:
            continue
        if path.is_file():
            entries.append(ImageEntry(source, path, key, stat.st_mtime_ns))
    entries.sort(key=lambda entry: (entry.modified_ns, entry.key))
    return entries


def read_image(path: Path, max_side: int = MAX_SIDE_PX) -> ReadImage:
    """
    Read an image file for display.

    TIFF files are read with tifffile. Grayscale images deeper than 8 bits are
    mapped to 8 bits between the `CONTRAST_PERCENTILES`. The pixel size is
    taken from FIBSEM Maestro's ImageJ metadata or the microscope's metadata.

    Args:
        path: A PNG or TIFF file.
        max_side: Longest side of the returned pixels; larger images are
            subsampled by a whole factor.

    Returns:
        The image.

    Raises:
        ImageReadError: If the file cannot be read, e.g. it is still being
            written, or holds no image this function can show.
    """
    try:
        if path.suffix.lower() in {".tif", ".tiff"}:
            with TiffFile(path) as tiff:
                data = tiff.pages.first.asarray()
                pixel_size = _tiff_pixel_size_nm(tiff)
        else:
            with PilImage.open(path) as image:
                data = np.asarray(image)
            pixel_size = None
    except (OSError, ValueError, TiffFileError, UnidentifiedImageError) as e:
        raise ImageReadError(f"Cannot read {path.name}: {e}") from e

    data = _as_planes(data, path)
    height, width = data.shape[:2]
    bits = data.dtype.itemsize * 8

    step = max(1, math.ceil(max(height, width) / max_side))
    pixels = _to_8bit(data[::step, ::step])
    return ReadImage(np.ascontiguousarray(pixels), width, height, bits, pixel_size)


def _as_planes(data: np.ndarray[Any, Any], path: Path) -> np.ndarray[Any, Any]:
    """The image as height × width, or height × width × 3 or 4 samples."""
    if data.ndim == 2:
        return data
    if data.ndim == 3 and data.shape[2] in (3, 4):
        return data
    if data.ndim == 3 and data.shape[2] in (1, 2):
        # grayscale, possibly with alpha
        return data[:, :, 0]
    raise ImageReadError(f"Cannot show {path.name}: unsupported shape {data.shape}.")


def _to_8bit(data: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """8-bit pixels: kept if already 8-bit, else stretched (gray) or scaled (colour)."""
    if data.dtype == np.uint8:
        return data
    if data.dtype == np.bool_:
        return data.astype(np.uint8) * 255
    if data.ndim == 3:
        # colour deeper than 8 bits: keep the relations between the channels
        top = float(np.iinfo(data.dtype).max) if data.dtype.kind in "ui" else 1.0
        return np.clip(data / top * 255.0, 0, 255).astype(np.uint8)

    values = data.astype(np.float64)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros(data.shape, np.uint8)
    low, high = np.percentile(finite, CONTRAST_PERCENTILES)
    if high <= low:
        return np.full(data.shape, 128, np.uint8)
    scaled = (np.nan_to_num(values, nan=low) - low) / (high - low) * 255.0
    return np.clip(scaled, 0, 255).astype(np.uint8)


def _tiff_pixel_size_nm(tiff: TiffFile) -> float | None:
    """The pixel size a TIFF records, in nanometres, or None."""
    # written by FIBSEM Maestro, in nm
    if (imagej := tiff.imagej_metadata) is not None:
        size = imagej.get("pixel_size")
        if isinstance(size, int | float) and size > 0:
            return float(size)

    # written by the microscope, in m
    if (fei := tiff.fei_metadata) is not None:
        scan = fei.get("Scan")
        size = scan.get("PixelWidth") if isinstance(scan, dict) else None
        if isinstance(size, int | float) and size > 0:
            return float(size) * 1e9
    return None
