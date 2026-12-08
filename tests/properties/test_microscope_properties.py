# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF


from fibsem_maestro.core.stage_position import StagePosition
from fibsem_maestro.properties.microscope_properties import MicroscopeProperties


def test_microscope_properties_get_property_names_returns_empty_when_all_none():
    props = MicroscopeProperties()

    assert props.get_property_names() == []


def test_microscope_properties_get_property_names_returns_set_fields():
    props = MicroscopeProperties(stage_position=StagePosition(x=1000.0, y=2000.0))

    assert props.get_property_names() == ["stage_position"]


def test_microscope_properties_get_property_names_includes_manufacturer_properties():
    props = MicroscopeProperties(**{"vendor.contrast": 0.5, "vendor.unset": None})

    assert props.get_property_names() == ["vendor.contrast"]
