"""Unit tests for Parabolix ballistic physics and JSON persistence."""

from __future__ import annotations

import pytest

from parabolix.physics import (
    MobileParams,
    build_angle_table,
    build_wind_matrix,
    calc_power,
    is_boomer_headwind,
    suggest_gravity,
    suggest_wind_factor,
    wind_direction_label,
)
from parabolix.storage import DEFAULT_MOBILES_BY_NAME, MobilesStore, SettingsStore


ARMOR = DEFAULT_MOBILES_BY_NAME["Armor"]


def test_armor_reference_values() -> None:
    p_zero = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=40, wind_strength=0, wind_deg=0)
    assert p_zero is not None
    assert abs(p_zero - 2.42) <= 0.02

    p_against = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=40, wind_strength=1, wind_deg=180)
    assert p_against is not None
    assert abs(p_against - 2.43) <= 0.02

    p_with = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=40, wind_strength=1, wind_deg=0)
    assert p_with is not None
    assert abs(p_with - 2.41) <= 0.02


def test_all_18_mobiles_calibrated_benchmark() -> None:
    benchmark = {
        "Aduka": (2.28, 2.44, 2.15),
        "Armor": (2.43, 2.59, 2.29),
        "Bigfoot": (2.66, 2.83, 2.51),
        "Kalsiddon": (2.30, 2.45, 2.17),
        "Nakmachine": (2.73, 2.90, 2.57),
        "Raonlauncher": (2.54, 2.71, 2.40),
        "Knight": (2.33, 2.48, 2.20),
        "Boomer": (2.24, None, 2.01),
        "Dragon": (2.06, 2.22, 1.94),
        "Grub": (2.23, 2.38, 2.11),
        "Ice": (2.23, 2.38, 2.11),
        "J.Frog": (2.05, 2.19, 1.93),
        "Trico": (2.60, 2.77, 2.45),
        "Turtle": (2.43, 2.59, 2.29),
        "A.sate": (2.48, 2.65, 2.34),
        "JD": (2.23, 2.38, 2.11),
        "Mage": (2.38, 2.56, 2.24),
        "Lightening": (2.28, 2.45, 2.14),
    }
    for name, (r0, rc, rf) in benchmark.items():
        m = DEFAULT_MOBILES_BY_NAME[name]
        o0 = calc_power(m, 1, 8.0, 50, 0, 0)
        assert o0 is not None and abs(o0 - r0) <= 0.02, f"{name} w0: {o0:.3f} vs {r0:.2f}"
        if rc is not None:
            oc = calc_power(m, 1, 8.0, 50, 10, 180)
            assert oc is not None and abs(oc - rc) <= 0.02, f"{name} c10: {oc:.3f} vs {rc:.2f}"
        of = calc_power(m, 1, 8.0, 50, 10, 0)
        assert of is not None and abs(of - rf) <= 0.02, f"{name} f10: {of:.3f} vs {rf:.2f}"


def test_armor_8_wind_directions_and_multi_range() -> None:
    expected_dirs = {
        0: 2.29,
        45: 2.25,
        90: 2.30,
        135: 2.45,
        180: 2.59,
        225: 2.61,
        270: 2.55,
        315: 2.42,
    }
    for deg, ref in expected_dirs.items():
        p = calc_power(ARMOR, 1, 8.0, 50, 10, deg)
        assert p is not None and abs(p - ref) <= 0.02, f"dir {deg}: {p:.3f} vs {ref:.2f}"

    for dist, ref in ((4, 1.70), (8, 2.41), (12, 2.95), (16, 3.42)):
        p = calc_power(ARMOR, 1, float(dist), 45, 0, 0)
        assert p is not None and abs(p - ref) <= 0.02

    for dist, ang, ref in ((8, 30, 2.70), (8, 50, 2.69), (8, 70, 3.97), (12, 50, 3.29)):
        p = calc_power(ARMOR, 1, float(dist), float(ang), 15, 180)
        assert p is not None and abs(p - ref) <= 0.03

    assert calc_power(ARMOR, 1, 8.0, 80, 0, 0) is None


def test_boomer_favor_vertical_and_headwind_flag() -> None:
    boomer = DEFAULT_MOBILES_BY_NAME["Boomer"]
    for ws, deg, ref in (
        (5, 0, 2.12),
        (10, 0, 2.01),
        (15, 0, 1.91),
        (20, 0, 1.83),
        (10, 90, 2.00),
        (10, 270, 2.46),
    ):
        p = calc_power(boomer, 1, 8.0, 50, ws, deg)
        assert p is not None and abs(p - ref) <= 0.02, f"Boomer ws={ws} deg={deg}: {p:.3f} vs {ref:.2f}"

    assert is_boomer_headwind(boomer, 1, 5, 180) is True
    assert is_boomer_headwind(boomer, -1, 5, 0) is True
    assert is_boomer_headwind(boomer, 1, 5, 135) is True
    assert is_boomer_headwind(boomer, 1, 0, 180) is False
    assert is_boomer_headwind(boomer, 1, 10, 0) is False
    assert is_boomer_headwind(boomer, 1, 10, 90) is False
    assert is_boomer_headwind(boomer, 1, 10, 270) is False
    assert is_boomer_headwind(ARMOR, 1, 10, 180) is False


def test_left_right_symmetry() -> None:
    p_right_against = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=50, wind_strength=10, wind_deg=180)
    p_left_against = calc_power(ARMOR, direction=-1, distance_parts=8.0, angle_deg=50, wind_strength=10, wind_deg=0)
    assert p_right_against is not None and p_left_against is not None
    assert p_right_against == pytest.approx(p_left_against, abs=1e-9)

    p_right_with = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=50, wind_strength=10, wind_deg=0)
    p_left_with = calc_power(ARMOR, direction=-1, distance_parts=8.0, angle_deg=50, wind_strength=10, wind_deg=180)
    assert p_right_with == pytest.approx(p_left_with, abs=1e-9)


def test_vertical_wind_effect() -> None:
    p_zero = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=45, wind_strength=0, wind_deg=0)
    p_up = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=45, wind_strength=12, wind_deg=90)
    p_down = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=45, wind_strength=12, wind_deg=270)
    assert p_zero is not None and p_up is not None and p_down is not None
    assert p_up < p_zero < p_down


def test_out_of_range_returns_none() -> None:
    p = calc_power(ARMOR, direction=1, distance_parts=16.0, angle_deg=80, wind_strength=26, wind_deg=180)
    assert p is None


def test_wind_direction_labels() -> None:
    assert wind_direction_label(1, 0, 180) == "s/ vento"
    assert wind_direction_label(1, 5, 0) == "favor"
    assert wind_direction_label(1, 5, 180) == "contra"
    assert wind_direction_label(-1, 5, 0) == "contra"
    assert wind_direction_label(1, 5, 90) == "cima"
    assert wind_direction_label(1, 5, 270) == "baixo"
    assert wind_direction_label(1, 5, 45) == "fav ↑"
    assert wind_direction_label(1, 5, 225) == "ctr ↓"


def test_angle_table_marks_safest() -> None:
    rows = build_angle_table(ARMOR, direction=1, distance_parts=8.0, wind_strength=6, wind_deg=180)
    assert len(rows) == len(range(20, 81, 5))
    safest_rows = [r for r in rows if r.is_safest]
    assert len(safest_rows) == 1
    assert safest_rows[0].power is not None
    valid_sens = [r.sensitivity for r in rows if r.power is not None and r.sensitivity is not None]
    assert safest_rows[0].sensitivity == min(valid_sens)


def test_wind_matrix_shape_and_consistency() -> None:
    angles = (40, 50, 60, 70, 80)
    distances = tuple(range(1, 17))
    matrix = build_wind_matrix(ARMOR, direction=1, wind_strength=4, wind_deg=180, angles=angles, distances=distances)
    assert tuple(matrix.keys()) == angles
    for a in angles:
        assert tuple(matrix[a].keys()) == distances
    expected = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=40, wind_strength=4, wind_deg=180)
    assert matrix[40][8] == pytest.approx(expected, abs=1e-9)


def test_calibration_suggesters_recover_params() -> None:
    obs_zero = calc_power(ARMOR, direction=1, distance_parts=8.0, angle_deg=45, wind_strength=0, wind_deg=0)
    assert obs_zero is not None
    g_est = suggest_gravity(distance_parts=8.0, angle_deg=45, observed_power=obs_zero)
    assert g_est is not None
    assert g_est == pytest.approx(ARMOR.gravity, abs=0.1)

    target_wf = 1.15
    custom = MobileParams(name="Test", mobile_class="Mecânico", gravity=ARMOR.gravity, wind_factor=target_wf)
    obs_wind = calc_power(custom, direction=1, distance_parts=8.0, angle_deg=50, wind_strength=14, wind_deg=180)
    assert obs_wind is not None
    wf_est = suggest_wind_factor(ARMOR, direction=1, distance_parts=8.0, angle_deg=50, wind_strength=14, wind_deg=180, observed_power=obs_wind)
    assert wf_est is not None
    assert wf_est == pytest.approx(target_wf, abs=0.005)


def test_storage_round_trip(tmp_path) -> None:
    mobiles_file = tmp_path / "mobiles.json"
    store = MobilesStore(path=mobiles_file)
    assert len(store.list_mobiles()) == 18
    assert store.create_profile("MeuServidor")
    armor = store.get_mobile("Armor")
    updated = MobileParams(
        name=armor.name,
        mobile_class=armor.mobile_class,
        gravity=75.0,
        wind_factor=0.80,
    )
    store.update_mobile(updated, save_now=True)

    reloaded = MobilesStore(path=mobiles_file)
    assert reloaded.active_profile == "MeuServidor"
    assert reloaded.get_mobile("Armor").gravity == pytest.approx(75.0)
    reloaded.restore_mobile_default("Armor")
    assert reloaded.get_mobile("Armor").gravity == pytest.approx(ARMOR.gravity)

    settings_file = tmp_path / "settings.json"
    cfg = SettingsStore(path=settings_file)
    cfg.set("mobile", "Boomer")
    cfg.set("distance", 10.5)
    cfg.set("angle", 60)
    cfg.save()

    cfg2 = SettingsStore(path=settings_file)
    assert cfg2.get("mobile") == "Boomer"
    assert cfg2.get("distance") == pytest.approx(10.5)
    assert cfg2.get("angle") == 60
