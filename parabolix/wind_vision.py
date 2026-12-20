"""Lightweight in-memory wind circle vision (arrow direction + 0-9 template bank)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QGuiApplication, QImage

from parabolix.storage import get_base_dir


NORM_SIZE = 64
PATCH_W = 14
PATCH_H = 20
MAX_TEMPLATES_PER_DIGIT = 4
DEDUP_NCC_THRESHOLD = 0.96


@dataclass(slots=True)
class WindReading:
    strength: Optional[int]
    strength_conf: float
    angle_deg: Optional[int]
    angle_conf: float
    is_black_screen: bool = False
    signature: str = ""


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


def _normalize_vector(vals: list[float]) -> list[float]:
    n = len(vals)
    if n == 0:
        return []
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n
    std = math.sqrt(var)
    if std < 1e-6:
        return [0.0] * n
    return [(v - mean) / std for v in vals]


def ncc_score(a: list[float], b: list[float]) -> float:
    """Normalized cross-correlation between two zero-mean unit-variance vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / len(a)


def _resample_patch(grid: list[list[float]], x0: int, y0: int, x1: int, y1: int) -> list[float]:
    """Bilinearly resample grid[y0:y1+1][x0:x1+1] to PATCH_W x PATCH_H and normalize."""
    src_w = max(1, x1 - x0 + 1)
    src_h = max(1, y1 - y0 + 1)
    gh = len(grid)
    gw = len(grid[0]) if gh else 1
    out: list[float] = []

    for py in range(PATCH_H):
        sy = y0 + (py + 0.5) * src_h / PATCH_H - 0.5
        sy = max(0.0, min(float(gh - 1), sy))
        iy0 = int(math.floor(sy))
        iy1 = min(gh - 1, iy0 + 1)
        fy = sy - iy0
        for px in range(PATCH_W):
            sx = x0 + (px + 0.5) * src_w / PATCH_W - 0.5
            sx = max(0.0, min(float(gw - 1), sx))
            ix0 = int(math.floor(sx))
            ix1 = min(gw - 1, ix0 + 1)
            fx = sx - ix0
            top = grid[iy0][ix0] * (1.0 - fx) + grid[iy0][ix1] * fx
            bot = grid[iy1][ix0] * (1.0 - fx) + grid[iy1][ix1] * fx
            out.append(top * (1.0 - fy) + bot * fy)

    return _normalize_vector(out)


def _build_digit_grid(img: QImage) -> list[list[float]]:
    """Crop circularly-masked center of normalized 64x64 wind circle and stretch contrast."""
    norm = _normalize_image(img)
    cx = (NORM_SIZE - 1) / 2.0
    cy = (NORM_SIZE - 1) / 2.0
    x_start, x_end = 10, 54
    y_start, y_end = 18, 46
    raw: list[list[Optional[float]]] = []
    vals: list[float] = []

    for y in range(y_start, y_end):
        row: list[Optional[float]] = []
        for x in range(x_start, x_end):
            if math.hypot(x - cx, y - cy) > 22.0:
                row.append(None)
                continue
            c = norm.pixelColor(x, y)
            r, g, b = c.red(), c.green(), c.blue()
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            # Gently dampen saturated warm-gold arrow glow so neutral/metallic digits stand out
            warm = max(0.0, float(r - b))
            val = lum - warm * 0.35
            row.append(val)
            vals.append(val)
        raw.append(row)

    if not vals:
        return [[0.0]]
    vals_sorted = sorted(vals)
    lo = vals_sorted[int(len(vals_sorted) * 0.20)]
    hi = vals_sorted[int(len(vals_sorted) * 0.97)]
    span = max(20.0, hi - lo)
    return [
        [0.0 if v is None else max(0.0, min(1.0, (v - lo) / span)) for v in row]
        for row in raw
    ]


def _tight_bbox(grid: list[list[float]], x0: int, x1: int, thresh: float = 0.42) -> Optional[tuple[int, int, int, int]]:
    gh = len(grid)
    min_x, max_x = x1, x0
    min_y, max_y = gh - 1, 0
    found = False
    for y in range(gh):
        row = grid[y]
        for x in range(x0, x1 + 1):
            if row[x] >= thresh:
                found = True
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if not found or (max_x - min_x) < 1 or (max_y - min_y) < 4:
        return None
    return min_x, min_y, max_x, max_y


def _find_split_column(grid: list[list[float]], col_l: int, col_r: int) -> tuple[int, float]:
    """Find best horizontal split valley in middle 44% of [col_l, col_r]."""
    gh = len(grid)
    col_sums = [sum(grid[y][x] for y in range(gh)) for x in range(col_l, col_r + 1)]
    span = col_r - col_l + 1
    s_lo = max(2, int(span * 0.28))
    s_hi = min(span - 3, int(span * 0.72))
    if s_lo > s_hi:
        return (col_l + col_r) // 2, 1.0
    best_idx = s_lo
    best_val = col_sums[s_lo]
    for i in range(s_lo, s_hi + 1):
        if col_sums[i] < best_val:
            best_val = col_sums[i]
            best_idx = i
    peak = max(col_sums) if col_sums else 1.0
    valley_ratio = (best_val / peak) if peak > 1e-6 else 1.0
    return col_l + best_idx, valley_ratio


def extract_digit_patches(
    img: QImage,
    expected_count: Optional[int] = None,
) -> list[list[float]]:
    """Extract 1 or 2 normalized 14x20 digit vectors from the wind circle center."""
    if is_image_blank_or_black(img):
        return []
    grid = _build_digit_grid(img)
    gw = len(grid[0])
    bbox = _tight_bbox(grid, 0, gw - 1, thresh=0.45)
    if bbox is None:
        return []
    col_l, row_t, col_r, row_b = bbox
    w = col_r - col_l + 1
    h = row_b - row_t + 1

    split_col, valley_ratio = _find_split_column(grid, col_l, col_r)
    if expected_count == 1:
        use_two = False
    elif expected_count == 2:
        use_two = True
    else:
        use_two = w >= 17 and (valley_ratio < 0.55 or (w / max(1, h)) > 0.78)

    if not use_two:
        return [_resample_patch(grid, col_l, row_t, col_r, row_b)]

    left_box = _tight_bbox(grid, col_l, max(col_l, split_col - 1), thresh=0.42) or (col_l, row_t, max(col_l, split_col - 1), row_b)
    right_box = _tight_bbox(grid, min(col_r, split_col + 1), col_r, thresh=0.42) or (min(col_r, split_col + 1), row_t, col_r, row_b)
    return [
        _resample_patch(grid, *left_box),
        _resample_patch(grid, *right_box),
    ]


class WindTemplateStore:
    """Lightweight JSON store of normalized 14x20 digit templates (0-9)."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else get_base_dir() / "data" / "wind_templates.json"
        self.digits: dict[str, list[list[float]]] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.digits = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            d_raw = raw.get("digits", {})
            parsed: dict[str, list[list[float]]] = {}
            if isinstance(d_raw, dict):
                for key, samples in d_raw.items():
                    if key in "0123456789" and isinstance(samples, list):
                        valid = [
                            [float(v) for v in vec]
                            for vec in samples
                            if isinstance(vec, list) and len(vec) == PATCH_W * PATCH_H
                        ]
                        if valid:
                            parsed[key] = valid[:MAX_TEMPLATES_PER_DIGIT]
            self.digits = parsed
        except Exception:
            self.digits = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "digits": {
                k: [[round(v, 4) for v in vec] for vec in samples]
                for k, samples in sorted(self.digits.items())
            }
        }
        self.path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def learned_digits(self) -> set[str]:
        return {k for k, samples in self.digits.items() if samples}

    def add_sample(self, digit: str, vec: list[float]) -> bool:
        if digit not in "0123456789" or len(vec) != PATCH_W * PATCH_H:
            return False
        bucket = self.digits.setdefault(digit, [])
        for existing in bucket:
            if ncc_score(existing, vec) >= DEDUP_NCC_THRESHOLD:
                return False
        bucket.append(vec)
        if len(bucket) > MAX_TEMPLATES_PER_DIGIT:
            bucket.pop(0)
        return True

    def clear(self) -> None:
        self.digits = {}
        self.save()


def _match_patch(vec: list[float], store: WindTemplateStore, allowed: Optional[set[str]] = None) -> tuple[Optional[str], float]:
    best_digit: Optional[str] = None
    best_score = -1.0
    for digit, samples in store.digits.items():
        if allowed is not None and digit not in allowed:
            continue
        for tpl in samples:
            score = ncc_score(vec, tpl)
            if score > best_score:
                best_score = score
                best_digit = digit
    return best_digit, max(0.0, best_score)


def recognize_wind_number(
    img: QImage,
    store: WindTemplateStore,
    min_conf: float = 0.70,
) -> tuple[Optional[int], float]:
    """Recognize GunBound wind strength (0-26) using learned 0-9 templates."""
    if not store.learned_digits() or is_image_blank_or_black(img):
        return None, 0.0

    best_val: Optional[int] = None
    best_conf = 0.0

    # Candidate 1: single digit (0-9)
    patches_1 = extract_digit_patches(img, expected_count=1)
    if len(patches_1) == 1:
        d1, s1 = _match_patch(patches_1[0], store)
        if d1 is not None and s1 > best_conf:
            best_conf = s1
            best_val = int(d1)

    # Candidate 2: two digits (10-26) when wide enough
    grid = _build_digit_grid(img)
    bbox = _tight_bbox(grid, 0, len(grid[0]) - 1, thresh=0.45)
    if bbox is not None:
        w = bbox[2] - bbox[0] + 1
        if w >= 14:
            patches_2 = extract_digit_patches(img, expected_count=2)
            if len(patches_2) == 2:
                tens, st = _match_patch(patches_2[0], store, allowed={"0", "1", "2"})
                if tens is not None:
                    allowed_ones = {"0", "1", "2", "3", "4", "5", "6"} if tens == "2" else set("0123456789")
                    ones, so = _match_patch(patches_2[1], store, allowed=allowed_ones)
                    if ones is not None:
                        conf_2 = min(st, so)
                        # Give a tiny edge to 2-digit splits when clearly wide
                        eff_2 = conf_2 + (0.04 if w >= 19 else 0.0)
                        eff_1 = best_conf
                        if eff_2 > eff_1:
                            best_val = int(tens) * 10 + int(ones)
                            best_conf = conf_2

    if best_val is not None and best_conf >= min_conf:
        return best_val, round(best_conf, 3)
    return None, round(best_conf, 3)


def learn_wind_number(img: QImage, true_value: int, store: WindTemplateStore) -> bool:
    """Learn digit templates for true_value (0-26) from the current RAM wind capture.

    Automatically detects zero-padded 2-digit HUDs ('00'-'09') when true_value < 10.
    """
    if true_value < 0 or true_value > 26 or is_image_blank_or_black(img):
        return False

    if true_value < 10:
        grid = _build_digit_grid(img)
        bbox = _tight_bbox(grid, 0, len(grid[0]) - 1, thresh=0.45)
        use_zero_pad = False
        if bbox is not None:
            col_l, row_t, col_r, row_b = bbox
            w = col_r - col_l + 1
            h = row_b - row_t + 1
            _, valley_ratio = _find_split_column(grid, col_l, col_r)
            if w >= 17 and (valley_ratio < 0.55 or (w / max(1, h)) > 0.78):
                use_zero_pad = True
        text = f"{int(true_value):02d}" if use_zero_pad else str(int(true_value))
    else:
        text = str(int(true_value))

    patches = extract_digit_patches(img, expected_count=len(text))
    if len(patches) != len(text):
        return False
    for digit, vec in zip(text, patches):
        store.add_sample(digit, vec)
    store.save()
    return True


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
        store: WindTemplateStore,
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
        strength, strength_conf = recognize_wind_number(img, store)
        reading = WindReading(
            strength=strength,
            strength_conf=strength_conf,
            angle_deg=angle,
            angle_conf=angle_conf,
            is_black_screen=False,
            signature=sig,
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
