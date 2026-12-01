# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The line-mode settings in a form: the lines per value follow their default."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gui_testkit.forms import children

from fibsem_maestro.settings.autofunction_settings import LineMode
from fibsem_maestro.ui.forms.editors.dynamic_default import DynamicDefaultWidget

if TYPE_CHECKING:
    from collections.abc import Callable

    from fibsem_maestro.ui.forms.builder import Form


def test_line_mode_form_shows_lines_per_value_following_its_default(
    live_form: Callable[..., Form],
) -> None:
    settings = LineMode()

    form = live_form(settings)

    editor = form.widget.field_widget("lines_per_value")
    assert isinstance(editor, DynamicDefaultWidget) or children(
        editor, DynamicDefaultWidget
    )
    assert settings.lines_per_value is None
