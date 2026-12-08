# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

"""Painted indicators of an action list item: the next-to-run arrow and the action's mark."""

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPaintEvent, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from fibsem_maestro.ui.app.action_status import ActionMark

_MARK_COLORS = {
    ActionMark.PREPARED: "#4caf50",
    ActionMark.WARNING: "#e0a030",
    ActionMark.ERROR: "#e05252",
}
"""Colour of each drawn mark; the same orange and red as the form's field issues."""


class MarkWidget(QWidget):
    """
    Draws an action's mark: a green check, an orange triangle or a red circle.

    Draws nothing for `ActionMark.NONE`.

    Args:
        parent: Parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self._mark = ActionMark.NONE

    @property
    def mark(self) -> ActionMark:
        """The mark drawn."""
        return self._mark

    def set_mark(self, mark: ActionMark) -> None:
        """
        Draw another mark.

        Args:
            mark: The mark.
        """
        if mark != self._mark:
            self._mark = mark
            self.update()

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        """Paint the mark."""
        _ = a0
        if self._mark is ActionMark.NONE:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(_MARK_COLORS[self._mark])
        pen = QPen(color)
        pen.setWidth(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        match self._mark:
            case ActionMark.PREPARED:
                painter.setPen(pen)
                painter.drawLine(1, 6, 4, 10)
                painter.drawLine(4, 10, 11, 1)
            case ActionMark.WARNING:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawPolygon(
                    QPolygonF([QPointF(6, 0.5), QPointF(11.5, 11), QPointF(0.5, 11)])
                )
                self._draw_exclamation(painter, top=4.0, bottom=7.5, dot=9.5)
            case ActionMark.ERROR:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QRectF(0.5, 0.5, 11, 11))
                self._draw_exclamation(painter, top=3.0, bottom=6.5, dot=8.8)
        painter.end()

    @staticmethod
    def _draw_exclamation(
        painter: QPainter, top: float, bottom: float, dot: float
    ) -> None:
        """Draw a white exclamation mark centred horizontally."""
        pen = QPen(QColor("white"))
        pen.setWidthF(1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(6, top), QPointF(6, bottom))
        painter.drawPoint(QPointF(6, dot))


class ArrowWidget(QWidget):
    """
    Draws a right-pointing arrow when on.

    Args:
        parent: Parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self._on = False

    @property
    def is_on(self) -> bool:
        """Whether the arrow is drawn."""
        return self._on

    def set_on(self, on: bool) -> None:
        """
        Show or hide the arrow.

        Args:
            on: True to draw it.
        """
        if on != self._on:
            self._on = on
            self.update()

    def paintEvent(self, a0: QPaintEvent | None) -> None:
        """Paint the arrow if on."""
        _ = a0
        if not self._on:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#5a9fd4"))
        pen.setWidth(2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(1, 6, 10, 6)
        painter.drawLine(6, 2, 10, 6)
        painter.drawLine(6, 10, 10, 6)
        painter.end()
