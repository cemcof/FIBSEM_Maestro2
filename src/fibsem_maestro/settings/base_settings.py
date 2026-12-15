# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import dataclasses
from typing import TYPE_CHECKING, Any, Self

from pydantic import BaseModel, ConfigDict

from fibsem_maestro.serializer.yaml_serializer import YamlSerializer

from .reactive import ReactiveModel

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pydantic.fields import FieldInfo

    from fibsem_maestro.serializer.serializer import Serializer


class BaseSettings(ReactiveModel):
    """
    Base class for configuration objects with file serialization support.
    """

    # forbid extra fields
    model_config = ConfigDict(extra="forbid")

    @classmethod
    def from_file(
        cls, file: Path, SerializerCls: type[Serializer] = YamlSerializer
    ) -> Self:
        """
        Create a new settings instance by loading data from a file.

        Args:
            file: Path to the settings file.
            SerializerCls: Serializer class used to decode the file
                (default: `YamlSerializer`).

        Returns:
            A new `BaseSettings` instance containing the loaded data.

        Raises:
            OSError: If the file cannot be opened or read.
            Exception: Propagated from the serializer on parsing or decoding errors.
        """
        return cls(**SerializerCls.load(file))

    def to_file(
        self, file: Path, SerializerCls: type[Serializer] = YamlSerializer
    ) -> None:
        """
        Serialize this settings object and write it to a file.

        Args:
            file: Path to the output file.
            SerializerCls: Serializer class used to encode and write the data
                (default: `YamlSerializer`).

        Raises:
            OSError: If the file cannot be opened or written to.
            Exception: Propagated from the serializer on serialization failure.
        """
        SerializerCls.write(
            file, _without_implicit_nones(self, self.model_dump(mode="json"))
        )

    def reload(
        self, file: Path, SerializerCls: type[Serializer] = YamlSerializer
    ) -> None:
        """
        Reload settings from a file into the current instance.

        The loaded values overwrite the existing fields, and the update is applied
        using the reactive `update()` method. This ensures that registered hooks
        are triggered exactly once, regardless of how many fields change.

        Args:
            file: Path to the settings file to load from.
            SerializerCls: Serializer class used to decode the file
                (default: `YamlSerializer`).

        Raises:
            OSError: If the file cannot be opened or read.
            Exception: Propagated from the serializer on parsing or decoding errors.
        """
        new_settings = type(self).from_file(file, SerializerCls)
        self.update(new_settings)


def _without_implicit_nones(obj: object, data: Any) -> Any:
    """
    The JSON dump of an object without the None values loading restores anyway.

    A None field of a model or dataclass is left out if its default is None,
    as `exclude_none` would; a None that differs from the default is kept, so
    it survives a reload (e.g. an unticked field whose default is a value).
    Dict values and list items are kept as they are, as `exclude_none` keeps them.

    Args:
        obj: The object dumped, or None where it is not known.
        data: Its dump, in JSON mode.

    Returns:
        The dump, pruned; nested models and dataclasses too.
    """
    if isinstance(data, list):
        items: list[object] = (
            list(obj)
            if isinstance(obj, (list, tuple)) and len(obj) == len(data)
            else [None] * len(data)
        )
        return [
            _without_implicit_nones(item, value)
            for item, value in zip(items, data, strict=True)
        ]
    if not isinstance(data, dict):
        return data

    child, none_is_default = _structure(obj)
    return {
        key: _without_implicit_nones(child(key), value)
        for key, value in data.items()
        if value is not None or not none_is_default(key)
    }


def _structure(
    obj: object,
) -> tuple[Callable[[str], object], Callable[[str], bool]]:
    """
    How to reach the dumped values of an object, and which of its keys default to None.

    Args:
        obj: A model, a dataclass, a dict, or None.

    Returns:
        The value of a key, and whether a None under a key is its default.
    """
    if isinstance(obj, BaseModel):
        fields = type(obj).model_fields
        extra = obj.model_extra or {}

        def model_child(key: str) -> object:
            return getattr(obj, key) if key in fields else extra.get(key)

        def model_none(key: str) -> bool:
            # an extra field has no default to restore
            return key not in fields or _defaults_to_none(fields[key])

        return model_child, model_none

    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        dc_fields = {f.name: f for f in dataclasses.fields(obj)}

        def dataclass_child(key: str) -> object:
            return getattr(obj, key, None)

        def dataclass_none(key: str) -> bool:
            field = dc_fields.get(key)
            return field is None or (
                field.default is None and field.default_factory is dataclasses.MISSING
            )

        return dataclass_child, dataclass_none

    def dict_child(key: str) -> object:
        return obj.get(key) if isinstance(obj, dict) else None

    def dict_none(_: str) -> bool:
        return False

    return dict_child, dict_none


def _defaults_to_none(field: FieldInfo) -> bool:
    """Whether a model field's default is None."""
    return field.default is None and field.default_factory is None
