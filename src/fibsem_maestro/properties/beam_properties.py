# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

from typing import Annotated

from pydantic import ConfigDict, Field

from fibsem_maestro.core.beam_shift import BeamShift
from fibsem_maestro.core.detector_mode import DetectorMode
from fibsem_maestro.core.lens_alignment import LensAlignment
from fibsem_maestro.core.resolution import Resolution
from fibsem_maestro.core.source_tilt import SourceTilt
from fibsem_maestro.core.stigmator import Stigmator
from fibsem_maestro.settings.base_settings import BaseSettings
from fibsem_maestro.settings.form_utils import FieldUnit


class BeamProperties(BaseSettings):
    model_config = ConfigDict(extra="allow")

    stigmator: Stigmator | None = Field(
        default=None,
        description="Stigmator settings for beam correction.",
    )

    stigmator_x: float | None = Field(
        default=None,
        description="Stigmator in the x-dimension.",
    )

    stigmator_y: float | None = Field(
        default=None,
        description="Stigmator in the y-dimension.",
    )

    lens_alignment: LensAlignment | None = Field(
        default=None,
        description="Alignment of lens in the microscope.",
    )

    lens_alignment_x: Annotated[float | None, FieldUnit(suffix="nm")] = Field(
        default=None,
        description="Alignment of lens in the microscope along the x-dimension.",
    )

    lens_alignment_y: Annotated[float | None, FieldUnit(suffix="nm")] = Field(
        default=None,
        description="Alignment of lens in the microscope along the y-dimension.",
    )

    beam_shift: BeamShift | None = Field(
        default=None,
        description="Beam shift.",
    )

    # beam shifts, areas and patterns are in scan coordinates: they hold only at
    # the scan rotation they were set at
    scan_rotation: Annotated[float | None, FieldUnit(suffix="°")] = Field(
        default=None,
        description="Rotation of the scan.",
    )

    # declared before contrast and brightness: properties are applied in field
    # order, and changing the mode can reset the detector's contrast and brightness
    detector_mode: DetectorMode | None = Field(
        default=None,
        description="Signal the detector records.",
    )

    detector_contrast: float | None = Field(
        default=None,
        description="Contrast level of the detector.",
    )

    detector_brightness: float | None = Field(
        default=None,
        description="Brightness level of the detector.",
    )

    source_tilt: SourceTilt | None = Field(
        default=None,
        description="Tilt settings for the electron source.",
    )

    beam_current: Annotated[float | None, FieldUnit(suffix="nA")] = Field(
        default=None,
        description="Beam current in nA.",
    )

    line_integration: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description="Number of line integrations per scan.",
    )

    dwell_time: Annotated[float, Field(gt=0), FieldUnit(suffix="ns")] | None = Field(
        default=None,
        description="Dwell time per pixel in nanoseconds.",
    )

    bit_depth: Annotated[int, Field(gt=0)] | None = Field(
        default=None,
        description="Bit depth of the detector output.",
    )

    resolution: Resolution | None = Field(
        default=None,
        description="Resolution of the scan in pixels.",
    )

    horizontal_field_width: (
        Annotated[float, Field(gt=0), FieldUnit(suffix="nm")] | None
    ) = Field(
        default=None,
        description="Horizontal field of view.",
    )

    vertical_field_width: (
        Annotated[float, Field(gt=0), FieldUnit(suffix="nm")] | None
    ) = Field(
        default=None,
        description="Vertical field of view.",
    )

    pixel_size: Annotated[float, Field(gt=0), FieldUnit(suffix="nm")] | None = Field(
        default=None,
        description="Physical size of a pixel.",
    )

    working_distance: Annotated[float, Field(gt=0), FieldUnit(suffix="nm")] | None = (
        Field(default=None, description="Distance from the final lens to the specimen.")
    )

    def get_property_names(self) -> list[str]:
        """
        Return a list of all property names that are not None, extra properties included.

        Returns:
            list[str]: List of property names.
        """
        names = [
            name for name in type(self).model_fields if getattr(self, name) is not None
        ]
        # manufacturer properties are stored as extra fields
        extra = self.model_extra or {}
        names.extend(name for name, value in extra.items() if value is not None)
        return names
