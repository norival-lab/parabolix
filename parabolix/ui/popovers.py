"""On-demand dark-glass popovers: Angles, Wind Matrix, and Calibration."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from parabolix import __version__
from parabolix.physics import (
    MAX_ANGLE,
    MIN_ANGLE,
    MobileParams,
    PARTS_PER_SCREEN,
    build_angle_table,
    build_wind_matrix,
    calc_power,
    format_power,
    is_boomer_headwind,
    suggest_gravity,
    suggest_wind_factor,
    wind_direction_label,
)
from parabolix.ui.styles import POPOVER_STYLESHEET
from parabolix.wind_vision import WindReading


class GlassPopover(QWidget):
    """Frameless translucent rounded card shown below (or above) the HUD bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(POPOVER_STYLESHEET)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setBrush(QColor(12, 18, 28, 240))
        painter.setPen(QPen(QColor(148, 186, 232, 105), 1.2))
        painter.drawRoundedRect(rect, 11, 11)


class AnglesPopover(GlassPopover):
    """Shows ±1° quick pills and 20°–80° table with sensitivity and 'Mais seguro' badge."""

    angle_selected = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(12, 10, 12, 10)
        self._root.setSpacing(8)

        header = QHBoxLayout()
        self._title = QLabel("Ângulos nesta distância")
        self._title.setObjectName("headerTitle")
        self._meta = QLabel("")
        self._meta.setObjectName("headerMeta")
        header.addWidget(self._title)
        header.addStretch(1)
        header.addWidget(self._meta)
        self._root.addLayout(header)

        self._no_wind_label = QLabel("")
        self._no_wind_label.setObjectName("headerMeta")
        self._root.addWidget(self._no_wind_label)

        # ±1° strip
        pm_row = QHBoxLayout()
        pm_row.setSpacing(6)
        self._pm_buttons: list[QPushButton] = []
        self._pm_angles: list[int] = [MIN_ANGLE, MIN_ANGLE, MIN_ANGLE]
        for idx in range(3):
            btn = QPushButton("")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self.angle_selected.emit(self._pm_angles[i]))
            pm_row.addWidget(btn)
            self._pm_buttons.append(btn)
        self._root.addLayout(pm_row)

        # Angle table grid
        self._grid_container = QWidget()
        self._grid = QGridLayout(self._grid_container)
        self._grid.setContentsMargins(0, 2, 0, 0)
        self._grid.setHorizontalSpacing(6)
        self._grid.setVerticalSpacing(3)
        self._root.addWidget(self._grid_container)

    def _clear_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def refresh(
        self,
        mobile: MobileParams,
        direction: int,
        distance: float,
        current_angle: int,
        wind_strength: int,
        wind_deg: int,
    ) -> None:
        w_label = wind_direction_label(direction, wind_strength, wind_deg)
        boomer_curve = is_boomer_headwind(mobile, direction, float(wind_strength), float(wind_deg))
        self._title.setText(f"{mobile.name} · {distance:.1f}p ({distance / PARTS_PER_SCREEN:.2f} tela)")
        self._meta.setText(f"vento {wind_strength} {w_label}")

        p_nowind = calc_power(mobile, direction, distance, current_angle, 0, 0)
        if boomer_curve:
            self._no_wind_label.setText(
                "⚠ Boomer com vento contra faz curva (backshot) — sem cálculo parabólico"
            )
            self._no_wind_label.setStyleSheet("color: #fbbf24; font-size: 11px; font-weight: 600;")
        else:
            self._no_wind_label.setText(
                f"Sem vento em {current_angle}°: {format_power(p_nowind)}  ·  Clique em um ângulo para aplicar"
            )
            self._no_wind_label.setStyleSheet("color: #94a3b8; font-size: 11px; font-family: Consolas, monospace;")

        self._pm_angles = [
            max(MIN_ANGLE, current_angle - 1),
            current_angle,
            min(MAX_ANGLE, current_angle + 1),
        ]
        for btn, ang in zip(self._pm_buttons, self._pm_angles):
            if boomer_curve:
                btn.setText(f"{ang}° · curva")
            else:
                p = calc_power(mobile, direction, distance, ang, wind_strength, wind_deg)
                btn.setText(f"{ang}° · {format_power(p)}")
            btn.setProperty("active", "true" if ang == current_angle else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

        self._clear_grid()
        hdr_style = "color: #94a3b8; font-size: 11px; font-weight: 700;"
        for col, text in enumerate(("Ângulo", "Força", "±1°", "Status")):
            lbl = QLabel(text)
            lbl.setStyleSheet(hdr_style)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter if col > 0 else Qt.AlignmentFlag.AlignLeft)
            self._grid.addWidget(lbl, 0, col)

        rows = build_angle_table(mobile, direction, distance, wind_strength, wind_deg)
        for idx, row in enumerate(rows, start=1):
            btn = QPushButton(f"{row.angle}°")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedWidth(56)
            if row.angle == current_angle:
                btn.setProperty("active", "true")
            elif not boomer_curve and row.is_safest:
                btn.setProperty("safest", "true")
            btn.clicked.connect(lambda _=False, a=row.angle: self.angle_selected.emit(a))
            self._grid.addWidget(btn, idx, 0)

            if boomer_curve:
                p_lbl = QLabel("—")
                p_lbl.setStyleSheet("font-family: Consolas, monospace; font-weight: 700; color: #fbbf24;")
                s_lbl = QLabel("—")
                s_lbl.setStyleSheet("font-family: Consolas, monospace; color: #94a3b8;")
                st = QLabel("faz curva")
                st.setStyleSheet("color: #fbbf24; font-size: 11px;")
            else:
                p_lbl = QLabel(format_power(row.power))
                p_lbl.setStyleSheet(
                    f"font-family: Consolas, monospace; font-weight: 700; color: {'#6ee7b7' if row.power is not None else '#fda4af'};"
                )
                s_text = f"±{row.sensitivity:.2f}" if row.sensitivity is not None else "—"
                s_lbl = QLabel(s_text)
                s_lbl.setStyleSheet("font-family: Consolas, monospace; color: #cbd5e1;")

                if row.power is None:
                    st = QLabel("não alcança")
                    st.setStyleSheet("color: #fda4af; font-size: 11px;")
                elif row.is_safest:
                    st = QLabel("Mais seguro")
                    st.setStyleSheet(
                        "color: #d1fae5; background-color: rgba(16,185,129,85); border: 1px solid rgba(52,211,153,160); "
                        "border-radius: 4px; padding: 1px 6px; font-size: 11px; font-weight: 700;"
                    )
                else:
                    st = QLabel("")

            p_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            s_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            st.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._grid.addWidget(p_lbl, idx, 1)
            self._grid.addWidget(s_lbl, idx, 2)
            self._grid.addWidget(st, idx, 3)

        self.adjustSize()


class MatrixPopover(GlassPopover):
    """Clickable matrix of Angles x Distances (1..16) for current mobile & wind."""

    cell_selected = Signal(int, float)
    include_30_toggled = Signal(bool)

    def __init__(self, include_30: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(12, 10, 12, 10)
        self._root.setSpacing(6)

        header = QHBoxLayout()
        self._title = QLabel("Matriz para este vento")
        self._title.setObjectName("headerTitle")
        self._chk_30 = QCheckBox("Incluir 30°")
        self._chk_30.setChecked(include_30)
        self._chk_30.toggled.connect(self.include_30_toggled.emit)
        header.addWidget(self._title)
        header.addStretch(1)
        header.addWidget(self._chk_30)
        self._root.addLayout(header)

        self._grid_container = QWidget()
        self._grid = QGridLayout(self._grid_container)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(3)
        self._grid.setVerticalSpacing(3)
        self._root.addWidget(self._grid_container)

    def _clear_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def refresh(
        self,
        mobile: MobileParams,
        direction: int,
        current_distance: float,
        current_angle: int,
        wind_strength: int,
        wind_deg: int,
        include_30: bool,
    ) -> None:
        self._chk_30.blockSignals(True)
        self._chk_30.setChecked(include_30)
        self._chk_30.blockSignals(False)

        w_label = wind_direction_label(direction, wind_strength, wind_deg)
        boomer_curve = is_boomer_headwind(mobile, direction, float(wind_strength), float(wind_deg))
        if boomer_curve:
            self._title.setText(f"Matriz · {mobile.name} · vento {wind_strength} {w_label} · ⚠ curva (backshot)")
        else:
            self._title.setText(f"Matriz · {mobile.name} · vento {wind_strength} {w_label}")

        angles = (30, 40, 50, 60, 70, 80) if include_30 else (40, 50, 60, 70, 80)
        distances = tuple(range(1, 17))
        matrix = build_wind_matrix(mobile, direction, wind_strength, wind_deg, angles, distances)

        self._clear_grid()

        corner = QLabel("∠ \\ p")
        corner.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 700;")
        corner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._grid.addWidget(corner, 0, 0)

        for col, d in enumerate(distances, start=1):
            dl = QLabel(str(d))
            dl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            color = "#fcd34d" if d == 8 else "#94a3b8"
            dl.setStyleSheet(f"color: {color}; font-family: Consolas, monospace; font-size: 11px; font-weight: 700;")
            self._grid.addWidget(dl, 0, col)

        for row_idx, ang in enumerate(angles, start=1):
            al = QLabel(f"{ang}°")
            al.setAlignment(Qt.AlignmentFlag.AlignCenter)
            al.setStyleSheet("color: #e2e8f0; font-family: Consolas, monospace; font-size: 11px; font-weight: 700;")
            self._grid.addWidget(al, row_idx, 0)

            for col_idx, d in enumerate(distances, start=1):
                p = matrix[ang][d]
                btn = QPushButton("—" if boomer_curve else format_power(p))
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setFixedSize(41, 24)
                is_active = (ang == current_angle and abs(d - current_distance) < 0.01)
                if boomer_curve:
                    btn.setToolTip("Boomer com vento contra faz curva")
                    btn.setStyleSheet("color: #fbbf24; background-color: rgba(251,191,36,16); border: 1px solid rgba(251,191,36,48); border-radius: 4px; font-family: Consolas, monospace; font-size: 11px; padding: 0;")
                elif is_active:
                    btn.setProperty("active", "true")
                elif p is None:
                    btn.setStyleSheet("color: #fda4af; background-color: rgba(255,255,255,8); border: 1px solid rgba(255,255,255,18); border-radius: 4px; font-family: Consolas, monospace; font-size: 11px; padding: 0;")
                else:
                    btn.setStyleSheet("color: #e2e8f0; background-color: rgba(255,255,255,16); border: 1px solid rgba(255,255,255,30); border-radius: 4px; font-family: Consolas, monospace; font-size: 11px; padding: 0;")
                btn.clicked.connect(lambda _=False, a=ang, dist=float(d): self.cell_selected.emit(a, dist))
                self._grid.addWidget(btn, row_idx, col_idx)

        self.adjustSize()


class CalibrationPopover(GlassPopover):
    """Live mobile calibration, server profiles, quick-suggest assistant, and overlay prefs."""

    profile_changed = Signal(str)
    profile_created = Signal(str)
    params_changed = Signal(object)  # MobileParams
    save_requested = Signal()
    restore_requested = Signal()
    opacity_changed = Signal(float)
    auto_opacity_toggled = Signal(bool)
    recenter_requested = Signal()
    scale_changed = Signal(float)
    reset_size_requested = Signal()
    open_vision_requested = Signal()
    github_repo_changed = Signal(str)
    check_update_requested = Signal()
    install_update_requested = Signal()
    auto_check_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_mobile: Optional[MobileParams] = None
        self._shot_ctx = (1, 8.0, 40, 0, 180)
        self._suggested_kind: Optional[str] = None
        self._suggested_value: Optional[float] = None
        self.setFixedWidth(332)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        title = QLabel("Calibração & Preferências")
        title.setObjectName("headerTitle")
        root.addWidget(title)

        # Profile selector
        prof_row = QHBoxLayout()
        prof_row.addWidget(QLabel("Perfil:"))
        self._profile_combo = QComboBox()
        self._profile_combo.currentTextChanged.connect(self._on_profile_changed)
        prof_row.addWidget(self._profile_combo, 1)
        btn_new = QPushButton("+ Novo")
        btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_new.clicked.connect(self._on_new_profile)
        prof_row.addWidget(btn_new)
        root.addLayout(prof_row)

        # Mobile calibration form
        self._mobile_lbl = QLabel("Mobile: Armor")
        self._mobile_lbl.setObjectName("headerMeta")
        root.addWidget(self._mobile_lbl)

        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(5)

        self._spin_g = self._make_spin(10.0, 200.0, 0.1, 2)
        self._spin_wf = self._make_spin(0.05, 2.50, 0.005, 3)
        self._spin_against = self._make_spin(0.50, 2.00, 0.01, 2)
        self._spin_with = self._make_spin(0.50, 2.00, 0.01, 2)

        form.addRow("Gravidade (g):", self._spin_g)
        form.addRow("Fator de vento:", self._spin_wf)
        form.addRow("Mult. contra:", self._spin_against)
        form.addRow("Mult. favor:", self._spin_with)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_save = QPushButton("Salvar")
        btn_save.setProperty("active", "true")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.clicked.connect(self.save_requested.emit)
        btn_restore = QPushButton("Restaurar padrão")
        btn_restore.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_restore.clicked.connect(self.restore_requested.emit)
        btn_row.addWidget(btn_save)
        btn_row.addWidget(btn_restore)
        root.addLayout(btn_row)

        # Quick suggestion assistant
        sep = QLabel("Assistente de ajuste rápido (usa tiro atual da barra)")
        sep.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: 700; margin-top: 2px;")
        root.addWidget(sep)

        assist_row = QHBoxLayout()
        assist_row.addWidget(QLabel("Força real:"))
        self._spin_obs = self._make_spin(0.10, 4.00, 0.01, 2, emit_change=False)
        self._spin_obs.setValue(2.42)
        assist_row.addWidget(self._spin_obs)
        btn_suggest = QPushButton("Sugerir")
        btn_suggest.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_suggest.clicked.connect(self._on_suggest)
        assist_row.addWidget(btn_suggest)
        root.addLayout(assist_row)

        apply_row = QHBoxLayout()
        self._suggest_lbl = QLabel("Vento 0 → sugere gravidade. Vento > 0 → fator de vento.")
        self._suggest_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self._suggest_lbl.setWordWrap(True)
        self._btn_apply_suggest = QPushButton("Aplicar")
        self._btn_apply_suggest.setEnabled(False)
        self._btn_apply_suggest.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_apply_suggest.clicked.connect(self._on_apply_suggest)
        apply_row.addWidget(self._suggest_lbl, 1)
        apply_row.addWidget(self._btn_apply_suggest)
        root.addLayout(apply_row)

        # Overlay preferences
        pref_title = QLabel("Overlay & Atalhos")
        pref_title.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: 700; margin-top: 2px;")
        root.addWidget(pref_title)

        op_row = QHBoxLayout()
        op_row.addWidget(QLabel("Opacidade:"))
        self._op_slider = QSlider(Qt.Orientation.Horizontal)
        self._op_slider.setRange(40, 100)
        self._op_slider.setValue(94)
        self._op_slider.valueChanged.connect(self._on_opacity_slide)
        self._op_val = QLabel("94%")
        self._op_val.setStyleSheet("font-family: Consolas, monospace; min-width: 34px;")
        op_row.addWidget(self._op_slider, 1)
        op_row.addWidget(self._op_val)
        root.addLayout(op_row)

        self._chk_auto_op = QCheckBox("Auto-opacidade (mais discreta fora do mouse)")
        self._chk_auto_op.toggled.connect(self.auto_opacity_toggled.emit)
        root.addWidget(self._chk_auto_op)

        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel("Escala:"))
        self._scale_slider = QSlider(Qt.Orientation.Horizontal)
        self._scale_slider.setRange(75, 145)
        self._scale_slider.setValue(100)
        self._scale_slider.valueChanged.connect(self._on_scale_slide)
        self._scale_val = QLabel("100%")
        self._scale_val.setStyleSheet("font-family: Consolas, monospace; min-width: 36px;")
        scale_row.addWidget(self._scale_slider, 1)
        scale_row.addWidget(self._scale_val)
        root.addLayout(scale_row)

        foot_row = QHBoxLayout()
        hint = QLabel("F7: vento · F8: ocultar · F9: travar")
        hint.setStyleSheet("color: #94a3b8; font-family: Consolas, monospace; font-size: 11px;")
        btn_reset_size = QPushButton("Tamanho padrão")
        btn_reset_size.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset_size.clicked.connect(self.reset_size_requested.emit)
        btn_center = QPushButton("Centralizar")
        btn_center.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_center.clicked.connect(self.recenter_requested.emit)
        foot_row.addWidget(hint)
        foot_row.addStretch(1)
        foot_row.addWidget(btn_reset_size)
        foot_row.addWidget(btn_center)
        root.addLayout(foot_row)

        btn_vision_open = QPushButton("👁 Configurar Visão do Vento")
        btn_vision_open.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_vision_open.clicked.connect(self.open_vision_requested.emit)
        root.addWidget(btn_vision_open)

        # GitHub auto-updater section
        upd_hdr = QHBoxLayout()
        upd_title = QLabel("Atualização (GitHub)")
        upd_title.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: 700; margin-top: 2px;")
        self._version_lbl = QLabel(f"v{__version__}")
        self._version_lbl.setObjectName("headerMeta")
        upd_hdr.addWidget(upd_title)
        upd_hdr.addStretch(1)
        upd_hdr.addWidget(self._version_lbl)
        root.addLayout(upd_hdr)

        repo_row = QHBoxLayout()
        repo_row.addWidget(QLabel("Repo:"))
        self._repo_input = QLineEdit()
        self._repo_input.setPlaceholderText("ex: usuario/parabolix")
        self._repo_input.editingFinished.connect(lambda: self.github_repo_changed.emit(self._repo_input.text().strip()))
        repo_row.addWidget(self._repo_input, 1)
        root.addLayout(repo_row)

        self._chk_auto_check = QCheckBox("Verificar atualizações ao abrir")
        self._chk_auto_check.toggled.connect(self.auto_check_toggled.emit)
        root.addWidget(self._chk_auto_check)

        upd_btn_row = QHBoxLayout()
        self._btn_check_upd = QPushButton("↻ Verificar")
        self._btn_check_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_check_upd.clicked.connect(self._on_check_clicked)
        self._btn_install_upd = QPushButton("⬇ Atualizar agora")
        self._btn_install_upd.setProperty("safest", "true")
        self._btn_install_upd.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_install_upd.setVisible(False)
        self._btn_install_upd.clicked.connect(self.install_update_requested.emit)
        upd_btn_row.addWidget(self._btn_check_upd)
        upd_btn_row.addWidget(self._btn_install_upd)
        root.addLayout(upd_btn_row)

        self._update_status_lbl = QLabel("Configure usuario/repo para verificar atualizações.")
        self._update_status_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self._update_status_lbl.setWordWrap(True)
        root.addWidget(self._update_status_lbl)

        self.adjustSize()

    def _make_spin(
        self,
        minimum: float,
        maximum: float,
        step: float,
        decimals: int,
        emit_change: bool = True,
    ) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        spin.setDecimals(decimals)
        if emit_change:
            spin.valueChanged.connect(self._on_param_edited)
        return spin

    def refresh(
        self,
        profiles: list[str],
        active_profile: str,
        mobile: MobileParams,
        shot_ctx: tuple[int, float, int, int, int],
        opacity: float,
        auto_opacity: bool,
        hotkey_status: Optional[dict[str, bool]] = None,
        github_repo: str = "",
        check_updates_on_start: bool = True,
        bar_scale: float = 1.0,
    ) -> None:
        self._current_mobile = mobile
        self._shot_ctx = shot_ctx
        self._mobile_lbl.setText(f"Mobile: {mobile.name} ({mobile.mobile_class})")

        self._profile_combo.blockSignals(True)
        self._profile_combo.clear()
        self._profile_combo.addItems(profiles)
        if active_profile in profiles:
            self._profile_combo.setCurrentText(active_profile)
        self._profile_combo.blockSignals(False)

        for spin, val in (
            (self._spin_g, mobile.gravity),
            (self._spin_wf, mobile.wind_factor),
            (self._spin_against, mobile.wind_against_mult),
            (self._spin_with, mobile.wind_with_mult),
        ):
            spin.blockSignals(True)
            spin.setValue(val)
            spin.blockSignals(False)

        op_pct = max(40, min(100, int(round(opacity * 100))))
        self._op_slider.blockSignals(True)
        self._op_slider.setValue(op_pct)
        self._op_slider.blockSignals(False)
        self._op_val.setText(f"{op_pct}%")

        self._chk_auto_op.blockSignals(True)
        self._chk_auto_op.setChecked(auto_opacity)
        self._chk_auto_op.blockSignals(False)

        scale_pct = max(75, min(145, int(round(bar_scale * 100))))
        self._scale_slider.blockSignals(True)
        self._scale_slider.setValue(scale_pct)
        self._scale_slider.blockSignals(False)
        self._scale_val.setText(f"{scale_pct}%")

        if hotkey_status:
            f8 = "ok" if hotkey_status.get("F8") else "ocupado"
            f9 = "ok" if hotkey_status.get("F9") else "ocupado"
            self._spin_obs.setToolTip(f"Status atalhos: F8 ({f8}) · F9 ({f9})")

        if not self._repo_input.hasFocus():
            self._repo_input.blockSignals(True)
            self._repo_input.setText(github_repo)
            self._repo_input.blockSignals(False)

        self._chk_auto_check.blockSignals(True)
        self._chk_auto_check.setChecked(check_updates_on_start)
        self._chk_auto_check.blockSignals(False)

        self.adjustSize()

    def _on_check_clicked(self) -> None:
        self.github_repo_changed.emit(self._repo_input.text().strip())
        self.check_update_requested.emit()

    def set_update_ui_state(
        self,
        status_text: str,
        busy: bool = False,
        update_tag: Optional[str] = None,
        is_error: bool = False,
    ) -> None:
        self._update_status_lbl.setText(status_text)
        if is_error:
            color = "#fda4af"
        elif update_tag:
            color = "#6ee7b7"
        else:
            color = "#94a3b8"
        self._update_status_lbl.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._btn_check_upd.setEnabled(not busy)
        self._btn_install_upd.setEnabled(not busy and bool(update_tag))
        self._btn_install_upd.setVisible(bool(update_tag))
        if update_tag:
            self._btn_install_upd.setText(f"⬇ Atualizar ({update_tag})")
        self.adjustSize()

    def _on_profile_changed(self, text: str) -> None:
        if text:
            self.profile_changed.emit(text)

    def _on_new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Novo perfil", "Nome do servidor/perfil:")
        if ok and name.strip():
            self.profile_created.emit(name.strip())

    def _on_param_edited(self) -> None:
        if self._current_mobile is None:
            return
        updated = MobileParams(
            name=self._current_mobile.name,
            mobile_class=self._current_mobile.mobile_class,
            gravity=round(self._spin_g.value(), 3),
            wind_factor=round(self._spin_wf.value(), 4),
            wind_against_mult=round(self._spin_against.value(), 3),
            wind_with_mult=round(self._spin_with.value(), 3),
        )
        self._current_mobile = updated
        self.params_changed.emit(updated)

    def _on_suggest(self) -> None:
        if self._current_mobile is None:
            return
        direction, dist, angle, wind_str, wind_deg = self._shot_ctx
        observed = self._spin_obs.value()
        if wind_str == 0:
            val = suggest_gravity(dist, float(angle), observed)
            if val is None:
                self._suggest_lbl.setText("Não foi possível sugerir gravidade com esses valores.")
                self._btn_apply_suggest.setEnabled(False)
                return
            self._suggested_kind = "g"
            self._suggested_value = val
            self._suggest_lbl.setText(f"Gravidade sugerida: {val:.2f} (atual {self._spin_g.value():.2f})")
            self._btn_apply_suggest.setEnabled(True)
        else:
            val = suggest_wind_factor(
                self._current_mobile, direction, dist, float(angle), float(wind_str), float(wind_deg), observed
            )
            if val is None:
                self._suggest_lbl.setText("Não foi possível ajustar fator de vento para esse tiro.")
                self._btn_apply_suggest.setEnabled(False)
                return
            self._suggested_kind = "wf"
            self._suggested_value = val
            self._suggest_lbl.setText(f"Fator sugerido: {val:.3f} (atual {self._spin_wf.value():.3f})")
            self._btn_apply_suggest.setEnabled(True)

    def _on_apply_suggest(self) -> None:
        if self._suggested_kind == "g" and self._suggested_value is not None:
            self._spin_g.setValue(self._suggested_value)
        elif self._suggested_kind == "wf" and self._suggested_value is not None:
            self._spin_wf.setValue(self._suggested_value)
        self._btn_apply_suggest.setEnabled(False)

    def _on_opacity_slide(self, value: int) -> None:
        self._op_val.setText(f"{value}%")
        self.opacity_changed.emit(value / 100.0)

    def _on_scale_slide(self, value: int) -> None:
        self._scale_val.setText(f"{value}%")
        self.scale_changed.emit(value / 100.0)


class VisionPopover(GlassPopover):
    """Live wind-vision preview, ROI selection, instant read, and 0-9 digit learning."""

    select_roi_requested = Signal()
    read_now_requested = Signal()
    learn_current_requested = Signal()
    auto_toggled = Signal(bool)
    invert_180_toggled = Signal(bool)
    clear_templates_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedWidth(332)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        hdr = QHBoxLayout()
        title = QLabel("Visão do Vento (100% em RAM)")
        title.setObjectName("headerTitle")
        self._roi_lbl = QLabel("sem área")
        self._roi_lbl.setObjectName("headerMeta")
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self._roi_lbl)
        root.addLayout(hdr)

        # Preview + live status row
        prev_row = QHBoxLayout()
        prev_row.setSpacing(10)
        self._preview = QLabel("Sem\ncaptura")
        self._preview.setFixedSize(96, 96)
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setStyleSheet(
            "background-color: rgba(7,12,20,235); border: 1px solid rgba(148,186,232,95); "
            "border-radius: 8px; color: #64748b; font-size: 11px;"
        )
        prev_row.addWidget(self._preview)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        self._status_lbl = QLabel("Marque o círculo do vento para iniciar.")
        self._status_lbl.setStyleSheet("color: #e2e8f0; font-size: 12px; font-weight: 600;")
        self._status_lbl.setWordWrap(True)
        self._detail_lbl = QLabel("Nenhum print é salvo no disco.")
        self._detail_lbl.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self._detail_lbl.setWordWrap(True)
        info_col.addWidget(self._status_lbl)
        info_col.addWidget(self._detail_lbl)
        info_col.addStretch(1)
        prev_row.addLayout(info_col, 1)
        root.addLayout(prev_row)

        # Action buttons
        btn_row1 = QHBoxLayout()
        btn_select = QPushButton("🎯 Selecionar área")
        btn_select.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_select.clicked.connect(self.select_roi_requested.emit)
        btn_snap = QPushButton("⚡ Ler agora (F7)")
        btn_snap.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_snap.clicked.connect(self.read_now_requested.emit)
        btn_row1.addWidget(btn_select)
        btn_row1.addWidget(btn_snap)
        root.addLayout(btn_row1)

        self._btn_learn = QPushButton("✓ Aprender valor atual da barra")
        self._btn_learn.setProperty("safest", "true")
        self._btn_learn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_learn.setEnabled(False)
        self._btn_learn.clicked.connect(self.learn_current_requested.emit)
        root.addWidget(self._btn_learn)

        # Digit bank badges 0-9
        bank_title = QLabel("Dígitos aprendidos (0–9):")
        bank_title.setStyleSheet("color: #7dd3fc; font-size: 11px; font-weight: 700;")
        root.addWidget(bank_title)

        digits_row = QHBoxLayout()
        digits_row.setSpacing(3)
        self._digit_badges: dict[str, QLabel] = {}
        for d in "0123456789":
            badge = QLabel(d)
            badge.setFixedSize(26, 22)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            digits_row.addWidget(badge)
            self._digit_badges[d] = badge
        root.addLayout(digits_row)

        # Toggles & clear
        self._chk_auto = QCheckBox("Leitura automática contínua (~0,45s)")
        self._chk_auto.toggled.connect(self.auto_toggled.emit)
        root.addWidget(self._chk_auto)

        bot_row = QHBoxLayout()
        self._chk_inv = QCheckBox("Inverter seta 180°")
        self._chk_inv.toggled.connect(self.invert_180_toggled.emit)
        btn_clear = QPushButton("Limpar banco")
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.clicked.connect(self.clear_templates_requested.emit)
        bot_row.addWidget(self._chk_inv)
        bot_row.addStretch(1)
        bot_row.addWidget(btn_clear)
        root.addLayout(bot_row)

        self.adjustSize()

    def refresh(
        self,
        roi: Optional[tuple[int, int, int, int]],
        auto_enabled: bool,
        invert_180: bool,
        learned_digits: set[str],
        last_image: Optional[QImage],
        last_reading: Optional[WindReading],
        current_bar_wind: int,
    ) -> None:
        self._roi_lbl.setText(f"{roi[2]}×{roi[3]} px" if roi else "sem área")

        self._chk_auto.blockSignals(True)
        self._chk_auto.setChecked(auto_enabled)
        self._chk_auto.blockSignals(False)

        self._chk_inv.blockSignals(True)
        self._chk_inv.setChecked(invert_180)
        self._chk_inv.blockSignals(False)

        for d, badge in self._digit_badges.items():
            if d in learned_digits:
                badge.setStyleSheet(
                    "background-color: rgba(16,185,129,95); border: 1px solid rgba(52,211,153,210); "
                    "border-radius: 4px; color: #d1fae5; font-family: Consolas, monospace; font-weight: 700;"
                )
            else:
                badge.setStyleSheet(
                    "background-color: rgba(255,255,255,12); border: 1px solid rgba(255,255,255,28); "
                    "border-radius: 4px; color: #64748b; font-family: Consolas, monospace;"
                )

        has_img = last_image is not None and not last_image.isNull()
        self._btn_learn.setEnabled(has_img and (last_reading is None or not last_reading.is_black_screen))
        self._btn_learn.setText(f"✓ Aprender valor da barra ({current_bar_wind})")

        if has_img and last_image is not None:
            pix = QPixmap.fromImage(last_image).scaled(
                94, 94, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            if last_reading is not None and last_reading.angle_deg is not None and not last_reading.is_black_screen:
                p = QPainter(pix)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                cx, cy = pix.width() / 2.0, pix.height() / 2.0
                rad = math.radians(last_reading.angle_deg)
                r = min(cx, cy) - 6.0
                p.setPen(QPen(QColor("#34d399"), 2.2))
                p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(rad) * r, cy - math.sin(rad) * r))
                p.setBrush(QColor("#34d399"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(cx + math.cos(rad) * r, cy - math.sin(rad) * r), 3.0, 3.0)
                p.end()
            self._preview.setPixmap(pix)
        else:
            self._preview.clear()
            self._preview.setText("Sem\ncaptura")

        if last_reading is None:
            if roi:
                self._status_lbl.setText("Área pronta. Clique ⚡ ou ligue o modo automático.")
                self._detail_lbl.setText("Depois ajuste o vento correto na barra e clique ✓.")
            else:
                self._status_lbl.setText("Marque o círculo do vento para iniciar.")
                self._detail_lbl.setText("Nenhum print é salvo no disco.")
        elif last_reading.is_black_screen:
            self._status_lbl.setText("⚠ Tela preta / bloqueada na captura")
            self._detail_lbl.setText("Verifique se o jogo está em modo janela/borderless.")
        else:
            ang_txt = f"{last_reading.angle_deg}° ({int(last_reading.angle_conf * 100)}%)" if last_reading.angle_deg is not None else "seta ?"
            if last_reading.strength is not None:
                str_txt = f"Vento {last_reading.strength} ({int(last_reading.strength_conf * 100)}%)"
                self._detail_lbl.setText(f"Direção: {ang_txt} · {len(learned_digits)}/10 dígitos")
            else:
                str_txt = "Número ainda não reconhecido"
                self._detail_lbl.setText(f"Direção: {ang_txt} · Ajuste na barra e clique ✓")
            self._status_lbl.setText(str_txt)

        self.adjustSize()
