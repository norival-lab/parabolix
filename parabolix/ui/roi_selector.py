"""Fullscreen translucent rectangle selector to mark the game's wind circle."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class RoiSelectorOverlay(QWidget):
    """Lets the user drag a box over the wind circle (ESC or right-click cancels)."""

    roi_selected = Signal(int, int, int, int)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._start: Optional[QPoint] = None
        self._current: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.virtualGeometry())

    def _selection_rect(self) -> Optional[QRect]:
        if self._start is None or self._current is None:
            return None
        return QRect(self._start, self._current).normalized()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            self.close()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._current = self._start
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._start is not None:
            self._current = event.position().toPoint()
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._start is not None:
            rect = self._selection_rect()
            self._start = None
            self._current = None
            if rect is not None and rect.width() >= 24 and rect.height() >= 24:
                top_left = self.mapToGlobal(rect.topLeft())
                self.close()
                self.roi_selected.emit(top_left.x(), top_left.y(), rect.width(), rect.height())
            else:
                self.cancelled.emit()
                self.close()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        full_path = QPainterPath()
        full_path.addRect(self.rect())

        sel = self._selection_rect()
        if sel is not None and sel.width() > 2 and sel.height() > 2:
            cut_path = QPainterPath()
            cut_path.addRect(sel)
            painter.fillPath(full_path.subtracted(cut_path), QColor(8, 13, 22, 135))

            painter.setPen(QPen(QColor(56, 189, 248), 2.0))
            painter.drawRect(sel)

            # Subtle inner circle guide to align the wind wheel
            painter.setPen(QPen(QColor(110, 231, 183, 175), 1.3, Qt.PenStyle.DashLine))
            painter.drawEllipse(sel.adjusted(2, 2, -2, -2))

            label = f"{sel.width()} × {sel.height()} px"
            badge_x = sel.left()
            badge_y = max(8, sel.top() - 24)
            painter.setBrush(QColor(12, 18, 28, 225))
            painter.setPen(QPen(QColor(56, 189, 248, 190), 1.0))
            painter.drawRoundedRect(badge_x, badge_y, 92, 20, 4, 4)
            painter.setPen(QColor(224, 242, 254))
            painter.drawText(badge_x, badge_y, 92, 20, Qt.AlignmentFlag.AlignCenter, label)
        else:
            painter.fillRect(self.rect(), QColor(8, 13, 22, 135))

        # Top guidance pill
        msg = "Arraste um quadrado justo em volta do círculo do vento  ·  ESC ou botão direito cancela"
        pill_w = min(self.width() - 40, 560)
        pill_x = (self.width() - pill_w) // 2
        painter.setBrush(QColor(12, 18, 28, 235))
        painter.setPen(QPen(QColor(56, 189, 248, 210), 1.4))
        painter.drawRoundedRect(pill_x, 22, pill_w, 34, 8, 8)
        painter.setPen(QColor(241, 245, 249))
        painter.drawText(pill_x, 22, pill_w, 34, Qt.AlignmentFlag.AlignCenter, msg)
