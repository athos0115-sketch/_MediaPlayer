"""Darkroom Filament v1.1 — MediaPlayer Canonical Design Tokens & Global QSS.

순흑·순백 및 컴포넌트 내부 raw 색상·인라인 QSS 하드코딩을 금지하며,
모든 UI 위젯과 QPainter 렌더링은 이 모듈의 토큰과 헬퍼만 참조한다.
"""

from __future__ import annotations

import re
from typing import Dict

from PyQt6.QtCore import Qt, QPointF, QRectF
from PyQt6.QtGui import (
    QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
)
from PyQt6.QtWidgets import QApplication, QWidget

MOTION_ENABLED: bool = True
RIM_CLAMP_MIN: float = 0.08
RIM_CLAMP_MAX: float = 0.92

TOKENS: Dict[str, str] = {
    # A. Surface Hierarchy
    "--bg-inset": "#0E0F12",
    "--bg-canvas": "#121316",
    "--bg-sidebar": "#15161A",
    "--bg-surface": "#18191D",
    "--bg-elevated": "#1E2026",
    # B. Specular Hairlines & 1px Warm Rim-Light
    "--border-subtle": "rgba(255, 255, 255, 0.04)",
    "--border-specular": "rgba(255, 255, 255, 0.07)",
    "--border-specular-strong": "rgba(255, 255, 255, 0.12)",
    "--rim-gold": "rgba(246, 196, 83, 0.45)",
    "--rim-orange": "rgba(240, 110, 53, 0.28)",
    "--rim-red": "rgba(229, 72, 77, 0.36)",
    "--rim-wash": "rgba(246, 196, 83, 0.05)",
    "--rim-center-default": "0.50",
    # C. Thermal Filament Spectrum & Semantic Accents
    "--filament-gold": "#F6C453",
    "--filament-orange": "#F06E35",
    "--filament-orange-text": "#F48C5E",
    "--filament-red": "#E5484D",
    "--ember-core": "#FFF5DC",
    "--filament-gold-bg": "rgba(246, 196, 83, 0.12)",
    "--filament-gold-border": "rgba(246, 196, 83, 0.28)",
    "--filament-orange-bg": "rgba(240, 110, 53, 0.14)",
    "--filament-orange-border": "rgba(240, 110, 53, 0.30)",
    "--filament-red-bg": "rgba(229, 72, 77, 0.14)",
    "--filament-red-border": "rgba(229, 72, 77, 0.30)",
    "--filament-neutral-bg": "rgba(255, 255, 255, 0.06)",
    "--filament-neutral-border": "rgba(255, 255, 255, 0.10)",
    "--status-danger-text": "#FCA5A5",
    # D. CTA, Ghost & Typography Colors
    "--cta-bg": "#F2F3F5",
    "--cta-hover": "#E6E8EC",
    "--cta-pressed": "#D8DBE0",
    "--cta-text": "#121316",
    "--btn-ghost-bg": "rgba(255, 255, 255, 0.04)",
    "--btn-ghost-hover": "rgba(255, 255, 255, 0.08)",
    "--text-primary": "#F2F3F5",
    "--text-secondary": "#9EA3AE",
    "--text-muted": "#848A96",
    "--text-disabled": "#50545E",
    # E. Shadows, Floating Surfaces & Backdrop (#08090C 알파 전용)
    "--surface-floating": "rgba(24, 25, 29, 0.94)",
    "--surface-osd": "rgba(24, 25, 29, 0.92)",
    "--shadow-floating": "0 12px 32px rgba(8, 9, 12, 0.55), 0 2px 6px rgba(8, 9, 12, 0.35)",
    "--shadow-card": "0 4px 16px rgba(8, 9, 12, 0.35)",
    "--backdrop-palette": "rgba(8, 9, 12, 0.68)",
    "--shadow-alpha-heavy": "rgba(8, 9, 12, 0.55)",
    "--shadow-alpha-soft": "rgba(8, 9, 12, 0.35)",
    # F. Typography, Spacing, Radius, Breakpoints & Motion
    "--font-sans": '"Inter", "Pretendard", "Segoe UI", "Malgun Gothic", sans-serif',
    "--font-mono": '"JetBrains Mono", "Cascadia Mono", "Consolas", monospace',
    "--text-editorial": "26px",
    "--text-metric": "24px",
    "--text-card-title": "14px",
    "--text-body": "13px",
    "--text-badge": "12px",
    "--text-micro": "11px",
    "--lh-editorial": "32px",
    "--lh-metric": "28px",
    "--lh-card-title": "20px",
    "--lh-body": "18px",
    "--lh-badge": "16px",
    "--lh-micro": "14px",
    "--space-1": "4px",
    "--space-2": "8px",
    "--space-3": "12px",
    "--space-4": "16px",
    "--space-5": "20px",
    "--space-6": "24px",
    "--space-8": "32px",
    "--radius-scroll": "3px",
    "--radius-xs": "6px",
    "--radius-sm": "8px",
    "--radius-item": "10px",
    "--radius-modal": "14px",
    "--radius-card": "16px",
    "--radius-pill": "999px",
    "--bp-min": "760px",
    "--bp-standard": "960px",
    "--bp-wide": "1360px",
    "--bp-content-max": "1120px",
    "--motion-fast": "120ms",
    "--motion-base": "160ms",
    "--motion-overlay": "220ms",
    "--motion-optic": "320ms",
    "--motion-rim-track": "160ms",
    "--motion-rim-decay": "360ms",
    "--motion-breath": "3200ms",
    "--ease-cubic": "cubic-bezier(0.22, 1, 0.36, 1)",
    "--ease-quart": "cubic-bezier(0.25, 1, 0.5, 1)",
    "--ease-overlay": "cubic-bezier(0.16, 1, 0.3, 1)",
}

_RGBA_RE = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)")


def px_int(name: str) -> int:
    """'16px' 토큰을 정수 픽셀로 반환한다."""
    return int(TOKENS[name].replace("px", "").strip())


def ms_int(name: str) -> int:
    """'120ms' 모션 토큰을 밀리초 정수로 반환한다."""
    if not MOTION_ENABLED:
        return 0
    return int(TOKENS[name].replace("ms", "").strip())


def float_token(name: str) -> float:
    """부동소수점 토큰 값을 반환한다."""
    return float(TOKENS[name].strip())


def parse_color(value: str, alpha_override: float | None = None) -> QColor:
    """HEX 또는 rgba(...) 문자열을 QColor로 변환한다."""
    raw = value.strip()
    if raw.startswith("#"):
        col = QColor(raw)
    else:
        match = _RGBA_RE.match(raw)
        if not match:
            col = QColor(raw)
        else:
            r, g, b = int(match.group(1)), int(match.group(2)), int(match.group(3))
            a = float(match.group(4)) if match.group(4) is not None else 1.0
            col = QColor(r, g, b)
            col.setAlphaF(max(0.0, min(1.0, a)))
    if alpha_override is not None:
        col.setAlphaF(max(0.0, min(1.0, alpha_override)))
    return col


def qcolor(token_name: str, alpha_override: float | None = None) -> QColor:
    """토큰 키에서 QColor를 생성한다."""
    return parse_color(TOKENS[token_name], alpha_override=alpha_override)


def font_for(role: str = "body", weight: int | None = None, mono: bool = False) -> QFont:
    """역할별 DIP 픽셀 폰트를 생성한다 (QFont.setPixelSize 통일)."""
    role_map = {
        "editorial": ("--text-editorial", QFont.Weight.DemiBold, False, -2.0),
        "metric": ("--text-metric", QFont.Weight.Medium, False, 0.0),
        "card-title": ("--text-card-title", QFont.Weight.Medium, False, 0.0),
        "body": ("--text-body", QFont.Weight.Normal, False, 0.0),
        "badge": ("--text-badge", QFont.Weight.Medium, False, 0.0),
        "micro": ("--text-micro", QFont.Weight.Medium, False, 0.0),
    }
    size_key, default_weight, default_mono, tracking_pct = role_map.get(
        role, ("--text-body", QFont.Weight.Normal, False, 0.0)
    )
    use_mono = mono or default_mono
    families = (
        ["JetBrains Mono", "Cascadia Mono", "Consolas", "monospace"]
        if use_mono
        else ["Inter", "Pretendard", "Segoe UI", "Malgun Gothic", "sans-serif"]
    )
    f = QFont()
    f.setFamilies(families)
    f.setPixelSize(px_int(size_key))
    f.setWeight(QFont.Weight(weight) if weight is not None else default_weight)
    if tracking_pct != 0.0:
        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100.0 + tracking_pct)
    return f


def apply_dpi_and_fonts(app: QApplication) -> None:
    """PassThrough DPI 정책 및 기본 폰트를 적용한다."""
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app.setFont(font_for("body"))


def repolish(widget: QWidget) -> None:
    """동적 QSS 프로퍼티 변경 후 스타일을 즉시 재평가한다."""
    if widget is None:
        return
    st = widget.style()
    if st is not None:
        st.unpolish(widget)
        st.polish(widget)
    widget.update()


def snap_border_rect(rect: QRectF, dpr: float = 1.0) -> QRectF:
    """DPI 배율에서 1px 헤어라인이 번지지 않도록 0.5px 오프셋 스냅한다."""
    inset = 0.5 / max(1.0, dpr)
    return rect.adjusted(inset, inset, -inset, -inset)


def paint_warm_rim_light(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    focus_ratio: float | None = None,
) -> None:
    """활성 포컬 요소 상단 1px에만 절제된 Warm Rim-Light 및 미세 워시를 그린다."""
    if rect.width() <= 4 or rect.height() <= 4:
        return
    center_x = float_token("--rim-center-default") if focus_ratio is None else focus_ratio
    center_x = max(RIM_CLAMP_MIN, min(RIM_CLAMP_MAX, center_x))

    clip_path = QPainterPath()
    clip_path.addRoundedRect(rect, radius, radius)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setClipPath(clip_path)

    wash_grad = QLinearGradient(rect.left(), rect.top(), rect.left(), min(rect.bottom(), rect.top() + 24.0))
    wash_grad.setColorAt(0.0, qcolor("--rim-wash"))
    wash_grad.setColorAt(1.0, qcolor("--rim-wash", alpha_override=0.0))
    painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), min(24.0, rect.height())), wash_grad)
    painter.restore()

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rim_grad = QLinearGradient(rect.left(), rect.top(), rect.right(), rect.top())
    left_stop = max(0.0, center_x - 0.28)
    right_stop = min(1.0, center_x + 0.30)
    rim_grad.setColorAt(0.0, qcolor("--border-specular"))
    if left_stop > 0.02:
        rim_grad.setColorAt(left_stop, qcolor("--rim-orange"))
    rim_grad.setColorAt(center_x, qcolor("--rim-gold"))
    if right_stop < 0.98:
        rim_grad.setColorAt(right_stop, qcolor("--rim-orange"))
    rim_grad.setColorAt(1.0, qcolor("--border-specular"))

    top_band = QRectF(rect.left(), rect.top(), rect.width(), min(radius + 2.0, rect.height() * 0.45))
    painter.setClipRect(top_band)
    pen = QPen(rim_grad, 1.0)
    painter.setPen(pen)
    painter.drawRoundedRect(rect, radius, radius)
    painter.restore()


def paint_ember_core_dot(painter: QPainter, center: QPointF, active: bool = True) -> None:
    """상태 인디케이터용 8px Ember Core Dot을 그린다."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if active:
        halo = QRadialGradient(center, 7.0)
        halo.setColorAt(0.0, qcolor("--ember-core"))
        halo.setColorAt(0.38, qcolor("--filament-orange", alpha_override=0.65))
        halo.setColorAt(1.0, qcolor("--filament-orange", alpha_override=0.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(center, 7.0, 7.0)

        core = QRadialGradient(center, 3.0)
        core.setColorAt(0.0, qcolor("--ember-core"))
        core.setColorAt(1.0, qcolor("--filament-gold"))
        painter.setBrush(core)
        painter.drawEllipse(center, 3.0, 3.0)
    else:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("--text-disabled"))
        painter.drawEllipse(center, 2.5, 2.5)
    painter.restore()


def build_qss() -> str:
    """TOKENS 기반 MediaPlayer 글로벌 QSS를 생성한다 (raw 색상 하드코딩 0건)."""
    t = TOKENS
    return f"""
    QMainWindow, QWidget {{
        background-color: {t["--bg-canvas"]};
        color: {t["--text-primary"]};
        font-family: {t["--font-sans"]};
        font-size: {t["--text-body"]};
    }}

    QWidget#guideRoot, QWidget#audioRoot {{
        background-color: {t["--bg-canvas"]};
    }}

    QFrame#guideCard, QFrame#audioCard {{
        background-color: {t["--bg-surface"]};
        border: 1px solid {t["--border-specular"]};
        border-radius: {t["--radius-card"]};
    }}

    QLabel {{
        background-color: transparent;
        border: none;
    }}
    QLabel[role="editorial"] {{
        font-size: {t["--text-editorial"]};
        font-weight: 600;
        letter-spacing: -0.5px;
        color: {t["--text-primary"]};
    }}
    QLabel[role="card-title"] {{
        font-size: {t["--text-card-title"]};
        font-weight: 500;
        color: {t["--text-primary"]};
    }}
    QLabel[role="secondary"] {{
        font-size: {t["--text-body"]};
        color: {t["--text-secondary"]};
    }}
    QLabel[role="muted"] {{
        font-size: {t["--text-micro"]};
        color: {t["--text-muted"]};
    }}
    QLabel[role="mono-badge"] {{
        font-family: {t["--font-mono"]};
        font-size: {t["--text-micro"]};
        color: {t["--text-secondary"]};
        background-color: {t["--bg-elevated"]};
        border: 1px solid {t["--border-specular"]};
        border-radius: {t["--radius-xs"]};
        padding: 2px 6px;
    }}
    QLabel[role="filament-badge"] {{
        font-size: {t["--text-badge"]};
        font-weight: 500;
        color: {t["--filament-orange-text"]};
        background-color: {t["--filament-orange-bg"]};
        border: 1px solid {t["--filament-orange-border"]};
        border-radius: {t["--radius-pill"]};
        padding: 3px 10px;
    }}

    QFrame[role="hairline-h"] {{
        background-color: {t["--border-subtle"]};
        border: none;
        max-height: 1px;
    }}
    QFrame[role="toolbar-sep"] {{
        background-color: {t["--border-specular"]};
        border: none;
        max-width: 1px;
    }}

    /* 고대비 Primary CTA & Ghost Button */
    QPushButton[role="cta-primary"] {{
        background-color: {t["--cta-bg"]};
        color: {t["--cta-text"]};
        border: none;
        border-radius: {t["--radius-pill"]};
        font-size: {t["--text-body"]};
        font-weight: 600;
        padding: 8px 18px;
    }}
    QPushButton[role="cta-primary"]:hover {{
        background-color: {t["--cta-hover"]};
    }}
    QPushButton[role="cta-primary"]:pressed {{
        background-color: {t["--cta-pressed"]};
    }}

    QPushButton[role="cta-ghost"] {{
        background-color: {t["--btn-ghost-bg"]};
        color: {t["--text-primary"]};
        border: 1px solid {t["--border-specular-strong"]};
        border-radius: {t["--radius-pill"]};
        font-size: {t["--text-body"]};
        font-weight: 500;
        padding: 8px 16px;
    }}
    QPushButton[role="cta-ghost"]:hover {{
        background-color: {t["--btn-ghost-hover"]};
    }}

    /* 도킹/분리 패널 헤더 및 버튼 */
    QWidget#panelContainer {{
        background-color: {t["--bg-sidebar"]};
    }}
    QWidget#panelHeader {{
        background-color: {t["--bg-sidebar"]};
        border-left: 1px solid {t["--border-specular"]};
        border-top: 1px solid {t["--border-specular"]};
        border-bottom: 1px solid {t["--border-subtle"]};
    }}
    QLabel[role="panel-title"] {{
        color: {t["--text-primary"]};
        font-size: {t["--text-badge"]};
        font-weight: 600;
        background: transparent;
        border: none;
    }}
    QPushButton[role="mode-btn"] {{
        background-color: {t["--bg-inset"]};
        color: {t["--text-secondary"]};
        border: 1px solid {t["--border-specular"]};
        border-radius: {t["--radius-xs"]};
        font-size: {t["--text-micro"]};
        font-weight: 500;
        padding: 3px 8px;
    }}
    QPushButton[role="mode-btn"]:hover {{
        background-color: {t["--bg-elevated"]};
        border-color: {t["--border-specular-strong"]};
        color: {t["--text-primary"]};
    }}
    QPushButton[role="mode-btn"][active="true"] {{
        background-color: {t["--bg-elevated"]};
        color: {t["--filament-gold"]};
        border: 1px solid {t["--filament-gold-border"]};
    }}
    QPushButton[role="panel-close"] {{
        background: transparent;
        color: {t["--text-muted"]};
        border: none;
        border-radius: {t["--radius-xs"]};
        font-size: {t["--text-card-title"]};
    }}
    QPushButton[role="panel-close"]:hover {{
        background-color: {t["--filament-red-bg"]};
        color: {t["--status-danger-text"]};
    }}

    /* 재생목록 리스트 */
    QListWidget[role="playlist"] {{
        background-color: {t["--bg-sidebar"]};
        border-left: 1px solid {t["--border-specular"]};
        border-top: none;
        border-right: none;
        border-bottom: none;
        padding: 6px;
        font-size: {t["--text-body"]};
        outline: none;
    }}
    QListWidget[role="playlist"]::item {{
        padding: 8px 10px;
        border-radius: {t["--radius-sm"]};
        margin-bottom: 2px;
        color: {t["--text-secondary"]};
    }}
    QListWidget[role="playlist"]::item:hover {{
        background-color: {t["--btn-ghost-bg"]};
        color: {t["--text-primary"]};
    }}
    QListWidget[role="playlist"]::item:selected {{
        background-color: {t["--bg-elevated"]};
        color: {t["--text-primary"]};
        border-left: 2px solid {t["--filament-orange"]};
        font-weight: 600;
    }}

    /* 플로팅 컨트롤 바 & OSD & 입력 팝업 */
    QWidget#overlayTransparent {{
        background: transparent;
        border: none;
    }}
    QWidget#cbContainer {{
        background-color: {t["--surface-floating"]};
        border: 1px solid {t["--border-specular"]};
        border-radius: {t["--radius-card"]};
    }}
    QPushButton[role="cb-btn"] {{
        background-color: transparent;
        color: {t["--text-secondary"]};
        border: 1px solid transparent;
        border-radius: {t["--radius-sm"]};
        font-size: {t["--text-badge"]};
        font-weight: 500;
        padding: 4px 8px;
    }}
    QPushButton[role="cb-btn"]:hover {{
        background-color: {t["--btn-ghost-hover"]};
        border-color: {t["--border-specular"]};
        color: {t["--text-primary"]};
    }}
    QPushButton[role="cb-btn"]:pressed {{
        background-color: {t["--bg-elevated"]};
    }}
    QPushButton[role="cb-btn"][active="true"] {{
        background-color: {t["--filament-orange-bg"]};
        color: {t["--filament-orange-text"]};
        border: 1px solid {t["--filament-orange-border"]};
    }}
    QPushButton[role="cb-play"] {{
        background-color: {t["--cta-bg"]};
        color: {t["--cta-text"]};
        border: none;
        border-radius: {t["--radius-sm"]};
        font-size: {t["--text-badge"]};
        font-weight: 600;
        padding: 4px 10px;
    }}
    QPushButton[role="cb-play"]:hover {{
        background-color: {t["--cta-hover"]};
    }}
    QPushButton[role="cb-play"]:pressed {{
        background-color: {t["--cta-pressed"]};
    }}
    QLabel[role="cb-time"] {{
        font-family: {t["--font-mono"]};
        font-size: {t["--text-micro"]};
        color: {t["--text-secondary"]};
        background: transparent;
        border: none;
    }}

    QSlider::groove:horizontal {{
        border: none;
        height: 4px;
        background: {t["--bg-inset"]};
        border-radius: 2px;
    }}
    QSlider::sub-page:horizontal {{
        background: {t["--filament-orange"]};
        border-radius: 2px;
    }}
    QSlider::handle:horizontal {{
        background: {t["--text-primary"]};
        border: 2px solid {t["--filament-orange"]};
        width: 12px;
        height: 12px;
        margin: -5px 0;
        border-radius: 7px;
    }}
    QSlider::handle:horizontal:hover {{
        background: {t["--ember-core"]};
        border-color: {t["--filament-gold"]};
    }}

    QLabel#osdLabel {{
        background-color: {t["--surface-osd"]};
        color: {t["--text-primary"]};
        font-size: {t["--text-body"]};
        font-weight: 500;
        padding: 8px 14px;
        border-radius: {t["--radius-sm"]};
        border: 1px solid {t["--filament-gold-border"]};
    }}

    QLineEdit[role="darkroom-input"] {{
        background-color: {t["--bg-surface"]};
        color: {t["--text-primary"]};
        font-size: {t["--text-card-title"]};
        font-weight: 500;
        border: 1px solid {t["--border-specular-strong"]};
        border-radius: {t["--radius-modal"]};
        padding: 8px 14px;
    }}
    QLineEdit[role="darkroom-input"]:focus {{
        border: 2px solid {t["--filament-orange"]};
    }}
    QLineEdit[role="darkroom-input"][state="error"] {{
        border: 2px solid {t["--filament-red"]};
        color: {t["--status-danger-text"]};
    }}

    /* 컨텍스트 / 트레이 메뉴 */
    QMenu {{
        background-color: {t["--bg-surface"]};
        color: {t["--text-primary"]};
        border: 1px solid {t["--border-specular-strong"]};
        border-radius: {t["--radius-modal"]};
        padding: 6px 4px;
        font-size: {t["--text-body"]};
    }}
    QMenu::item {{
        padding: 7px 26px 7px 14px;
        border-radius: {t["--radius-sm"]};
        margin: 1px 4px;
        color: {t["--text-secondary"]};
    }}
    QMenu::item:selected {{
        background-color: {t["--bg-elevated"]};
        color: {t["--text-primary"]};
    }}
    QMenu::item:disabled {{
        color: {t["--text-disabled"]};
    }}
    QMenu::separator {{
        height: 1px;
        background: {t["--border-subtle"]};
        margin: 5px 8px;
    }}

    /* 스크롤바 */
    QScrollBar:vertical {{
        background: transparent;
        width: 6px;
        margin: 4px 0px;
    }}
    QScrollBar::handle:vertical {{
        background: {t["--border-specular-strong"]};
        border-radius: {t["--radius-scroll"]};
        min-height: 28px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0px;
        background: transparent;
    }}
    """
