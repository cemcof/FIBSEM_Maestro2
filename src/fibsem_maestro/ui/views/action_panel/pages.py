# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""The pages of an action panel: the switcher between them and the footer guiding through them."""

from enum import Enum

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QResizeEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from fibsem_maestro.ui.forms.style import BORDER_COLOR, CARD_COLORS, CARD_RADIUS
from fibsem_maestro.ui.widgets.form_style import HIGHLIGHT_COLOR
from fibsem_maestro.ui.widgets.icons import (
    ICON_INFO,
    ICON_NEXT,
    ICON_PREPARE,
    render_icon,
)


class Page(Enum):
    """A page of an action panel, in the order the user goes through them."""

    SNAPSHOT = "snapshot"
    """The microscope properties the action keeps in its snapshot."""

    SETTINGS = "settings"
    """The rest of the action's settings."""

    PROPAGATIONS = "propagations"
    """The propagation rules of which the action is the parent."""


PAGE_LABELS = {
    Page.SNAPSHOT: "Snapshot",
    Page.SETTINGS: "Settings",
    Page.PROPAGATIONS: "Propagations",
}
"""The name of each page, on its switcher segment and its Next button."""

PAGE_DESCRIPTIONS = {
    Page.SNAPSHOT: (
        "Set the microscope to the state this action needs, tick the properties "
        "that matter for it, and press Prepare to take a snapshot of them. The "
        "action restores the snapshot every time before it runs and updates it "
        "afterwards."
    ),
    Page.SETTINGS: "What the action does, how it does it, and how often it runs.",
    Page.PROPAGATIONS: (
        "Each time this action runs, pass some of its properties on to other "
        "actions, so that they use the values this action has just found instead "
        "of the older ones in their own snapshots."
    ),
}
"""What each page sets up, shown above it until the action has started."""

ISSUE_COLOR = "#e5484d"
"""The dot on a segment whose page shows an error."""

HELP_BACKGROUND = "#1c2e40"
"""The help box: the window colour tinted with the accent."""

HELP_BORDER = "#2c4b68"
"""The frame of the help box."""

HELP_ICON_COLOR = "#6fb3e8"
"""The help box's info icon: a lighter accent."""

_SWITCHER_OBJECT_NAME = "pageSwitcher"
_SEGMENT_OBJECT_NAME = "pageSegment"
_NUMBER_OBJECT_NAME = "pageNumber"
_FOOTER_OBJECT_NAME = "pageFooter"
_HELP_OBJECT_NAME = "pageHelp"

_SWITCHER_STYLESHEET = f"""
    QFrame#{_SWITCHER_OBJECT_NAME} {{
        background-color: {CARD_COLORS["a"][0]};
        border: 1px solid {BORDER_COLOR};
        border-radius: {CARD_RADIUS}px;
    }}
    QPushButton#{_SEGMENT_OBJECT_NAME} {{
        border: none;
        border-radius: 5px;
        background: transparent;
        padding: 0px 12px;
        min-height: 30px;
    }}
    QPushButton#{_SEGMENT_OBJECT_NAME}:hover {{
        background: {CARD_COLORS["a"][1]};
    }}
    QPushButton#{_SEGMENT_OBJECT_NAME}:checked {{
        background: {HIGHLIGHT_COLOR};
    }}
    QLabel#{_NUMBER_OBJECT_NAME} {{
        background: {BORDER_COLOR};
        border-radius: 9px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel#{_NUMBER_OBJECT_NAME}[current="true"] {{
        background: white;
        color: {HIGHLIGHT_COLOR};
    }}
"""
"""The segments in a rounded strip, like the tools; the current one filled with the accent."""

_FOOTER_STYLESHEET = f"""
    QFrame#{_FOOTER_OBJECT_NAME} {{
        border: none;
        border-top: 1px solid {BORDER_COLOR};
    }}
"""
"""A divider above the footer."""

_HELP_STYLESHEET = f"""
    QFrame#{_HELP_OBJECT_NAME} {{
        background-color: {HELP_BACKGROUND};
        border: 1px solid {HELP_BORDER};
        border-radius: {CARD_RADIUS}px;
    }}
    QFrame#{_HELP_OBJECT_NAME} QLabel {{
        background: transparent;
        border: none;
    }}
"""
"""A rounded box tinted with the accent, set apart from the forms."""

_NUMBER_SIZE = 18  # px
_DOT_SIZE = 8  # px
_FOOTER_ICON_SIZE = 16  # px
_HELP_ICON_SIZE = 18  # px


class _Segment(QPushButton):
    """
    One segment of the switcher: the page's number in a circle, its name, and an issue dot.

    Args:
        number: The page's number, from 1.
        label: The page's name.
        parent: Parent widget.
    """

    def __init__(self, number: int, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(_SEGMENT_OBJECT_NAME)
        self.setCheckable(True)
        self.setAccessibleName(label)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(7)

        self._number = QLabel(str(number))
        self._number.setObjectName(_NUMBER_OBJECT_NAME)
        self._number.setFixedSize(_NUMBER_SIZE, _NUMBER_SIZE)
        self._number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._number)

        self._label = QLabel(label)
        layout.addWidget(self._label)

        # the labels are drawn on the button; clicks go to the button
        for child in (self._number, self._label):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._label.setStyleSheet("background: transparent;")

        self._dot = QLabel(self)
        self._dot.setFixedSize(_DOT_SIZE, _DOT_SIZE)
        self._dot.setStyleSheet(
            f"background: {ISSUE_COLOR}; border-radius: {_DOT_SIZE // 2}px;"
        )
        self._dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._dot.hide()

        self.setMinimumWidth(layout.sizeHint().width())
        self.toggled.connect(self._on_toggled)

    @property
    def text_label(self) -> QLabel:
        """The label showing the page's name."""
        return self._label

    @property
    def has_issue(self) -> bool:
        """Whether the segment shows the issue dot."""
        return not self._dot.isHidden()

    def set_issue(self, issue: bool) -> None:
        """
        Show or hide the issue dot.

        Args:
            issue: Whether the page shows an error.
        """
        self._dot.setVisible(issue)
        self._dot.raise_()

    def resizeEvent(self, a0: QResizeEvent | None) -> None:
        """Keep the issue dot in the top-right corner."""
        super().resizeEvent(a0)
        self._dot.move(self.width() - _DOT_SIZE - 4, 3)

    def _on_toggled(self, checked: bool) -> None:
        self._number.setProperty("current", checked)
        # a dynamic property selects its style only after a polish
        style = self._number.style()
        if style is not None:
            style.unpolish(self._number)
            style.polish(self._number)
        font = self._label.font()
        font.setBold(checked)
        self._label.setFont(font)


class PageSwitcher(QFrame):
    """
    Numbered segments choosing the page of an action panel; a dot marks a page with an error.

    Args:
        pages: The pages, in order.
        parent: Parent widget.
    """

    page_selected = pyqtSignal(object)
    """The user clicked the segment of a `Page`."""

    def __init__(self, pages: list[Page], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(_SWITCHER_OBJECT_NAME)
        self.setStyleSheet(_SWITCHER_STYLESHEET)
        self.setAccessibleName("Pages")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)

        self._segments: dict[Page, _Segment] = {}
        for number, page in enumerate(pages, start=1):
            segment = _Segment(number, PAGE_LABELS[page])
            segment.clicked.connect(lambda _=False, p=page: self._on_clicked(p))
            layout.addWidget(segment)
            self._segments[page] = segment

    @property
    def pages(self) -> tuple[Page, ...]:
        """The pages, in order."""
        return tuple(self._segments)

    def segment(self, page: Page) -> QPushButton:
        """
        The segment of a page.

        Args:
            page: One of `pages`.

        Returns:
            The segment's button.
        """
        return self._segments[page]

    def has_issue(self, page: Page) -> bool:
        """
        Whether a page's segment shows the issue dot.

        Args:
            page: One of `pages`.

        Returns:
            True if the dot is shown.
        """
        return self._segments[page].has_issue

    def set_current(self, page: Page) -> None:
        """
        Show which page is shown.

        Args:
            page: One of `pages`.
        """
        for each, segment in self._segments.items():
            segment.setChecked(each is page)

    def set_issue(self, page: Page, issue: bool) -> None:
        """
        Show or hide the issue dot of a page.

        Args:
            page: One of `pages`.
            issue: Whether the page shows an error.
        """
        self._segments[page].set_issue(issue)

    def _on_clicked(self, page: Page) -> None:
        # a click on the current segment would uncheck it
        self._segments[page].setChecked(True)
        self.page_selected.emit(page)


class HelpBox(QFrame):
    """
    A tinted box with an info icon, describing what the page shown sets up.

    Args:
        parent: Parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(_HELP_OBJECT_NAME)
        self.setStyleSheet(_HELP_STYLESHEET)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 9, 14, 9)
        layout.setSpacing(10)

        icon = QLabel()
        icon.setPixmap(
            render_icon(
                ICON_INFO,
                QColor(HELP_ICON_COLOR),
                _HELP_ICON_SIZE,
                self.devicePixelRatioF(),
            )
        )
        icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)

        self._text = QLabel()
        self._text.setWordWrap(True)
        layout.addWidget(self._text, 1)

    @property
    def text(self) -> str:
        """The description shown."""
        return self._text.text()

    def set_page(self, page: Page) -> None:
        """
        Describe a page.

        Args:
            page: The page shown.
        """
        self._text.setText(PAGE_DESCRIPTIONS[page])


class GuideFooter(QFrame):
    """
    The bottom of an action panel guiding through its pages: one button, Prepare or Next.

    Args:
        parent: Parent widget.
    """

    prepare_clicked = pyqtSignal()
    """The button showed Prepare and was clicked."""

    next_clicked = pyqtSignal()
    """The button showed Next and was clicked."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(_FOOTER_OBJECT_NAME)
        self.setStyleSheet(_FOOTER_STYLESHEET)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.addStretch(1)

        self._button = QPushButton()
        self._button.setMinimumHeight(32)
        self._button.setStyleSheet(
            f"QPushButton {{ background: {HIGHLIGHT_COLOR}; color: white; "
            "border-radius: 5px; padding: 0px 14px; }"
            "QPushButton:disabled { background: #37414F; color: #788d9c; }"
        )
        self._button.clicked.connect(self._on_clicked)
        layout.addWidget(self._button)
        self._prepare = False

    @property
    def button(self) -> QPushButton:
        """The footer's button."""
        return self._button

    @property
    def shows_prepare(self) -> bool:
        """Whether the button shows Prepare (rather than Next)."""
        return self._prepare

    def show_prepare(self, enabled: bool) -> None:
        """
        Make the button take a snapshot.

        Args:
            enabled: Whether Prepare can be used now.
        """
        self._prepare = True
        self._button.setText("Prepare")
        self._button.setIcon(self._icon(ICON_PREPARE))
        # the icon before the text
        self._button.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._button.setEnabled(enabled)

    def show_next(self, page: Page) -> None:
        """
        Make the button go to the next page.

        Args:
            page: The next page.
        """
        self._prepare = False
        self._button.setText(f"Next: {PAGE_LABELS[page]}")
        self._button.setIcon(self._icon(ICON_NEXT))
        # the chevron after the text
        self._button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._button.setEnabled(True)

    def _icon(self, body: str) -> QIcon:
        pixmap = render_icon(
            body, QColor("white"), _FOOTER_ICON_SIZE, self.devicePixelRatioF()
        )
        self._button.setIconSize(QSize(_FOOTER_ICON_SIZE, _FOOTER_ICON_SIZE))
        return QIcon(pixmap)

    def _on_clicked(self) -> None:
        if self._prepare:
            self.prepare_clicked.emit()
        else:
            self.next_clicked.emit()
