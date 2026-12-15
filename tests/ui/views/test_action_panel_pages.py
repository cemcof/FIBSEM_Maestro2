# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The pages of the action panel, the guide through them, and which actions offer Test."""

from typing import TYPE_CHECKING

import pytest
from gui_testkit import TIMEOUT_MS
from gui_testkit.app import wait_for_task
from gui_testkit.driving import children, panel_of
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QListWidget

from fibsem_maestro.action.registry import ACTION_REGISTRY
from fibsem_maestro.settings.autofunction_settings import StepMode
from fibsem_maestro.settings.property_names import PropertyNames
from fibsem_maestro.ui.actions_ui.default_tools import TEST_TOOL
from fibsem_maestro.ui.forms.editors.field_label import FieldLabel
from fibsem_maestro.ui.views.action_panel.pages import Page

if TYPE_CHECKING:
    from pytestqt.qtbot import QtBot

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.ui.composition import Composition
    from fibsem_maestro.ui.views.action_panel.panel import ActionPanel

KEY = "imaging"
"""An action with every page: snapshot, settings and rules."""

WD = PropertyNames(electron_beam=["working_distance"])


def shown(app: Composition, action: Action) -> ActionPanel:
    app.window.action_list.select(action)
    return panel_of(app, action)


def prepared(qtbot: QtBot, app: Composition, name: str) -> Action:
    """An action prepared through the commands, before its panel is built."""
    action = app.commands.add_action(KEY, name)
    wait_for_task(qtbot, app.tasks, app.commands.prepare_action(action))
    return action


def test_panel_of_a_new_action_opens_on_the_snapshot_and_offers_prepare(
    app: Composition,
) -> None:
    panel = shown(app, app.commands.add_action(KEY, "new"))

    assert panel.pages == (Page.SNAPSHOT, Page.SETTINGS, Page.PROPAGATIONS)
    assert panel.current_page is Page.SNAPSHOT
    assert not panel.help_box.isHidden()
    assert not panel.footer.isHidden()
    assert panel.footer.shows_prepare
    assert panel.footer.button.isEnabled()


def test_footer_prepare_takes_the_snapshot_then_leads_through_the_pages(
    qtbot: QtBot, app: Composition
) -> None:
    action = app.commands.add_action(KEY, "new")
    panel = shown(app, action)

    panel.footer.button.click()
    qtbot.waitUntil(lambda: not app.tasks.busy, timeout=TIMEOUT_MS)
    assert action.has_stored_properties()
    assert not panel.footer.shows_prepare
    assert panel.current_page is Page.SNAPSHOT

    panel.footer.button.click()
    assert panel.current_page is Page.SETTINGS
    panel.footer.button.click()
    assert panel.current_page is Page.PROPAGATIONS
    # nothing follows the last page
    assert panel.footer.isHidden()


def test_footer_offers_prepare_again_after_the_snapshot_properties_change(
    qtbot: QtBot, app: Composition
) -> None:
    action = prepared(qtbot, app, "action")
    panel = shown(app, action)
    panel.show_page(Page.SNAPSHOT)
    assert not panel.footer.shows_prepare

    action.settings.properties_to_collect = WD
    app.session.commit_settings(action)

    assert panel.footer.shows_prepare


def test_footer_prepare_is_disabled_while_a_task_runs(
    qtbot: QtBot, app: Composition
) -> None:
    first = app.commands.add_action(KEY, "first")
    second = app.commands.add_action(KEY, "second")
    panel = shown(app, second)

    handle = app.commands.prepare_action(first)
    assert not panel.footer.button.isEnabled()
    wait_for_task(qtbot, app.tasks, handle)
    assert panel.footer.button.isEnabled()


def test_panel_of_a_prepared_action_opens_on_the_settings(
    qtbot: QtBot, app: Composition
) -> None:
    panel = shown(app, prepared(qtbot, app, "action"))

    assert panel.current_page is Page.SETTINGS
    assert not panel.footer.shows_prepare


def test_switcher_shows_any_page_at_any_time(app: Composition) -> None:
    panel = shown(app, app.commands.add_action(KEY, "new"))
    switcher = panel.switcher
    assert switcher is not None

    switcher.segment(Page.PROPAGATIONS).click()
    assert panel.current_page is Page.PROPAGATIONS
    assert switcher.segment(Page.PROPAGATIONS).isChecked()

    # a click on the shown page keeps it shown
    switcher.segment(Page.PROPAGATIONS).click()
    assert switcher.segment(Page.PROPAGATIONS).isChecked()

    switcher.segment(Page.SNAPSHOT).click()
    assert panel.current_page is Page.SNAPSHOT
    assert not switcher.segment(Page.PROPAGATIONS).isChecked()


def test_guide_is_hidden_once_the_action_has_started(
    app: Composition, monkeypatch: pytest.MonkeyPatch
) -> None:
    action = app.commands.add_action(KEY, "action")
    panel = shown(app, action)

    monkeypatch.setattr(app.session, "has_started", lambda _: True)
    app.session.commit_settings(action)

    assert panel.help_box.isHidden()
    assert panel.footer.isHidden()
    # the pages stay
    assert panel.switcher is not None


def test_snapshot_page_shows_the_properties_to_collect_with_its_issues(
    qtbot: QtBot, app: Composition
) -> None:
    action = prepared(qtbot, app, "action")
    panel = shown(app, action)
    switcher = panel.switcher
    assert switcher is not None
    assert not switcher.has_issue(Page.SNAPSHOT)

    action.settings.properties_to_collect = WD
    app.session.commit_settings(action)

    # a changed collection needs a new snapshot: an error, marked on its page only
    assert switcher.has_issue(Page.SNAPSHOT)
    assert not switcher.has_issue(Page.PROPAGATIONS)


def test_settings_page_is_marked_while_its_form_shows_an_error(
    app: Composition,
) -> None:
    # a new milling has required settings still unset
    action = app.commands.add_action("milling", "milling")
    panel = shown(app, action)
    switcher = panel.switcher
    assert switcher is not None

    assert panel.form.has_errors()
    assert switcher.has_issue(Page.SETTINGS)
    assert not switcher.has_issue(Page.SNAPSHOT)


def test_propagations_page_is_marked_for_a_rule_issue(app: Composition) -> None:
    parent = app.commands.add_action(KEY, "parent")
    app.commands.add_action(KEY, "child")
    panel = shown(app, parent)
    switcher = panel.switcher
    assert switcher is not None

    # the parent propagates a property it does not keep in its snapshot
    rule = app.session.add_rule(parent)
    app.session.set_rule_dependents(rule, ["child"])
    app.session.set_rule_properties(rule, WD)

    assert switcher.has_issue(Page.PROPAGATIONS)


@pytest.mark.parametrize("key", ["refocus", "post_milling_correction"])
def test_action_without_a_snapshot_or_rules_has_a_single_page(
    app: Composition, key: str
) -> None:
    panel = shown(app, app.commands.add_action(key, "single"))

    assert panel.pages == (Page.SETTINGS,)
    assert panel.switcher is None
    assert panel.footer.isHidden()
    assert not panel.help_box.isHidden()


@pytest.mark.parametrize("key", sorted(ACTION_REGISTRY))
def test_header_offers_test_only_to_actions_that_can_test(
    app: Composition, key: str
) -> None:
    action = app.commands.add_action(key, "action")
    header = shown(app, action).header

    if action.TESTABLE:
        assert header.button(TEST_TOOL.key) is not None
    else:
        with pytest.raises(KeyError):
            header.button(TEST_TOOL.key)


def test_test_tool_is_disabled_for_an_autofunction_in_step_mode(
    app: Composition,
) -> None:
    action = app.commands.add_action("autofunction", "autofocus")
    button = shown(app, action).header.button(TEST_TOOL.key)
    assert button.isEnabled()

    action.settings.mode = StepMode()
    app.session.commit_settings(action)

    assert not button.isEnabled()


def test_snapshot_page_shows_microscope_and_beams_side_by_side_in_full(
    qtbot: QtBot, app: Composition
) -> None:
    panel = shown(app, app.commands.add_action(KEY, "new"))
    app.window.show()
    qtbot.waitExposed(app.window)
    page = panel.page_widget(Page.SNAPSHOT)
    labels = {label.text(): label for label in children(page, FieldLabel)}
    order = ["microscope", "electron beam", "ion beam"]

    def top_left(name: str) -> QPoint:
        return labels[name].mapTo(page, QPoint(0, 0))

    # one row of labels, left to right
    assert len({top_left(name).y() for name in order}) == 1
    lefts = [top_left(name).x() for name in order]
    assert lefts == sorted(lefts)
    assert len(set(lefts)) == len(lefts)
    # every property listed without scrolling
    for checklist in children(page, QListWidget):
        last = checklist.item(checklist.count() - 1)
        assert last is not None
        viewport = checklist.viewport()
        assert viewport is not None
        assert viewport.rect().contains(checklist.visualItemRect(last))


def test_help_box_describes_the_page_shown(app: Composition) -> None:
    panel = shown(app, app.commands.add_action(KEY, "new"))
    texts = set()
    for page in panel.pages:
        panel.show_page(page)
        texts.add(panel.help_box.text)

    assert len(texts) == len(panel.pages)
    assert all(texts)
