# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

from typing import TYPE_CHECKING, Self, TypeVar

from pydantic import BaseModel

from fibsem_maestro.core.direction import Direction
from fibsem_maestro.core.errors import AutoscriptNotAvailableError
from fibsem_maestro.core.point import MPoint, NMPoint, PixelPoint, RelativePoint

if TYPE_CHECKING:
    from autoscript_sdb_microscope_client.structures import Rectangle as RectangleAs

    from fibsem_maestro.core.resolution import Resolution

T = TypeVar("T", PixelPoint, RelativePoint, NMPoint, MPoint)
U = TypeVar("U", int, float)


class _Area[T: (PixelPoint, RelativePoint, NMPoint, MPoint), U: (int, float)](
    BaseModel
):
    """
    Represents an area of an image.

    Attributes:
        origin (T):
            Coordinates of the top left corner of the area.
        width (U):
            The width of the area.
        height (U):
            The height of the area.
    """

    origin: T
    width: U
    height: U

    def update(self, other: Self) -> None:
        """
        Update the area with the values from another area instance.

        Args:
            other (_Area): Another _Area instance to copy values from.
        """
        self.origin = other.origin
        self.width = other.width
        self.height = other.height

    def shifted(self, delta: T) -> Self:
        """
        Get an area of the same type and dimensions with origin shifted by `delta`.

        Args:
            delta: The amount to shift the origin by.

        Returns:
            An area of the same type with the shifted origin.
        """
        return type(self)(
            origin=self.origin + delta, width=self.width, height=self.height
        )

    def expanded(self, amount: U) -> Self:
        """
        Get an area expanded by `amount` on all four sides.

        Note:
            The returned area may extend beyond valid image bounds.
            Clamping or padding is the caller's responsibility.

        Args:
            amount: The distance to expand on each side, in the same
                units as `width` and `height`.

        Returns:
            A new area of the same type with the expanded geometry.
        """
        # type-checker ignores - type checker does not see that U must have the same type as the inner fields of self.origin
        return type(self)(
            origin=type(self.origin)(
                x=self.origin.x - amount,  # ty: ignore[invalid-argument-type]
                y=self.origin.y - amount,  # ty: ignore[invalid-argument-type]
            ),
            width=self.width + 2 * amount,
            height=self.height + 2 * amount,
        )

    def shifted_in_direction(self, direction: Direction, delta: U) -> Self:
        """
        Get an area of the same type and dimensions with origin shifted by `delta` in the given direction.

        `UP` corresponds to decreasing y-axis coordinates, `DOWN` corresponds to increasing y-axis coordinates.
        `LEFT` corresponds to decreasing x-axis coordinates, `RIGHT` corresponds to increasing x-axis coordinates.

        Args:
            direction (Direction): The direction to shift in.
            delta (U): The distance to shift by in units of the area's origin.

        Returns:
            A new area of the same type with the shifted origin.
        """
        # type-checker ignores - type checker does not see that U must have the same type as the inner fields of self.origin
        match direction:
            case Direction.UP:
                shift = type(self.origin)(x=0.0, y=-delta)  # ty: ignore[invalid-argument-type]
            case Direction.DOWN:
                shift = type(self.origin)(x=0.0, y=delta)  # ty: ignore[invalid-argument-type]
            case Direction.LEFT:
                shift = type(self.origin)(x=-delta, y=0.0)  # ty: ignore[invalid-argument-type]
            case Direction.RIGHT:
                shift = type(self.origin)(x=delta, y=0.0)  # ty: ignore[invalid-argument-type]

        return self.shifted(shift)

    def contains(self, other: Self, *, tolerance: float = 0.0) -> bool:
        """
        Check whether `other` lies entirely inside this area.

        Edges are inclusive: an area that shares one or more edges with this
        area (including an identical area) counts as inside.

        Both areas must be the same type, i.e. expressed in the same units.

        Args:
            other: The area to test.
            tolerance: Slack allowed on every edge, in the same units as
                `width` and `height`. Useful for float-based areas, where
                accumulated rounding (e.g. after `shifted`) can push an edge
                that should coincide with this area's edge slightly past it.
                Must be non-negative.

        Returns:
            True if `other` lies within this area (up to `tolerance`),
            False otherwise.

        Raises:
            TypeError: If `other` is not the same area type as this area.
            ValueError: If `tolerance` is negative.
        """
        if type(other) is not type(self):
            raise TypeError(
                f"Cannot compare {type(self).__name__} with {type(other).__name__}; "
                "convert both areas to the same units first."
            )
        if tolerance < 0:
            raise ValueError(f"Tolerance must be non-negative, got {tolerance}.")

        return (
            other.origin.x >= self.origin.x - tolerance
            and other.origin.y >= self.origin.y - tolerance
            and other.origin.x + other.width <= self.origin.x + self.width + tolerance
            and other.origin.y + other.height <= self.origin.y + self.height + tolerance
        )

    def has_size(self) -> bool:
        """
        Check whether the area covers a non-empty region.

        Returns:
            True if both `width` and `height` are positive, False if either is
            zero or negative.
        """
        return self.width > 0 and self.height > 0

    def intersection(self, other: Self) -> Self:
        """
        Get the part of this area that also lies inside `other`.

        Both areas must be the same type, i.e. expressed in the same units.

        Args:
            other: The area to intersect with.

        Returns:
            An area of the same type covering the overlap. If the areas do not
            overlap, its width and height are zero (see `has_size`) and its
            origin carries no meaning.

        Raises:
            TypeError: If `other` is not the same area type as this area.
        """
        if type(other) is not type(self):
            raise TypeError(
                f"Cannot intersect {type(self).__name__} with {type(other).__name__}; "
                "convert both areas to the same units first."
            )

        left = max(self.origin.x, other.origin.x)
        top = max(self.origin.y, other.origin.y)
        right = min(self.origin.x + self.width, other.origin.x + other.width)
        bottom = min(self.origin.y + self.height, other.origin.y + other.height)

        # type-checker ignores - type checker does not see that U must have the same type as the inner fields of self.origin
        return type(self)(
            origin=type(self.origin)(x=left, y=top),  # ty: ignore[invalid-argument-type]
            width=max(right - left, 0),
            height=max(bottom - top, 0),
        )


class RelativeArea(_Area[RelativePoint, float]):
    """
    Represents an area using relative coordinates (0-1).
    """

    def to_pixels(self, resolution: Resolution) -> PixelArea:
        """
        Convert the relative area to pixel coordinates.

        Args:
            resolution (Resolution): Resolution of the image in pixels.

        Returns:
            PixelArea: A new instance of PixelArea with coordinates
                and dimensions converted to absolute pixel values.
        """
        return PixelArea(
            origin=self.origin.to_pixels(resolution),
            width=round(self.width * resolution.width),
            height=round(self.height * resolution.height),
        )

    def to_nanometers(self, resolution: Resolution, pixel_size_nm: float) -> NMArea:
        """
        Convert the relative area to nanometers.

        Args:
            resolution (Resolution): Resolution of the image in pixels.
            pixel_size_nm (float): The size of a pixel in nanometers.

        Returns:
            NMArea: A new instance of NMArea with coordinates
                and dimensions converted to nanometers.
        """
        return self.to_pixels(resolution).to_nanometers(pixel_size_nm)

    def to_meters(self, resolution: Resolution, pixel_size_m: float) -> MArea:
        """
        Convert the relative area to meters.

        Args:
            resolution (Resolution): Resolution of the image in pixels.
            pixel_size_m (float): The size of a pixel in meters.

        Returns:
            MArea: A new instance of MArea with coordinates
                and dimensions converted to meters.
        """
        return self.to_pixels(resolution).to_meters(pixel_size_m)

    def is_full_frame(self) -> bool:
        """
        Returns True if the area captures the entire field of view.
        """
        return (
            self.origin.x == 0.0
            and self.origin.y == 0
            and self.width == 1.0
            and self.height == 1.0
        )

    @classmethod
    def full(cls) -> Self:
        """
        Get area that captures the entire field of view.

        Returns:
            RelativeArea: An instance of relative area that captures the entire field of view.
        """
        return cls(origin=RelativePoint(x=0.0, y=0.0), width=1.0, height=1.0)

    def to_autoscript(self) -> RectangleAs:
        """
        Convert the relative scanning area to Autoscript's rectangle.

        Returns:
            RectangleAs: A new instance of RectangleAs with the same coordinates
                and dimensions as the relative scanning area.

        Raises:
            AutoscriptNotAvailableError: If the Autoscript library is not installed.
        """
        try:
            from autoscript_sdb_microscope_client.structures import (
                Rectangle as RectangleAs,
            )
        except ImportError as e:
            raise AutoscriptNotAvailableError() from e

        return RectangleAs(
            left=self.origin.x, top=self.origin.y, width=self.width, height=self.height
        )

    @classmethod
    def from_autoscript(cls, rectangle: RectangleAs) -> Self:
        """
        Convert Autoscript's rectangle to relative area.

        Returns:
            RelativeArea: A new instance of relative area with the same
                coordinates and dimenions as the rectangle.

        Raises:
            AutoscriptNotAvailableError: If the Autoscript library is not installed.
        """
        try:
            from autoscript_sdb_microscope_client.structures import (
                Rectangle,  # noqa: F401
            )
        except ImportError as e:
            raise AutoscriptNotAvailableError() from e

        return cls(
            origin=RelativePoint(x=rectangle.left, y=rectangle.top),
            width=rectangle.width,
            height=rectangle.height,
        )


class PixelArea(_Area[PixelPoint, int]):
    """Represents an area using absolute pixel coordinates."""

    def to_relative(self, resolution: Resolution) -> RelativeArea:
        """
        Convert the pixel-based area to relative coordinates.

        Args:
            resolution (Resolution): Resolution of the image in pixels.

        Returns:
            RelativeArea: A new instance of RelativeArea with coordinates
                and dimensions converted to relative values (0-1).
        """
        return RelativeArea(
            origin=self.origin.to_relative(resolution),
            width=self.width / resolution.width,
            height=self.height / resolution.height,
        )

    def to_nanometers(self, pixel_size_nm: float) -> NMArea:
        """
        Convert the pixel-based scanning area to nanometers.

        Args:
            pixel_size_nm (float): The size of a pixel in nanometers.

        Returns:
            NMArea: A new instance of NMArea with coordinates
                and dimensions converted to nanometers.
        """
        return NMArea(
            origin=self.origin.to_nanometers(pixel_size_nm),
            width=self.width * pixel_size_nm,
            height=self.height * pixel_size_nm,
        )

    def to_meters(self, pixel_size_m: float) -> MArea:
        """
        Convert the pixel-based area to meters.

        Args:
            pixel_size_m (float): The size of a pixel in meters.

        Returns:
            MArea: A new instance of MArea with coordinates
                and dimensions converted to meters.
        """
        return MArea(
            origin=self.origin.to_meters(pixel_size_m),
            width=self.width * pixel_size_m,
            height=self.height * pixel_size_m,
        )


class NMArea(_Area[NMPoint, float]):
    """Represents an area in nanometers."""

    def to_relative(self, resolution: Resolution, pixel_size_nm: float) -> RelativeArea:
        """
        Convert the nanometer-based area to relative coordinates.

        Args:
            resolution (Resolution): Resolution of the image in pixels.
            pixel_size_nm (float): The size of a pixel in nanometers.

        Returns:
            RelativeArea: A new instance of RelativeArea with coordinates
                and dimensions converted to relative values (0-1).
        """
        return self.to_pixels(pixel_size_nm).to_relative(resolution)

    def to_pixels(self, pixel_size_nm: float) -> PixelArea:
        """
        Convert the nanometer-based scanning area to pixel coordinates.

        Args:
            pixel_size_nm (float): The size of a pixel in nanometers.

        Returns:
            PixelArea: A new instance of PixelArea with coordinates
                and dimensions converted to absolute pixel values.
        """
        return PixelArea(
            origin=self.origin.to_pixels(pixel_size_nm),
            width=round(self.width / pixel_size_nm),
            height=round(self.height / pixel_size_nm),
        )

    def to_meters(self) -> MArea:
        """
        Convert the nanometer-based area to meters.

        Returns:
            MArea: A new instance of MArea with coordinates
                and dimensions converted to meters.
        """
        return MArea(
            origin=self.origin.to_meters(),
            width=self.width * 1e-9,
            height=self.height * 1e-9,
        )


class MArea(_Area[MPoint, float]):
    """Represents an area in meters."""

    def to_relative(self, resolution: Resolution, pixel_size_m: float) -> RelativeArea:
        """
        Convert the meter-based area to relative coordinates.

        Args:
            resolution (Resolution): Resolution of the image in pixels.
            pixel_size_m (float): The size of a pixel in meters.

        Returns:
            RelativeArea: A new instance of RelativeArea with coordinates
                and dimensions converted to relative values (0-1).
        """
        return self.to_pixels(pixel_size_m).to_relative(resolution)

    def to_pixels(self, pixel_size_m: float) -> PixelArea:
        """
        Convert the meter-based area to pixel coordinates.

        Args:
            pixel_size_m (float): The size of a pixel in meters.

        Returns:
            PixelArea: A new instance of PixelArea with coordinates
                and dimensions converted to absolute pixel values.
        """
        return PixelArea(
            origin=self.origin.to_pixels(pixel_size_m),
            width=round(self.width / pixel_size_m),
            height=round(self.height / pixel_size_m),
        )

    def to_nanometers(self) -> NMArea:
        """
        Convert the meter-based area to nanometers.

        Returns:
            NMArea: A new instance of NMArea with coordinates
                and dimensions converted to nanometers.
        """
        return NMArea(
            origin=self.origin.to_nanometers(),
            width=self.width * 1e9,
            height=self.height * 1e9,
        )
