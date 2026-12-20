"""Main Top HUD Strip overlay window for Parabolix."""

from __future__ import annotations

import os
import sys
from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl, Slot
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from parabolix import __version__
from parabolix.physics import (
    MAX_ANGLE,
    MAX_WIND,
    MIN_ANGLE,
    MIN_WIND,
    MobileParams,
    PARTS_PER_SCREEN,
    breakdown_power,
    calc_power,
    format_power,
    is_boomer_headwind,
    wind_direction_label,
)
from parabolix.storage import CLASS_ORDER, MobilesStore, SettingsStore, get_base_dir
from parabolix.ui.compass import WindCompassWidget
from parabolix.ui.popovers import AnglesPopover, CalibrationPopover, MatrixPopover, VisionPopover
from parabolix.ui.power_meter import PowerMeterWidget
from parabolix.ui.roi_selector import RoiSelectorOverlay
from parabolix.ui.styles import build_hud_stylesheet
from parabolix.updater import (
    ReleaseInfo,
    UpdateCheckWorker,
    UpdateDownloadWorker,
    is_valid_repo_slug,
)
from parabolix.win_overlay import set_click_through
from parabolix.wind_vision import (
    WindTemplateStore,
    WindVisionTracker,
    capture_roi_image,
    learn_wind_number,
)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _create_tray_icon() -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(12, 18, 28, 240))
    p.setPen(QPen(QColor(56, 189, 248), 2.5))
    p.drawEllipse(2, 2, 28, 28)
    # Stylized parabolic arc
    p.setPen(QPen(QColor(110, 231, 183), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(6, 9, 20, 22, 15 * 16, 150 * 16)
    p.setBrush(QColor(250, 204, 21))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(14, 10, 4, 4)
    p.end()
    return QIcon(pix)


class _DragGrip(QLabel):
    """Drag handle for moving the frameless HUD bar (double-click recenters)."""

    def __init__(self, target_window: "HudBarWindow", parent: QWidget | None = None) -> None:
        super().__init__("⋮⋮", parent)
        self._target = target_window
        self._drag_offset: Optional[QPoint] = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setFixedWidth(22)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("color: #cbd5e1; font-size: 13px; font-weight: 700;")
        self.setToolTip("Arraste para mover (ou clique em qualquer área vazia da barra) · Duplo-clique para centralizar no topo")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._target.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._target.move(event.globalPosition().toPoint() - self._drag_offset)
            self._target.reposition_active_popover()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._target.persist_position()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._target.recenter_top()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _WheelStepper(QFrame):
    """Compact stepper box responding to mouse wheel (±step, Shift ±fast_step)."""

    def __init__(self, on_step, step: float, fast_step: float, tooltip: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("stepperBox")
        self._on_step = on_step
        self._step = step
        self._fast_step = fast_step
        self.setToolTip(tooltip)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy == 0:
            return
        mag = self._fast_step if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else self._step
        self._on_step(mag if dy > 0 else -mag)
        event.accept()


class HudBarWindow(QWidget):
    """Compact top HUD overlay strip with on-demand Angles/Matrix/Calibration popovers."""

    def __init__(
        self,
        mobiles_store: MobilesStore,
        settings_store: SettingsStore,
        enable_tray: bool = True,
        hotkey_status: Optional[dict[str, bool]] = None,
    ) -> None:
        super().__init__()
        self.mobiles_store = mobiles_store
        self.settings_store = settings_store
        self.hotkey_status = hotkey_status or {"F8": False, "F9": False}

        # State
        self.mobile_name: str = str(self.settings_store.get("mobile", "Armor"))
        self.direction: int = 1 if int(self.settings_store.get("direction", 1)) >= 0 else -1
        self.distance: float = float(_clamp(float(self.settings_store.get("distance", 8.0)), 1.0, 16.0))
        self.angle: int = int(_clamp(int(self.settings_store.get("angle", 40)), MIN_ANGLE, MAX_ANGLE))
        self.wind_strength: int = int(_clamp(int(self.settings_store.get("wind_strength", 1)), MIN_WIND, MAX_WIND))
        self.wind_deg: int = int(self.settings_store.get("wind_deg", 180)) % 360
        self.active_opacity: float = float(_clamp(float(self.settings_store.get("opacity", 0.94)), 0.40, 1.00))
        self.idle_opacity: float = float(_clamp(float(self.settings_store.get("idle_opacity", 0.55)), 0.30, 0.95))
        self.auto_opacity: bool = bool(self.settings_store.get("auto_opacity", True))
        self.collapsed: bool = bool(self.settings_store.get("collapsed", False))
        self.include_30: bool = bool(self.settings_store.get("include_30_in_matrix", False))
        self.github_repo: str = str(self.settings_store.get("github_repo", "")).strip()
        self.check_updates_on_start: bool = bool(self.settings_store.get("check_updates_on_start", True))
        self.bar_scale: float = float(_clamp(float(self.settings_store.get("bar_scale", 1.0)), 0.75, 1.45))
        raw_w = self.settings_store.get("bar_width")
        self.bar_width: Optional[int] = int(raw_w) if raw_w is not None else None
        raw_roi = self.settings_store.get("wind_roi")
        self.wind_roi: Optional[tuple[int, int, int, int]] = (
            (int(raw_roi[0]), int(raw_roi[1]), int(raw_roi[2]), int(raw_roi[3]))
            if isinstance(raw_roi, (list, tuple)) and len(raw_roi) == 4
            else None
        )
        self.wind_auto_read: bool = bool(self.settings_store.get("wind_auto_read", False))
        self.wind_invert_180: bool = bool(self.settings_store.get("wind_invert_180", False))
        self.wind_templates = WindTemplateStore()
        self.wind_tracker = WindVisionTracker()
        self._roi_selector: Optional[RoiSelectorOverlay] = None
        self._resizing_edge: str = ""
        self._resize_origin_global: Optional[QPoint] = None
        self._resize_origin_geom: Optional[QRect] = None
        self._dragging_window: bool = False
        self._drag_offset: Optional[QPoint] = None
        self._step_buttons: list[tuple[QPushButton, int]] = []
        self._action_buttons: list[QPushButton] = []
        self._drag_grips: list[_DragGrip] = []
        self._available_release: Optional[ReleaseInfo] = None
        self._check_worker: Optional[UpdateCheckWorker] = None
        self._download_worker: Optional[UpdateDownloadWorker] = None
        self._check_interactive: bool = False
        self.click_through: bool = False
        self._hovered: bool = False
        self._active_popover_name: Optional[str] = None
        self._last_power: Optional[float] = None
        self._boomer_curve: bool = False

        self.setWindowTitle("Parabolix")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setStyleSheet(build_hud_stylesheet(self.bar_scale))

        # Popovers
        self._angles_pop = AnglesPopover()
        self._angles_pop.angle_selected.connect(self._on_angle_selected)
        self._matrix_pop = MatrixPopover(include_30=self.include_30)
        self._matrix_pop.cell_selected.connect(self._on_matrix_selected)
        self._matrix_pop.include_30_toggled.connect(self._on_include_30_toggled)
        self._calib_pop = CalibrationPopover()
        self._calib_pop.profile_changed.connect(self._on_profile_changed)
        self._calib_pop.profile_created.connect(self._on_profile_created)
        self._calib_pop.params_changed.connect(self._on_params_changed)
        self._calib_pop.save_requested.connect(self._on_save_mobiles)
        self._calib_pop.restore_requested.connect(self._on_restore_mobile)
        self._calib_pop.opacity_changed.connect(self._on_opacity_changed)
        self._calib_pop.auto_opacity_toggled.connect(self._on_auto_opacity_toggled)
        self._calib_pop.recenter_requested.connect(self.recenter_top)
        self._calib_pop.scale_changed.connect(self._on_scale_slider_changed)
        self._calib_pop.reset_size_requested.connect(self.reset_bar_size)
        self._calib_pop.github_repo_changed.connect(self._on_github_repo_changed)
        self._calib_pop.check_update_requested.connect(lambda: self.check_for_updates(interactive=True))
        self._calib_pop.install_update_requested.connect(self.install_available_update)
        self._calib_pop.auto_check_toggled.connect(self._on_auto_check_toggled)
        self._calib_pop.open_vision_requested.connect(lambda: self.toggle_popover("vision"))

        self._vision_pop = VisionPopover()
        self._vision_pop.select_roi_requested.connect(self.start_roi_selection)
        self._vision_pop.read_now_requested.connect(self.read_wind_now)
        self._vision_pop.learn_current_requested.connect(self.learn_current_wind_number)
        self._vision_pop.auto_toggled.connect(self.set_wind_auto_read)
        self._vision_pop.invert_180_toggled.connect(self._on_wind_invert_180_toggled)
        self._vision_pop.clear_templates_requested.connect(self._on_clear_wind_templates)

        self._popovers: dict[str, QWidget] = {
            "angles": self._angles_pop,
            "matrix": self._matrix_pop,
            "calibration": self._calib_pop,
            "vision": self._vision_pop,
        }

        self._build_ui()
        self._populate_mobiles()
        self._apply_collapse_state()
        self.recalculate()
        self._restore_position()
        self._update_window_opacity()

        self._tray: Optional[QSystemTrayIcon] = None
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._setup_tray()

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._save_settings)

        self._vision_timer = QTimer(self)
        self._vision_timer.setInterval(450)
        self._vision_timer.timeout.connect(self._poll_wind_vision)
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen" and self.wind_auto_read and self.wind_roi:
            self._vision_timer.start()
        self._sync_vision_button_state()

        # Silent startup update check (skip in offscreen tests / when tray disabled)
        if (
            enable_tray
            and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
            and self.check_updates_on_start
            and is_valid_repo_slug(self.github_repo)
        ):
            QTimer.singleShot(2500, lambda: self.check_for_updates(interactive=False))

    def _build_ui(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)

        # ---- Expanded Strip Widget ----
        self._expanded_widget = QWidget()
        self._expanded_widget.setFixedHeight(56)
        self._expanded_row = QHBoxLayout(self._expanded_widget)
        row = self._expanded_row
        row.setContentsMargins(6, 4, 6, 4)
        row.setSpacing(5)

        grip = _DragGrip(self)
        self._drag_grips.append(grip)
        row.addWidget(grip)

        self._mobile_combo = QComboBox()
        self._mobile_combo.setObjectName("mobileCombo")
        self._mobile_combo.currentTextChanged.connect(self._on_mobile_changed)
        row.addWidget(self._mobile_combo)

        self._btn_dir = QPushButton("→")
        self._btn_dir.setObjectName("hudBtn")
        self._btn_dir.setFixedSize(28, 28)
        self._btn_dir.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_dir.setToolTip("Inverter lado do tiro (Direita / Esquerda)")
        self._btn_dir.clicked.connect(self.toggle_direction)
        row.addWidget(self._btn_dir)

        # Distance stepper
        self._dist_box = _WheelStepper(
            self.step_distance,
            0.5,
            1.0,
            "Distância (partes, 8 = 1 tela).\nRodinha: ±0.5 · Shift+rodinha: ±1.0",
        )
        self._dist_box.setFixedHeight(28)
        dl = QHBoxLayout(self._dist_box)
        dl.setContentsMargins(3, 2, 3, 2)
        dl.setSpacing(2)
        d_minus = self._make_step_btn("−", lambda: self.step_distance(-0.5))
        self._dist_lbl = QLabel("8.0p")
        self._dist_lbl.setObjectName("monoValue")
        self._dist_lbl.setStyleSheet("color: #bae6fd; min-width: 36px;")
        self._dist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d_plus = self._make_step_btn("+", lambda: self.step_distance(0.5))
        dl.addWidget(d_minus)
        dl.addWidget(self._dist_lbl)
        dl.addWidget(d_plus)
        row.addWidget(self._dist_box)

        # Angle stepper
        self._ang_box = _WheelStepper(
            self.step_angle,
            1,
            5,
            "Ângulo (10°–80°).\nRodinha: ±1° · Shift+rodinha: ±5°",
        )
        self._ang_box.setFixedHeight(28)
        al = QHBoxLayout(self._ang_box)
        al.setContentsMargins(3, 2, 3, 2)
        al.setSpacing(2)
        a_minus = self._make_step_btn("−", lambda: self.step_angle(-1))
        self._angle_lbl = QLabel("40°")
        self._angle_lbl.setObjectName("monoValue")
        self._angle_lbl.setStyleSheet("color: #fde68a; min-width: 28px;")
        self._angle_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        a_plus = self._make_step_btn("+", lambda: self.step_angle(1))
        al.addWidget(a_minus)
        al.addWidget(self._angle_lbl)
        al.addWidget(a_plus)
        row.addWidget(self._ang_box)

        # Wind compass + strength stepper + relative label
        self._compass = WindCompassWidget(size=40)
        self._compass.angle_changed.connect(self._on_wind_angle_changed)
        self._compass.strength_delta.connect(self.step_wind)
        row.addWidget(self._compass)

        wind_col = QVBoxLayout()
        wind_col.setContentsMargins(0, 0, 0, 0)
        wind_col.setSpacing(2)
        self._wind_box = _WheelStepper(
            self.step_wind,
            1,
            5,
            "Força do vento (0–26).\nRodinha: ±1 · Shift+rodinha: ±5",
        )
        self._wind_box.setFixedHeight(24)
        wl = QHBoxLayout(self._wind_box)
        wl.setContentsMargins(2, 1, 2, 1)
        wl.setSpacing(2)
        wl.addWidget(self._make_step_btn("−", lambda: self.step_wind(-1), size=19))
        wl.addWidget(self._make_step_btn("+", lambda: self.step_wind(1), size=19))
        self._wind_rel_lbl = QLabel("contra")
        self._wind_rel_lbl.setObjectName("windLabel")
        self._wind_rel_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        wind_col.addWidget(self._wind_box)
        wind_col.addWidget(self._wind_rel_lbl)
        row.addLayout(wind_col)

        # Separator
        self._out_sep = QFrame()
        self._out_sep.setFrameShape(QFrame.Shape.VLine)
        self._out_sep.setStyleSheet("color: rgba(255,255,255,40);")
        self._out_sep.setFixedHeight(32)
        row.addWidget(self._out_sep)

        # Output block (expands horizontally when bar is widened)
        out_col = QVBoxLayout()
        out_col.setContentsMargins(0, 0, 0, 0)
        out_col.setSpacing(1)
        top_out = QHBoxLayout()
        top_out.setContentsMargins(0, 0, 0, 0)
        top_out.setSpacing(6)
        self._power_lbl = QLabel("2.43")
        self._power_lbl.setObjectName("powerBig")
        self._power_lbl.setMinimumWidth(46)
        self._pm_lbl = QLabel("2.47/2.39")
        self._pm_lbl.setObjectName("pmLabel")
        top_out.addWidget(self._power_lbl)
        top_out.addWidget(self._pm_lbl)
        top_out.addStretch(1)
        self._meter = PowerMeterWidget(width=96, height=9)
        out_col.addLayout(top_out)
        out_col.addWidget(self._meter)
        self._out_wrap = QWidget()
        self._out_wrap.setLayout(out_col)
        self._out_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(self._out_wrap, 1)

        # Action buttons
        self._btn_vision = self._make_action_btn("👁", "Auto-leitura do vento (clique esq: ligar/desligar · clique dir: configurar)", self._on_vision_btn_clicked)
        self._btn_vision.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._btn_vision.customContextMenuRequested.connect(lambda _p: self.toggle_popover("vision"))
        self._btn_snap = self._make_action_btn("⚡", "Ler vento agora (atalho F7)", self.read_wind_now)
        self._btn_angles = self._make_action_btn("∠", "Tabela de ângulos (20°–80° + Mais seguro)", lambda: self.toggle_popover("angles"))
        self._btn_matrix = self._make_action_btn("⊞", "Matriz Vento × Distância (1–16)", lambda: self.toggle_popover("matrix"))
        self._btn_update = self._make_action_btn("↻", "Verificar / instalar atualizações do GitHub", self._on_update_bar_clicked)
        self._btn_calib = self._make_action_btn("⚙", "Calibração, perfis e preferências", lambda: self.toggle_popover("calibration"))
        self._btn_collapse = self._make_action_btn("—", "Recolher para pílula compacta", self.toggle_collapse)
        self._btn_close = QPushButton("×")
        self._btn_close.setObjectName("closeBtn")
        self._btn_close.setFixedSize(24, 24)
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.setToolTip("Fechar Parabolix")
        self._btn_close.clicked.connect(self.quit_app)
        self._action_buttons.append(self._btn_close)

        for b in (self._btn_vision, self._btn_snap, self._btn_angles, self._btn_matrix, self._btn_update, self._btn_calib, self._btn_collapse, self._btn_close):
            row.addWidget(b)

        # ---- Collapsed Pill Widget ----
        self._pill_widget = QWidget()
        self._pill_widget.setFixedHeight(32)
        prow = QHBoxLayout(self._pill_widget)
        prow.setContentsMargins(6, 2, 4, 2)
        prow.setSpacing(8)
        pill_grip = _DragGrip(self)
        self._drag_grips.append(pill_grip)
        prow.addWidget(pill_grip)
        self._pill_mobile = QLabel("Armor")
        self._pill_mobile.setStyleSheet("color: #bae6fd; font-weight: 700; font-size: 12px;")
        self._pill_angle = QLabel("40°")
        self._pill_angle.setObjectName("monoValue")
        self._pill_angle.setStyleSheet("color: #fde68a;")
        self._pill_wind = QLabel("v1")
        self._pill_wind.setObjectName("monoValue")
        self._pill_wind.setStyleSheet("color: #cbd5e1;")
        self._pill_power = QLabel("2.43")
        self._pill_power.setStyleSheet("font-family: Consolas, monospace; font-size: 14px; font-weight: 800; color: #6ee7b7;")
        btn_expand = self._make_action_btn("＋", "Expandir barra Parabolix", self.toggle_collapse)
        prow.addWidget(self._pill_mobile)
        prow.addWidget(self._pill_angle)
        prow.addWidget(self._pill_wind)
        prow.addWidget(self._pill_power)
        prow.addWidget(btn_expand)

        outer.addWidget(self._expanded_widget)
        outer.addWidget(self._pill_widget)

    def _make_step_btn(self, text: str, callback, size: int = 21) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("stepBtn")
        btn.setFixedSize(size, size)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(callback)
        self._step_buttons.append((btn, size))
        return btn

    def _make_action_btn(self, text: str, tooltip: str, callback) -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("actionBtn")
        btn.setFixedSize(24, 24)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.clicked.connect(callback)
        self._action_buttons.append(btn)
        return btn

    def _populate_mobiles(self) -> None:
        self._mobile_combo.blockSignals(True)
        self._mobile_combo.clear()
        mobiles = self.mobiles_store.list_mobiles()
        model = self._mobile_combo.model()
        first_valid: Optional[str] = None

        for cls_name in CLASS_ORDER:
            group = [m for m in mobiles if m.mobile_class == cls_name]
            if not group:
                continue
            self._mobile_combo.addItem(f"— {cls_name} —")
            header_idx = self._mobile_combo.count() - 1
            item = model.item(header_idx)
            if item is not None:
                item.setEnabled(False)
            for m in group:
                self._mobile_combo.addItem(m.name)
                if first_valid is None:
                    first_valid = m.name

        # Any mobile outside standard class order
        extras = [m for m in mobiles if m.mobile_class not in CLASS_ORDER]
        for m in extras:
            self._mobile_combo.addItem(m.name)
            if first_valid is None:
                first_valid = m.name

        if self._mobile_combo.findText(self.mobile_name) >= 0:
            self._mobile_combo.setCurrentText(self.mobile_name)
        elif first_valid is not None:
            self.mobile_name = first_valid
            self._mobile_combo.setCurrentText(first_valid)

        self._mobile_combo.blockSignals(False)

    def _setup_tray(self) -> None:
        self._tray = QSystemTrayIcon(_create_tray_icon(), self)
        self._tray.setToolTip("Parabolix — Calculadora Flutuante")
        menu = QMenu()
        act_read = QAction("Ler vento agora (F7)", self)
        act_read.triggered.connect(self.read_wind_now)
        act_vision = QAction("Visão do Vento", self)
        act_vision.triggered.connect(lambda: self.toggle_popover("vision"))
        act_vis = QAction("Mostrar / Ocultar (F8)", self)
        act_vis.triggered.connect(self.toggle_visibility)
        act_lock = QAction("Travar / Destravar Click-Through (F9)", self)
        act_lock.triggered.connect(self.toggle_click_through)
        act_center = QAction("Centralizar no topo", self)
        act_center.triggered.connect(self.recenter_top)
        act_reset = QAction("Tamanho padrão", self)
        act_reset.triggered.connect(self.reset_bar_size)
        act_upd = QAction("Verificar atualizações", self)
        act_upd.triggered.connect(self._on_update_bar_clicked)
        act_quit = QAction("Sair", self)
        act_quit.triggered.connect(self.quit_app)
        menu.addAction(act_read)
        menu.addAction(act_vision)
        menu.addAction(act_vis)
        menu.addAction(act_lock)
        menu.addAction(act_center)
        menu.addAction(act_reset)
        menu.addAction(act_upd)
        menu.addSeparator()
        menu.addAction(act_quit)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_visibility()

    def current_mobile(self) -> MobileParams:
        return self.mobiles_store.get_mobile(self.mobile_name)

    def current_power_text(self) -> str:
        if self._boomer_curve:
            return "curva"
        return format_power(self._last_power)

    def recalculate(self) -> None:
        mobile = self.current_mobile()
        boomer_curve = is_boomer_headwind(mobile, self.direction, float(self.wind_strength), float(self.wind_deg))
        self._boomer_curve = boomer_curve

        # Update common controls
        self._btn_dir.setText("→" if self.direction >= 0 else "←")
        self._dist_lbl.setText(f"{self.distance:.1f}p")
        self._angle_lbl.setText(f"{self.angle}°")
        self._compass.set_wind(self.wind_strength, self.wind_deg)
        w_label = wind_direction_label(self.direction, self.wind_strength, self.wind_deg)
        self._wind_rel_lbl.setText(w_label)

        if boomer_curve:
            self._last_power = None
            p_text = "curva"
            self._power_lbl.setText(p_text)
            self._power_lbl.setProperty("boomerCurve", "true")
            self._power_lbl.setProperty("outOfRange", "false")
            self._power_lbl.style().unpolish(self._power_lbl)
            self._power_lbl.style().polish(self._power_lbl)
            self._pm_lbl.setText("backshot")
            self._meter.set_power(None)
            self._out_wrap.setToolTip(
                "Boomer com vento contra faz curva (backshot).\n"
                "Esse caso não segue parábola simples."
            )
            self._pill_power.setStyleSheet(
                "font-family: Consolas, monospace; font-size: 13px; font-weight: 800; color: #fbbf24;"
            )
        else:
            p = calc_power(mobile, self.direction, self.distance, float(self.angle), float(self.wind_strength), float(self.wind_deg))
            p_nowind = calc_power(mobile, self.direction, self.distance, float(self.angle), 0.0, 0.0)
            p_minus = calc_power(mobile, self.direction, self.distance, float(max(MIN_ANGLE, self.angle - 1)), float(self.wind_strength), float(self.wind_deg))
            p_plus = calc_power(mobile, self.direction, self.distance, float(min(MAX_ANGLE, self.angle + 1)), float(self.wind_strength), float(self.wind_deg))
            self._last_power = p

            p_text = format_power(p)
            self._power_lbl.setText(p_text)
            self._power_lbl.setProperty("boomerCurve", "false")
            self._power_lbl.setProperty("outOfRange", "true" if p is None else "false")
            self._power_lbl.style().unpolish(self._power_lbl)
            self._power_lbl.style().polish(self._power_lbl)
            self._pm_lbl.setText(f"{format_power(p_minus)}/{format_power(p_plus)}")
            self._meter.set_power(p)

            self._out_wrap.setToolTip(
                f"{mobile.name} · {self.angle}° · {self.distance:.1f}p ({self.distance / PARTS_PER_SCREEN:.2f} tela)\n"
                f"Força: {p_text} ({breakdown_power(p)})\n"
                f"Sem vento: {format_power(p_nowind)}\n"
                f"Vento: {self.wind_strength} {w_label} ({self.wind_deg}°)"
            )
            self._pill_power.setStyleSheet(
                f"font-family: Consolas, monospace; font-size: 14px; font-weight: 800; color: {'#fda4af' if p is None else '#6ee7b7'};"
            )

        # Update collapsed pill
        self._pill_mobile.setText(mobile.name)
        self._pill_angle.setText(f"{self.angle}°")
        self._pill_wind.setText(f"v{self.wind_strength}")
        self._pill_power.setText(p_text)

        # Refresh active popover if visible
        if self._active_popover_name == "angles":
            self._angles_pop.refresh(mobile, self.direction, self.distance, self.angle, self.wind_strength, self.wind_deg)
            self.reposition_active_popover()
        elif self._active_popover_name == "matrix":
            self._matrix_pop.refresh(mobile, self.direction, self.distance, self.angle, self.wind_strength, self.wind_deg, self.include_30)
            self.reposition_active_popover()
        elif self._active_popover_name == "calibration":
            self._calib_pop.refresh(
                self.mobiles_store.profile_names(),
                self.mobiles_store.active_profile,
                mobile,
                (self.direction, self.distance, self.angle, self.wind_strength, self.wind_deg),
                self.active_opacity,
                self.auto_opacity,
                self.hotkey_status,
                github_repo=self.github_repo,
                check_updates_on_start=self.check_updates_on_start,
                bar_scale=self.bar_scale,
            )
            self.reposition_active_popover()
        elif self._active_popover_name == "vision":
            self._vision_pop.refresh(
                self.wind_roi,
                self.wind_auto_read,
                self.wind_invert_180,
                self.wind_templates.learned_digits(),
                self.wind_tracker.last_image,
                self.wind_tracker.last_reading,
                self.wind_strength,
            )
            self.reposition_active_popover()

    def _schedule_save(self) -> None:
        self._save_timer.start()

    def _save_settings(self) -> None:
        self.settings_store.set("mobile", self.mobile_name)
        self.settings_store.set("direction", self.direction)
        self.settings_store.set("distance", self.distance)
        self.settings_store.set("angle", self.angle)
        self.settings_store.set("wind_strength", self.wind_strength)
        self.settings_store.set("wind_deg", self.wind_deg)
        self.settings_store.set("opacity", round(self.active_opacity, 2))
        self.settings_store.set("auto_opacity", self.auto_opacity)
        self.settings_store.set("collapsed", self.collapsed)
        self.settings_store.set("include_30_in_matrix", self.include_30)
        self.settings_store.set("github_repo", self.github_repo)
        self.settings_store.set("check_updates_on_start", self.check_updates_on_start)
        self.settings_store.set("bar_width", self.bar_width)
        self.settings_store.set("bar_scale", round(self.bar_scale, 3))
        self.settings_store.set("wind_roi", list(self.wind_roi) if self.wind_roi else None)
        self.settings_store.set("wind_auto_read", self.wind_auto_read)
        self.settings_store.set("wind_invert_180", self.wind_invert_180)
        self.settings_store.save()

    def persist_position(self) -> None:
        pos = self.pos()
        self.settings_store.set("x", pos.x())
        self.settings_store.set("y", pos.y())
        self.settings_store.save()

    def _restore_position(self) -> None:
        x = self.settings_store.get("x")
        y = self.settings_store.get("y")
        if x is not None and y is not None:
            ix = int(float(x))
            iy = int(float(y))
            probe = QRect(ix, iy, 60, 30)
            for screen in QApplication.screens():
                geo = screen.availableGeometry()
                if geo.intersects(probe):
                    nx = int(_clamp(ix, geo.left(), geo.right() - 60))
                    ny = int(_clamp(iy, geo.top(), geo.bottom() - 30))
                    self.move(nx, ny)
                    return
        self.recenter_top()

    def recenter_top(self) -> None:
        screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        if self.collapsed:
            self.adjustSize()
        if screen is not None:
            geo = screen.availableGeometry()
            nx = geo.left() + (geo.width() - self.width()) // 2
            ny = geo.top() + 8
            self.move(nx, ny)
            self.reposition_active_popover()
            self.persist_position()

    # ---- Actions & Slots ----
    def _on_mobile_changed(self, text: str) -> None:
        if not text or text.startswith("—"):
            return
        self.mobile_name = text
        self.recalculate()
        self._schedule_save()

    def toggle_direction(self) -> None:
        self.direction = -1 if self.direction >= 0 else 1
        self.recalculate()
        self._schedule_save()

    def step_distance(self, delta: float) -> None:
        self.distance = float(_clamp(round((self.distance + delta) * 2.0) / 2.0, 1.0, 16.0))
        self.recalculate()
        self._schedule_save()

    def step_angle(self, delta: float) -> None:
        self.angle = int(_clamp(self.angle + int(round(delta)), MIN_ANGLE, MAX_ANGLE))
        self.recalculate()
        self._schedule_save()

    def step_wind(self, delta: float) -> None:
        self.wind_strength = int(_clamp(self.wind_strength + int(round(delta)), MIN_WIND, MAX_WIND))
        self.recalculate()
        self._schedule_save()

    def _on_wind_angle_changed(self, deg: int) -> None:
        self.wind_deg = int(deg) % 360
        self.recalculate()
        self._schedule_save()

    def _on_angle_selected(self, angle: int) -> None:
        self.angle = int(_clamp(angle, MIN_ANGLE, MAX_ANGLE))
        self.recalculate()
        self._schedule_save()

    def _on_matrix_selected(self, angle: int, dist: float) -> None:
        self.angle = int(_clamp(angle, MIN_ANGLE, MAX_ANGLE))
        self.distance = float(_clamp(dist, 1.0, 16.0))
        self.recalculate()
        self._schedule_save()

    def _on_include_30_toggled(self, checked: bool) -> None:
        self.include_30 = checked
        self.recalculate()
        self._schedule_save()

    def _on_profile_changed(self, profile_name: str) -> None:
        if self.mobiles_store.set_active_profile(profile_name):
            self._populate_mobiles()
            self.recalculate()

    def _on_profile_created(self, profile_name: str) -> None:
        if self.mobiles_store.create_profile(profile_name):
            self.recalculate()

    def _on_params_changed(self, params: MobileParams) -> None:
        self.mobiles_store.update_mobile(params, save_now=False)
        self.recalculate()

    def _on_save_mobiles(self) -> None:
        self.mobiles_store.save()

    def _on_restore_mobile(self) -> None:
        self.mobiles_store.restore_mobile_default(self.mobile_name)
        self.recalculate()

    def _on_opacity_changed(self, value: float) -> None:
        self.active_opacity = float(_clamp(value, 0.40, 1.00))
        self._update_window_opacity()
        self._schedule_save()

    def _on_auto_opacity_toggled(self, enabled: bool) -> None:
        self.auto_opacity = enabled
        self._update_window_opacity()
        self._schedule_save()

    # ---- Wind Vision (In-Memory RAM Capture) ----
    def _sync_vision_button_state(self) -> None:
        active = (self._active_popover_name == "vision") or (self.wind_auto_read and self.wind_roi is not None)
        self._btn_vision.setProperty("active", "true" if active else "false")
        self._btn_vision.style().unpolish(self._btn_vision)
        self._btn_vision.style().polish(self._btn_vision)

    def _on_vision_btn_clicked(self) -> None:
        if self.wind_roi is None:
            self.toggle_popover("vision")
            return
        self.set_wind_auto_read(not self.wind_auto_read)

    def set_wind_auto_read(self, enabled: bool) -> None:
        self.wind_auto_read = bool(enabled)
        if self.wind_auto_read and self.wind_roi and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            self._vision_timer.start()
        else:
            self._vision_timer.stop()
        self._sync_vision_button_state()
        if self._active_popover_name == "vision":
            self.recalculate()
        self._schedule_save()

    def _on_wind_invert_180_toggled(self, enabled: bool) -> None:
        self.wind_invert_180 = bool(enabled)
        self.wind_tracker.last_applied_signature = ""
        if self.wind_tracker.last_image is not None:
            self.wind_tracker.analyze_image(
                self.wind_tracker.last_image, self.wind_templates, invert_180=self.wind_invert_180, instant=True
            )
        if self._active_popover_name == "vision":
            self.recalculate()
        self._schedule_save()

    def _on_clear_wind_templates(self) -> None:
        self.wind_templates.clear()
        if self._active_popover_name == "vision":
            self.recalculate()

    def start_roi_selection(self) -> None:
        self.close_popovers()
        self._vision_timer.stop()
        self._roi_selector = RoiSelectorOverlay()
        self._roi_selector.roi_selected.connect(self._on_roi_selected)
        self._roi_selector.cancelled.connect(self._on_roi_cancelled)
        self._roi_selector.show()
        self._roi_selector.raise_()
        self._roi_selector.activateWindow()

    @Slot(int, int, int, int)
    def _on_roi_selected(self, x: int, y: int, w: int, h: int) -> None:
        self.wind_roi = (x, y, w, h)
        self.wind_tracker.reset()
        self._roi_selector = None
        self._schedule_save()
        if self.wind_auto_read and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            self._vision_timer.start()
        self.read_wind_now()
        if self._active_popover_name != "vision":
            self.toggle_popover("vision")

    @Slot()
    def _on_roi_cancelled(self) -> None:
        self._roi_selector = None
        if self.wind_auto_read and self.wind_roi and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            self._vision_timer.start()

    def _apply_vision_reading(self, reading) -> None:
        changed = False
        if reading.angle_deg is not None and reading.angle_conf >= 0.25:
            new_deg = int(reading.angle_deg) % 360
            if new_deg != self.wind_deg:
                self.wind_deg = new_deg
                changed = True
        if reading.strength is not None:
            new_str = int(_clamp(reading.strength, MIN_WIND, MAX_WIND))
            if new_str != self.wind_strength:
                self.wind_strength = new_str
                changed = True
        if changed:
            self.recalculate()
            self._schedule_save()

    @Slot()
    def read_wind_now(self) -> None:
        if self.wind_roi is None:
            if self._active_popover_name != "vision":
                self.toggle_popover("vision")
            return
        img = capture_roi_image(self.wind_roi)
        if img is None:
            return
        reading, should_apply = self.wind_tracker.analyze_image(
            img, self.wind_templates, invert_180=self.wind_invert_180, instant=True
        )
        if should_apply:
            self._apply_vision_reading(reading)
        if self._active_popover_name == "vision":
            self.recalculate()

    @Slot()
    def _poll_wind_vision(self) -> None:
        if not self.wind_auto_read or self.wind_roi is None:
            return
        img = capture_roi_image(self.wind_roi)
        if img is None:
            return
        reading, should_apply = self.wind_tracker.analyze_image(
            img, self.wind_templates, invert_180=self.wind_invert_180, instant=False
        )
        if should_apply:
            self._apply_vision_reading(reading)
        elif self._active_popover_name == "vision":
            self._vision_pop.refresh(
                self.wind_roi,
                self.wind_auto_read,
                self.wind_invert_180,
                self.wind_templates.learned_digits(),
                self.wind_tracker.last_image,
                self.wind_tracker.last_reading,
                self.wind_strength,
            )

    def learn_current_wind_number(self) -> None:
        img = self.wind_tracker.last_image
        if img is None:
            return
        if learn_wind_number(img, self.wind_strength, self.wind_templates):
            self.wind_tracker.analyze_image(
                img, self.wind_templates, invert_180=self.wind_invert_180, instant=True
            )
        if self._active_popover_name == "vision":
            self.recalculate()

    # ---- GitHub Auto-Update ----
    def _set_update_badge(self, available: bool, tag: Optional[str] = None) -> None:
        self._btn_update.setProperty("updateAvailable", "true" if available else "false")
        self._btn_update.style().unpolish(self._btn_update)
        self._btn_update.style().polish(self._btn_update)
        if available and tag:
            self._btn_update.setToolTip(f"Atualização {tag} disponível! Clique para abrir e instalar.")
        else:
            self._btn_update.setToolTip("Verificar / instalar atualizações do GitHub")

    def _on_github_repo_changed(self, repo: str) -> None:
        clean = repo.strip()
        if clean != self.github_repo:
            self.github_repo = clean
            self._available_release = None
            self._set_update_badge(False)
            self._schedule_save()

    def _on_auto_check_toggled(self, enabled: bool) -> None:
        self.check_updates_on_start = enabled
        self._schedule_save()

    def _on_update_bar_clicked(self) -> None:
        if not self.isVisible():
            self.show()
            self.raise_()
        if not is_valid_repo_slug(self.github_repo):
            if self._active_popover_name != "calibration":
                self.toggle_popover("calibration")
            self._calib_pop.set_update_ui_state(
                "Informe o repositório (usuario/repo) abaixo para ativar.",
                busy=False,
                update_tag=None,
                is_error=False,
            )
            self.reposition_active_popover()
            return
        if self._available_release is not None:
            if self._active_popover_name != "calibration":
                self.toggle_popover("calibration")
            self._calib_pop.set_update_ui_state(
                f"Nova versão {self._available_release.tag_name} disponível!",
                busy=False,
                update_tag=self._available_release.tag_name,
            )
            self.reposition_active_popover()
            return
        self.check_for_updates(interactive=True)

    def check_for_updates(self, interactive: bool = True) -> None:
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        if not is_valid_repo_slug(self.github_repo):
            if interactive:
                if self._active_popover_name != "calibration":
                    self.toggle_popover("calibration")
                self._calib_pop.set_update_ui_state(
                    "Formato inválido. Use usuario/repositorio.",
                    busy=False,
                    is_error=True,
                )
            return

        if interactive:
            if self._active_popover_name != "calibration":
                self.toggle_popover("calibration")
            self._calib_pop.set_update_ui_state("Verificando no GitHub...", busy=True)

        self._check_interactive = interactive
        self._check_worker = UpdateCheckWorker(self.github_repo, __version__, self)
        self._check_worker.checked.connect(self._handle_update_checked)
        self._check_worker.failed.connect(self._handle_update_check_failed)
        self._check_worker.start()

    @Slot(object, bool, str)
    def _handle_update_checked(self, info: Optional[ReleaseInfo], is_newer: bool, msg: str) -> None:
        self._on_update_checked(info, is_newer, msg, self._check_interactive)

    @Slot(str)
    def _handle_update_check_failed(self, err: str) -> None:
        self._on_update_check_failed(err, self._check_interactive)

    def _on_update_checked(self, info: Optional[ReleaseInfo], is_newer: bool, msg: str, interactive: bool) -> None:
        if is_newer and info is not None:
            self._available_release = info
            self._set_update_badge(True, info.tag_name)
            self._calib_pop.set_update_ui_state(msg, busy=False, update_tag=info.tag_name)
            if self._tray is not None and not interactive:
                self._tray.showMessage("Parabolix", f"{msg} Clique em ↻ para atualizar.", QSystemTrayIcon.MessageIcon.Information, 3500)
        else:
            self._available_release = None
            self._set_update_badge(False)
            if interactive:
                self._calib_pop.set_update_ui_state(msg, busy=False, update_tag=None)
        if self._active_popover_name == "calibration":
            self.reposition_active_popover()

    def _on_update_check_failed(self, err: str, interactive: bool) -> None:
        if interactive:
            self._calib_pop.set_update_ui_state(err, busy=False, is_error=True)
            if self._active_popover_name == "calibration":
                self.reposition_active_popover()

    def install_available_update(self) -> None:
        if self._available_release is None:
            return
        if self._download_worker is not None and self._download_worker.isRunning():
            return
        self._calib_pop.set_update_ui_state(
            "Baixando atualização...",
            busy=True,
            update_tag=self._available_release.tag_name,
        )
        self._download_worker = UpdateDownloadWorker(self._available_release, get_base_dir(), self)
        self._download_worker.progress.connect(self._on_download_progress)
        self._download_worker.ready_to_restart.connect(self._on_update_ready)
        self._download_worker.failed.connect(self._on_download_failed)
        self._download_worker.start()

    @Slot(int)
    def _on_download_progress(self, pct: int) -> None:
        tag = self._available_release.tag_name if self._available_release else None
        self._calib_pop.set_update_ui_state(f"Baixando atualização... {pct}%", busy=True, update_tag=tag)

    @Slot(str)
    def _on_update_ready(self, payload: str) -> None:
        mode, _, detail = payload.partition(":")
        if mode == "frozen":
            self._calib_pop.set_update_ui_state(detail or "Reiniciando...", busy=True)
            QTimer.singleShot(300, self.quit_app)
        elif mode == "browser":
            QDesktopServices.openUrl(QUrl(detail))
            tag = self._available_release.tag_name if self._available_release else None
            self._calib_pop.set_update_ui_state(
                "Página da release aberta no navegador para download.",
                busy=False,
                update_tag=tag,
            )
        else:
            self._available_release = None
            self._set_update_badge(False)
            self._calib_pop.set_update_ui_state(detail or "Atualizado! Reinicie o Parabolix.", busy=False)

    @Slot(str)
    def _on_download_failed(self, err: str) -> None:
        tag = self._available_release.tag_name if self._available_release else None
        self._calib_pop.set_update_ui_state(err, busy=False, update_tag=tag, is_error=True)

    def toggle_popover(self, name: str) -> None:
        if self._active_popover_name == name:
            self.close_popovers()
            return
        self.close_popovers()
        if name not in self._popovers:
            return
        self._active_popover_name = name
        self.recalculate()
        pop = self._popovers[name]
        self.reposition_active_popover()
        pop.show()
        self._sync_action_button_states()
        self._update_window_opacity()

    def close_popovers(self) -> None:
        self._active_popover_name = None
        for pop in self._popovers.values():
            pop.hide()
        self._sync_action_button_states()
        self._update_window_opacity()

    def _sync_action_button_states(self) -> None:
        mapping = {
            "angles": self._btn_angles,
            "matrix": self._btn_matrix,
            "calibration": self._btn_calib,
        }
        for key, btn in mapping.items():
            btn.setProperty("active", "true" if self._active_popover_name == key else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._sync_vision_button_state()

    def reposition_active_popover(self) -> None:
        if not self._active_popover_name:
            return
        pop = self._popovers[self._active_popover_name]
        pop.adjustSize()
        bar_geo = self.frameGeometry()
        px = bar_geo.right() - pop.width()
        py = bar_geo.bottom() + 6

        screen = QApplication.screenAt(bar_geo.center()) or QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            if py + pop.height() > geo.bottom():
                py = bar_geo.top() - pop.height() - 6
            px = int(_clamp(px, geo.left() + 4, geo.right() - pop.width() - 4))
            py = int(_clamp(py, geo.top() + 4, geo.bottom() - pop.height() - 4))
        pop.move(px, py)

    # ---- Free Resize & Proportional Scale ----
    def apply_scale(
        self,
        scale: float,
        preserve_width: bool = True,
        target_width: Optional[int] = None,
    ) -> None:
        s = float(_clamp(scale, 0.75, 1.45))
        self.bar_scale = s
        self.setStyleSheet(build_hud_stylesheet(s))

        bar_h = max(42, min(84, round(56 * s)))
        ctrl_h = max(22, round(28 * s))
        act_sz = max(19, round(24 * s))
        compass_sz = max(30, min(58, round(40 * s)))
        spacing = max(3, round(5 * s))

        self._expanded_widget.setFixedHeight(bar_h)
        self._expanded_row.setSpacing(spacing)
        self._btn_dir.setFixedSize(ctrl_h, ctrl_h)
        self._dist_box.setFixedHeight(ctrl_h)
        self._ang_box.setFixedHeight(ctrl_h)
        self._wind_box.setFixedHeight(max(19, round(24 * s)))
        self._compass.set_compass_size(compass_sz)
        self._meter.set_meter_scale(s)
        self._out_sep.setFixedHeight(max(24, round(32 * s)))
        self._dist_lbl.setStyleSheet(f"color: #bae6fd; min-width: {max(28, round(36 * s))}px;")
        self._angle_lbl.setStyleSheet(f"color: #fde68a; min-width: {max(22, round(28 * s))}px;")
        self._power_lbl.setMinimumWidth(max(36, round(46 * s)))

        for btn, base_sz in self._step_buttons:
            sz = max(16, round(base_sz * s))
            btn.setFixedSize(sz, sz)
        for btn in self._action_buttons:
            btn.setFixedSize(act_sz, act_sz)
        for grip in self._drag_grips:
            grip.setFixedWidth(max(16, round(22 * s)))

        if not self.collapsed:
            self._expanded_widget.updateGeometry()
            self.layout().activate()
            min_w = self._expanded_widget.sizeHint().width() + 12
            total_h = bar_h + 8
            self.setMinimumSize(min_w, total_h)
            self.setMaximumSize(1400, total_h)

            if target_width is not None:
                final_w = int(_clamp(target_width, min_w, 1400))
                self.bar_width = final_w
            elif preserve_width and self.bar_width is not None:
                final_w = int(_clamp(self.bar_width, min_w, 1400))
            else:
                final_w = min_w
            self.resize(final_w, total_h)
            self.reposition_active_popover()
            self.update()

    def set_bar_width(self, width: int) -> None:
        if self.collapsed:
            self.bar_width = int(_clamp(width, 400, 1400))
            self._schedule_save()
            return
        min_w = max(1, self.minimumWidth())
        final_w = int(_clamp(width, min_w, 1400))
        self.bar_width = final_w
        self.resize(final_w, self.height())
        self.reposition_active_popover()
        self.update()
        self._schedule_save()

    def reset_bar_size(self) -> None:
        self.bar_width = None
        self.bar_scale = 1.0
        self.apply_scale(1.0, preserve_width=False)
        if self._active_popover_name == "calibration":
            self.recalculate()
        self._schedule_save()

    def _on_scale_slider_changed(self, value: float) -> None:
        self.apply_scale(value, preserve_width=True)
        self._schedule_save()

    def _hit_test_edges(self, pos: QPoint) -> str:
        if self.collapsed or self.click_through:
            return ""
        margin = 7
        w = self.width()
        h = self.height()
        edge = ""
        if pos.y() <= margin:
            edge += "t"
        elif pos.y() >= h - margin:
            edge += "b"
        if pos.x() <= margin:
            edge += "l"
        elif pos.x() >= w - margin:
            edge += "r"
        return edge

    def _cursor_for_edge(self, edge: str) -> Qt.CursorShape:
        if edge in ("tl", "br"):
            return Qt.CursorShape.SizeFDiagCursor
        if edge in ("tr", "bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if edge in ("l", "r"):
            return Qt.CursorShape.SizeHorCursor
        if edge in ("t", "b"):
            return Qt.CursorShape.SizeVerCursor
        return Qt.CursorShape.ArrowCursor

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.click_through:
            edge = self._hit_test_edges(event.position().toPoint())
            if edge:
                self._resizing_edge = edge
                self._resize_origin_global = event.globalPosition().toPoint()
                self._resize_origin_geom = self.geometry()
                event.accept()
                return
            self._dragging_window = True
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging_window and self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self.reposition_active_popover()
            event.accept()
            return

        if self._resizing_edge and self._resize_origin_global is not None and self._resize_origin_geom is not None:
            delta = event.globalPosition().toPoint() - self._resize_origin_global
            orig = self._resize_origin_geom
            edge = self._resizing_edge

            target_w: Optional[int] = None
            new_scale = self.bar_scale

            if "r" in edge:
                target_w = orig.width() + delta.x()
            elif "l" in edge:
                target_w = orig.width() - delta.x()

            if "b" in edge:
                new_h = orig.height() + delta.y()
                new_scale = float(_clamp((new_h - 8) / 56.0, 0.75, 1.45))
            elif "t" in edge:
                new_h = orig.height() - delta.y()
                new_scale = float(_clamp((new_h - 8) / 56.0, 0.75, 1.45))

            self.apply_scale(new_scale, preserve_width=True, target_width=target_w)

            new_x = self.x()
            new_y = self.y()
            if "l" in edge:
                new_x = orig.right() - self.width() + 1
            if "t" in edge:
                new_y = orig.bottom() - self.height() + 1
            if new_x != self.x() or new_y != self.y():
                self.move(new_x, new_y)
                self.reposition_active_popover()
            event.accept()
            return

        edge = self._hit_test_edges(event.position().toPoint())
        self.setCursor(self._cursor_for_edge(edge))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging_window and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_window = False
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.persist_position()
            event.accept()
            return

        if self._resizing_edge and event.button() == Qt.MouseButton.LeftButton:
            self._resizing_edge = ""
            self._resize_origin_global = None
            self._resize_origin_geom = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._save_settings()
            self.persist_position()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _apply_collapse_state(self) -> None:
        if self.collapsed:
            self.close_popovers()
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self._expanded_widget.hide()
            self._pill_widget.show()
            self.adjustSize()
        else:
            self._pill_widget.hide()
            self._expanded_widget.show()
            self.apply_scale(self.bar_scale, preserve_width=True)

    def toggle_collapse(self) -> None:
        self.collapsed = not self.collapsed
        self._apply_collapse_state()
        self._schedule_save()

    def toggle_visibility(self) -> None:
        if self.isVisible():
            self.close_popovers()
            self.hide()
        else:
            self.show()
            self.raise_()

    def toggle_click_through(self) -> None:
        self.click_through = not self.click_through
        if self.click_through:
            self.close_popovers()
        set_click_through(int(self.winId()), self.click_through)
        self._update_window_opacity()
        self.update()
        if self._tray is not None:
            state_txt = "TRAVADO (cliques passam para o jogo)" if self.click_through else "DESTRAVADO"
            self._tray.showMessage("Parabolix", f"Modo click-through: {state_txt}", QSystemTrayIcon.MessageIcon.Information, 1600)

    def _update_window_opacity(self) -> None:
        if self.click_through:
            target = max(0.32, self.active_opacity - 0.16)
        elif self.auto_opacity and not self._hovered and self._active_popover_name is None:
            target = self.idle_opacity
        else:
            target = self.active_opacity
        self.setWindowOpacity(target)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._update_window_opacity()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._update_window_opacity()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        radius = rect.height() / 2.0 if self.collapsed else 12.0
        painter.setBrush(QColor(12, 18, 28, 232))
        border_color = QColor(251, 191, 36, 200) if self.click_through else QColor(148, 186, 232, 95)
        painter.setPen(QPen(border_color, 1.4))
        painter.drawRoundedRect(rect, radius, radius)
        # Subtle resize cue in bottom-right corner when expanded & unlocked
        if not self.collapsed and not self.click_through:
            grip_pen = QPen(QColor(148, 186, 232, 110), 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(grip_pen)
            r = self.width() - 6
            b = self.height() - 6
            painter.drawLine(r - 6, b, r, b - 6)
            painter.drawLine(r - 2, b, r, b - 2)

    def quit_app(self) -> None:
        self._vision_timer.stop()
        self.close_popovers()
        self._save_settings()
        self.persist_position()
        for worker in (self._check_worker, self._download_worker):
            if worker is not None and worker.isRunning():
                worker.wait(800)
        if self._tray is not None:
            self._tray.hide()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:
        self.close_popovers()
        self._save_settings()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(event)
