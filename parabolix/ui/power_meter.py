"""Compact 0-4 segmented power meter widget painted with QPainter."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from parabolix.physics import MAX_POWER


class PowerMeterWidget(QWidget):
    def __init__(self, width: int = 96, height: int = 9, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._power: Optional[float] = 2.43
        self.setMinimumWidth(width)
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_meter_scale(self, scale: float) -> None:
        s = max(0.75, min(1.45, float(scale)))
        self.setMinimumWidth(max(68, round(96 * s)))
        self.setFixedHeight(max(7, round(9 * s)))
        self.update()

    def set_power(self, power: Optional[float]) -> None:
        if self._power != power:
            self._power = power
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = rect.height() / 2.0

        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)

        # Dark track background
        painter.setBrush(QColor(7, 11, 18, 228))
        painter.setPen(QPen(QColor(148, 186, 232, 80), 1.0))
        painter.drawRoundedRect(rect, radius, radius)

        # Gradient fill
        if self._power is not None and self._power > 0:
            ratio = max(0.0, min(1.0, self._power / MAX_POWER))
            fill_w = rect.width() * ratio
            painter.save()
            painter.setClipPath(clip)
            grad = QLinearGradient(rect.left(), 0.0, rect.right(), 0.0)
            grad.setColorAt(0.00, QColor("#22c55e"))
            grad.setColorAt(0.32, QColor("#84cc16"))
            grad.setColorAt(0.58, QColor("#facc15"))
            grad.setColorAt(0.80, QColor("#f97316"))
            grad.setColorAt(1.00, QColor("#ef4444"))
            painter.fillRect(QRectF(rect.left(), rect.top(), fill_w, rect.height()), grad)
            painter.restore()

        # Bar dividers at 1, 2, 3
        painter.setPen(QPen(QColor(255, 255, 255, 95), 1.0))
        for frac in (0.25, 0.50, 0.75):
            x = rect.left() + rect.width() * frac
            painter.drawLine(int(x), int(rect.top()), int(x), int(rect.bottom()))

        # Bright marker needle
        if self._power is not None:
            ratio = max(0.0, min(1.0, self._power / MAX_POWER))
            nx = max(rect.left() + 1.0, min(rect.right() - 1.0, rect.left() + rect.width() * ratio))
            painter.setPen(QPen(QColor("#ffffff"), 2.0))
            painter.drawLine(int(nx), int(rect.top()), int(nx), int(rect.bottom()))
