# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import dataclasses
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import ConfigDict, Field

from fibsem_maestro.core.beam_shift import BeamShift
from fibsem_maestro.core.detector_mode import DetectorMode
from fibsem_maestro.core.lens_alignment import LensAlignment
from fibsem_maestro.core.resolution import Resolution
from fibsem_maestro.core.source_tilt import SourceTilt
from fibsem_maestro.core.stigmator import Stigmator
from fibsem_maestro.settings.base_settings import BaseSettings
from fibsem_maestro.settings.form_utils import FieldUnit

if TYPE_CHECKING:
    from collections.abc import Collection

COMPONENTS: dict[str, tuple[str, str]] = {
    "stigmator": ("stigmator_x", "stigmator_y"),
    "lens_alignment": ("lens_alignment_x", "lens_alignment_y"),
}
"""Beam properties made of two others: the composite's x and y components."""

_COMPOSITE_TYPES: dict[str, type[Stigmator | LensAlignment]] = {
    "stigmator": Stigmator,
    "lens_alignment": LensAlignment,
}

_PART_OF: dict[str, tuple[str, str]] = {
    component: (composite, axis)
    for composite, components in COMPONENTS.items()
    for component, axis in zip(components, ("x", "y"), strict=True)
}
"""Each component: its composite, and the composite's attribute it is."""


def covers(collected: Collection[str], name: str) -> bool:
    """
    Whether collecting some beam properties collects another.

    Collecting a composite collects its components, and collecting both
    components collects the composite.

    Args:
        collected: Names of the collected beam properties.
        name: The property's name.

    Returns:
        True if `name` or the same values in another form is collected.
    """
    if name in collected:
        return True
    if name in _PART_OF:
        return _PART_OF[name][0] in collected
    if name in COMPONENTS:
        return all(component in collected for component in COMPONENTS[name])
    return False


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

    def value_of(self, name: str) -> Any | None:
        """
        The value of a property, taken from another form if it is stored only there.

        A component is taken from its stored composite, and a composite is made
        of its two stored components.

        Args:
            name: The property's name.

        Returns:
            The value, or None if it is stored in no form.
        """
        if (value := getattr(self, name, None)) is not None:
            return value

        if name in _PART_OF:
            composite, axis = _PART_OF[name]
            stored = getattr(self, composite)
            return None if stored is None else getattr(stored, axis)

        if name in COMPONENTS:
            x, y = (getattr(self, component) for component in COMPONENTS[name])
            if x is not None and y is not None:
                return _COMPOSITE_TYPES[name](x, y)

        return None

    def write(self, name: str, value: Any) -> None:
        """
        Write a property's value into every form of it stored here.

        A component stored only within its composite updates that part of the
        composite, and a composite updates its stored components; no name is
        added for a value stored in another form. A property stored in no
        form is set as it is.

        Args:
            name: The property's name.
            value: Its new value.
        """
        written = False
        if name in _PART_OF:
            composite, axis = _PART_OF[name]
            if (stored := getattr(self, composite)) is not None:
                setattr(self, composite, dataclasses.replace(stored, **{axis: value}))
                written = True
        elif name in COMPONENTS:
            for component, part in zip(
                COMPONENTS[name], (value.x, value.y), strict=True
            ):
                if getattr(self, component) is not None:
                    setattr(self, component, part)
                    written = True

        if not written or getattr(self, name, None) is not None:
            setattr(self, name, value)
