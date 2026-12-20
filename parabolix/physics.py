"""2D ballistic physics engine for GunBound shots."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Iterable, Optional


MAX_POWER = 4.0
PARTS_PER_SCREEN = 8.0
MIN_ANGLE = 10
MAX_ANGLE = 80
MIN_WIND = 0
MAX_WIND = 26


@dataclass(slots=True)
class MobileParams:
    name: str
    mobile_class: str
    gravity: float
    wind_factor: float
    wind_against_mult: float = 1.0
    wind_with_mult: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "MobileParams":
        return cls(
            name=str(data["name"]),
            mobile_class=str(data.get("mobile_class", "Mecânico")),
            gravity=float(data["gravity"]),
            wind_factor=float(data["wind_factor"]),
            wind_against_mult=float(data.get("wind_against_mult", 1.0)),
            wind_with_mult=float(data.get("wind_with_mult", 1.0)),
        )


@dataclass(slots=True)
class AngleRow:
    angle: int
    power: Optional[float]
    sensitivity: Optional[float]
    is_safest: bool = False


def calc_power(
    mobile: MobileParams,
    direction: int,
    distance_parts: float,
    angle_deg: float,
    wind_strength: float,
    wind_deg: float,
) -> Optional[float]:
    """Compute shot power in bars (0.00-4.00) or None if out of range.

    direction: +1 for shooting right, -1 for shooting left.
    distance_parts: 8.0 == 1 full screen (800 units).
    wind_deg: 0° = right, 90° = up, 180° = left, 270° = down.
    """
    if distance_parts <= 0:
        return 0.0
    if angle_deg <= 0 or angle_deg >= 90:
        return None
    if mobile.gravity <= 0:
        return None

    dir_sign = 1 if direction >= 0 else -1
    dist_units = distance_parts * 100.0
    theta = math.radians(angle_deg)
    w_rad = math.radians(wind_deg)

    cos_rel = dir_sign * math.cos(w_rad)
    horiz_mult = mobile.wind_with_mult if cos_rel >= 0.0 else mobile.wind_against_mult
    ax = wind_strength * mobile.wind_factor * cos_rel * horiz_mult
    ay = wind_strength * mobile.wind_factor * math.sin(w_rad)

    g_eff = mobile.gravity - ay
    if g_eff <= 1.0:
        return None

    sin_t = math.sin(theta)
    k = math.sin(2.0 * theta) / g_eff + (2.0 * ax * sin_t * sin_t) / (g_eff * g_eff)
    if k <= 0.0:
        return None

    power = math.sqrt(dist_units / k) / 100.0
    if not math.isfinite(power) or power < 0.0 or power > MAX_POWER:
        return None
    return power


def format_power(power: Optional[float]) -> str:
    if power is None:
        return "—"
    return f"{power:.2f}"


def breakdown_power(power: Optional[float]) -> str:
    if power is None:
        return "fora de alcance"
    full = int(math.floor(power))
    pct = int(round((power - full) * 100.0))
    if pct >= 100:
        full += 1
        pct = 0
    if full >= 4:
        return "4 barras cheias"
    return f"{full} bar + {pct}%"


def is_boomer_headwind(
    mobile: MobileParams,
    direction: int,
    wind_strength: float,
    wind_deg: float,
) -> bool:
    """True when Boomer shoots into a horizontal headwind (causes hook/backshot curve)."""
    if mobile.name.strip().lower() != "boomer" or wind_strength <= 0:
        return False
    dir_sign = 1 if direction >= 0 else -1
    cos_rel = dir_sign * math.cos(math.radians(wind_deg))
    return cos_rel < -0.15


def wind_direction_label(direction: int, wind_strength: float, wind_deg: float) -> str:
    if wind_strength <= 0:
        return "s/ vento"
    shot_rad = 0.0 if direction >= 0 else math.pi
    w_rad = math.radians(wind_deg)
    rel_x = math.cos(w_rad - shot_rad)
    rel_y = math.sin(w_rad)
    if abs(rel_x) > 0.85:
        return "favor" if rel_x > 0 else "contra"
    if abs(rel_y) > 0.85:
        return "cima" if rel_y > 0 else "baixo"
    horiz = "fav" if rel_x > 0 else "ctr"
    vert = "↑" if rel_y > 0 else "↓"
    return f"{horiz} {vert}"


def angle_sensitivity(
    mobile: MobileParams,
    direction: int,
    distance_parts: float,
    angle_deg: float,
    wind_strength: float,
    wind_deg: float,
) -> Optional[float]:
    """Max |p(a ± 1) - p(a)| over valid neighboring angles."""
    base = calc_power(mobile, direction, distance_parts, angle_deg, wind_strength, wind_deg)
    if base is None:
        return None
    diffs: list[float] = []
    for delta in (-1, 1):
        neighbor = angle_deg + delta
        if MIN_ANGLE <= neighbor <= MAX_ANGLE:
            p_n = calc_power(mobile, direction, distance_parts, neighbor, wind_strength, wind_deg)
            if p_n is not None:
                diffs.append(abs(p_n - base))
    if not diffs:
        return None
    return max(diffs)


def build_angle_table(
    mobile: MobileParams,
    direction: int,
    distance_parts: float,
    wind_strength: float,
    wind_deg: float,
    angles: Iterable[int] = tuple(range(20, 81, 5)),
) -> list[AngleRow]:
    rows: list[AngleRow] = []
    for angle in angles:
        p = calc_power(mobile, direction, distance_parts, angle, wind_strength, wind_deg)
        sens = (
            angle_sensitivity(mobile, direction, distance_parts, angle, wind_strength, wind_deg)
            if p is not None
            else None
        )
        rows.append(AngleRow(angle=angle, power=p, sensitivity=sens, is_safest=False))

    candidates = [row for row in rows if row.power is not None and row.sensitivity is not None]
    if candidates:
        safest = min(candidates, key=lambda r: (r.sensitivity, abs(r.angle - 55)))
        safest.is_safest = True
    return rows


def build_wind_matrix(
    mobile: MobileParams,
    direction: int,
    wind_strength: float,
    wind_deg: float,
    angles: Iterable[int] = (40, 50, 60, 70, 80),
    distances: Iterable[int] = tuple(range(1, 17)),
) -> dict[int, dict[int, Optional[float]]]:
    dist_list = list(distances)
    matrix: dict[int, dict[int, Optional[float]]] = {}
    for angle in angles:
        matrix[angle] = {
            dist: calc_power(mobile, direction, float(dist), float(angle), wind_strength, wind_deg)
            for dist in dist_list
        }
    return matrix


def suggest_gravity(
    distance_parts: float,
    angle_deg: float,
    observed_power: float,
) -> Optional[float]:
    """Invert zero-wind formula to estimate gravity from an observed shot."""
    if distance_parts <= 0 or observed_power <= 0 or observed_power > MAX_POWER:
        return None
    if angle_deg <= 0 or angle_deg >= 90:
        return None
    dist_units = distance_parts * 100.0
    v_sq = (observed_power * 100.0) ** 2
    g = (v_sq * math.sin(math.radians(2.0 * angle_deg))) / dist_units
    if not math.isfinite(g) or g <= 1.0 or g > 300.0:
        return None
    return round(g, 2)


def suggest_wind_factor(
    mobile: MobileParams,
    direction: int,
    distance_parts: float,
    angle_deg: float,
    wind_strength: float,
    wind_deg: float,
    observed_power: float,
    low: float = 0.05,
    high: float = 2.50,
    steps: int = 245,
) -> Optional[float]:
    """Estimate wind_factor in [low, high] so calc_power matches observed_power."""
    if wind_strength <= 0 or observed_power <= 0 or observed_power > MAX_POWER:
        return None

    def error(wf: float) -> Optional[float]:
        probe = MobileParams(
            name=mobile.name,
            mobile_class=mobile.mobile_class,
            gravity=mobile.gravity,
            wind_factor=wf,
            wind_against_mult=mobile.wind_against_mult,
            wind_with_mult=mobile.wind_with_mult,
        )
        p = calc_power(probe, direction, distance_parts, angle_deg, wind_strength, wind_deg)
        if p is None:
            return None
        return p - observed_power

    # Coarse scan to locate sign changes and closest point
    step_size = (high - low) / steps
    best_wf: Optional[float] = None
    best_abs = float("inf")
    prev_wf: Optional[float] = None
    prev_err: Optional[float] = None
    brackets: list[tuple[float, float]] = []

    for i in range(steps + 1):
        wf = low + i * step_size
        err = error(wf)
        if err is None:
            prev_wf = None
            prev_err = None
            continue
        if abs(err) < best_abs:
            best_abs = abs(err)
            best_wf = wf
        if prev_wf is not None and prev_err is not None:
            if prev_err == 0.0:
                return round(prev_wf, 3)
            if (prev_err < 0.0 < err) or (prev_err > 0.0 > err):
                brackets.append((prev_wf, wf))
        prev_wf = wf
        prev_err = err

    if brackets:
        # Prefer the bracket closest to the current mobile wind_factor
        a, b = min(brackets, key=lambda pair: abs((pair[0] + pair[1]) * 0.5 - mobile.wind_factor))
        fa = error(a)
        for _ in range(40):
            mid = (a + b) * 0.5
            fm = error(mid)
            if fm is None:
                break
            if abs(fm) < 1e-5:
                return round(mid, 3)
            if fa is not None and ((fa < 0.0 < fm) or (fa > 0.0 > fm)):
                b = mid
            else:
                a = mid
                fa = fm
        return round((a + b) * 0.5, 3)

    if best_wf is not None and best_abs <= 0.02:
        return round(best_wf, 3)
    return None
