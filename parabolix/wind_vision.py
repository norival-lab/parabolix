"""Lightweight in-memory wind circle vision (arrow direction + automatic ONNX digit OCR)."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import sys
from typing import Optional

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QImage

from parabolix.storage import get_base_dir


NORM_SIZE = 64
DIGIT_CLASS_INDICES = (6749, 4410, 78, 7721, 5806, 6977, 5961, 409, 6979, 2879)
DEFAULT_OCR_MIN_CONF = 0.45


@dataclass(slots=True)
class WindReading:
    strength: Optional[int]
    strength_conf: float
    angle_deg: Optional[int]
    angle_conf: float
    is_black_screen: bool = False
    signature: str = ""
    ocr_error: str = ""


def capture_roi_image(roi: tuple[int, int, int, int]) -> Optional[QImage]:
    """Capture a screen rectangle directly into RAM (zero disk writes)."""
    x, y, w, h = (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))
    if w < 16 or h < 16:
        return None
    center = QPoint(x + w // 2, y + h // 2)
    screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
    if screen is None:
        return None
    geo = screen.geometry()
    local_x = x - geo.x()
    local_y = y - geo.y()
    pixmap = screen.grabWindow(0, local_x, local_y, w, h)
    if pixmap.isNull():
        return None
    return pixmap.toImage().convertToFormat(QImage.Format.Format_RGB32)


def is_image_blank_or_black(img: QImage) -> bool:
    """Detect blocked/black capture or solid blank region."""
    if img.isNull() or img.width() < 8 or img.height() < 8:
        return True
    rgb = img.convertToFormat(QImage.Format.Format_RGB32)
    step_x = max(1, rgb.width() // 10)
    step_y = max(1, rgb.height() // 10)
    min_lum = 255.0
    max_lum = 0.0
    for y in range(0, rgb.height(), step_y):
        for x in range(0, rgb.width(), step_x):
            c = rgb.pixelColor(x, y)
            lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            if lum < min_lum:
                min_lum = lum
            if lum > max_lum:
                max_lum = lum
    return (max_lum - min_lum) < 6.0


def _normalize_image(img: QImage) -> QImage:
    return img.convertToFormat(QImage.Format.Format_RGB32).scaled(
        NORM_SIZE,
        NORM_SIZE,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _ang_diff(a: float, b: float) -> float:
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


def detect_wind_direction(img: QImage, invert_180: bool = False) -> tuple[Optional[int], float]:
    """Estimate 360-degree wind arrow direction (0=right, 90=up, 180=left, 270=down)."""
    if is_image_blank_or_black(img):
        return None, 0.0

    norm = _normalize_image(img)
    cx = (NORM_SIZE - 1) / 2.0
    cy = (NORM_SIZE - 1) / 2.0

    ring_lums: list[float] = []
    pixels: list[tuple[float, float, float, int, int, int, float]] = []

    for y in range(NORM_SIZE):
        dy = y - cy
        for x in range(NORM_SIZE):
            dx = x - cx
            dist = math.hypot(dx, dy)
            if 8.0 <= dist <= 25.5:
                c = norm.pixelColor(x, y)
                r, g, b = c.red(), c.green(), c.blue()
                lum = 0.299 * r + 0.587 * g + 0.114 * b
                ring_lums.append(lum)
                pixels.append((dx, dy, dist, r, g, b, lum))

    if not ring_lums:
        return None, 0.0

    ring_lums.sort()
    bg_lum = ring_lums[int(len(ring_lums) * 0.25)]

    # Build 72-bin (5° each) angular histogram of arrow signal
    num_bins = 72
    bins = [0.0] * num_bins
    total_weight = 0.0
    weighted_pts: list[tuple[float, float, float, float]] = []

    for dx, dy, dist, r, g, b, lum in pixels:
        warm = max(0.0, float(r - b))
        vivid = float(max(r, g, b) - min(r, g, b))
        bright_delta = max(0.0, lum - bg_lum - 18.0)

        # Favor warm-gold/colored arrow pixels (like GB WC) and vivid cyan/yellow arrows
        score = 0.0
        if warm > 24.0 and lum > bg_lum + 15.0:
            score = warm * 1.45 + bright_delta * 0.45
        elif vivid > 34.0 and lum > bg_lum + 22.0 and dist >= 10.0:
            score = vivid * 0.9 + bright_delta * 0.35

        if score <= 0.0:
            continue

        # Weight slightly outward so the arrow tip & shaft dominate center digits
        r_weight = 0.4 + 0.8 * (dist / 26.5)
        w = score * r_weight
        ang = (math.degrees(math.atan2(-dy, dx)) + 360.0) % 360.0
        idx = int(ang // 5.0) % num_bins
        bins[idx] += w
        total_weight += w
        weighted_pts.append((ang, dist, w, score))

    if total_weight < 450.0 or len(weighted_pts) < 12:
        return None, 0.0

    # Smooth circularly with [0.25, 0.5, 0.25]
    smoothed = [
        0.25 * bins[(i - 1) % num_bins] + 0.5 * bins[i] + 0.25 * bins[(i + 1) % num_bins]
        for i in range(num_bins)
    ]

    # Pick strongest axis (i vs i + 36 -> opposite halves)
    best_axis_idx = 0
    best_axis_val = -1.0
    half = num_bins // 2
    for i in range(half):
        pair_val = smoothed[i] + smoothed[i + half]
        if pair_val > best_axis_val:
            best_axis_val = pair_val
            best_axis_idx = i

    axis_deg_a = best_axis_idx * 5.0 + 2.5
    axis_deg_b = (axis_deg_a + 180.0) % 360.0

    # Resolve tip vs tail along the axis:
    # A wide arrowhead concentrates mass further out and/or more intensely on one end
    def _half_metrics(target_deg: float) -> tuple[float, float, float]:
        w_sum = 0.0
        r_sum = 0.0
        near_peak = 0.0
        for ang, dist, w, _ in weighted_pts:
            d = _ang_diff(ang, target_deg)
            if d <= 28.0:
                w_sum += w
                r_sum += w * dist
            if d <= 18.0:
                near_peak += w
        mean_r = (r_sum / w_sum) if w_sum > 0.0 else 0.0
        return w_sum, mean_r, near_peak

    wa, ra, pa = _half_metrics(axis_deg_a)
    wb, rb, pb = _half_metrics(axis_deg_b)

    # Combine radial reach and angular mass to pick the tip direction
    if abs(pa - pb) > 0.12 * max(pa, pb, 1.0):
        chosen_deg = axis_deg_a if pa > pb else axis_deg_b
    elif abs(ra - rb) > 0.4:
        chosen_deg = axis_deg_a if ra > rb else axis_deg_b
    else:
        chosen_deg = axis_deg_a if wa >= wb else axis_deg_b

    # Refine chosen angle using weighted circular mean within ±22° of chosen_deg
    sin_s = 0.0
    cos_s = 0.0
    ref_w = 0.0
    for ang, _dist, w, _ in weighted_pts:
        if _ang_diff(ang, chosen_deg) <= 22.0:
            rad = math.radians(ang)
            sin_s += w * math.sin(rad)
            cos_s += w * math.cos(rad)
            ref_w += w
    if ref_w > 0.0 and (abs(sin_s) > 1e-6 or abs(cos_s) > 1e-6):
        refined = (math.degrees(math.atan2(sin_s, cos_s)) + 360.0) % 360.0
    else:
        refined = chosen_deg

    if invert_180:
        refined = (refined + 180.0) % 360.0

    # Confidence from energy concentrated within ±20° of the detected axis
    axis_window_w = sum(
        w for ang, _dist, w, _ in weighted_pts
        if _ang_diff(ang, axis_deg_a) <= 22.0 or _ang_diff(ang, axis_deg_b) <= 22.0
    )
    conf_raw = axis_window_w / max(total_weight, 1e-6)
    conf = max(0.0, min(1.0, (conf_raw - 0.18) / 0.62))
    return int(round(refined)) % 360, round(conf, 3)


def resolve_ocr_model_path(custom_path: Optional[Path] = None) -> Optional[Path]:
    """Locate the bundled wind_ocr.onnx model file."""
    candidates: list[Path] = []
    if custom_path is not None:
        candidates.append(Path(custom_path))
    candidates.append(get_base_dir() / "data" / "models" / "wind_ocr.onnx")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "data" / "models" / "wind_ocr.onnx")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _qimage_to_rgb_array(img: QImage) -> np.ndarray:
    rgba = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = rgba.width(), rgba.height()
    bpl = rgba.bytesPerLine()
    buf = np.frombuffer(rgba.constBits(), dtype=np.uint8).reshape((h, bpl))
    return buf[:, : w * 4].reshape((h, w, 4))[:, :, :3].copy()


def _preprocess_for_ocr(img: QImage) -> np.ndarray:
    """Warm-dampened percentile-stretched grayscale tensor (1, 1, 64, W) in [0, 1]."""
    rgb = _qimage_to_rgb_array(img).astype(np.float32)
    h, w, _ = rgb.shape
    y0, y1 = int(h * 0.27), int(h * 0.73)
    x0, x1 = int(w * 0.16), int(w * 0.84)
    crop = rgb[y0:y1, x0:x1]
    r_ch, g_ch, b_ch = crop[:, :, 0], crop[:, :, 1], crop[:, :, 2]
    val = (0.299 * r_ch + 0.587 * g_ch + 0.114 * b_ch) - 0.35 * np.maximum(0.0, r_ch - b_ch)
    lo = float(np.percentile(val, 20))
    hi = float(np.percentile(val, 97))
    g8 = np.ascontiguousarray(
        (np.clip((val - lo) / max(20.0, hi - lo), 0.0, 1.0) * 255.0).astype(np.uint8)
    )
    ch, cw = g8.shape
    # Keep g8 alive until scaled pixels are copied out
    qgray = QImage(g8.data, cw, ch, cw, QImage.Format.Format_Grayscale8)
    target_w = max(1, int(cw * (64.0 / ch)))
    scaled = qgray.scaled(
        target_w,
        64,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    sbpl = scaled.bytesPerLine()
    sbuf = np.frombuffer(scaled.constBits(), dtype=np.uint8).reshape((64, sbpl))[:, :target_w]
    arr = sbuf.astype(np.float32) / 255.0
    return arr[np.newaxis, np.newaxis, :, :]


def decode_wind_logits(
    logits: np.ndarray,
    min_conf: float = DEFAULT_OCR_MIN_CONF,
) -> tuple[Optional[int], float]:
    """Decode CTC logits (T, 1, 8210) restricting non-blank peaks to digits 0-9 (0..26)."""
    if logits.ndim == 3:
        seq = logits[:, 0, :]
    elif logits.ndim == 2:
        seq = logits
    else:
        return None, 0.0

    if seq.shape[0] == 0 or seq.shape[1] <= max(DIGIT_CLASS_INDICES):
        return None, 0.0

    shifted = seq - np.max(seq, axis=1, keepdims=True)
    exps = np.exp(shifted)
    probs = exps / np.maximum(np.sum(exps, axis=1, keepdims=True), 1e-9)
    top_ids = np.argmax(seq, axis=1)

    digits: list[str] = []
    confs: list[float] = []
    prev_id = 0
    for t, tid in enumerate(top_ids):
        tid_int = int(tid)
        if tid_int != 0 and tid_int != prev_id:
            d_probs = probs[t, list(DIGIT_CLASS_INDICES)]
            best_d = int(np.argmax(d_probs))
            d_sum = float(np.sum(d_probs))
            rel_conf = float(d_probs[best_d] / max(d_sum, 1e-9))
            digits.append(str(best_d))
            confs.append(rel_conf)
        prev_id = tid_int

    if not digits or len(digits) > 2:
        return None, 0.0

    val = int("".join(digits))
    if not (0 <= val <= 26):
        return None, 0.0

    conf = float(min(confs))
    if conf < min_conf:
        return None, 0.0
    return val, round(conf, 3)


class WindNumberOcr:
    """Lazy-loaded in-memory ONNX OCR engine restricted to GunBound wind values (0-26)."""

    def __init__(self, model_path: Optional[Path] = None) -> None:
        self.model_path = Path(model_path) if model_path is not None else None
        self._session = None
        self._input_name: str = ""
        self.last_error: Optional[str] = None

    def _ensure_session(self) -> bool:
        if self._session is not None:
            return True
        path = resolve_ocr_model_path(self.model_path)
        if path is None:
            self.last_error = "Modelo wind_ocr.onnx não encontrado."
            return False
        try:
            # Import onnxruntime lazily AFTER PySide6.QtCore is loaded (avoids Windows DLL error)
            import onnxruntime as ort

            ort.set_default_logger_severity(3)
            self._session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            self._input_name = self._session.get_inputs()[0].name
            self.last_error = None
            return True
        except Exception as exc:
            self.last_error = f"Falha ao iniciar OCR: {exc}"
            return False

    def recognize(
        self,
        img: QImage,
        min_conf: float = DEFAULT_OCR_MIN_CONF,
    ) -> tuple[Optional[int], float]:
        """Recognize wind strength (0-26) directly from a QImage in RAM."""
        if is_image_blank_or_black(img) or img.width() < 12 or img.height() < 12:
            return None, 0.0
        if not self._ensure_session() or self._session is None:
            return None, 0.0
        try:
            inp = _preprocess_for_ocr(img)
            out = self._session.run(None, {self._input_name: inp})[0]
            return decode_wind_logits(out, min_conf=min_conf)
        except Exception as exc:
            self.last_error = f"Erro no OCR: {exc}"
            return None, 0.0


def compute_frame_signature(img: QImage) -> str:
    """Coarse 8x8 quantized brightness signature to detect real on-screen wind changes."""
    if img.isNull():
        return ""
    small = img.convertToFormat(QImage.Format.Format_RGB32).scaled(
        8,
        8,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )
    chars: list[str] = []
    for y in range(8):
        for x in range(8):
            c = small.pixelColor(x, y)
            lum = int(0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue())
            chars.append(f"{lum >> 4:x}")
    return "".join(chars)


class WindVisionTracker:
    """In-memory frame tracker with debounce and manual-override respect."""

    def __init__(self) -> None:
        self.last_image: Optional[QImage] = None
        self.last_reading: Optional[WindReading] = None
        self.last_applied_signature: str = ""
        self._pending: Optional[WindReading] = None
        self._pending_count: int = 0

    def reset(self) -> None:
        self.last_image = None
        self.last_reading = None
        self.last_applied_signature = ""
        self._pending = None
        self._pending_count = 0

    def _signature_diff(self, a: str, b: str) -> int:
        if not a or not b or len(a) != len(b):
            return 999
        return sum(abs(int(x, 16) - int(y, 16)) for x, y in zip(a, b))

    def _readings_match(self, a: WindReading, b: WindReading) -> bool:
        if a.strength != b.strength:
            return False
        if a.angle_deg is not None and b.angle_deg is not None:
            return _ang_diff(float(a.angle_deg), float(b.angle_deg)) <= 8.0
        return a.angle_deg == b.angle_deg

    def analyze_image(
        self,
        img: QImage,
        ocr: Optional[WindNumberOcr] = None,
        invert_180: bool = False,
        instant: bool = False,
    ) -> tuple[WindReading, bool]:
        """Analyze img in RAM and return (reading, should_apply_to_hud)."""
        self.last_image = img
        if is_image_blank_or_black(img):
            reading = WindReading(None, 0.0, None, 0.0, is_black_screen=True, signature="")
            self.last_reading = reading
            return reading, False

        sig = compute_frame_signature(img)
        angle, angle_conf = detect_wind_direction(img, invert_180=invert_180)
        strength, strength_conf = ocr.recognize(img) if ocr is not None else (None, 0.0)
        ocr_err = (ocr.last_error or "") if ocr is not None else ""
        reading = WindReading(
            strength=strength,
            strength_conf=strength_conf,
            angle_deg=angle,
            angle_conf=angle_conf,
            is_black_screen=False,
            signature=sig,
            ocr_error=ocr_err,
        )
        self.last_reading = reading

        has_value = (angle is not None and angle_conf >= 0.25) or (strength is not None)
        if not has_value:
            return reading, False

        if instant:
            self.last_applied_signature = sig
            self._pending = reading
            self._pending_count = 2
            return reading, True

        # Respect manual adjustments when the wind on screen hasn't changed
        if self.last_applied_signature and self._signature_diff(sig, self.last_applied_signature) <= 6:
            return reading, False

        if self._pending is not None and self._readings_match(self._pending, reading):
            self._pending_count += 1
        else:
            self._pending = reading
            self._pending_count = 1

        if self._pending_count >= 2:
            self.last_applied_signature = sig
            return reading, True
        return reading, False
