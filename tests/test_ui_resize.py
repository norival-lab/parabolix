"""Offscreen Qt tests for free resizing and proportional scaling of HudBarWindow."""

from __future__ import annotations

import os
import warnings

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from parabolix.storage import MobilesStore, SettingsStore
from parabolix.ui.hud_bar import HudBarWindow


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_settings_store_persists_bar_width_and_scale(tmp_path) -> None:
    cfg_path = tmp_path / "settings.json"
    store = SettingsStore(path=cfg_path)
    store.set("bar_width", 910)
    store.set("bar_scale", 1.2)
    store.save()

    reloaded = SettingsStore(path=cfg_path)
    assert reloaded.get("bar_width") == 910
    assert reloaded.get("bar_scale") == pytest.approx(1.2)


def test_hud_bar_scale_width_collapse_and_reset(tmp_path) -> None:
    _get_app()
    warnings.simplefilter("error")
    mobiles = MobilesStore(path=tmp_path / "mobiles.json")
    settings = SettingsStore(path=tmp_path / "settings.json")
    w = HudBarWindow(mobiles, settings, enable_tray=False)
    w.show()

    base_h = w.height()
    w.apply_scale(0.80, preserve_width=False)
    assert w.height() < base_h
    assert w.bar_scale == pytest.approx(0.80)

    w.apply_scale(1.25, preserve_width=False)
    assert w.height() > base_h
    assert w.bar_scale == pytest.approx(1.25)
    scaled_h = w.height()

    target_w = min(1400, max(1050, w.minimumWidth() + 120))
    w.set_bar_width(target_w)
    assert w.width() == target_w
    assert w.bar_width == target_w

    # Collapse and expand must preserve custom scale & width
    w.toggle_collapse()
    assert w.collapsed is True
    assert w.height() < scaled_h

    w.toggle_collapse()
    assert w.collapsed is False
    assert w.bar_scale == pytest.approx(1.25)
    assert w.width() == target_w
    assert w.height() == scaled_h

    # Reset back to default
    w.reset_bar_size()
    assert w.bar_scale == pytest.approx(1.0)
    assert w.bar_width is None
    assert w.height() == base_h

    w.close()


def test_hit_test_edges_detection(tmp_path) -> None:
    _get_app()
    mobiles = MobilesStore(path=tmp_path / "mobiles.json")
    settings = SettingsStore(path=tmp_path / "settings.json")
    w = HudBarWindow(mobiles, settings, enable_tray=False)
    w.show()

    assert w._hit_test_edges(QPoint(2, w.height() // 2)) == "l"
    assert w._hit_test_edges(QPoint(w.width() - 2, w.height() // 2)) == "r"
    assert w._hit_test_edges(QPoint(w.width() // 2, w.height() - 2)) == "b"
    assert w._hit_test_edges(QPoint(w.width() - 2, w.height() - 2)) == "br"
    assert w._hit_test_edges(QPoint(w.width() // 2, w.height() // 2)) == ""

    w.toggle_collapse()
    assert w._hit_test_edges(QPoint(2, w.height() // 2)) == ""
    w.close()
