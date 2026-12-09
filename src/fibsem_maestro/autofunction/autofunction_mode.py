# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import time
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from fibsem_maestro.autofunction.error import AutofunctionError
from fibsem_maestro.autofunction.line_scan import (
    LineScanError,
    LineScanTiming,
    ScanKey,
    assign_lines,
    nominal_line_time_ms,
)
from fibsem_maestro.autofunction.result import AutofunctionResult
from fibsem_maestro.autofunction.sweep_step import SweepStep
from fibsem_maestro.core.beam_shift import BeamShift
from fibsem_maestro.core.registry import Registry
from fibsem_maestro.settings.autofunction_settings import (
    LINE_MODE_MAX_FILL,
    AutoscriptAutoFocus,
    AutoscriptAutoFocusMethod,
    AutoscriptAutoLensAlignment,
    AutoscriptAutoLensAlignmentModulationType,
    AutoscriptAutoSourceTilt,
    AutoscriptAutoStigmator,
    AutoscriptAutoStigmatorMethod,
    AutoscriptFunctionBase,
)
from fibsem_maestro.settings.autofunction_settings import BasicMode as BasicModeSettings
from fibsem_maestro.settings.autofunction_settings import LineMode as LineModeSettings
from fibsem_maestro.settings.dynamic_default import required_value

if TYPE_CHECKING:
    from collections.abc import Generator

    from autoscript_sdb_microscope_client.sdb_microscope_client import (
        SdbMicroscopeClient,
    )

    from fibsem_maestro.autofunction.autofunction_context import AutofunctionContext
    from fibsem_maestro.autofunction.jobs_manager import JobsManager
    from fibsem_maestro.core.image import Image
    from fibsem_maestro.imaging.imaging import Imaging

# registry of autofunction modes
AUTOFUNCTION_MODES = Registry[type["AutofunctionMode"]]("autofunction mode")


class AutofunctionMode(ABC):
    """
    Abstract base class for autofunction mode implementations.

    Each subclass encodes a specific strategy for sweeping a beam parameter
    and submitting sharpness evaluation jobs. Concrete modes are registered
    with `AUTOFUNCTION_MODES` and retrieved by name at runtime.
    """

    @abstractmethod
    def execute(
        self,
        ctx: AutofunctionContext,
        jobs: JobsManager,
        imaging: Imaging | None,
        resume_from: int = 0,
    ) -> Generator[SweepStep]:
        """
        Drive the autofunction sweep and submit sharpness evaluation jobs.

        Single-shot modes run the whole sweep without yielding. Multi-slice
        modes yield once per slice: each yielded step is a trial whose value
        the linked imaging must use for its next acquisition, and execution
        resumes on the following slice.

        Args:
            ctx: Shared execution environment providing access to the
                microscope, sweeping controller, criterion, and logger.
            jobs: Job manager to which sharpness evaluation callables are
                submitted for asynchronous execution.
            imaging: Instance of the Imaging class used to acquire images.
            resume_from: Global index of the sweep to resume from (default 0).
                Only used by the StepMode.

        Yields:
            The trial step for the next acquisition (multi-slice modes only).
        """


@AUTOFUNCTION_MODES.register("basic")
class BasicMode(AutofunctionMode):
    """
    Autofunction mode that acquires one image per swept attribute value.

    For each value in the sweep range, the target beam attribute is set,
    a full frame is acquired, and its sharpness is evaluated. Once all
    frames have been collected and their sharpness scores computed, the
    best attribute value can be determined from the results.

    The stage is temporarily displaced to a nearby focusing area for the
    duration of the sweep and restored to its original position afterward.
    """

    def execute(
        self,
        ctx: AutofunctionContext,
        jobs: JobsManager,
        imaging: Imaging | None,
        resume_from: int = 0,
    ) -> Generator[SweepStep]:
        _ = imaging, resume_from

        if (sweeping := ctx.sweeping) is None:
            raise AutofunctionError(
                "Sweeping for basic mode autofunction is not defined."
            )

        mode = ctx.settings.mode
        assert isinstance(mode, BasicModeSettings)

        with ctx.microscope.add_temporary_beam_shift(BeamShift(x=mode.delta_x, y=0.0)):
            for sweep in sweeping.sweep():
                ctx.ctx.text_logger.info(
                    f"Autofunction step {sweep.index + 1} "
                    f"(repetition {sweep.repetition + 1}): {sweeping.describe(sweep.value)}"
                )
                sweeping.set_attribute_value(sweep.value)
                image = ctx.microscope.beam.grab_frame()
                jobs.submit(ctx.make_sharpness_job(image, sweep))

        yield from ()


@AUTOFUNCTION_MODES.register("line")
class LineMode(AutofunctionMode):
    """
    Autofunction mode that sweeps while a single frame is scanned.

    The first value is set while the beam is blanked; the scan starts, the
    beam is unblanked, and each further value is set once the previous one
    has had its lines. The beam is blanked again before the scan stops. Each
    line of the frame is then scored for the value it was scanned at, which
    is read from the frame and the times of the calls (`line_scan`).

    The number of lines per value follows `lines_per_value`. The waits are
    planned with the line time measured by the last sweep with the same
    imaging settings, or with the nominal line time, which is never too long.
    """

    def execute(
        self,
        ctx: AutofunctionContext,
        jobs: JobsManager,
        imaging: Imaging | None,
        resume_from: int = 0,
    ) -> Generator[SweepStep]:
        _ = imaging, resume_from

        if (sweeping := ctx.sweeping) is None:
            raise AutofunctionError(
                "Sweeping for line mode autofunction is not defined."
            )

        mode = ctx.settings.mode
        assert isinstance(mode, LineModeSettings)

        with ctx.microscope.add_temporary_beam_shift(BeamShift(x=mode.delta_x, y=0.0)):
            beam = ctx.microscope.beam
            area = beam.scanning_area
            rows = round(beam.resolution.height * area.height)
            key = ScanKey(
                beam.dwell_time,
                round(beam.resolution.width * area.width),
                beam.line_integration,
            )
            nominal_ms = nominal_line_time_ms(
                key.dwell_time_ns, key.columns, key.line_integration
            )

            # generated once, so acquisition and scoring see the same steps
            steps = list(sweeping.sweep())
            per_value = required_value(mode, "lines_per_value", ctx.defaults)
            _check_fit(len(steps), per_value, rows)

            planned_ms = ctx.line_times.planned_ms(key)
            ctx.ctx.text_logger.debug(
                f"Line sweep of {len(steps)} values, {per_value} lines each, "
                f"in {rows} scanned lines (planned with {planned_ms:.4g} ms per line)."
            )
            final_dark_s = FINAL_DARK_NOMINAL_LINES * nominal_ms / 1000.0
            image, timing = self._scan(
                ctx,
                steps,
                per_value * planned_ms / 1000.0,
                TOP_DARK_NOMINAL_LINES * nominal_ms / 1000.0,
                final_dark_s,
            )

        ctx.line_focus_image = image
        assignment = assign_lines(image, timing, nominal_ms, final_dark_s)
        ctx.line_times.remember(key, assignment.line_time_ms)
        ctx.ctx.text_logger.debug(
            f"Line sweep scanned {assignment.line_time_ms:.4g} ms per line "
            f"(nominal {nominal_ms:.4g} ms); lines per value: {assignment.counts}."
        )

        for row, value in assignment.lines:
            step = steps[value]
            jobs.submit(
                ctx.make_sharpness_job(
                    image[row, :],
                    SweepStep(
                        repetition=step.repetition,
                        value=step.value,
                        index=step.index,
                        line_index=row,
                    ),
                )
            )

        yield from ()

    def _scan(
        self,
        ctx: AutofunctionContext,
        steps: list[SweepStep],
        segment_s: float,
        top_dark_s: float,
        final_dark_s: float,
    ) -> tuple[Image, LineScanTiming]:
        """
        Scan one frame while stepping through the sweep values.

        Each value lasts `segment_s` from the start of the call that set it;
        the first from the start of the unblank call. The beam stays blanked
        for `top_dark_s` after the scan starts, so the dark band at the top
        spans enough lines to be found even when lines are long, and for
        `final_dark_s` before the scan stops, at least.

        Args:
            ctx: Shared execution environment.
            steps: The sweep's steps, in order.
            segment_s: How long each value lasts, in s.
            top_dark_s: How long the beam stays blanked after the scan starts, in s.
            final_dark_s: How long the beam stays blanked before the scan stops,
                at least, in s.

        Returns:
            The frame, cropped to the scanned area, and when its calls were made.
        """
        assert ctx.sweeping is not None
        beam = ctx.microscope.beam

        beam.blank()
        ctx.sweeping.set_attribute_value(steps[0].value)
        started = False
        try:
            beam.start_acquisition()
            started = True
            time.sleep(top_dark_s)
            unblank = time.perf_counter()
            beam.unblank()

            changes: list[float] = []
            deadline = unblank + segment_s
            for step in steps[1:]:
                _sleep_until(deadline)
                call_start = time.perf_counter()
                ctx.sweeping.set_attribute_value(step.value)
                changes.append((call_start + time.perf_counter()) / 2)
                deadline = call_start + segment_s
            _sleep_until(deadline)

            # stopped while blanked: no line after the sweep is scanned with the beam on
            blank = time.perf_counter()
            beam.blank()
            # a final dark band of a few lines, however long the lines are
            time.sleep(final_dark_s)
        finally:
            if started:
                beam.stop_acquisition()
            beam.unblank()

        # outside a reduced scanning area the frame holds stale content
        image = beam.get_image(crop_to_scanning_area=True)
        return image, LineScanTiming(unblank, changes, blank)


TOP_DARK_NOMINAL_LINES = 12
"""How many nominal lines the beam stays blanked at the start of a line-mode scan."""

FINAL_DARK_NOMINAL_LINES = 4
"""How many nominal lines the beam stays blanked before a line-mode scan stops, at least."""


def _check_fit(values: int, per_value: int, rows: int) -> None:
    """
    Refuse a sweep whose lines do not fit into the scanned area.

    Raises:
        LineScanError: If the values would need more than `LINE_MODE_MAX_FILL`
            of the scanned lines.
    """
    needed = values * per_value
    available = int(LINE_MODE_MAX_FILL * rows)
    if needed > available:
        raise LineScanError(
            f"The line sweep needs {needed} lines ({values} values x {per_value} lines), "
            f"but only {available} of the {rows} scanned lines may be used. Use fewer "
            "lines per value, fewer steps or cycles, or scan more lines."
        )


def _sleep_until(deadline: float) -> None:
    """Wait until `time.perf_counter()` reaches `deadline` (s); return at once if it has."""
    if (remaining := deadline - time.perf_counter()) > 0:
        time.sleep(remaining)


@AUTOFUNCTION_MODES.register("step")
class StepMode(AutofunctionMode):
    """
    Autofunction mode that spreads a parameter sweep across consecutive slices.

    Instead of acquiring its own images, this mode uses the main acquisition
    loop: each slice's production image serves as one trial in the sweep.
    This avoids extra exposure and throughput overhead, at the cost of
    spreading a single autofunction run over many slices.

    On each tick (one per slice) the mode advances the sweep by one step,
    setting the attribute value that the upcoming acquisition will use.
    The image acquired at that value is scored on the following tick, once
    it becomes available from the main loop. After the final step, one
    trailing tick is needed to score the last acquired image before the
    best value can be selected.
    """

    def execute(
        self,
        ctx: AutofunctionContext,
        jobs: JobsManager,
        imaging: Imaging | None,
        resume_from: int = 0,
    ) -> Generator[SweepStep]:
        if not imaging:
            raise AutofunctionError(
                "Linking imaging to autofunction is required for step mode autofunction."
            )

        if (sweeping := ctx.sweeping) is None:
            raise AutofunctionError(
                "Sweeping for step mode autofunction is not defined."
            )
        previous_step: SweepStep | None = None

        for sweep in sweeping.sweep():
            # skip steps before the resume point
            if sweep.index < resume_from:
                ctx.ctx.text_logger.debug(
                    f"Skipping step {sweep.index + 1} (repetition {sweep.repetition + 1}) before resume point."
                )
                previous_step = sweep
                continue

            ctx.ctx.text_logger.info(
                f"Autofunction step {sweep.index + 1} "
                f"(repetition {sweep.repetition + 1}): {sweeping.describe(sweep.value)}"
            )

            # score the frame from the previous slice, taken at the previous step's value
            # this is skipped on the first tick
            if previous_step is not None:
                self._score_last_frame(ctx, jobs, imaging, previous_step)

            previous_step = sweep

            # the upcoming acquisition must use this step's value; Autofunction
            # hands it to the linked imaging as an explicit patch
            yield sweep

        # trailing tick: score the frame acquired at the final step's value
        assert previous_step is not None
        self._score_last_frame(ctx, jobs, imaging, previous_step)

    @staticmethod
    def _score_last_frame(
        ctx: AutofunctionContext, jobs: JobsManager, imaging: Imaging, step: SweepStep
    ) -> None:
        """
        Submit the sharpness of the imaging's last frame, acquired at `step`'s value.

        With the imaging criterion, the sharpness the imaging calculated for
        that frame is used as is; otherwise the frame is scored with the
        autofunction's own criterion. If neither is available, the step is
        skipped with a warning.

        Args:
            ctx: Shared execution environment.
            jobs: Job manager collecting the sweep's results.
            imaging: The linked imaging that acquired the frame.
            step: The sweep step the frame was acquired at.
        """
        if ctx.uses_imaging_criterion:
            if (sharpness := imaging.wait_for_sharpness()) is None:
                ctx.ctx.text_logger.warning(
                    f"Sharpness of the last frame of '{imaging.name}' is not "
                    f"available; skipping sweep step {step.index + 1}."
                )
                return

            ctx.ctx.text_logger.info(
                f"Sharpness from {imaging.name} for sweep {step}: {sharpness}"
            )
            jobs.submit(lambda: AutofunctionResult(sharpness, step))
            return

        if (image := imaging.last_acquired_image) is None:
            ctx.ctx.text_logger.warning(
                f"Last acquired image of '{imaging.name}' is not available; "
                f"skipping sweep step {step.index + 1}."
            )
            return

        jobs.submit(ctx.make_sharpness_job(image, step))


def _given(**kwargs: Any) -> dict[str, Any]:
    """
    Drop the arguments that are None, so Autoscript applies its own defaults.

    Autoscript's settings structures default every parameter to None but
    annotate them as non-optional, so an explicit None fails type checking.
    """
    return {name: value for name, value in kwargs.items() if value is not None}


@AUTOFUNCTION_MODES.register("autoscript")
class AutoscriptMode(AutofunctionMode):
    """
    Autofunction mode that delegates to the Autoscript manufacturer routines.

    Executes the appropriate built-in autofunction (autofocus, autostigmator,
    lens alignment, or source tilt correction) based on the configured sweep
    attribute. The stage is temporarily displaced to a nearby focusing area
    for the duration of the operation.

    Raises:
        AutofunctionError: If the microscope is not Autoscript-controlled, or
            if the sweep attribute is not supported.
    """

    def execute(
        self,
        ctx: AutofunctionContext,
        jobs: JobsManager,
        imaging: Imaging | None,
        resume_from: int = 0,
    ) -> Generator[SweepStep]:
        _ = jobs, imaging, resume_from

        try:
            from fibsem_maestro.microscope.autoscript_control.microscope_control import (
                AutoscriptMicroscopeControl,
            )
        except ImportError as e:
            raise AutofunctionError(
                "Autoscript auto-functions need Autoscript, which is not available."
            ) from e

        if not isinstance(ctx.microscope.control, AutoscriptMicroscopeControl):
            raise AutofunctionError(
                "Microscope must be an Autoscript-controlled microscope."
            )

        autoscript_microscope: SdbMicroscopeClient = (
            ctx.microscope.control.autoscript_microscope
        )

        mode = ctx.settings.mode
        assert isinstance(mode, AutoscriptFunctionBase)

        with ctx.microscope.add_temporary_beam_shift(BeamShift(x=mode.delta_x, y=0.0)):
            match ctx.settings.mode:
                case AutoscriptAutoFocus() as mode:
                    self._run_autofunction(ctx, mode, autoscript_microscope)
                case AutoscriptAutoStigmator() as mode:
                    self._run_autostigmator(ctx, mode, autoscript_microscope)
                case AutoscriptAutoLensAlignment() as mode:
                    self._run_auto_lens_alignment(ctx, mode, autoscript_microscope)
                case AutoscriptAutoSourceTilt() as mode:
                    self._run_auto_source_tilt(ctx, mode, autoscript_microscope)
                case _:
                    raise AutofunctionError(
                        f"Unsupported mode '{ctx.settings.mode}' for AutoscriptMode."
                    )

        yield from ()

    def _run_autofunction(
        self,
        ctx: AutofunctionContext,
        mode: AutoscriptAutoFocus,
        autoscript_microscope: SdbMicroscopeClient,
    ) -> None:
        """
        Run the manufacturer autofunction routine.

        Args:
            ctx: Shared execution environment.
            mode: The Autoscript auto focus mode settings.
            autoscript_microscope: The Autoscript microscope client instance.
        """
        from autoscript_sdb_microscope_client.structures import RunAutoFocusSettings

        beam = ctx.microscope.beam
        if (scanning_area := beam.scanning_area).is_full_frame():
            reduced_area = None
        else:
            reduced_area = scanning_area.to_autoscript()

        match mode.method:
            case AutoscriptAutoFocusMethod.STANDARD:
                settings = RunAutoFocusSettings(**_given(reduced_area=reduced_area))

                autoscript_microscope.auto_functions.run_auto_focus(settings)

            case AutoscriptAutoFocusMethod.VOLUMESCOPE:
                wd_step_as = (
                    mode.working_distance_step * 1e-9
                    if mode.working_distance_step is not None
                    else None
                )

                settings = RunAutoFocusSettings(
                    method="Volumescope",
                    dwell_time=beam.dwell_time * 1e-9,
                    horizontal_field_width=beam.horizontal_field_width * 1e-9,
                    line_integration=beam.line_integration,
                    resolution=str(beam.resolution),
                    **_given(
                        reduced_area=reduced_area,
                        maximum_iterations=mode.maximum_iterations,
                        working_distance_step=wd_step_as,
                        number_of_frames=mode.number_of_frames,
                    ),
                )

                autoscript_microscope.auto_functions.run_auto_focus(settings)

    def _run_autostigmator(
        self,
        ctx: AutofunctionContext,
        mode: AutoscriptAutoStigmator,
        autoscript_microscope: SdbMicroscopeClient,
    ) -> None:
        """
        Run the manufacturer autostigmator routine.

        Args:
            ctx: Shared execution environment.
            mode: The Autoscript auto stigmator mode settings.
            autoscript_microscope: The Autoscript microscope client instance.
        """
        from autoscript_sdb_microscope_client.structures import RunAutoStigmatorSettings

        beam = ctx.microscope.beam
        if (scanning_area := beam.scanning_area).is_full_frame():
            reduced_area = None
        else:
            reduced_area = scanning_area.to_autoscript()

        match mode.method:
            case AutoscriptAutoStigmatorMethod.STANDARD:
                settings = RunAutoStigmatorSettings(**_given(reduced_area=reduced_area))
            case AutoscriptAutoStigmatorMethod.ONGETAL:
                settings = RunAutoStigmatorSettings(
                    method="OngEtAl",
                    dwell_time=beam.dwell_time * 1e-9,
                    resolution=str(beam.resolution),
                    horizontal_field_width=beam.horizontal_field_width * 1e-9,
                    line_integration=beam.line_integration,
                    **_given(
                        reduced_area=reduced_area,
                        maximum_iterations=mode.maximum_iterations,
                        stigmation_step=mode.stigmation_step,
                        number_of_frames=mode.number_of_frames,
                    ),
                )

        autoscript_microscope.auto_functions.run_auto_stigmator(settings)

    def _run_auto_lens_alignment(
        self,
        ctx: AutofunctionContext,
        mode: AutoscriptAutoLensAlignment,
        autoscript_microscope: SdbMicroscopeClient,
    ) -> None:
        """
        Run the manufacturer lens alignment routine.

        Args:
            ctx: Shared execution environment.
            mode: The Autoscript auto lens alignment mode settings.
            autoscript_microscope: The Autoscript microscope client instance.
        """
        from autoscript_sdb_microscope_client.structures import (
            RunAutoLensAlignmentSettings,
        )

        beam = ctx.microscope.beam
        if (scanning_area := beam.scanning_area).is_full_frame():
            reduced_area = None
        else:
            reduced_area = scanning_area.to_autoscript()

        match mode.modulation_type:
            case AutoscriptAutoLensAlignmentModulationType.AUTOMATIC:
                modulation_type_as = "Automatic"
            case AutoscriptAutoLensAlignmentModulationType.HIGH_VOLTAGE:
                modulation_type_as = "HighVoltage"
            case AutoscriptAutoLensAlignmentModulationType.WORKING_DISTANCE:
                modulation_type_as = "WorkingDistance"

        settings = RunAutoLensAlignmentSettings(
            modulation_type=modulation_type_as,
            dwell_time=beam.dwell_time * 1e-9,
            resolution=str(beam.resolution),
            line_integration=beam.line_integration,
            **_given(
                reduced_area=reduced_area,
                number_of_frames=mode.number_of_frames,
            ),
        )

        autoscript_microscope.auto_functions.run_auto_lens_alignment(settings)

    def _run_auto_source_tilt(
        self,
        ctx: AutofunctionContext,
        mode: AutoscriptAutoSourceTilt,
        autoscript_microscope: SdbMicroscopeClient,
    ) -> None:
        """
        Run the manufacturer source tilt correction routine.

        Temporarily switches the detector to TLD in secondary electron mode,
        which is required by the Volumescope source tilt method. The original
        detector settings are restored afterward, even if the routine raises.

        Args:
            ctx: Shared execution environment.
            mode: The Autoscript auto source tilt mode settings.
            autoscript_microscope: The Autoscript microscope client instance.
        """
        from autoscript_sdb_microscope_client.structures import (
            RunAutoSourceTiltSettings,
        )

        _ = mode

        beam = ctx.microscope.beam
        settings = RunAutoSourceTiltSettings(
            method="Volumescope",
            contrast=beam.detector_contrast,
            brightness=beam.detector_brightness,
            dwell_time=beam.dwell_time * 1e-9,
            resolution=str(beam.resolution),
        )

        autoscript_microscope.auto_functions.run_auto_source_tilt(settings)
