# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF


from pydantic import ConfigDict, Field

from fibsem_maestro.core.stage_position import StagePosition
from fibsem_maestro.settings.base_settings import BaseSettings


class MicroscopeProperties(BaseSettings):
    model_config = ConfigDict(extra="allow")

    stage_position: StagePosition | None = Field(
        default=None,
        description="Position and orientation of the microscope stage (in nanometers and degrees).",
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
