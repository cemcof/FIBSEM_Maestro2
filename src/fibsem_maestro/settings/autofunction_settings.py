# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF


from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from fibsem_maestro.core.area import RelativeArea
from fibsem_maestro.core.beam_type import BeamType
from fibsem_maestro.core.frequency import Every, Frequency
from fibsem_maestro.imaging.imaging import Imaging
from fibsem_maestro.settings.base_settings import BaseSettings
from fibsem_maestro.settings.criterion_settings import CriterionSettings
from fibsem_maestro.settings.dynamic_default import (
    DefaultContext,
    DynamicDefault,
    properties_missing,
    properties_not_collected,
)
from fibsem_maestro.settings.form_utils import (
    AcquisitionOffset,
    BeamSource,
    FieldUnit,
    FormHint,
    NestedUnion,
    WidgetType,
)
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.settings.sweeping_settings import (
    LinearSweeping,
    SweepingSettings,
)

FocusOffset = Annotated[float, FieldUnit(suffix="nm")]
"""Beam shift along x, in nm, to focus away from the sample area during the sweep."""

ScanningArea = Annotated[
    list[RelativeArea],
    FormHint(
        widget=WidgetType.AREA_SELECT,
        max_areas=1,
        # a refocus has no beam of its own: it images with the beam of its
        # linked imaging
        beam_sources=(
            BeamSource("beam_type"),
            BeamSource("beam_type", via="linked_imaging"),
        ),
        offset=AcquisitionOffset(source="mode.delta_x"),
    ),
]
"""The area an autofunction mode scans during its sweep; empty for the whole frame."""


class BasicMode(BaseSettings):
    type: Literal["basic"] = Field(
        default="basic", description="Grab a frame for each value of the sweep."
    )
    scanning_area: ScanningArea = Field(
        default_factory=list[RelativeArea],
        description="Area scanned during the sweep. The whole frame if none is set.",
    )
    delta_x: FocusOffset = Field(
        default=0.0,
        description="Offset for out of sample focusing on the x-axis.",
    )
    sweeping: SweepingSettings = Field(
        default_factory=LinearSweeping,
        description="What is swept and how the best value is chosen.",
    )
    max_sweeps: Annotated[int, Field(ge=1)] = Field(
        default=1,
        description="Repeat the sweep while the best is at the range edge, up to this many times.",
    )
    criterion: CriterionSettings = Field(
        default_factory=CriterionSettings,
        description="Setting for criterion to be used.",
    )


LINE_MODE_MIN_LINES_PER_VALUE = 20
"""Fewest lines a line-mode sweep may scan per value; single lines are too noisy."""

LINE_MODE_DEFAULT_FILL = 0.5
"""Share of the scanned lines a line-mode sweep fills by default."""

LINE_MODE_MAX_FILL = 0.6
"""Largest share of the scanned lines a line-mode sweep may plan to fill."""


def _scanned_lines(mode: LineMode, context: DefaultContext) -> int | None:
    """Lines of the stored resolution within the mode's scanning area; None if unknown."""
    props = context.beam_properties()
    if props is None or props.resolution is None:
        return None
    height = mode.scanning_area[0].height if mode.scanning_area else 1.0
    return round(props.resolution.height * height)


def _sweep_values(mode: LineMode, context: DefaultContext) -> int | None:
    """Values one sweep of the mode scans, over all its cycles; None if unknown."""
    # imported here: the autofunction package imports these settings
    from fibsem_maestro.autofunction.sweeping import values_per_sweep

    return values_per_sweep(mode.sweeping, context)


def _default_lines_per_value(mode: LineMode, context: DefaultContext) -> int | None:
    """`LINE_MODE_DEFAULT_FILL` of the scanned lines, shared by the sweep's values."""
    lines, values = _scanned_lines(mode, context), _sweep_values(mode, context)
    if lines is None or not values:
        return None
    per_value = int(LINE_MODE_DEFAULT_FILL * lines / values)
    return per_value if per_value >= LINE_MODE_MIN_LINES_PER_VALUE else None


def _no_default_lines_per_value(mode: LineMode, context: DefaultContext) -> str:
    """Why the lines per value cannot be computed: no resolution, no sweep, or too few lines."""
    props = context.beam_properties()
    if props is None:
        return properties_missing("resolution", "a number of lines")
    if props.resolution is None:
        return properties_not_collected(
            "resolution", "'resolution'", "a number of lines"
        )
    values = _sweep_values(mode, context)
    if not values:
        return "The number of sweep values is not known until the sweep range is."
    return (
        f"The {_scanned_lines(mode, context)} scanned lines give fewer than "
        f"{LINE_MODE_MIN_LINES_PER_VALUE} lines to each of the {values} sweep values; "
        "scan more lines or sweep fewer values."
    )


class LineMode(BaseSettings):
    """
    Sweeps while one frame is scanned; each scanned line is scored for the value it was scanned at.

    The values follow each other with no pause in the scan. Which lines belong
    to which value is read from the frame: the beam is blanked when the scan
    starts and before it stops, and the dark bands at both ends give the time
    of every line.
    """

    type: Literal["line"] = Field(
        default="line", description="Perform the sweep while acquiring a single frame."
    )
    scanning_area: ScanningArea = Field(
        default_factory=list[RelativeArea],
        description="Area scanned during the sweep. The whole frame if none is set.",
    )
    delta_x: FocusOffset = Field(
        default=0.0,
        description="Offset for out of sample focusing on the x-axis.",
    )
    sweeping: SweepingSettings = Field(
        default_factory=LinearSweeping,
        description="What is swept and how the best value is chosen.",
    )
    max_sweeps: Annotated[int, Field(ge=1)] = Field(
        default=1,
        description="Repeat the sweep while the best is at the range edge, up to this many times.",
    )
    criterion: CriterionSettings = Field(
        default_factory=CriterionSettings,
        description="Setting for criterion to be used.",
    )
    lines_per_value: Annotated[
        Annotated[int, Field(ge=LINE_MODE_MIN_LINES_PER_VALUE)] | None,
        DynamicDefault(
            _default_lines_per_value,
            _no_default_lines_per_value,
            "the scanned lines of the stored resolution and the number of sweep values",
        ),
    ] = Field(
        default=None,
        description="Lines scanned at each swept value. By default the sweep fills most of the scanned area.",
    )


class CustomCriterion(BaseSettings):
    source: Literal["custom"] = Field(
        default="custom",
        description="Scores each frame with a criterion of its own.",
    )
    criterion: CriterionSettings = Field(
        default_factory=CriterionSettings,
        description="Setting for criterion to be used.",
    )


class ImagingCriterion(BaseSettings):
    source: Literal["imaging"] = Field(
        default="imaging",
        description="Reuses the sharpness the linked imaging calculates for each frame.",
    )


StepCriterion = Annotated[
    CustomCriterion | ImagingCriterion, Field(discriminator="source")
]


class StepMode(BaseSettings):
    type: Literal["step"] = Field(
        default="step",
        description="Apply the sweep values to the imaging and analyze the frames it acquires.",
    )
    sweeping: SweepingSettings = Field(
        default_factory=LinearSweeping,
        description="What is swept and how the best value is chosen.",
    )
    max_sweeps: Annotated[int, Field(ge=1)] = Field(
        default=1,
        description="Repeat the sweep while the best is at the range edge, up to this many times.",
    )
    criterion: StepCriterion = Field(
        default_factory=CustomCriterion,
        description="Where the sharpness of each frame comes from.",
    )

    @model_validator(mode="before")
    @classmethod
    def _read_bare_criterion(cls, data: Any) -> Any:
        """
        Read step-mode settings saved before the criterion source existed.

        A criterion stored without a `source` is a custom criterion.

        Args:
            data: The raw input being validated.

        Returns:
            The input, with a bare criterion wrapped as a custom one.
        """
        if (
            isinstance(data, dict)
            and isinstance(criterion := data.get("criterion"), dict)
            and "source" not in criterion
        ):
            return {**data, "criterion": {"source": "custom", "criterion": criterion}}
        return data


class AutoscriptFunctionBase(BaseSettings):
    """
    Base for auto-functions delegated to Autoscript's `auto_functions` API.

    Attributes:
        type: Outer discriminator. Identical for every Autoscript variant.
    """

    type: Literal["autoscript"] = Field(
        default="autoscript", description="Use the built-in autoscript algorithm."
    )
    scanning_area: ScanningArea = Field(
        default_factory=list[RelativeArea],
        description="Area scanned during the sweep. The whole frame if none is set.",
    )
    delta_x: FocusOffset = Field(
        default=0.0,
        description="Offset for out of sample focusing on the x-axis.",
    )


class AutoscriptAutoFocusMethod(Enum):
    STANDARD = "standard"
    VOLUMESCOPE = "volumescope"


class AutoscriptAutoFocus(AutoscriptFunctionBase):
    target_attribute: Literal["working_distance"] = Field(
        default="working_distance", description="Autofocus (working distance)."
    )
    method: AutoscriptAutoFocusMethod = Field(
        default=AutoscriptAutoFocusMethod.STANDARD,
        description="Autofocus algorithm to use.",
    )
    working_distance_step: Annotated[
        float | None, Field(ge=0), FieldUnit(suffix="nm")
    ] = Field(
        default=None,
        description="Working distance step to use. Volumescope only; defaults if unset.",
    )
    number_of_frames: Annotated[int | None, Field(ge=0)] = Field(
        default=None,
        description="Number of frames to integrate. Volumescope only; defaults if unset.",
    )
    maximum_iterations: Annotated[int | None, Field(ge=0)] = Field(
        default=None,
        description="Max iterations for finding optimal focus. Volumescope only; defaults if unset.",
    )


class AutoscriptAutoStigmatorMethod(Enum):
    STANDARD = "standard"
    ONGETAL = "OngEtAl"


class AutoscriptAutoStigmator(AutoscriptFunctionBase):
    target_attribute: Literal["stigmator"] = Field(
        default="stigmator", description="Autostigmator."
    )
    method: AutoscriptAutoStigmatorMethod = Field(
        default=AutoscriptAutoStigmatorMethod.STANDARD,
        description="Autostigmator algorithm to use.",
    )
    stigmation_step: Annotated[float | None, Field(ge=0)] = Field(
        default=None,
        description="Stigmation step to use. OngEtAl only; defaults if unset.",
    )
    number_of_frames: Annotated[int | None, Field(ge=0)] = Field(
        default=None,
        description="Number of frames to integrate. OngEtAl only; defaults if unset.",
    )
    maximum_iterations: Annotated[int | None, Field(ge=0)] = Field(
        default=None,
        description="Max iterations for finding optimal stigmator settings. OngEtAl only; defaults if unset.",
    )


class AutoscriptAutoLensAlignmentModulationType(Enum):
    AUTOMATIC = "automatic"
    HIGH_VOLTAGE = "high voltage"
    WORKING_DISTANCE = "working distance"


class AutoscriptAutoLensAlignment(AutoscriptFunctionBase):
    target_attribute: Literal["lens_alignment"] = Field(
        default="lens_alignment", description="Auto lens alignment."
    )
    modulation_type: AutoscriptAutoLensAlignmentModulationType = Field(
        default=AutoscriptAutoLensAlignmentModulationType.AUTOMATIC,
        description="Modulation type for lens alignment adjustment",
    )
    number_of_frames: Annotated[int | None, Field(ge=0)] = Field(
        default=None,
        description="Number of frames to integrate. Defaults if unset.",
    )


class AutoscriptAutoSourceTilt(AutoscriptFunctionBase):
    target_attribute: Literal["source_tilt"] = Field(
        default="source_tilt", description="Auto source tilt."
    )


AutoscriptMode = Annotated[
    AutoscriptAutoFocus
    | AutoscriptAutoStigmator
    | AutoscriptAutoLensAlignment
    | AutoscriptAutoSourceTilt,
    Field(discriminator="target_attribute"),
    NestedUnion(label="autoscript mode"),
]

AutofunctionMode = Annotated[
    BasicMode | LineMode | StepMode | AutoscriptMode,
    Field(discriminator="type"),
]


MaxEdgeSweeps = Annotated[int, Field(ge=1)] | None
"""Consecutive sweeps with the best value at the edge that make a run fail."""


class AutofunctionSettings(BaseSettings):
    linked_imaging: Annotated[
        str, FormHint(widget=WidgetType.ACTION_SELECTOR, action_type_filter=[Imaging])
    ] = Field(
        default="",
        description="Name of the imaging action linked to this autofunction.",
    )
    mode: AutofunctionMode = Field(
        default_factory=BasicMode,
        description="Autofunction mode to use.",
    )
    beam_type: BeamType = Field(
        default=BeamType.ELECTRON,
        description="Beam on which the autofunction should be performed.",
    )
    max_workers: Annotated[int, Field(gt=0)] = Field(
        default=1,
        description="Maximal number of threads used for the calculations in this action.",
    )
    grab_frame_after: bool = Field(
        default=False,
        description="Grab a frame once the best value is applied.",
    )
    sharpness_limit: Annotated[float, Field(gt=0)] | None = Field(
        default=None,
        description="Autofunction runs if the image is less sharp than this limit. If not checked, this condition is not applied.",
    )
    max_edge_sweeps: MaxEdgeSweeps = Field(
        default=3,
        description=(
            "Fail if the best value lies at the edge of the swept range in this many "
            "sweeps in a row. If not checked, this is not checked."
        ),
    )
    stop_at_failure: bool = Field(
        default=True,
        description="If checked, a failed autofunction stops the execution. If not checked, a warning is printed.",
    )
    execution_frequency: Frequency = Field(
        default_factory=Every,
        description="How often the action runs",
    )
    properties_to_collect: PropertyNames = Field(
        default_factory=PropertyNames,
        description="Selection of microscope and beam properties relevant for this action.",
    )
