"""
Measure the timing behind line-mode autofocus on the instrument.

Run it with the Python of the FIBSEM Maestro installation on the microscope PC:

    <maestro venv>/Scripts/python line_timing.py --ip localhost

Before running:
    - In the microscope UI, select the electron beam (quad 1) with a textured,
      focused area of the sample, and pause the live scan.
    - Set the imaging you use for line focus (resolution, dwell time, line
      integration, reduced area if any). A frame time of 2-10 s works best.

The script never moves the stage. It blanks and unblanks the electron beam,
briefly zeroes detector contrast and brightness (restored afterwards), and
changes the working distance by `--wd-step-um` (restored afterwards).

It measures:
    0. how long each Maestro beam call takes (no scanning);
    1. the real line time, and where blank/unblank edges land, from a frame
       with blank pulses;
    2. when a working-distance change shows up in the image, from a frame
       with the focus switched back and forth.

Results are printed and saved to `--out` (TIFF frames, a JSON file with all
timestamps, and PNG plots if matplotlib is available). Send the folder back.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import tifffile
from scipy.ndimage import median_filter

from fibsem_maestro.logging.text.memory import MemoryTextLogger
from fibsem_maestro.microscope.microscope import Microscope
from fibsem_maestro.settings.microscope_settings import MicroscopeSettings

if TYPE_CHECKING:
    from collections.abc import Callable


class CallLog:
    """Times calls relative to a common origin (perf_counter)."""

    def __init__(self) -> None:
        self.origin = time.perf_counter()
        self.calls: list[dict[str, Any]] = []

    def now(self) -> float:
        return (time.perf_counter() - self.origin) * 1000.0  # ms

    def call(self, kind: str, fn: Callable[[], Any], **extra: Any) -> Any:
        start = self.now()
        result = fn()
        self.calls.append(
            {"kind": kind, "start_ms": start, "end_ms": self.now(), **extra}
        )
        return result

    def sleep(self, seconds: float) -> None:
        start = self.now()
        time.sleep(seconds)
        self.calls.append({"kind": "sleep", "start_ms": start, "end_ms": self.now()})


def bands(
    values: np.ndarray, low_is: str, high_is: str
) -> tuple[list[tuple[str, int, int]], float]:
    """Runs of rows below/above the midpoint between the 2nd and 98th percentile."""
    lo, hi = np.percentile(values, 2), np.percentile(values, 98)
    threshold = lo + 0.5 * (hi - lo)
    labels = np.where(values < threshold, low_is, high_is)
    runs: list[tuple[str, int, int]] = []
    start = 0
    for row in range(1, len(labels) + 1):
        if row == len(labels) or labels[row] != labels[start]:
            runs.append((str(labels[start]), start, row - 1))
            start = row
    return runs, float(threshold)


def row_sharpness(image: np.ndarray) -> np.ndarray:
    """Variance of the horizontal differences of each row, smoothed over 5 rows."""
    raw = np.var(np.diff(image.astype(np.float64), axis=1), axis=1)
    return median_filter(raw, size=5, mode="nearest")


def time_calls(beam: Any, repeats: int) -> dict[str, dict[str, float]]:
    """Experiment 0: duration of each wrapper call, without scanning."""
    wd = beam.working_distance
    timings: dict[str, list[float]] = {}

    def timed(name: str, fn: Callable[[], Any]) -> None:
        start = time.perf_counter()
        fn()
        timings.setdefault(name, []).append((time.perf_counter() - start) * 1000.0)

    for _ in range(repeats):
        if hasattr(beam, "select_modality"):  # Autoscript only
            timed("select_modality", beam.select_modality)
        timed("get working_distance", lambda: beam.working_distance)
        timed(
            "set working_distance (same value)",
            lambda: setattr(beam, "working_distance", wd),
        )
        timed("blank", beam.blank)
        timed("unblank", beam.unblank)
        blanked = beam.total_blanked()
        timed("total_blanked enter", blanked.__enter__)
        timed("total_blanked exit", lambda b=blanked: b.__exit__(None, None, None))

    return {
        name: {
            "median_ms": statistics.median(values),
            "min_ms": min(values),
            "max_ms": max(values),
        }
        for name, values in timings.items()
    }


def blank_pulses(beam: Any, frame_s: float, log: CallLog) -> np.ndarray:
    """Experiment 1: bright and dark bands from blank-only pulses, then one total_blanked pulse."""
    bright, dark = 0.08 * frame_s, 0.05 * frame_s
    beam.unblank()
    log.call("start_acquisition", beam.start_acquisition)
    try:
        log.sleep(bright)
        for pulse in (1, 2):
            log.call("blank", beam.blank, pulse=pulse)
            log.sleep(dark)
            log.call("unblank", beam.unblank, pulse=pulse)
            log.sleep(bright)
        blanked = beam.total_blanked()
        log.call("total_blanked enter", blanked.__enter__, pulse=3)
        log.sleep(dark)
        log.call(
            "total_blanked exit", lambda: blanked.__exit__(None, None, None), pulse=3
        )
        log.sleep(bright)
        log.call("blank", beam.blank, pulse=4)
        log.call("stop_acquisition", beam.stop_acquisition)
    finally:
        beam.unblank()
    return np.asarray(beam.get_image(crop_to_scanning_area=True))


def focus_switching(
    beam: Any, frame_s: float, step_nm: float, changes: int, log: CallLog
) -> np.ndarray:
    """Experiment 2: switch the focus away and back, holding each for a fixed time."""
    hold = 0.08 * frame_s
    base = beam.working_distance
    beam.unblank()
    log.call("start_acquisition", beam.start_acquisition)
    try:
        log.sleep(hold)
        for change in range(changes):
            value = base + step_nm if change % 2 == 0 else base
            log.call(
                "set working_distance",
                lambda v=value: setattr(beam, "working_distance", v),
                change=change,
                defocused=change % 2 == 0,
            )
            log.sleep(hold)
        log.call("blank", beam.blank)
        log.call("stop_acquisition", beam.stop_acquisition)
    finally:
        beam.working_distance = base
        beam.unblank()
    return np.asarray(beam.get_image(crop_to_scanning_area=True))


def analyse_pulses(
    image: np.ndarray, log: CallLog, nominal_line_ms: float
) -> dict[str, Any]:
    means = image.astype(np.float64).mean(axis=1)
    runs, threshold = bands(means, "dark", "bright")
    calls = log.calls
    start = next(c for c in calls if c["kind"] == "start_acquisition")
    stop = next(c for c in calls if c["kind"] == "stop_acquisition")

    # dark bands that begin after row 0, in order: pulse 1, 2, 3 (total_blanked), 4 (blank + stop)
    dark = [(a, b) for kind, a, b in runs if kind == "dark" and a > 0]
    result: dict[str, Any] = {
        "row_runs": runs,
        "threshold": threshold,
        "dark_level_blank_only": None,
        "dark_level_total_blanked": None,
        "bright_level": float(np.median(means[means >= threshold])),
    }
    if len(dark) >= 2:
        blanks = [c for c in calls if c["kind"] == "blank"]
        unblanks = [c for c in calls if c["kind"] == "unblank"]
        # same call kind at both ends: the unknown delay inside the call cancels
        lt_blank = (blanks[1]["start_ms"] - blanks[0]["start_ms"]) / (
            dark[1][0] - dark[0][0]
        )
        lt_unblank = (unblanks[1]["start_ms"] - unblanks[0]["start_ms"]) / (
            dark[1][1] - dark[0][1]
        )
        result["line_time_ms_from_blank_edges"] = lt_blank
        result["line_time_ms_from_unblank_edges"] = lt_unblank
        result["line_overhead_factor"] = (
            statistics.mean([lt_blank, lt_unblank]) / nominal_line_ms
        )
        result["dark_level_blank_only"] = float(
            np.median(np.concatenate([means[a : b + 1] for a, b in dark[:2]]))
        )
        lt = statistics.mean([lt_blank, lt_unblank])
        # where the first row was scanned, if the first blank took effect at its call's end (upper bound)
        result["row0_after_start_call_ms_max"] = (
            blanks[0]["end_ms"] - dark[0][0] * lt - start["start_ms"]
        )
        result["row0_after_start_call_ms_min"] = (
            blanks[0]["start_ms"] - dark[0][0] * lt - start["end_ms"]
        )
        result["rows_scanned_until_stop_expected"] = (
            stop["start_ms"] - start["start_ms"]
        ) / lt
    if len(dark) >= 3:
        a, b = dark[2]
        result["dark_level_total_blanked"] = float(np.median(means[a : b + 1]))
    return result


def analyse_focus(
    image: np.ndarray, log: CallLog, line_ms: float | None
) -> dict[str, Any]:
    sharp = row_sharpness(image)
    runs, threshold = bands(sharp, "blurred", "sharp")
    result: dict[str, Any] = {"row_runs": runs, "threshold": threshold}
    calls = [c for c in log.calls if c["kind"] == "set working_distance"]
    blank = next(c for c in log.calls if c["kind"] == "blank")
    means = image.astype(np.float64).mean(axis=1)
    dark_rows = np.where(means < means.min() + 0.5 * (np.median(means) - means.min()))[
        0
    ]
    if line_ms is None or len(dark_rows) == 0:
        return result
    # anchor: the final blank edge; its row ~ the blank call
    blank_row = int(dark_rows[dark_rows > 0][0]) if np.any(dark_rows > 0) else None
    if blank_row is None:
        return result
    transitions = [b + 1 for (_, _, b) in runs[:-1]]
    rows = []

    def to_row(t: float) -> float:
        return blank_row - (blank["start_ms"] - t) / line_ms

    for c in calls:
        rows.append(
            {
                "change": c["change"],
                "call_rows": [to_row(c["start_ms"]), to_row(c["end_ms"])],
                "call_ms": c["end_ms"] - c["start_ms"],
            }
        )
    result["blank_anchor_row"] = blank_row
    result["blank_call_ms"] = blank["end_ms"] - blank["start_ms"]
    result["observed_transition_rows"] = transitions
    result["calls"] = rows
    return result


def plot(path: Path, image: np.ndarray, profile: np.ndarray, label: str) -> None:
    try:
        import matplotlib as mpl

        mpl.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return
    fig, (ax_img, ax_prof) = plt.subplots(
        1, 2, figsize=(12, 8), sharey=True, gridspec_kw={"width_ratios": [2, 1]}
    )
    ax_img.imshow(image, cmap="gray", aspect="auto")
    ax_img.set_ylabel("row")
    ax_prof.plot(profile, np.arange(len(profile)))
    ax_prof.set_xlabel(label)
    ax_prof.invert_yaxis()
    fig.tight_layout()
    fig.savefig(path, dpi=100)
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--ip", default="localhost", help="microscope server address")
    parser.add_argument(
        "--port", default="", help="microscope server port (empty: default)"
    )
    parser.add_argument(
        "--control", default="autoscript", help="microscope control (testing only)"
    )
    parser.add_argument(
        "--wd-step-um",
        type=float,
        default=20.0,
        help="defocus used in experiment 2, in um",
    )
    parser.add_argument(
        "--changes",
        type=int,
        default=6,
        help="working-distance changes in experiment 2",
    )
    parser.add_argument(
        "--repeats", type=int, default=10, help="repetitions in experiment 0"
    )
    parser.add_argument("--out", default="line_timing_out", help="output folder")
    parser.add_argument("--yes", action="store_true", help="do not ask before scanning")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    microscope = Microscope(
        MicroscopeSettings(control=args.control, ip_address=args.ip, port=args.port),
        MemoryTextLogger(lambda: 0),
    )
    beam = microscope.electron_beam

    resolution, area = beam.resolution, beam.scanning_area
    dwell_ns, li = beam.dwell_time, beam.line_integration
    width_px = resolution.width * area.width
    rows = round(resolution.height * area.height)
    nominal_line_ms = dwell_ns * width_px * li * 1e-6
    frame_s = rows * nominal_line_ms / 1000.0
    setup = {
        "resolution": str(resolution),
        "scanning_area": str(area),
        "dwell_ns": dwell_ns,
        "line_integration": li,
        "scanned_rows": rows,
        "nominal_line_ms": nominal_line_ms,
        "nominal_frame_s": frame_s,
        "working_distance_nm": beam.working_distance,
    }
    print("Imaging:", json.dumps(setup, indent=2))
    if frame_s < 1.0:
        print(
            "Warning: the nominal frame time is under 1 s; use a longer dwell or more rows if you can."
        )
    if (
        not args.yes
        and input(
            "Run the experiments (blanking, scanning, focus changes)? [y/N] "
        ).lower()
        != "y"
    ):
        return 1

    results: dict[str, Any] = {"setup": setup}

    print("\nExperiment 0: call durations (no scanning)")
    results["call_durations"] = time_calls(beam, args.repeats)
    for name, t in results["call_durations"].items():
        print(
            f"  {name:38s} median {t['median_ms']:7.1f} ms  (min {t['min_ms']:.1f}, max {t['max_ms']:.1f})"
            f"  = {t['median_ms'] / nominal_line_ms:5.1f} nominal lines"
        )

    print("\nExperiment 1: blank pulses")
    log1 = CallLog()
    image1 = blank_pulses(beam, frame_s, log1)
    tifffile.imwrite(out / "pulses.tif", image1)
    results["pulses"] = {
        "calls": log1.calls,
        **analyse_pulses(image1, log1, nominal_line_ms),
    }
    plot(out / "pulses.png", image1, image1.astype(float).mean(axis=1), "row mean")
    p = results["pulses"]
    print("  bands (kind, first row, last row):", [tuple(r) for r in p["row_runs"]])
    if "line_overhead_factor" in p:
        print(
            f"  real line time: {p['line_time_ms_from_blank_edges']:.3f} ms (blank edges), "
            f"{p['line_time_ms_from_unblank_edges']:.3f} ms (unblank edges); nominal {nominal_line_ms:.3f} ms"
        )
        print(f"  line overhead factor: {p['line_overhead_factor']:.3f}")
        print(
            f"  row levels: bright {p['bright_level']:.0f}, blank only {p['dark_level_blank_only']:.0f}, "
            f"total_blanked {p['dark_level_total_blanked']}"
        )
    else:
        print("  Could not find two dark bands; see pulses.png.")

    print("\nExperiment 2: focus switching")
    log2 = CallLog()
    image2 = focus_switching(
        beam, frame_s, args.wd_step_um * 1000.0, args.changes, log2
    )
    tifffile.imwrite(out / "focus.tif", image2)
    line_ms = None
    if "line_overhead_factor" in p:
        line_ms = statistics.mean(
            [p["line_time_ms_from_blank_edges"], p["line_time_ms_from_unblank_edges"]]
        )
    results["focus"] = {"calls": log2.calls, **analyse_focus(image2, log2, line_ms)}
    plot(out / "focus.png", image2, row_sharpness(image2), "row sharpness")
    f = results["focus"]
    print(
        "  sharp/blurred bands (kind, first row, last row):",
        [tuple(r) for r in f["row_runs"]],
    )
    for c in f.get("calls", []):
        print(
            f"  change {c['change']}: call took {c['call_ms']:.1f} ms, scanned rows "
            f"{c['call_rows'][0]:.0f}-{c['call_rows'][1]:.0f} (+/- {f['blank_call_ms'] / line_ms:.0f})"
        )
    print("  observed transitions at rows:", f.get("observed_transition_rows"))

    (out / "results.json").write_text(json.dumps(results, indent=2, default=str))
    print(f"\nSaved to {out.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
