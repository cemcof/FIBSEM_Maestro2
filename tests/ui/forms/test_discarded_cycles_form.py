# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Discarded cycles in a form: a cycle the sweep does not have is refused where it is edited."""

from typing import TYPE_CHECKING

from gui_testkit.forms import children, editor_at, field_at

from fibsem_maestro.settings.sweeping_settings import LinearSweeping
from fibsem_maestro.ui.forms.editors.int import IntWidget
from fibsem_maestro.ui.forms.issues import Severity

if TYPE_CHECKING:
    from collections.abc import Callable

    from fibsem_maestro.ui.forms.builder import Form
    from fibsem_maestro.ui.forms.editor import FieldEditor


def _errors(editor: FieldEditor[object]) -> list[str]:
    return [i.message for i in editor.issues() if i.severity is Severity.ERROR]


def _form(live_form: Callable[..., Form]) -> tuple[LinearSweeping, Form]:
    settings = LinearSweeping(range=(-1.0, 1.0), cycles=3, discarded_cycles=[3])
    return settings, live_form(settings)


def _discarded_item(form: Form) -> IntWidget:
    (item,) = children(editor_at(form.widget, "discarded_cycles"), IntWidget)
    return item


def test_discarding_a_cycle_the_sweep_does_not_have_is_refused(
    live_form: Callable[..., Form],
) -> None:
    settings, form = _form(live_form)

    _discarded_item(form).set_value(4)

    assert settings.discarded_cycles == [3]
    assert _errors(field_at(form.widget, "discarded_cycles"))
    assert form.has_errors()


def test_fewer_cycles_than_a_discarded_one_are_refused(
    live_form: Callable[..., Form],
) -> None:
    settings, form = _form(live_form)
    cycles = editor_at(form.widget, "cycles")

    cycles.set_value(2)

    assert settings.cycles == 3
    assert _errors(field_at(form.widget, "cycles"))

    # with the discarded cycle within range, lowering the cycles is accepted
    _discarded_item(form).set_value(1)
    cycles.set_value(3)
    cycles.set_value(2)

    assert (settings.cycles, settings.discarded_cycles) == (2, [1])
    assert not form.has_errors()
