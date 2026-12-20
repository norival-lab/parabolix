"""Interactive 360-degree wind compass widget painted with QPainter."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


SNAP_ANGLES = (0, 45, 90, 135, 180, 225, 270, 315, 360)


class WindCompassWidget(QWidget):
    """Compact circular wind compass supporting click/drag angle & wheel strength."""

    angle_changed = Signal(int)
    strength_delta = Signal(int)

    def __init__(self, size: int = 40, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = size
        self._wind_deg = 180
        self._wind_strength = 1
        self._dragging = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setToolTip(
            "Direção do vento: clique ou arraste para girar (0°–359°).\n"
            "Rodinha do mouse: ajusta força (±1, Shift ±5)."
        )

    def set_compass_size(self, size: int) -> None:
        clamped = max(30, min(64, int(size)))
        if clamped != self._size:
            self._size = clamped
            self.setFixedSize(clamped, clamped)
            self.update()

    def set_wind(self, strength: int, deg: int) -> None:
        deg_norm = int(round(deg)) % 360
        if self._wind_strength != strength or self._wind_deg != deg_norm:
            self._wind_strength = strength
            self._wind_deg = deg_norm
            self.update()

    def _update_angle_from_pos(self, pos: QPointF) -> None:
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        dx = pos.x() - cx
        dy = pos.y() - cy
        if abs(dx) < 1.5 and abs(dy) < 1.5:
            return
        # Physics convention: 0° right, 90° up, 180° left, 270° down
        deg = round(math.degrees(math.atan2(-dy, dx)))
        if deg < 0:
            deg += 360
        for snap in SNAP_ANGLES:
            if abs(deg - snap) <= 5:
                deg = snap % 360
                break
        if deg != self._wind_deg:
            self._wind_deg = deg
            self.update()
            self.angle_changed.emit(deg)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._update_angle_from_pos(event.position())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._update_angle_from_pos(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = 5 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1
        self.strength_delta.emit(step if delta > 0 else -step)
        event.accept()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = min(cx, cy) - 1.5

        # Outer dark ring
        painter.setBrush(QColor(7, 12, 20, 232))
        painter.setPen(QPen(QColor(148, 186, 232, 115), 1.4))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

        # Cardinal tick marks
        tick_pen = QPen(QColor(148, 186, 232, 95), 1.0)
        painter.setPen(tick_pen)
        for deg in (0, 90, 180, 270):
            rad = math.radians(deg)
            x1 = cx + math.cos(rad) * (radius - 3.5)
            y1 = cy - math.sin(rad) * (radius - 3.5)
            x2 = cx + math.cos(rad) * (radius - 0.5)
            y2 = cy - math.sin(rad) * (radius - 0.5)
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Wind arrow
        size = float(min(self.width(), self.height()))
        stroke_w = max(1.6, size * 0.055)
        head_len = max(5.5, size * 0.19)
        head_wing = max(2.8, size * 0.095)
        arrow_color = QColor(100, 116, 139) if self._wind_strength <= 0 else QColor(250, 204, 21)
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(-self._wind_deg)

        shaft_pen = QPen(arrow_color, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(shaft_pen)
        painter.drawLine(QPointF(0.0, 0.0), QPointF(radius - head_len * 0.65, 0.0))

        painter.setBrush(arrow_color)
        painter.setPen(Qt.PenStyle.NoPen)
        head = QPolygonF(
            [
                QPointF(radius - 1.0, 0.0),
                QPointF(radius - head_len, -head_wing),
                QPointF(radius - head_len, head_wing),
            ]
        )
        painter.drawPolygon(head)
        painter.restore()

        # Center wind strength badge
        badge_r = max(7.5, radius * 0.50)
        painter.setBrush(QColor(12, 18, 28, 240))
        painter.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
        painter.drawEllipse(QPointF(cx, cy), badge_r, badge_r)

        font = QFont("Consolas", max(7, int(round(size * 0.22))))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(148, 163, 184) if self._wind_strength <= 0 else QColor(254, 240, 138))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, str(self._wind_strength))
