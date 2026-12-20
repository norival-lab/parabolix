"""Tests for lightweight RAM wind vision, template bank, and Vision UI."""

from __future__ import annotations

import math
import os
import warnings

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication

from parabolix.storage import MobilesStore, SettingsStore
from parabolix.ui.hud_bar import HudBarWindow
from parabolix.ui.roi_selector import RoiSelectorOverlay
from parabolix.wind_vision import (
    WindTemplateStore,
    WindVisionTracker,
    detect_wind_direction,
    is_image_blank_or_black,
    learn_wind_number,
    recognize_wind_number,
)


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


SEVEN_SEG = {
    "0": "abcdef",
    "1": "bc",
    "2": "abged",
    "3": "abgcd",
    "4": "fgbc",
    "5": "afgcd",
    "6": "afgecd",
    "7": "abc",
    "8": "abcdefg",
    "9": "abfgcd",
}


def _draw_7seg_digit(p: QPainter, ch: str, x: float, y: float, w: float, h: float, color: QColor) -> None:
    t = max(2.0, w * 0.22)
    segs = SEVEN_SEG[ch]
    p.setBrush(color)
    p.setPen(Qt.PenStyle.NoPen)
    if "a" in segs:
        p.drawRect(int(x), int(y), int(w), int(t))
    if "d" in segs:
        p.drawRect(int(x), int(y + h - t), int(w), int(t))
    if "g" in segs:
        p.drawRect(int(x), int(y + h / 2 - t / 2), int(w), int(t))
    if "f" in segs:
        p.drawRect(int(x), int(y), int(t), int(h / 2))
    if "e" in segs:
        p.drawRect(int(x), int(y + h / 2), int(t), int(h / 2))
    if "b" in segs:
        p.drawRect(int(x + w - t), int(y), int(t), int(h / 2))
    if "c" in segs:
        p.drawRect(int(x + w - t), int(y + h / 2), int(t), int(h / 2))


def _make_wind_circle(
    strength: int,
    arrow_deg: int,
    size: int = 64,
    include_arrow: bool = True,
    zero_pad: bool = False,
) -> QImage:
    """Render a synthetic GunBound WC-like wind circle for deterministic vision testing."""
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor(35, 39, 44))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    cx, cy = size / 2.0, size / 2.0
    # Outer metallic cyan ring
    p.setBrush(QColor(68, 72, 71))
    p.setPen(QPen(QColor(139, 193, 177), 3.0))
    p.drawEllipse(QPointF(cx, cy), size * 0.44, size * 0.44)

    # Warm gold arrow pointing to arrow_deg
    if include_arrow and strength > 0:
        p.save()
        p.translate(cx, cy)
        p.rotate(-arrow_deg)
        p.setBrush(QColor(215, 165, 85))
        p.setPen(Qt.PenStyle.NoPen)
        poly = QPolygonF(
            [
                QPointF(size * 0.37, 0.0),
                QPointF(size * 0.06, -size * 0.14),
                QPointF(-size * 0.10, -size * 0.05),
                QPointF(-size * 0.10, size * 0.05),
                QPointF(size * 0.06, size * 0.14),
            ]
        )
        p.drawPolygon(poly)
        p.restore()

    # Centered neutral bright 7-segment digits (independent of offscreen system fonts)
    text = f"{strength:02d}" if zero_pad else str(strength)
    dw, dh, gap = size * 0.16, size * 0.30, size * 0.05
    total_w = len(text) * dw + (len(text) - 1) * gap
    start_x = cx - total_w / 2.0
    start_y = cy - dh / 2.0
    for idx, ch in enumerate(text):
        _draw_7seg_digit(p, ch, start_x + idx * (dw + gap), start_y, dw, dh, QColor(235, 238, 240))
    p.end()
    return img


def _ang_diff(a: int, b: int) -> int:
    d = abs(a - b) % 360
    return min(d, 360 - d)


def test_blank_and_black_detection() -> None:
    black = QImage(64, 64, QImage.Format.Format_RGB32)
    black.fill(QColor(0, 0, 0))
    assert is_image_blank_or_black(black) is True

    circle = _make_wind_circle(12, 90)
    assert is_image_blank_or_black(circle) is False


def test_arrow_direction_8_ways_and_invert() -> None:
    for target in (0, 45, 90, 135, 180, 225, 270, 315):
        img = _make_wind_circle(10, target)
        deg, conf = detect_wind_direction(img)
        assert deg is not None, f"Failed to detect {target}°"
        assert conf > 0.25
        assert _ang_diff(deg, target) <= 18, f"Expected {target}°, got {deg}°"

        inv_deg, _ = detect_wind_direction(img, invert_180=True)
        assert inv_deg is not None
        assert _ang_diff(inv_deg, (target + 180) % 360) <= 18


def test_template_learning_and_recognition_round_trip(tmp_path) -> None:
    _get_app()
    tpl_path = tmp_path / "wind_templates.json"
    store = WindTemplateStore(path=tpl_path)
    assert store.learned_digits() == set()

    # Teach 0-9 using clean synthetic circles (without arrow covering digits)
    for d in range(10):
        assert learn_wind_number(_make_wind_circle(d, 0, include_arrow=False), d, store) is True

    reloaded = WindTemplateStore(path=tpl_path)
    assert reloaded.learned_digits() == set("0123456789")

    # Verify 1-digit recognition
    for d in range(10):
        val, conf = recognize_wind_number(_make_wind_circle(d, 0, include_arrow=False), reloaded, min_conf=0.65)
        assert val == d, f"Expected {d}, got {val} (conf={conf})"

    # Teach two-digit samples so tight 2-digit kerning is also covered
    for v in (12, 18, 24, 26):
        assert learn_wind_number(_make_wind_circle(v, 0, include_arrow=False), v, reloaded) is True

    for v in (12, 18, 24, 26):
        val, conf = recognize_wind_number(_make_wind_circle(v, 0, include_arrow=False), reloaded, min_conf=0.65)
        assert val == v, f"Expected {v}, got {val} (conf={conf})"


def test_tracker_debounce_manual_override_and_instant(tmp_path) -> None:
    _get_app()
    store = WindTemplateStore(path=tmp_path / "wind_templates.json")
    for d in (0, 1, 2, 5):
        learn_wind_number(_make_wind_circle(d, 0, include_arrow=False), d, store)

    tracker = WindVisionTracker()
    img_a = _make_wind_circle(5, 90)
    img_b = _make_wind_circle(2, 180)

    # Auto mode requires 2 consecutive matching frames
    r1, apply1 = tracker.analyze_image(img_a, store, instant=False)
    assert apply1 is False
    r2, apply2 = tracker.analyze_image(img_a, store, instant=False)
    assert apply2 is True
    assert r2.angle_deg is not None and _ang_diff(r2.angle_deg, 90) <= 18

    # Same frame again must NOT override manual changes
    _r3, apply3 = tracker.analyze_image(img_a, store, instant=False)
    assert apply3 is False

    # Instant mode applies immediately in 1 frame
    r4, apply4 = tracker.analyze_image(img_b, store, instant=True)
    assert apply4 is True
    assert r4.angle_deg is not None and _ang_diff(r4.angle_deg, 180) <= 18


def test_vision_popover_and_roi_selector_smoke(tmp_path) -> None:
    _get_app()
    warnings.simplefilter("error")
    mobiles = MobilesStore(path=tmp_path / "mobiles.json")
    settings = SettingsStore(path=tmp_path / "settings.json")
    w = HudBarWindow(mobiles, settings, enable_tray=False)
    w.wind_templates = WindTemplateStore(path=tmp_path / "wind_templates.json")
    w.show()
    w.toggle_popover("vision")
    w.wind_roi = (100, 100, 64, 64)
    w.wind_tracker.analyze_image(_make_wind_circle(5, 45), w.wind_templates, instant=True)
    w.recalculate()
    w.learn_current_wind_number()
    w.set_wind_auto_read(True)
    w.set_wind_auto_read(False)
    w.close()

    sel = RoiSelectorOverlay()
    sel.show()
    sel.close()


def test_zero_padded_two_digit_winds(tmp_path) -> None:
    _get_app()
    store = WindTemplateStore(path=tmp_path / "wind_templates.json")

    for v in (0, 5, 9):
        img = _make_wind_circle(v, 0, include_arrow=False, zero_pad=True)
        assert learn_wind_number(img, v, store) is True

    assert {"0", "5", "9"}.issubset(store.learned_digits())

    for v in (0, 5, 9):
        val, conf = recognize_wind_number(_make_wind_circle(v, 0, include_arrow=False, zero_pad=True), store, min_conf=0.65)
        assert val == v, f"Expected {v:02d}, got {val} (conf={conf})"
        assert conf >= 0.85
