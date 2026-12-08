# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Self

from fibsem_maestro.core.errors import AutoscriptNotAvailableError
from fibsem_maestro.settings.form_utils import FieldUnit

if TYPE_CHECKING:
    from autoscript_sdb_microscope_client.structures import (
        StagePosition as StagePositionAs,
    )


@dataclass
class StagePosition:
    """
    Represents the position and orientation of a stage in an electron microscope.

    Positional attributes (x, y, z) are in nanometers, while rotational attributes (rotation, tilt) are in degrees.
    """

    x: Annotated[float, FieldUnit(suffix="nm")] = 0.0
    y: Annotated[float, FieldUnit(suffix="nm")] = 0.0
    z: Annotated[float, FieldUnit(suffix="nm")] = 0.0
    rotation: Annotated[float, FieldUnit(suffix="°")] = 0.0
    tilt: Annotated[float, FieldUnit(suffix="°")] = 0.0

    def to_xy(self) -> tuple[float, float]:
        """
        Extract the x and y coordinates of the stage position.

        Returns:
            tuple[float, float]: A tuple containing the x and y coordinates in nanometers.
        """
        return self.x, self.y

    def inverted(self) -> Self:
        """
        Returns a new StagePosition instance with inverted coordinates.

        The output structure only makes sense when used for relative positioning.
        """
        return type(self)(
            x=-self.x, y=-self.y, z=-self.z, rotation=-self.rotation, tilt=-self.tilt
        )

    @classmethod
    def from_stage_position_autoscript(
        cls, stage_position_autoscript: StagePositionAs
    ) -> Self:
        """
        Create a StagePosition instance from an AutoScript StagePosition object.

        Converts positional units from meters to nanometers and angular
        units from radians to degrees.

        Args:
            stage_position_autoscript (StagePositionAs): An AutoScript StagePosition object
                with positional coordinates in meters and angular coordinates in radians.

        Returns:
            StagePosition: A StagePosition instance with coordinates
                in nanometers and angles in degrees.

        Raises:
            AutoscriptNotAvailableError: If the Autoscript library is not installed.
        """
        # TODO: all fields can be None - how should we handle that?
        return cls(
            x=(stage_position_autoscript.x or 0) * 1e9,
            y=(stage_position_autoscript.y or 0) * 1e9,
            z=(stage_position_autoscript.z or 0) * 1e9,
            rotation=math.degrees(stage_position_autoscript.r or 0),
            tilt=math.degrees(stage_position_autoscript.t or 0),
        )

    def to_stage_position_autoscript(self) -> StagePositionAs:
        """
        Convert the StagePosition instance to an AutoScript StagePosition object.

        Converts positional units from nanometers to meters and angular units from degrees to radians.

        Returns:
            StagePositionAs: An AutoScript StagePosition object with
                positional coordinates in meters and angular coordinates in radians.

        Raises:
            AutoscriptNotAvailableError: If the Autoscript library is not installed.
        """
        try:
            from autoscript_sdb_microscope_client.structures import (
                StagePosition as StagePositionAs,
            )
        except ImportError as e:
            raise AutoscriptNotAvailableError() from e

        return StagePositionAs(
            x=self.x * 1e-9,
            y=self.y * 1e-9,
            z=self.z * 1e-9,
            r=math.radians(self.rotation),
            t=math.radians(self.tilt),
            coordinate_system="Specimen",
        )

    def to_stage_delta_autoscript(self) -> StagePositionAs:
        """
        Convert this position, read as a relative move, to an AutoScript StagePosition.

        Axes with a zero change are left unset, so the move does not command them.
        Positions in metres, angles in radians, specimen coordinates.

        Returns:
            StagePositionAs: The relative move, for `relative_move`.

        Raises:
            AutoscriptNotAvailableError: If the Autoscript library is not installed.
        """
        try:
            from autoscript_sdb_microscope_client.structures import (
                StagePosition as StagePositionAs,
            )
        except ImportError as e:
            raise AutoscriptNotAvailableError() from e

        changes = {
            "x": self.x * 1e-9,
            "y": self.y * 1e-9,
            "z": self.z * 1e-9,
            "r": math.radians(self.rotation),
            "t": math.radians(self.tilt),
        }

        # unchanged axes are omitted rather than passed as None
        return StagePositionAs(
            coordinate_system="Specimen",
            **{axis: value for axis, value in changes.items() if value != 0.0},
        )

    def __add__(self, other: StagePosition) -> StagePosition:
        """
        Adds two StagePosition instances element-wise.

        Args:
            other (StagePosition): Another StagePosition instance to add to this one.

        Returns:
            StagePosition: A new StagePosition instance with the summed x, y, z, rotation, and tilt values.
        """
        return StagePosition(
            x=self.x + other.x,
            y=self.y + other.y,
            z=self.z + other.z,
            rotation=self.rotation + other.rotation,
            tilt=self.tilt + other.tilt,
        )
