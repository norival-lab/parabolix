"""Entry point for the Parabolix overlay HUD application."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from parabolix.storage import MobilesStore, SettingsStore
from parabolix.ui.hud_bar import HudBarWindow
from parabolix.win_overlay import WinHotkeyManager


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Parabolix")
    app.setQuitOnLastWindowClosed(False)

    mobiles_store = MobilesStore()
    settings_store = SettingsStore()

    hotkeys = WinHotkeyManager(app)
    hotkey_status = hotkeys.register_defaults()

    window = HudBarWindow(
        mobiles_store=mobiles_store,
        settings_store=settings_store,
        enable_tray=True,
        hotkey_status=hotkey_status,
    )

    hotkeys.toggle_visibility.connect(window.toggle_visibility)
    hotkeys.toggle_click_through.connect(window.toggle_click_through)
    hotkeys.read_wind_now.connect(window.read_wind_now)
    app.aboutToQuit.connect(hotkeys.unregister_all)

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
