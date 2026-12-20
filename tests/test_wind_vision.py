"""Tests for lightweight RAM wind vision, ONNX digit OCR, and Vision UI."""

from __future__ import annotations

import os
import warnings

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication

from parabolix.storage import MobilesStore, SettingsStore
from parabolix.ui.hud_bar import HudBarWindow
from parabolix.ui.roi_selector import RoiSelectorOverlay
from parabolix.wind_vision import (
    DIGIT_CLASS_INDICES,
    WindNumberOcr,
    WindVisionTracker,
    decode_wind_logits,
    detect_wind_direction,
    is_image_blank_or_black,
    resolve_ocr_model_path,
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
    size: int = 74,
    include_arrow: bool = True,
    zero_pad: bool = False,
) -> QImage:
    """Render a synthetic GunBound WC-like wind circle for deterministic vision testing."""
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor(35, 39, 44))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    cx, cy = size / 2.0, size / 2.0
    p.setBrush(QColor(68, 72, 71))
    p.setPen(QPen(QColor(139, 193, 177), 3.0))
    p.drawEllipse(QPointF(cx, cy), size * 0.44, size * 0.44)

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

    text = f"{strength:02d}" if zero_pad else str(strength)
    dw, dh, gap = size * 0.16, size * 0.30, size * 0.06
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


def _make_logits(class_seq: list[int], boost_digit: dict[int, tuple[int, float]] | None = None) -> np.ndarray:
    """Create synthetic (T, 1, 8210) float32 logits for CTC decoding tests."""
    num_classes = 8210
    logits = np.zeros((len(class_seq), 1, num_classes), dtype=np.float32)
    for t, cid in enumerate(class_seq):
        logits[t, 0, cid] = 8.0
        if boost_digit and t in boost_digit:
            d, val = boost_digit[t]
            logits[t, 0, DIGIT_CLASS_INDICES[d]] = val
    return logits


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


def _make_3d_delta_oval_circle(deg: int, w: int = 84, h: int = 65) -> QImage:
    """Render a 16:9 stretched oval wind disc with bright HUD corners & 2-face 3D delta arrow."""
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(235, 228, 195))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    cx, cy = w / 2.0, h / 2.0
    p.setBrush(QColor(95, 130, 140))
    p.setPen(QPen(QColor(25, 28, 30), 2.5))
    p.drawEllipse(QPointF(cx, cy), w * 0.46, h * 0.46)
    p.setBrush(QColor(66, 68, 66))
    p.setPen(QPen(QColor(22, 24, 24), 2.5))
    p.drawEllipse(QPointF(cx, cy), w * 0.38, h * 0.38)
    p.save()
    p.translate(cx, cy)
    p.scale(w / 65.0, 1.0)
    p.rotate(-deg)
    r = h * 0.34
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(150, 142, 138))
    p.drawPolygon(QPolygonF([QPointF(r, 0), QPointF(-r * 0.78, -r * 0.58), QPointF(-r * 0.30, 0)]))
    p.setBrush(QColor(220, 196, 152))
    p.drawPolygon(QPolygonF([QPointF(r, 0), QPointF(-r * 0.30, 0), QPointF(-r * 0.78, r * 0.58)]))
    p.restore()
    p.end()
    return img


def test_arrow_direction_3d_delta_oval_with_hud_corners() -> None:
    for target in (0, 45, 90, 135, 180, 225, 270, 315):
        img = _make_3d_delta_oval_circle(target)
        deg, conf = detect_wind_direction(img)
        assert deg is not None, f"Failed to detect 3D delta {target}°"
        assert conf > 0.25
        assert _ang_diff(deg, target) <= 15, f"Expected {target}°, got {deg}°"

        inv_deg, _ = detect_wind_direction(img, invert_180=True)
        assert inv_deg is not None
        assert _ang_diff(inv_deg, (target + 180) % 360) <= 15


def test_decode_wind_logits_digit_only_and_bounds() -> None:
    d_idx = DIGIT_CLASS_INDICES
    # Valid sequences including repeated timesteps collapsed by CTC
    assert decode_wind_logits(_make_logits([0, d_idx[0], d_idx[0], 0, d_idx[0], 0]))[0] == 0
    assert decode_wind_logits(_make_logits([0, d_idx[7], d_idx[7], 0]))[0] == 7
    assert decode_wind_logits(_make_logits([d_idx[1], 0, d_idx[1]]))[0] == 11
    assert decode_wind_logits(_make_logits([d_idx[2], 0, d_idx[4]]))[0] == 24
    assert decode_wind_logits(_make_logits([d_idx[2], d_idx[6]]))[0] == 26

    # Out of bounds (27), 3 digits (123), and blank-only
    assert decode_wind_logits(_make_logits([d_idx[2], d_idx[7]])) == (None, 0.0)
    assert decode_wind_logits(_make_logits([d_idx[1], 0, d_idx[2], 0, d_idx[3]])) == (None, 0.0)
    assert decode_wind_logits(_make_logits([0, 0, 0])) == (None, 0.0)

    # Non-digit global peak still maps to best digit on non-blank timestep
    non_digit_id = 123
    assert non_digit_id not in d_idx
    val, conf = decode_wind_logits(
        _make_logits([0, non_digit_id, 0], boost_digit={1: (5, 7.5)})
    )
    assert val == 5
    assert conf > 0.90


def _make_vector_wind_circle(text: str, size: int = 74) -> QImage:
    """Render clean anti-aliased vector digits (font-independent for offscreen Qt)."""
    img = QImage(size, size, QImage.Format.Format_RGB32)
    img.fill(QColor(35, 39, 44))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    cx, cy = size / 2.0, size / 2.0
    p.setBrush(QColor(68, 72, 71))
    p.setPen(QPen(QColor(139, 193, 177), 3.0))
    p.drawEllipse(QPointF(cx, cy), size * 0.44, size * 0.44)

    pen = QPen(
        QColor(238, 242, 245),
        3.4,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(pen)
    dw, dh, gap = 12.0, 22.0, 7.0
    total_w = len(text) * dw + (len(text) - 1) * gap
    sx = cx - total_w / 2.0
    sy = cy - dh / 2.0
    for i, ch in enumerate(text):
        x = sx + i * (dw + gap)
        y = sy
        if ch == "0":
            p.drawRoundedRect(x, y, dw, dh, dw * 0.45, dw * 0.45)
        elif ch == "1":
            p.drawLine(QPointF(x + dw * 0.25, y + 4.0), QPointF(x + dw * 0.58, y))
            p.drawLine(QPointF(x + dw * 0.58, y), QPointF(x + dw * 0.58, y + dh))
        elif ch == "2":
            path = QPainterPath()
            path.moveTo(x, y + 5.0)
            path.cubicTo(x, y - 1.0, x + dw, y - 1.0, x + dw, y + 5.5)
            path.cubicTo(x + dw, y + 11.0, x, y + 15.0, x, y + dh)
            path.lineTo(x + dw, y + dh)
            p.drawPath(path)
        elif ch == "4":
            path = QPainterPath()
            path.moveTo(x + dw * 0.78, y + dh)
            path.lineTo(x + dw * 0.78, y)
            path.lineTo(x, y + dh * 0.68)
            path.lineTo(x + dw, y + dh * 0.68)
            p.drawPath(path)
    p.end()
    return img


def test_wind_number_ocr_end_to_end_real_model() -> None:
    _get_app()
    model_path = resolve_ocr_model_path()
    assert model_path is not None and model_path.is_file()

    ocr = WindNumberOcr(model_path=model_path)
    assert ocr._session is None  # Lazy load until first call

    black = QImage(74, 74, QImage.Format.Format_RGB32)
    black.fill(QColor(0, 0, 0))
    assert ocr.recognize(black) == (None, 0.0)
    assert ocr._session is None  # Blank frame skips loading

    for expected in (0, 11, 24):
        circle = _make_vector_wind_circle(f"{expected:02d}", size=74)
        val, conf = ocr.recognize(circle)
        assert val == expected, f"Expected {expected:02d}, got {val} (conf={conf}, err={ocr.last_error})"
        assert conf >= 0.45
    assert ocr._session is not None


def test_tracker_debounce_manual_override_and_instant() -> None:
    _get_app()
    tracker = WindVisionTracker()
    img_a = _make_wind_circle(5, 90)
    img_b = _make_wind_circle(2, 180)

    # Auto mode requires 2 consecutive matching frames
    _r1, apply1 = tracker.analyze_image(img_a, ocr=None, instant=False)
    assert apply1 is False
    r2, apply2 = tracker.analyze_image(img_a, ocr=None, instant=False)
    assert apply2 is True
    assert r2.angle_deg is not None and _ang_diff(r2.angle_deg, 90) <= 18

    # Same frame again must NOT override manual changes
    _r3, apply3 = tracker.analyze_image(img_a, ocr=None, instant=False)
    assert apply3 is False

    # Instant mode applies immediately in 1 frame
    r4, apply4 = tracker.analyze_image(img_b, ocr=None, instant=True)
    assert apply4 is True
    assert r4.angle_deg is not None and _ang_diff(r4.angle_deg, 180) <= 18


def test_vision_popover_and_roi_selector_smoke(tmp_path) -> None:
    _get_app()
    warnings.simplefilter("error")
    mobiles = MobilesStore(path=tmp_path / "mobiles.json")
    settings = SettingsStore(path=tmp_path / "settings.json")
    w = HudBarWindow(mobiles, settings, enable_tray=False)
    w.show()
    w.toggle_popover("vision")
    w.wind_roi = (100, 100, 74, 74)
    w.wind_tracker.analyze_image(_make_wind_circle(5, 45), ocr=w.wind_ocr, instant=True)
    w.recalculate()
    w.set_wind_auto_read(True)
    w.set_wind_auto_read(False)
    w.close()

    sel = RoiSelectorOverlay()
    sel.show()
    sel.close()
