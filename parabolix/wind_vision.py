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


def _ang_diff(a: float, b: float) -> float:
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


def _locate_inner_ellipse(lum: np.ndarray) -> tuple[float, float, float, float, bool]:
    """2-pass 36-ray scan for the dark inner bezel ring (handles 4:3 circles & 16:9 ovals)."""
    h, w = lum.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    rx, ry = w * 0.48, h * 0.48
    found_bezel = False

    for _ in range(2):
        pts_x: list[float] = []
        pts_y: list[float] = []
        crossed_count = 0
        r_min = max(5, int(min(w, h) * 0.28))
        r_max = int(max(w, h) * 0.56)
        for k in range(36):
            rad = math.radians(k * 10.0)
            ca, sa = math.cos(rad), -math.sin(rad)
            best_l = 999.0
            best_r = -1
            best_pt: Optional[tuple[int, int]] = None
            crossed_bright = False
            for r in range(r_min, r_max):
                x = int(round(cx + r * ca))
                y = int(round(cy + r * sa))
                if x < 0 or x >= w or y < 0 or y >= h:
                    break
                v = float(lum[y, x])
                if v < best_l:
                    best_l = v
                    best_r = r
                    best_pt = (x, y)
                if best_l < 58.0 and v > best_l + 22.0:
                    crossed_bright = True
                    break
            if best_pt is not None and best_l < 66.0 and (crossed_bright or best_r >= int(min(w, h) * 0.36)):
                pts_x.append(float(best_pt[0]))
                pts_y.append(float(best_pt[1]))
                if crossed_bright:
                    crossed_count += 1
        if len(pts_x) >= 22 and crossed_count >= 14:
            xs = np.array(pts_x, dtype=np.float32)
            ys = np.array(pts_y, dtype=np.float32)
            x_lo, x_hi = float(np.percentile(xs, 6)), float(np.percentile(xs, 94))
            y_lo, y_hi = float(np.percentile(ys, 6)), float(np.percentile(ys, 94))
            new_rx = 0.5 * (x_hi - x_lo)
            new_ry = 0.5 * (y_hi - y_lo)
            if new_rx >= w * 0.28 and new_ry >= h * 0.28:
                cx = 0.5 * (x_lo + x_hi)
                cy = 0.5 * (y_lo + y_hi)
                rx, ry = new_rx, new_ry
                found_bezel = True
        else:
            break
    return cx, cy, rx, ry, found_bezel


def detect_wind_direction(img: QImage, invert_180: bool = False) -> tuple[Optional[int], float]:
    """Estimate 360-degree wind arrow direction (0=right, 90=up, 180=left, 270=down).

    Handles both edge-on arrows and 3D delta ('paper-airplane') arrows with uneven
    two-face lighting, as well as 16:9 stretched oval bezels and rectangular ROIs.
    """
    if is_image_blank_or_black(img):
        return None, 0.0
    w0, h0 = img.width(), img.height()
    if w0 < 12 or h0 < 12:
        return None, 0.0

    scale = min(1.0, 72.0 / max(w0, h0))
    if scale < 1.0:
        nw = max(16, int(round(w0 * scale)))
        nh = max(16, int(round(h0 * scale)))
        work = img.convertToFormat(QImage.Format.Format_RGBA8888).scaled(
            nw,
            nh,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    else:
        work = img.convertToFormat(QImage.Format.Format_RGBA8888)

    rgb = _qimage_to_rgb_array(work).astype(np.float32)
    h, w, _ = rgb.shape
    r_ch, g_ch, b_ch = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    lum = 0.299 * r_ch + 0.587 * g_ch + 0.114 * b_ch
    warm = np.maximum(0.0, r_ch - b_ch)
    vivid = np.maximum(np.maximum(r_ch, g_ch), b_ch) - np.minimum(np.minimum(r_ch, g_ch), b_ch)

    cx, cy, rx, ry, found_bezel = _locate_inner_ellipse(lum)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    if not found_bezel:
        ux0 = (xx - cx) / max(rx, 1.0)
        uy0 = (yy - cy) / max(ry, 1.0)
        rn0 = np.hypot(ux0, uy0)
        inner_ref = lum[(rn0 >= 0.30) & (rn0 <= 0.72)]
        if inner_ref.size >= 16:
            inner_med = float(np.median(inner_ref))
            for frac in np.linspace(0.76, 0.96, 11):
                ring_vals = lum[(rn0 >= frac - 0.025) & (rn0 <= frac + 0.025)]
                if ring_vals.size >= 16 and float(np.median(ring_vals)) > inner_med + 35.0:
                    rx *= float(frac - 0.04)
                    ry *= float(frac - 0.04)
                    found_bezel = True
                    break
    ux = (xx - cx) / max(rx, 1.0)
    uy = (yy - cy) / max(ry, 1.0)
    r_norm = np.hypot(ux, uy)
    ang = (np.degrees(np.arctan2(-uy, ux)) + 360.0) % 360.0

    dx_lim, dy_lim = (0.58, 0.48) if found_bezel else (0.66, 0.56)
    r_max_lim = 0.89 if found_bezel else 0.96
    in_digit = ((ux / dx_lim) ** 2 + (uy / dy_lim) ** 2) <= 1.0
    disc = (r_norm >= 0.36) & (r_norm <= r_max_lim) & (~in_digit)
    if np.count_nonzero(disc) < 20:
        return None, 0.0

    # Cancel 3D glass-dish lighting gradient by fitting a plane to the darker 60% of disc pixels
    od_lum = lum[disc]
    p60 = float(np.percentile(od_lum, 60))
    bg_mask = disc & (lum <= p60)
    if np.count_nonzero(bg_mask) >= 12:
        a_mat = np.column_stack([ux[bg_mask], uy[bg_mask], np.ones(np.count_nonzero(bg_mask), dtype=np.float32)])
        coeffs, *_ = np.linalg.lstsq(a_mat, lum[bg_mask], rcond=None)
        bg_plane = coeffs[0] * ux + coeffs[1] * uy + coeffs[2]
    else:
        bg_plane = np.full_like(lum, float(np.median(od_lum)))

    lum_ex = np.maximum(0.0, lum - bg_plane - 18.0)
    warm_ex = np.maximum(0.0, warm - 22.0) * 0.45
    vivid_ex = np.maximum(0.0, vivid - 30.0) * 0.20
    fg = np.where(
        disc & ((lum_ex > 0.0) | ((warm > 26.0) & (lum > bg_plane + 8.0))),
        lum_ex + warm_ex + vivid_ex,
        0.0,
    )
    if float(np.sum(fg)) < 100.0:
        return None, 0.0

    bin_idx = (ang // 5.0).astype(np.int32) % 72
    w_fg = fg * (0.35 + 0.95 * np.clip(r_norm, 0.0, 1.0))
    outer_fg = np.where(r_norm >= 0.62, fg, 0.0)

    energy = np.bincount(bin_idx.ravel(), weights=w_fg.ravel(), minlength=72).astype(np.float64)
    outer_e = np.bincount(bin_idx.ravel(), weights=outer_fg.ravel(), minlength=72).astype(np.float64)
    r_sum = np.bincount(bin_idx.ravel(), weights=(w_fg * r_norm).ravel(), minlength=72).astype(np.float64)

    e_sm = 0.25 * np.roll(energy, 1) + 0.50 * energy + 0.25 * np.roll(energy, -1)
    o_sm = 0.25 * np.roll(outer_e, 1) + 0.50 * outer_e + 0.25 * np.roll(outer_e, -1)
    total_e = float(np.sum(e_sm))
    if total_e <= 1e-6:
        return None, 0.0
    e_norm = e_sm / total_e
    o_norm = o_sm / max(float(np.sum(o_sm)), 1e-6)

    scores = np.zeros(72, dtype=np.float64)
    for i in range(72):
        nose_bins = [(i + k) % 72 for k in range(-3, 4)]
        nose_narrow = [(i + k) % 72 for k in range(-2, 3)]
        flank_l = [(i + k) % 72 for k in range(9, 23)]
        flank_r = [(i - k) % 72 for k in range(9, 23)]
        rear_l = [(i + 36 + k) % 72 for k in range(2, 12)]
        rear_r = [(i + 36 - k) % 72 for k in range(2, 12)]
        rear_c = [(i + 36 + k) % 72 for k in range(-3, 4)]

        nose_e = float(np.sum(e_norm[nose_bins]))
        if nose_e < 0.08:
            scores[i] = -1.0
            continue

        nose_o = float(np.sum(o_norm[nose_narrow]))
        flank_e = float(np.sum(e_norm[flank_l]) + np.sum(e_norm[flank_r]))
        rl = float(np.sum(e_norm[rear_l]))
        rr = float(np.sum(e_norm[rear_r]))
        rc = float(np.sum(e_norm[rear_c]))
        rear_total = float(np.sum(e_norm[[(i + 36 + k) % 72 for k in range(-11, 12)]]))
        delta_sym = 2.0 * min(rl, rr)

        nose_w_sum = float(np.sum(energy[nose_bins]))
        nose_r_mean = float(np.sum(r_sum[nose_bins])) / max(nose_w_sum, 1e-6)

        score = (
            1.40 * nose_e
            + 0.70 * nose_o
            + 0.35 * rear_total
            + 1.35 * delta_sym
            - 2.10 * flank_e
            + 0.25 * nose_r_mean
        )
        if delta_sym < 0.10:
            score += 0.45 * (nose_e - rc)
        scores[i] = score

    best_i = int(np.argmax(scores))
    best_score = float(scores[best_i])
    if best_score <= 0.0:
        return None, 0.0

    chosen_deg = best_i * 5.0 + 2.5
    ang_diff = np.abs(ang - chosen_deg) % 360.0
    ang_diff = np.minimum(ang_diff, 360.0 - ang_diff)
    ref_mask = disc & (w_fg > 0.0) & (ang_diff <= 20.0)
    if np.any(ref_mask):
        rads = np.radians(ang[ref_mask])
        ws = w_fg[ref_mask]
        sin_s = float(np.sum(ws * np.sin(rads)))
        cos_s = float(np.sum(ws * np.cos(rads)))
        refined = (math.degrees(math.atan2(sin_s, cos_s)) + 360.0) % 360.0
    else:
        refined = chosen_deg

    if invert_180:
        refined = (refined + 180.0) % 360.0

    conf = max(0.0, min(1.0, best_score / 1.25))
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
