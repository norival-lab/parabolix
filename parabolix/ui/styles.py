"""Dark-glass HUD stylesheet constants for Parabolix."""

APP_STYLESHEET = """
QWidget {
    font-family: "Segoe UI", "Inter", sans-serif;
    color: #f1f5f9;
}

QComboBox#mobileCombo {
    background-color: rgba(15, 23, 38, 235);
    border: 1px solid rgba(148, 186, 232, 95);
    border-radius: 6px;
    padding: 2px 4px;
    font-size: 12px;
    font-weight: 600;
    color: #f8fafc;
    min-width: 82px;
    min-height: 24px;
}

QComboBox#mobileCombo:hover,
QComboBox#mobileCombo:focus {
    border-color: rgba(56, 189, 248, 210);
}

QComboBox#mobileCombo::drop-down {
    border: none;
    width: 16px;
}

QComboBox#mobileCombo::down-arrow {
    width: 8px;
    height: 8px;
}

QComboBox QAbstractItemView {
    background-color: #0f172a;
    border: 1px solid rgba(148, 186, 232, 120);
    color: #f1f5f9;
    selection-background-color: rgba(14, 165, 233, 180);
    selection-color: #ffffff;
    outline: none;
    font-size: 12px;
    padding: 2px;
}

QPushButton#hudBtn,
QPushButton#stepBtn,
QPushButton#actionBtn {
    background-color: rgba(255, 255, 255, 20);
    border: 1px solid rgba(255, 255, 255, 42);
    border-radius: 5px;
    color: #e2e8f0;
    font-size: 12px;
    font-weight: 600;
    padding: 0px 4px;
}

QPushButton#hudBtn:hover,
QPushButton#stepBtn:hover,
QPushButton#actionBtn:hover {
    background-color: rgba(56, 189, 248, 70);
    border-color: rgba(56, 189, 248, 170);
    color: #ffffff;
}

QPushButton#actionBtn[active="true"] {
    background-color: rgba(14, 165, 233, 95);
    border-color: rgba(56, 189, 248, 220);
    color: #e0f2fe;
}

QPushButton#actionBtn[updateAvailable="true"] {
    background-color: rgba(16, 185, 129, 110);
    border-color: rgba(52, 211, 153, 230);
    color: #d1fae5;
}

QPushButton#closeBtn {
    background-color: rgba(255, 255, 255, 16);
    border: 1px solid rgba(255, 255, 255, 36);
    border-radius: 5px;
    color: #cbd5e1;
    font-size: 12px;
    font-weight: 700;
    padding: 0px 4px;
}

QPushButton#closeBtn:hover {
    background-color: rgba(239, 68, 68, 140);
    border-color: rgba(248, 113, 113, 210);
    color: #ffffff;
}

QFrame#stepperBox {
    background-color: rgba(255, 255, 255, 14);
    border: 1px solid rgba(255, 255, 255, 30);
    border-radius: 6px;
}

QLabel#monoValue {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    font-weight: 700;
}

QLabel#powerBig {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 19px;
    font-weight: 800;
    color: #6ee7b7;
}

QLabel#powerBig[outOfRange="true"] {
    color: #fda4af;
}

QLabel#powerBig[boomerCurve="true"] {
    color: #fbbf24;
    font-size: 16px;
}

QLabel#pmLabel {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    color: #94a3b8;
}

QLabel#windLabel {
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    color: #fde68a;
}

QToolTip {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid rgba(56, 189, 248, 160);
    padding: 4px 6px;
    font-size: 12px;
}
"""

POPOVER_STYLESHEET = """
QWidget {
    font-family: "Segoe UI", "Inter", sans-serif;
    color: #f1f5f9;
    font-size: 12px;
}

QPushButton {
    background-color: rgba(255, 255, 255, 20);
    border: 1px solid rgba(255, 255, 255, 42);
    border-radius: 5px;
    color: #e2e8f0;
    padding: 3px 7px;
    font-size: 12px;
}

QPushButton:hover {
    background-color: rgba(56, 189, 248, 65);
    border-color: rgba(56, 189, 248, 175);
    color: #ffffff;
}

QPushButton[active="true"] {
    background-color: rgba(14, 165, 233, 105);
    border-color: rgba(56, 189, 248, 225);
    color: #e0f2fe;
    font-weight: 700;
}

QPushButton[safest="true"] {
    background-color: rgba(16, 185, 129, 75);
    border-color: rgba(52, 211, 153, 210);
    color: #d1fae5;
    font-weight: 700;
}

QComboBox, QDoubleSpinBox, QLineEdit {
    background-color: rgba(15, 23, 38, 235);
    border: 1px solid rgba(148, 186, 232, 95);
    border-radius: 5px;
    padding: 2px 6px;
    color: #f8fafc;
    font-size: 12px;
}

QComboBox:focus, QDoubleSpinBox:focus, QLineEdit:focus {
    border-color: rgba(56, 189, 248, 210);
}

QComboBox QAbstractItemView {
    background-color: #0f172a;
    border: 1px solid rgba(148, 186, 232, 120);
    color: #f1f5f9;
    selection-background-color: rgba(14, 165, 233, 180);
}

QCheckBox {
    spacing: 6px;
    color: #cbd5e1;
    font-size: 12px;
}

QSlider::groove:horizontal {
    height: 4px;
    background: rgba(255, 255, 255, 45);
    border-radius: 2px;
}

QSlider::sub-page:horizontal {
    background: #38bdf8;
    border-radius: 2px;
}

QSlider::handle:horizontal {
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
    background: #f8fafc;
    border: 1px solid #38bdf8;
}

QLabel#headerTitle {
    font-size: 12px;
    font-weight: 700;
    color: #e0f2fe;
}

QLabel#headerMeta {
    font-size: 11px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    color: #94a3b8;
}
"""
