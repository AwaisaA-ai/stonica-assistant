"""
Stonica — the interface.

A dark HUD: metrics on the left, the activity log on the right, the reactor core
(or holographic head) in the middle, and a content panel beneath it for anything
the assistant wants to show rather than say. A live toolkit overlay lists every
capability the current session exposes to the model.

The window is a plain QMainWindow; everything that looks like a HUD is painted
by HudCanvas with QPainter, so there is no GPU requirement and no image assets.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import random
import sys
import threading
import time
import webbrowser
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpacerItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.avatar import HoloAvatar
from core.romanize import romanize
from core import ui_sound
from memory import config_manager as cfg

# ── Palette ──────────────────────────────────────────────────────────────────


class C:
    BG = "#070a10"
    PANEL = "#0c121b"
    PANEL2 = "#101926"
    BORDER = "#3fd8f0"
    BORDER_B = "#3fd8f0"
    BORDER_A = "#3fd8f0"
    PRI = "#3fd8f0"
    PRI_DIM = "#3fd8f0"
    PRI_GHO = "#3fd8f0"
    ACC = "#00ffd5"
    ACC2 = "#e6f6fa"
    GREEN = "#4be39b"
    GREEN_D = "#2e9458"
    RED = "#f05a65"
    TEXT = "#e6f6fa"
    TEXT_DIM = "#5d808c"
    TEXT_MED = "#9cc4d1"
    WHITE = "#e6f6fa"
    DARK = "#070a10"
    BAR_BG = "#050b11"


class _UiSoundFilter(QObject):
    """Plays Stonic-style click/hover sounds for every button in the app."""

    def eventFilter(self, watched, event):  # noqa: N802
        try:
            if isinstance(watched, (QPushButton, QToolButton)) and watched.isEnabled():
                if event.type() == QEvent.Type.Enter:
                    ui_sound.play_hover()
                elif event.type() == QEvent.Type.MouseButtonPress:
                    ui_sound.play_click()
        except Exception:
            pass
        return super().eventFilter(watched, event)


_HUE_LINKED = (
    "BG", "PANEL", "PANEL2", "BORDER", "BORDER_B", "BORDER_A", "PRI", "PRI_DIM",
    "PRI_GHO", "TEXT", "TEXT_DIM", "TEXT_MED", "WHITE", "DARK", "BAR_BG",
)
_PALETTE_DEFAULTS = {k: getattr(C, k) for k in _HUE_LINKED}
DEFAULT_UI_COLOR = _PALETTE_DEFAULTS["PRI"]

# Entries used as translucent surfaces and edges. Qt's colour format is
# #AARRGGBB, so the alpha goes first; keeping them translucent is what makes
# the HUD panels read as glass instead of solid blocks of accent colour.
_PALETTE_ALPHA = {
    "BORDER": 0.18,
    "BORDER_B": 0.48,
    "BORDER_A": 0.35,
    "PRI_DIM": 0.55,
    "PRI_GHO": 0.12,
}

UI_THEMES = [
    {"name": "CYAN", "accent": "#3fd8f0"},
    {"name": "EMBER", "accent": "#e5b654"},
    {"name": "COBALT", "accent": "#4fa3e3"},
    {"name": "VIOLET", "accent": "#9a6cf5"},
    {"name": "MINT", "accent": "#57c98f"},
    {"name": "GHOST", "accent": "#a6a6a6"},
]


def apply_ui_accent(accent_hex: str) -> bool:
    """Re-derive the whole accent-linked palette from one hue."""
    import colorsys

    accent_hex = (accent_hex or "").strip().lower()
    if not (accent_hex.startswith("#") and len(accent_hex) == 7):
        return False
    try:
        int(accent_hex[1:], 16)
    except ValueError:
        return False

    def _hsv(h: str):
        r = int(h[1:3], 16) / 255
        g = int(h[3:5], 16) / 255
        b = int(h[5:7], 16) / 255
        return colorsys.rgb_to_hsv(r, g, b)

    base_h = _hsv(_PALETTE_DEFAULTS["PRI"])[0]
    acc_h, acc_s, _ = _hsv(accent_hex)
    dh = acc_h - base_h
    grey = acc_s < 0.08

    for key, hex0 in _PALETTE_DEFAULTS.items():
        h, s, v = _hsv(hex0)
        if grey:
            s *= 0.15
        r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
        alpha = _PALETTE_ALPHA.get(key)
        prefix = f"{int(alpha * 255 + 0.5):02x}" if alpha else ""
        setattr(
            C,
            key,
            f"#{prefix}{int(r*255+0.5):02x}{int(g*255+0.5):02x}{int(b*255+0.5):02x}",
        )
    return True


def current_palette() -> dict[str, str]:
    return {k: getattr(C, k) for k in _HUE_LINKED}


def retheme_all_widgets(old: dict, new: dict) -> None:
    mapping = {
        old[k].lower(): new[k].lower() for k in old if old[k].lower() != new.get(k, old[k]).lower()
    }
    if not mapping:
        return
    app = QApplication.instance()
    if app is None:
        return
    for widget in app.allWidgets():
        try:
            ss = widget.styleSheet()
            if ss:
                s2 = ss
                for o, n in mapping.items():
                    if o in s2:
                        s2 = s2.replace(o, n)
                if s2 != ss:
                    widget.setStyleSheet(s2)
            widget.update()
        except Exception:
            pass


def qcol(h: str, a: int = 255) -> QColor:
    c = QColor(h)
    c.setAlpha(a)
    return c


# ── Fonts ────────────────────────────────────────────────────────────────────

_FONTS_DIR = Path(__file__).resolve().parent / "assets" / "fonts"
_BRAND_DIR = Path(__file__).resolve().parent / "assets" / "branding"
STATE_FONT_FAMILIES = ["Kaushan Script", "Segoe Script", "Segoe UI"]


def load_bundled_fonts() -> None:
    """Register the fonts shipped in assets/fonts (needs a QApplication)."""
    try:
        for path in sorted(_FONTS_DIR.glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(path))
    except Exception as exc:
        print(f"[UI] font load failed: {exc}")


def state_font(pixel_size: int) -> QFont:
    """The calligraphic face used for the LISTENING / SPEAKING / PROCESSING words."""
    font = QFont(STATE_FONT_FAMILIES[0])
    try:
        font.setFamilies(STATE_FONT_FAMILIES)
    except Exception:
        pass
    font.setPixelSize(max(6, int(pixel_size)))
    return font


# ── System metrics ───────────────────────────────────────────────────────────


class _SysMetrics:
    def __init__(self):
        self.values = {"cpu": 0.0, "ram": 0.0, "gpu": 0.0, "temp": 0.0}
        self._psutil = None
        try:
            import psutil

            self._psutil = psutil
        except Exception:
            pass

    def update(self) -> dict:
        try:
            if self._psutil is not None:
                self.values["cpu"] = float(self._psutil.cpu_percent(interval=None))
                self.values["ram"] = float(self._psutil.virtual_memory().percent)
                temps = getattr(self._psutil, "sensors_temperatures", lambda: {})()
                for entries in (temps or {}).values():
                    if entries:
                        self.values["temp"] = float(entries[0].current or 0.0)
                        break
        except Exception:
            pass
        try:
            import pynvml

            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            self.values["gpu"] = float(
                pynvml.nvmlDeviceGetUtilizationRates(handle).gpu
            )
        except Exception:
            pass
        return dict(self.values)


# ── HUD canvas ───────────────────────────────────────────────────────────────


class HudCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.avatar = HoloAvatar()
        self.assistant_name = cfg.get_assistant_name()
        self.state = "IDLE"
        self.level = 0.0
        self._display_level = 0.0
        self.hud_style = cfg.get_hud_style()
        self._t = 0.0
        self._boot = 0.0
        self._pings: list[float] = []
        self._hover = False
        self._mouse = QPointF(0.0, 0.0)
        self.setMouseTracking(True)
        self._last = time.monotonic()
        self._visemes: list[tuple[float, float, float, float]] = []
        self._history = [0.0] * 48
        self._dirty = True
        logo_path = _BRAND_DIR / "stonica-logo.png"
        self._logo = QPixmap(str(logo_path)) if logo_path.exists() else QPixmap()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def set_state(self, state: str) -> None:
        state = (state or "IDLE").upper()
        if state != self.state:
            self._dirty = True
            if self.hud_style == "reactor":
                self._pings.append(time.monotonic())
                del self._pings[:-3]
        self.state = state

    def mouseMoveEvent(self, event):  # noqa: N802
        self._hover = True
        self._mouse = event.position()
        self._dirty = True
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self._dirty = True
        super().leaveEvent(event)

    def set_audio_level(self, level: float) -> None:
        new_level = max(0.0, min(1.0, float(level or 0.0)))
        if abs(new_level - self.level) > 0.02:
            self._dirty = True
        self.level = new_level

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        self.avatar.glance(dx, dy, hold)
        self._dirty = True

    def push_visemes(self, frames, hop: float, at: float) -> None:
        now = time.time()
        for index, (level, openness, width) in enumerate(frames or []):
            self._visemes.append((at + index * hop, openness, width, level))
        cutoff = now - 1.0
        self._visemes = [v for v in self._visemes if v[0] >= cutoff][-400:]
        if frames:
            self._dirty = True

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        self._t += dt
        self._boot = min(1.0, self._boot + dt / 1.2)
        
        new_display = self._display_level + (self.level - self._display_level) * 0.25
        if abs(new_display - self._display_level) > 0.01:
            self._dirty = True
        self._display_level = new_display
        
        self._history.append(self._display_level)
        self._history = self._history[-48:]

        mouth_open = None
        mouth_wide = None
        if self._visemes:
            wall = time.time()
            current = None
            for entry in self._visemes:
                if entry[0] <= wall + 0.05:
                    current = entry
                else:
                    break
            if current is not None:
                mouth_open, mouth_wide = current[1], current[2]
                self._visemes = [v for v in self._visemes if v[0] > wall - 0.4]
                self._dirty = True
        speaking = self.state == "SPEAKING"
        self.avatar.step(
            dt,
            state=self.state,
            level=self._display_level,
            speaking=speaking,
            mouth_open=mouth_open,
            mouth_wide=mouth_wide,
        )
        # Always repaint: rotation/waveforms depend on _t even when level is steady.
        self._dirty = False
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())

        # Background: near-black with a faint amber wash and grid.
        p.fillRect(rect, QColor(C.BG))
        grad = QRadialGradient(rect.center(), max(rect.width(), rect.height()) * 0.7)
        grad.setColorAt(0.0, qcol(C.PRI, 20))
        grad.setColorAt(1.0, qcol(C.BG, 0))
        p.fillRect(rect, QBrush(grad))

        p.setPen(QPen(qcol(C.BORDER, 70), 1))
        step = 34
        x = 0
        while x < rect.width():
            p.drawLine(QPointF(x, 0), QPointF(x, rect.height()))
            x += step
        y = 0
        while y < rect.height():
            p.drawLine(QPointF(0, y), QPointF(rect.width(), y))
            y += step

        if self.hud_style == "reactor":
            self._paint_reactor(p, rect)
        elif self.hud_style == "harmonic":
            self._paint_harmonic(p, rect)
        elif self.hud_style == "orb":
            self._paint_orb(p, rect)
        else:
            self._paint_core(p, rect)
            self.avatar.paint(p, rect.adjusted(0, rect.height() * 0.06, 0, 0), current_palette())

        # The reactor and harmonic HUDs show the state inside the core, so the
        # bottom caption would only collide with them.
        if self.hud_style not in ("reactor", "harmonic"):
            self._paint_caption(p, rect)
        p.end()

    def _paint_caption(self, p: QPainter, rect: QRectF) -> None:
        labels = {
            "IDLE": "STANDBY",
            "LISTENING": "LISTENING",
            "THINKING": "PROCESSING",
            "SPEAKING": "SPEAKING",
            "SLEEPING": "ASLEEP",
            "MUTED": "MUTED",
        }
        text = labels.get(self.state, self.state)
        color = {
            "LISTENING": C.GREEN,
            "SPEAKING": C.PRI,
            "THINKING": C.ACC,
            "MUTED": C.RED,
        }.get(self.state, C.PRI)
        p.setPen(QPen(qcol(color, 230)))
        font = state_font(16)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
        p.setFont(font)
        p.drawText(
            QRectF(0, rect.height() - 42, rect.width(), 28),
            Qt.AlignmentFlag.AlignCenter,
            text,
        )

    def _paint_reactor(self, p: QPainter, rect: QRectF) -> None:
        """SVG-style Stonica core: concentric rings, tick ring, centre readout."""
        cx = rect.center().x()
        cy = rect.center().y()
        u = min(rect.width(), rect.height()) / 400.0
        level = self._display_level
        ease = 1.0 - (1.0 - self._boot) ** 3
        signal = C.PRI

        def _mix(a: str, b: str, t: float) -> str:
            ca, cb = QColor(a), QColor(b)
            return QColor(
                int(ca.red() * (1 - t) + cb.red() * t),
                int(ca.green() * (1 - t) + cb.green() * t),
                int(ca.blue() * (1 - t) + cb.blue() * t),
            ).name()

        hi = _mix(C.PRI, "#ffffff", 0.58)
        dim = C.PRI_DIM
        line = C.BORDER
        muted = C.TEXT_DIM
        accent = {
            "LISTENING": C.GREEN,
            "SPEAKING": C.PRI,
            "THINKING": C.ACC,
            "MUTED": C.RED,
        }.get(self.state, C.PRI)

        def rr(value: float) -> float:
            return value * u

        def arc(radius, start_deg, span_deg, color, width, alpha=255):
            if span_deg <= 0 or radius <= 0:
                return
            pen = QPen(qcol(color, alpha), max(1.0, width))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(
                QRectF(cx - radius, cy - radius, radius * 2, radius * 2),
                int(round(start_deg * 16)),
                int(round(span_deg * 16)),
            )

        # ── ambient wash ───────────────────────────────────────────────────
        halo = QRadialGradient(QPointF(cx, cy), rr(230))
        halo.setColorAt(0.0, qcol(signal, 22 + int(level * 20)))
        halo.setColorAt(0.55, qcol(signal, 7))
        halo.setColorAt(1.0, qcol(signal, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(QPointF(cx, cy), rr(230), rr(230))
        p.setBrush(Qt.BrushStyle.NoBrush)

        # ── 1. outer hairline ──────────────────────────────────────────────
        p.setPen(QPen(qcol(line, 190), 1))
        p.drawEllipse(QPointF(cx, cy), rr(186), rr(186))

        # ── 2. dotted ring (static, 120 dots) ──────────────────────────────
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(dim, 180)))
        for i in range(120):
            ang = math.radians(i * 3.0)
            p.drawEllipse(
                QPointF(cx + math.cos(ang) * rr(174), cy + math.sin(ang) * rr(174)),
                rr(1.5),
                rr(1.5),
            )
        p.setBrush(Qt.BrushStyle.NoBrush)

        # ── 3. thick segmented ring + glowing sweep segments ───────────────
        for i in range(10):
            arc(rr(150), i * 36.0, 28.8, dim, rr(22), 215)
        glow_rot = (self._t * -4.0) % 360.0  # 90 s / turn, reverse
        for base in (0.0, 180.0):
            arc(rr(150), glow_rot + base, 28.8, hi, rr(26), 40)
            arc(rr(150), glow_rot + base, 28.8, hi, rr(22), 225)

        # ── 4. counter-rotating dash ring (2 x 108 deg) ────────────────────
        r4 = (self._t * -2.571) % 360.0  # ~140 s / turn, reverse
        for base in (0.0, 180.0):
            arc(rr(124), r4 + base, 108.0, signal, rr(2), 235)

        # ── 5. inner hairline ──────────────────────────────────────────────
        p.setPen(QPen(qcol(line, 175), 1))
        p.drawEllipse(QPointF(cx, cy), rr(110), rr(110))

        # ── 6. fine tick ring (20 dashes) ──────────────────────────────────
        r6 = (self._t * 6.0) % 360.0  # 60 s / turn
        for i in range(20):
            arc(rr(98), r6 + i * 18.0, 14.4, signal, rr(5), 240)

        # ── 7. rotating text ring ──────────────────────────────────────────
        text = (
            "STONICA CORE // FORGE // PATCH // SCOUT // QUILL // RELAY // LEDGER // "
            "41 TASKS CLOSED OVERNIGHT // SPEND UNDER BUDGET // "
        )
        chars = list(text)
        n = max(1, len(chars))
        tf = QFont("Consolas")
        tf.setPixelSize(max(6, int(round(7.0 * u))))
        p.setFont(tf)
        p.setPen(qcol(muted, 205))
        text_rot = math.radians((self._t * 3.0) % 360.0)  # 120 s / turn
        for i, ch in enumerate(chars):
            if ch == " ":
                continue
            ang = text_rot + (i / n) * math.tau - math.pi / 2
            px = cx + math.cos(ang) * rr(189)
            py = cy + math.sin(ang) * rr(189)
            p.save()
            p.translate(px, py)
            p.rotate(math.degrees(ang) + 90.0)
            p.drawText(
                QRectF(-rr(6), -rr(6), rr(12), rr(12)),
                Qt.AlignmentFlag.AlignCenter,
                ch,
            )
            p.restore()

        # ── 8. centre gradient disc ────────────────────────────────────────
        disc = QRadialGradient(QPointF(cx, cy), rr(80))
        disc.setColorAt(0.0, qcol(C.BG, 235))
        disc.setColorAt(0.70, qcol(C.BG, 220))
        disc.setColorAt(0.86, qcol(signal, 85))
        disc.setColorAt(0.96, qcol(hi, 175))
        disc.setColorAt(1.0, qcol(hi, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(disc))
        p.drawEllipse(QPointF(cx, cy), rr(80), rr(80))
        p.setBrush(Qt.BrushStyle.NoBrush)

        # ── 9. core boundary + slow dashed inner ring ──────────────────────
        p.setPen(QPen(qcol(hi, 55), max(1.0, rr(4))))
        p.drawEllipse(QPointF(cx, cy), rr(80), rr(80))
        p.setPen(QPen(qcol(hi, 225), max(1.0, rr(1.5))))
        p.drawEllipse(QPointF(cx, cy), rr(80), rr(80))
        inner_rot = (self._t * -12.0) % 360.0  # 30 s / turn, reverse
        for i in range(30):
            arc(rr(66), inner_rot + i * 12.0, 8.0, dim, max(1.0, rr(1)), 195)

        # ── 10. boot/ping pulses ───────────────────────────────────────────
        now = time.monotonic()
        for started in list(self._pings):
            age = now - started
            if age > 1.15:
                self._pings.remove(started)
                continue
            t = max(0.0, min(1.0, age / 1.15))
            radius = rr(82) * (1.0 + 1.35 * t)
            p.setPen(
                QPen(
                    qcol(hi, int(155 * (1.0 - t))),
                    max(0.6, rr(2) * (1.0 - t) + 0.6),
                )
            )
            p.drawEllipse(QPointF(cx, cy), radius, radius)

        # ── 11. centre readout ─────────────────────────────────────────────
        value = int(round(min(99.0, 3.0 + level * 96.0) * ease))
        label_font = QFont("Segoe UI")
        label_font.setPixelSize(max(7, int(round(8.4 * u))))
        label_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(label_font)
        p.setPen(qcol(muted, 235))
        p.drawText(
            QRectF(cx - rr(120), cy - rr(40), rr(240), rr(20)),
            Qt.AlignmentFlag.AlignCenter,
            "CORE LOAD",
        )

        big_font = QFont("Consolas")
        big_font.setPixelSize(max(14, int(round(34.4 * u))))
        small_font = QFont("Consolas")
        small_font.setPixelSize(max(7, int(round(15.0 * u))))
        txt = f"{value:02d}"
        small_txt = "/99"
        fm_big = QFontMetricsF(big_font)
        fm_small = QFontMetricsF(small_font)
        big_w = fm_big.horizontalAdvance(txt)
        small_w = fm_small.horizontalAdvance(small_txt)
        total_w = big_w + rr(2) + small_w
        x0 = cx - total_w / 2
        baseline = cy + rr(4) + fm_big.ascent() * 0.33
        p.setFont(big_font)
        p.setPen(qcol(hi, 245))
        p.drawText(QPointF(x0, baseline), txt)
        p.setFont(small_font)
        p.setPen(qcol(signal, 225))
        p.drawText(QPointF(x0 + big_w + rr(2), baseline), small_txt)

        sub_text = {
            "IDLE": "CORE ONLINE",
            "LISTENING": "LISTENING",
            "SPEAKING": "TRANSMITTING",
            "THINKING": "PROCESSING",
            "SLEEPING": "STANDBY",
            "MUTED": "MIC MUTED",
        }.get(self.state, self.state)
        p.setFont(state_font(max(9, int(round(11.5 * u)))))
        p.setPen(qcol(accent, 230))
        p.drawText(
            QRectF(cx - rr(120), cy + rr(24), rr(240), rr(20)),
            Qt.AlignmentFlag.AlignCenter,
            sub_text,
        )

        # ── 12. hover crosshair ────────────────────────────────────────────
        if self._hover:
            mx = max(rect.left(), min(rect.right(), self._mouse.x()))
            my = max(rect.top(), min(rect.bottom(), self._mouse.y()))
            p.setPen(QPen(qcol(signal, 42), 1))
            p.drawLine(QPointF(rect.left(), my), QPointF(rect.right(), my))
            p.drawLine(QPointF(mx, rect.top()), QPointF(mx, rect.bottom()))
            p.setPen(QPen(qcol(hi, 95), 1))
            p.drawRect(QRectF(mx - rr(8), my - rr(8), rr(16), rr(16)))

    def _paint_core(self, p: QPainter, rect: QRectF) -> None:
        cx, cy = rect.center().x(), rect.center().y()
        radius = min(rect.width(), rect.height()) * 0.33
        level = self._display_level

        # Spectrum ring.
        count = len(self._history)
        for index, value in enumerate(self._history):
            angle = index / count * math.tau - math.pi / 2
            inner = radius * 1.18
            outer = inner + 4 + value * radius * 0.28
            p.setPen(QPen(qcol(C.PRI, 70 + int(value * 140)), 2))
            p.drawLine(
                QPointF(cx + math.cos(angle) * inner, cy + math.sin(angle) * inner),
                QPointF(cx + math.cos(angle) * outer, cy + math.sin(angle) * outer),
            )

        # Three arcs turning at a rate the state sets.
        speed = {"THINKING": 2.4, "SPEAKING": 1.3, "LISTENING": 0.7}.get(self.state, 0.35)
        for index, (rr, span) in enumerate(((1.02, 1.5), (1.10, 0.8), (1.16, 0.5))):
            base = self._t * speed * (1 if index % 2 == 0 else -1) + index * 1.7
            p.setPen(QPen(qcol(C.PRI, 120 - index * 30), 1.6))
            p.drawArc(
                QRectF(cx - radius * rr, cy - radius * rr, radius * rr * 2, radius * rr * 2),
                int(base * 16 * 180 / math.pi),
                int(span * 16 * 180 / math.pi),
            )

        # Gauge rings.
        for rr, alpha in ((0.82, 60), (0.60, 45), (0.38, 30)):
            p.setPen(QPen(qcol(C.PRI, alpha), 1))
            p.drawEllipse(QPointF(cx, cy), radius * rr, radius * rr)

        # Core glow brightens with the voice.
        core_r = radius * (0.20 + 0.06 * level)
        glow = QRadialGradient(QPointF(cx, cy), core_r * 2.6)
        glow.setColorAt(0.0, qcol(C.ACC2, 150 + int(80 * level)))
        glow.setColorAt(0.35, qcol(C.PRI, 110 + int(70 * level)))
        glow.setColorAt(1.0, qcol(C.PRI, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), core_r * 2.6, core_r * 2.6)

        p.setBrush(QBrush(qcol(C.WHITE, 220)))
        p.drawEllipse(QPointF(cx, cy), core_r * 0.32, core_r * 0.32)

    def _paint_harmonic(self, p: QPainter, rect: QRectF) -> None:
        """Harmonic envelope HUD: rotating dashed ring, waveform ring, EQ bars."""
        cx = rect.center().x()
        cy = rect.center().y()
        base = min(rect.width(), rect.height())
        level = self._display_level
        ease = 1.0 - (1.0 - self._boot) ** 3
        active = self.state in ("SPEAKING", "LISTENING")
        t = self._t

        outer_r = base * 0.355 * ease
        wave_r = base * 0.255 * ease
        core_r = base * 0.185 * ease
        if outer_r < 6:
            return

        p.save()
        p.setClipRect(rect)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # corner brackets
        arm = max(6.0, base * 0.035)
        inset = 7.0
        p.setPen(QPen(qcol(C.PRI, 235), max(1.0, base * 0.0035)))
        left, top = rect.left() + inset, rect.top() + inset
        right, bottom = rect.right() - inset, rect.bottom() - inset
        for x, y, dx, dy in (
            (left, top, 1, 1),
            (right, top, -1, 1),
            (left, bottom, 1, -1),
            (right, bottom, -1, -1),
        ):
            p.drawLine(QPointF(x, y), QPointF(x + dx * arm, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy * arm))

        # header labels
        header_font = QFont("Consolas")
        header_font.setPixelSize(max(7, int(round(base * 0.026))))
        header_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.5)
        p.setFont(header_font)
        header_y = rect.top() + base * 0.045
        p.setPen(qcol(C.TEXT_DIM, 220))
        p.drawText(
            QRectF(rect.left() + base * 0.05, header_y, rect.width() * 0.5, base * 0.05),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "HARMONIC ENVELOPE // 48kHz",
        )
        p.setPen(qcol(C.PRI, 235))
        p.drawText(
            QRectF(cx, header_y, rect.width() / 2 - base * 0.05, base * 0.05),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"PROFILE: {self.assistant_name} // LIVE",
        )

        # rotating dashed outer ring
        p.save()
        p.translate(cx, cy)
        p.rotate((t * 9.0) % 360.0)
        dash = QPen(qcol(C.PRI, 170), max(1.0, base * 0.0032))
        dash.setDashPattern([11.0, 4.0, 2.0, 4.0])
        p.setPen(dash)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(0, 0), outer_r, outer_r)
        p.restore()

        # harmonic waveform ring
        amp = base * (0.010 + 0.016 * level) * (1.6 if active else 1.0)
        phase = t * (1.8 if active else 0.8)
        path = QPainterPath()
        points = 220
        for i in range(points + 1):
            angle = i / points * math.tau
            wave1 = math.sin(angle * 6 + phase) * amp
            wave2 = math.cos(angle * 4 - phase * 0.7) * (amp * 0.55)
            radius = wave_r + wave1 + wave2
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        path.closeSubpath()
        for width, alpha in ((max(3.0, base * 0.016), 26), (max(2.0, base * 0.009), 60)):
            p.setPen(QPen(qcol(C.PRI, alpha), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
        p.setPen(QPen(qcol(C.PRI, 245), max(1.2, base * 0.0045)))
        p.drawPath(path)

        # inner core
        grad = QRadialGradient(QPointF(cx, cy), core_r)
        grad.setColorAt(0.0, qcol(C.PANEL2, 235))
        grad.setColorAt(1.0, qcol(C.BG, 225))
        p.setPen(QPen(qcol(C.PRI, 120), max(1.0, base * 0.003)))
        p.setBrush(QBrush(grad))
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)

        # centred name + state
        name_font = QFont("Segoe UI")
        name_font.setPixelSize(max(10, int(round(base * 0.05))))
        name_font.setWeight(QFont.Weight.Bold)
        name_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(name_font)
        p.setPen(qcol(C.PRI, 250))
        p.drawText(
            QRectF(cx - core_r, cy - base * 0.06, core_r * 2, base * 0.05),
            Qt.AlignmentFlag.AlignCenter,
            self.assistant_name,
        )
        status = {
            "IDLE": "STANDBY",
            "LISTENING": "LISTENING",
            "THINKING": "PROCESSING",
            "SPEAKING": "SPEAKING",
            "SLEEPING": "ASLEEP",
            "MUTED": "MUTED",
        }.get(self.state, self.state)
        status_font = QFont("Segoe UI")
        status_font.setPixelSize(max(8, int(round(base * 0.030))))
        status_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2.0)
        p.setFont(status_font)
        p.setPen(qcol(C.PRI if active else C.TEXT_DIM, 235))
        p.drawText(
            QRectF(cx - core_r, cy + base * 0.005, core_r * 2, base * 0.045),
            Qt.AlignmentFlag.AlignCenter,
            status,
        )

        # symmetric equalizer bars
        bar_count = 24
        start = outer_r * 1.22
        available = rect.width() / 2 - base * 0.04
        spacing = max(2.5, (available - start) / bar_count)
        max_half = base * 0.045
        for side in (-1, 1):
            for i in range(bar_count):
                taper = (1.0 - i / bar_count) ** 1.55
                pulse = (
                    0.55 + 0.45 * math.sin(t * 3.2 - i * 0.45)
                    if active
                    else 0.85 + 0.15 * math.sin(t * 1.5 - i * 0.3)
                )
                half = max(1.0, taper * max_half * (0.6 + 0.4 * pulse) * (1.0 + level))
                alpha = int(255 * (0.25 + taper * 0.75))
                x = cx + side * (start + i * spacing)
                p.setPen(
                    QPen(
                        qcol(C.PRI, alpha),
                        max(1.0, base * 0.007),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                p.drawLine(QPointF(x, cy - half), QPointF(x, cy + half))

        p.restore()

    def _paint_orb(self, p: QPainter, rect: QRectF) -> None:
        cx, cy = rect.center().x(), rect.center().y()
        radius = min(rect.width(), rect.height()) * 0.30
        level = self._display_level
        glow = QRadialGradient(QPointF(cx, cy), radius * (1.1 + 0.2 * level))
        glow.setColorAt(0.0, qcol(C.ACC2, 200))
        glow.setColorAt(0.4, qcol(C.PRI, 120))
        glow.setColorAt(0.75, qcol(C.ACC, 40))
        glow.setColorAt(1.0, qcol(C.ACC, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), radius * 1.35, radius * 1.35)

        # Orbiting particles.
        for index in range(24):
            angle = self._t * 0.6 + index / 24 * math.tau
            rr = radius * (0.72 + 0.10 * math.sin(self._t * 1.4 + index))
            px = cx + math.cos(angle) * rr
            py = cy + math.sin(angle * 1.3) * rr * 0.72
            p.setBrush(QBrush(qcol(C.PRI, 90 + int(level * 120))))
            p.drawEllipse(QPointF(px, py), 1.6, 1.6)

        p.setBrush(QBrush(qcol(C.WHITE, 190)))
        p.drawEllipse(QPointF(cx, cy), radius * 0.34, radius * 0.34)


# ── Small widgets ────────────────────────────────────────────────────────────


class HologramWidget(QWidget):
    # Isometric hologram stack, painted (mirrors the mockup's SVG graphic).
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(110, 90)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        cx = w / 2.0

        def layer(top: float, half_w: float, fill: int, line: int, width: float):
            poly = QPolygonF(
                [
                    QPointF(cx, h * top - h * 0.10),
                    QPointF(cx - half_w, h * top),
                    QPointF(cx, h * top + h * 0.10),
                    QPointF(cx + half_w, h * top),
                ]
            )
            p.setPen(QPen(qcol(C.PRI, line), width))
            p.setBrush(qcol(C.PRI, fill))
            p.drawPolygon(poly)

        layer(0.72, w * 0.38, 26, 140, 1.2)
        layer(0.53, w * 0.38, 40, 190, 1.2)
        layer(0.34, w * 0.34, 58, 235, 1.4)

        # Glowing bars on the top layer.
        for x, top, height, color, alpha in (
            (cx - 14, 0.30, 0.13, C.PRI, 210),
            (cx - 3, 0.24, 0.19, C.WHITE, 200),
            (cx + 8, 0.27, 0.15, C.ACC, 190),
        ):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcol(color, alpha))
            p.drawRect(QRectF(x, h * top, 4.0, h * height))

        # Dashed projection lines between the layers.
        p.setPen(QPen(qcol(C.PRI, 70), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx - w * 0.38, h * 0.72), QPointF(cx - w * 0.34, h * 0.34))
        p.drawLine(QPointF(cx + w * 0.38, h * 0.72), QPointF(cx + w * 0.34, h * 0.34))
        p.end()


class MetricBar(QWidget):
    def __init__(self, label: str, color: str = C.PRI, parent=None):
        super().__init__(parent)
        self.label = label
        self.color = color
        self.value = 0.0
        self.text = "0%"
        self.setFixedHeight(30)

    def set_value(self, pct: float, text: str) -> None:
        self.value = max(0.0, min(1.0, pct / 100.0))
        self.text = text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(qcol(C.TEXT_DIM, 200)))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRectF(0, 0, self.width() * 0.5, 12), Qt.AlignmentFlag.AlignLeft, self.label)
        p.setPen(QPen(qcol(C.TEXT, 220)))
        p.drawText(
            QRectF(self.width() * 0.5, 0, self.width() * 0.5, 12),
            Qt.AlignmentFlag.AlignRight,
            self.text,
        )
        bar = QRectF(0, 16, self.width(), 5)
        p.fillRect(bar, qcol(C.BAR_BG, 255))
        p.fillRect(QRectF(0, 16, self.width() * self.value, 5), qcol(self.color, 220))
        p.end()


class LogWidget(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setMaximumBlockCount(400)
        self.setStyleSheet(
            f"background:{C.PANEL}; color:{C.TEXT}; border:none;"
            f"font-family:'Consolas','Cascadia Mono',monospace; font-size:10px;"
            f"padding:8px;"
        )

    def append_log(self, text: str) -> None:
        text = romanize((text or "").strip())
        if not text:
            return
        if text.startswith("You:"):
            color = C.ACC2
        elif text.startswith("[Tool]") or text.startswith("SYS:"):
            color = C.PRI_DIM
        elif ":" in text and text.split(":", 1)[0] == cfg.get_assistant_name():
            color = C.PRI
        elif text.startswith("MCP:") or text.startswith("WhatsApp:"):
            color = C.GREEN
        else:
            color = C.TEXT_MED
        safe = (
            text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        self.append(
            f'<div style="color:{color}; margin-bottom:3px;">{safe}</div>'
        )
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())


class _Overlay(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            f"background:{C.PANEL}; border:1px solid {C.BORDER_B}; border-radius:8px;"
        )
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(30)
        self._shadow.setColor(qcol("#000000", 180))
        self._shadow.setOffset(0, 8)
        self.setGraphicsEffect(self._shadow)

    def showEvent(self, event):  # noqa: N802
        ui_sound.play_panel_open()
        super().showEvent(event)


class SetupOverlay(QWidget):
    done = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"background:{C.BG};")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(80, 70, 80, 70)
        layout.setSpacing(14)

        title = QLabel(" ".join(cfg.get_assistant_name().upper()))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(
            f"color:{C.PRI}; font-family:'Segoe UI'; font-size:30px; letter-spacing:12px;"
        )
        sub = QLabel("First run — connect a Gemini API key to wake the assistant.")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:11px;")
        layout.addWidget(title)
        layout.addWidget(sub)
        layout.addSpacing(18)

        self.key_input = QLineEdit()
        self.key_input.setPlaceholderText("Gemini API key")
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.name_input = QLineEdit(cfg.get_assistant_name())
        self.name_input.setReadOnly(True)
        self.name_input.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.name_input.setToolTip("The assistant's name is fixed and cannot be changed.")
        self.user_input = QLineEdit()
        self.user_input.setPlaceholderText("Your name (optional)")
        for widget, label, editable in (
            (self.key_input, "API KEY", True),
            (self.name_input, "ASSISTANT NAME (FIXED)", False),
            (self.user_input, "YOUR NAME", True),
        ):
            row = QLabel(label)
            row.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
            layout.addWidget(row)
            if editable:
                widget.setStyleSheet(
                    f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER};"
                    f"padding:9px; border-radius:4px; font-size:12px;"
                )
            else:
                widget.setStyleSheet(
                    f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER};"
                    f"padding:9px; border-radius:4px; font-size:12px;"
                )
            layout.addWidget(widget)

        layout.addSpacing(10)
        btn = QPushButton("INITIALISE")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER_B};"
            f"padding:11px; letter-spacing:3px; font-size:11px; border-radius:4px;"
        )
        btn.clicked.connect(self._submit)
        layout.addWidget(btn)
        layout.addStretch(1)

    def _submit(self):
        key = self.key_input.text().strip()
        if len(key) < 15:
            ui_sound.play_error()
            QMessageBox.warning(self, cfg.get_assistant_name(), "That API key looks too short.")
            return
        ui_sound.play_success()
        self.done.emit(
            key, cfg.get_assistant_name(), self.user_input.text().strip()
        )


class ConfirmBanner(_Overlay):
    answered = pyqtSignal(bool)

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setFixedWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        head = QLabel(title.upper())
        head.setStyleSheet(f"color:{C.PRI}; font-size:11px; letter-spacing:2px;")
        body = QLabel(detail)
        body.setWordWrap(True)
        body.setStyleSheet(f"color:{C.TEXT}; font-size:11px;")
        layout.addWidget(head)
        layout.addWidget(body)
        layout.addSpacing(8)
        row = QHBoxLayout()
        for text, value, color in (("CANCEL", False, C.TEXT_DIM), ("CONFIRM", True, C.PRI)):
            btn = QPushButton(text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"background:transparent; color:{color}; border:1px solid {C.BORDER};"
                f"padding:8px 14px; font-size:10px; letter-spacing:1px;"
            )
            btn.clicked.connect(lambda _=False, v=value: self._answer(v))
            row.addWidget(btn)
        layout.addLayout(row)

    def _answer(self, value: bool):
        self.answered.emit(value)
        self.hide()


class CustomizeOverlay(_Overlay):
    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(460, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)

        head = QLabel("CUSTOMISE")
        head.setStyleSheet(f"color:{C.PRI}; font-size:12px; letter-spacing:3px;")
        layout.addWidget(head)

        # The form outgrew the old fixed 500px box once the voice style field
        # was added, so the fields live in a scroll area and the buttons stay
        # pinned at the bottom of the overlay.
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea{border:none; background:transparent;}"
            "QScrollBar:vertical{background:transparent; width:8px; margin:0;}"
            "QScrollBar::handle:vertical{background:#2a3a44; border-radius:4px; min-height:24px;}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical{height:0;}"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical{background:transparent;}"
        )
        self.form_body = QWidget()
        self.form_body.setStyleSheet("background:transparent;")
        form = QVBoxLayout(self.form_body)
        form.setContentsMargins(0, 0, 10, 0)
        form.setSpacing(8)
        self.scroll.setWidget(self.form_body)
        layout.addWidget(self.scroll, 1)

        # The assistant name is fixed. It is shown read-only so the identity is
        # visible, but only "YOUR NAME" can be edited here.
        self.name_input = QLineEdit(cfg.get_assistant_name())
        self.name_input.setReadOnly(True)
        self.name_input.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.name_input.setToolTip("The assistant's name is fixed and cannot be changed.")
        self.user_input = QLineEdit(cfg.get_user_name())
        self.user_input.setPlaceholderText("Your name")
        for label, widget, editable in (
            ("ASSISTANT NAME (FIXED)", self.name_input, False),
            ("YOUR NAME", self.user_input, True),
        ):
            lbl = QLabel(label)
            lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
            if editable:
                widget.setStyleSheet(
                    f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER};"
                    f"padding:7px; border-radius:4px;"
                )
            else:
                widget.setStyleSheet(
                    f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER};"
                    f"padding:7px; border-radius:4px;"
                )
            form.addWidget(lbl)
            form.addWidget(widget)

        groq_lbl = QLabel("GROQ API KEY (CODING - OPTIONAL)")
        groq_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(groq_lbl)
        self.groq_input = QLineEdit(cfg.get_groq_key())
        self.groq_input.setPlaceholderText("gsk_... (project coding runs on Groq when set)")
        self.groq_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.groq_input.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER};"
            f"padding:7px; border-radius:4px;"
        )
        form.addWidget(self.groq_input)

        gateway_lbl = QLabel("STONIC GATEWAY (LIVE TTS FALLBACK - OPTIONAL)")
        gateway_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(gateway_lbl)
        self.gateway_url = QLineEdit(cfg.get_gateway_url())
        self.gateway_url.setPlaceholderText("https://your-gateway.example.com")
        self.gateway_url.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER}; padding:7px; border-radius:4px;"
        )
        form.addWidget(self.gateway_url)
        self.gateway_token = QLineEdit(cfg.get_gateway_token())
        self.gateway_token.setPlaceholderText("Gateway token (for Live TTS fallback)")
        self.gateway_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.gateway_token.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER}; padding:7px; border-radius:4px;"
        )
        form.addWidget(self.gateway_token)

        voice_lbl = QLabel("VOICE (FEMALE / MALE)")
        voice_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(voice_lbl)
        self.voice = QComboBox()
        for name in cfg.AVAILABLE_VOICES:
            self.voice.addItem(cfg.voice_label(name), name)
        self.voice.setCurrentIndex(max(0, self.voice.findData(cfg.get_voice())))
        self.voice.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER}; padding:6px;"
        )
        form.addWidget(self.voice)

        rel_lbl = QLabel("RELATIONSHIP MODE (FEMALE VOICE)")
        rel_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(rel_lbl)
        self.relationship = QComboBox()
        for key, label in cfg.RELATIONSHIP_MODES.items():
            self.relationship.addItem(label, key)
        self.relationship.setCurrentIndex(
            max(0, self.relationship.findData(cfg.get_relationship_mode()))
        )
        self.relationship.setStyleSheet(self.voice.styleSheet())
        form.addWidget(self.relationship)

        style_lbl = QLabel("VOICE STYLE (SLOW / SOFT / ROMANTIC)")
        style_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(style_lbl)
        self.voice_style = QComboBox()
        self.voice_style.addItems(list(cfg.VOICE_STYLES))
        self.voice_style.setCurrentText(cfg.get_voice_style())
        self.voice_style.setStyleSheet(self.voice.styleSheet())
        form.addWidget(self.voice_style)

        tempo_lbl = QLabel("VOICE SPEED (1.0 = NORMAL, 0.8 = VERY SLOW)")
        tempo_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(tempo_lbl)
        self.voice_tempo = QComboBox()
        for text, value in (
            ("Normal (1.0)", 1.0),
            ("Soft (0.95)", 0.95),
            ("Slow (0.9)", 0.9),
            ("Very slow (0.85)", 0.85),
            ("Whisper slow (0.8)", 0.8),
        ):
            self.voice_tempo.addItem(text, value)
        self._select_tempo(cfg.get_voice_tempo())
        self.voice_tempo.setStyleSheet(self.voice.styleSheet())
        form.addWidget(self.voice_tempo)

        gain_lbl = QLabel("VOICE VOLUME (OUTPUT)")
        gain_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(gain_lbl)
        self.voice_gain = QComboBox()
        for text, value in (
            ("Full (100%)", 1.0),
            ("Soft (85%)", 0.85),
            ("Quiet (70%)", 0.7),
            ("Low (55%)", 0.55),
            ("Whisper (40%)", 0.4),
        ):
            self.voice_gain.addItem(text, value)
        self._select_gain(cfg.get_output_gain())
        self.voice_gain.setStyleSheet(self.voice.styleSheet())
        form.addWidget(self.voice_gain)

        tts_lbl = QLabel("TTS ENGINE")
        tts_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(tts_lbl)
        self.tts_engine = QComboBox()
        self.tts_engine.addItems(list(cfg.TTS_ENGINES))
        self.tts_engine.setCurrentText(cfg.get_tts_engine())
        self.tts_engine.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER}; padding:6px;"
        )
        form.addWidget(self.tts_engine)

        expr_lbl = QLabel("EXPRESSIVE TTS (EMOTIONS, SOUNDS)")
        expr_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(expr_lbl)
        self.expr_tts = QCheckBox("Enable expressive TTS (style tags, sounds)")
        self.expr_tts.setChecked(cfg.get_expressive_tts_enabled())
        self.expr_tts.setStyleSheet(f"color:{C.TEXT}; font-size:10px;")
        form.addWidget(self.expr_tts)

        snd_lbl = QLabel("UI SOUNDS (CLICK / HOVER)")
        snd_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(snd_lbl)
        self.ui_sounds = QCheckBox("Play click & hover sounds on buttons")
        self.ui_sounds.setChecked(cfg.get_ui_sounds_enabled())
        self.ui_sounds.setStyleSheet(f"color:{C.TEXT}; font-size:10px;")
        form.addWidget(self.ui_sounds)

        hud_lbl = QLabel("HUD CENTREPIECE")
        hud_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(hud_lbl)
        self.hud = QComboBox()
        self.hud.addItems(list(cfg.HUD_STYLES))
        self.hud.setCurrentText(cfg.get_hud_style())
        self.hud.setStyleSheet(self.voice.styleSheet())
        form.addWidget(self.hud)

        colour_lbl = QLabel("ACCENT COLOUR")
        colour_lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
        form.addWidget(colour_lbl)
        swatch_row = QHBoxLayout()
        for theme in UI_THEMES:
            btn = QPushButton()
            btn.setFixedSize(28, 28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"background:{theme['accent']}; border:1px solid {C.BORDER_B}; border-radius:14px;"
            )
            btn.setToolTip(theme["name"])
            btn.clicked.connect(lambda _=False, c=theme["accent"]: self.ui.preview_color(c))
            swatch_row.addWidget(btn)
        swatch_row.addStretch(1)
        form.addLayout(swatch_row)
        form.addStretch(1)

        row = QHBoxLayout()
        cancel = QPushButton("CANCEL")
        cancel.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER}; padding:8px 14px;"
        )
        cancel.clicked.connect(self.hide)
        save = QPushButton("SAVE")
        save.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER_B}; padding:8px 18px;"
        )
        save.clicked.connect(self._save)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(save)
        layout.addLayout(row)

    def _select_tempo(self, tempo: float) -> None:
        """Pick the dropdown entry closest to the stored tempo."""
        best = 0
        for index in range(self.voice_tempo.count()):
            if abs(self.voice_tempo.itemData(index) - tempo) < abs(
                self.voice_tempo.itemData(best) - tempo
            ):
                best = index
        self.voice_tempo.setCurrentIndex(best)

    def _select_gain(self, gain: float) -> None:
        """Pick the dropdown entry closest to the stored output gain."""
        best = 0
        for index in range(self.voice_gain.count()):
            if abs(self.voice_gain.itemData(index) - gain) < abs(
                self.voice_gain.itemData(best) - gain
            ):
                best = index
        self.voice_gain.setCurrentIndex(best)

    def _save(self):
        previous_voice = cfg.get_voice()
        previous_style = cfg.get_voice_style()
        previous_tempo = cfg.get_voice_tempo()
        previous_gain = cfg.get_output_gain()
        previous_relationship = cfg.get_relationship_mode()
        cfg.save_assistant_config(cfg.get_assistant_name(), self.user_input.text())
        cfg.save_groq_key(self.groq_input.text())
        cfg.save_gateway_config(self.gateway_url.text(), self.gateway_token.text())
        cfg.save_voice(self.voice.currentData() or self.voice.currentText())
        cfg.save_relationship_mode(self.relationship.currentData())
        cfg.save_voice_style(self.voice_style.currentText())
        cfg.save_voice_tempo(self.voice_tempo.currentData())
        cfg.save_output_gain(self.voice_gain.currentData())
        cfg.save_tts_engine(self.tts_engine.currentText())
        cfg.save_expressive_tts_enabled(self.expr_tts.isChecked())
        cfg.save_ui_sounds_enabled(self.ui_sounds.isChecked())
        ui_sound.set_enabled(self.ui_sounds.isChecked())
        cfg.save_hud_style(self.hud.currentText())
        self.ui.apply_identity(
            cfg.get_assistant_name(), self.user_input.text().strip()
        )
        self.ui.refresh_hud_style()
        self.hide()
        # A voice or style change only reaches the model on a fresh connection;
        # without this the new voice was ignored until the app was restarted.
        if (
            previous_voice != (self.voice.currentData() or self.voice.currentText())
            or previous_style != self.voice_style.currentText()
            or previous_tempo != cfg.get_voice_tempo()
            or previous_gain != cfg.get_output_gain()
            or previous_relationship != cfg.get_relationship_mode()
        ):
            notify = getattr(self.ui, "on_voice_change", None)
            if callable(notify):
                with contextlib.suppress(Exception):
                    notify()



class MemoryOverlay(_Overlay):
    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(560, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        head = QLabel("MEMORY")
        head.setStyleSheet(f"color:{C.PRI}; font-size:12px; letter-spacing:3px;")
        layout.addWidget(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("border:none; background:transparent;")
        self.body = QWidget()
        self.body.setStyleSheet("background:transparent;")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setSpacing(6)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(self.body)
        layout.addWidget(self.scroll, 1)
        close = QPushButton("CLOSE")
        close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER}; padding:7px 14px;"
        )
        close.clicked.connect(self.hide)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.reload()

    def reload(self):
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        from memory.memory_manager import all_facts

        facts = all_facts()
        if not facts:
            empty = QLabel("Nothing stored yet.")
            empty.setStyleSheet(f"color:{C.TEXT_DIM};")
            self.body_layout.addWidget(empty)
        for fact in facts:
            row = QWidget()
            row.setStyleSheet(f"background:{C.PANEL2}; border:1px solid {C.BORDER}; border-radius:4px;")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 6, 8, 6)
            label = QLabel(f"<b>{fact['key']}</b> — {fact['value']}<br>"
                           f"<span style='color:{C.TEXT_DIM};font-size:9px'>{fact['category']} · {fact['updated']}</span>")
            label.setWordWrap(True)
            label.setStyleSheet(f"color:{C.TEXT}; font-size:10px; border:none;")
            forget = QPushButton("×")
            forget.setFixedSize(22, 22)
            forget.setStyleSheet(
                f"background:transparent; color:{C.RED}; border:none; font-size:14px;"
            )
            forget.clicked.connect(
                lambda _=False, c=fact["category"], k=fact["key"]: self._forget(c, k)
            )
            row_layout.addWidget(label, 1)
            row_layout.addWidget(forget)
            self.body_layout.addWidget(row)
        self.body_layout.addStretch(1)

    def _forget(self, category: str, key: str):
        from memory.memory_manager import forget

        forget(category, key)
        self.reload()


class AudioDeviceOverlay(_Overlay):
    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(420, 300)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        head = QLabel("AUDIO DEVICES")
        head.setStyleSheet(f"color:{C.PRI}; font-size:12px; letter-spacing:3px;")
        layout.addWidget(head)

        from core import audio_devices

        self.input_box = QComboBox()
        self.output_box = QComboBox()
        self.input_box.addItems(audio_devices.list_devices("input"))
        self.output_box.addItems(audio_devices.list_devices("output"))
        self.input_box.setCurrentText(cfg.get_input_device() or audio_devices.DEFAULT_LABEL)
        self.output_box.setCurrentText(cfg.get_output_device() or audio_devices.DEFAULT_LABEL)
        style = (
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER}; padding:7px;"
        )
        for label, box in (("MICROPHONE", self.input_box), ("SPEAKERS", self.output_box)):
            lbl = QLabel(label)
            lbl.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;")
            box.setStyleSheet(style)
            layout.addWidget(lbl)
            layout.addWidget(box)
        layout.addStretch(1)
        row = QHBoxLayout()
        cancel = QPushButton("CANCEL")
        cancel.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER}; padding:7px 14px;"
        )
        cancel.clicked.connect(self.hide)
        apply = QPushButton("APPLY")
        apply.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER_B}; padding:7px 16px;"
        )
        apply.clicked.connect(self._apply)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(apply)
        layout.addLayout(row)

    def _apply(self):
        from core import audio_devices

        inp = self.input_box.currentText()
        out = self.output_box.currentText()
        cfg.save_input_device("" if inp == audio_devices.DEFAULT_LABEL else inp)
        cfg.save_output_device("" if out == audio_devices.DEFAULT_LABEL else out)
        self.ui.on_audio_device_change()
        self.hide()


class TrustedContactsOverlay(_Overlay):
    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(620, 500)
        self._rows = QWidget()
        self._rows_layout = QVBoxLayout(self._rows)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(6)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        head = QLabel("TRUSTED CONTACTS")
        head.setStyleSheet(f"color:{C.PRI}; font-size:12px; letter-spacing:3px;")
        layout.addWidget(head)

        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:10px;")
        layout.addWidget(self.info)

        top = QHBoxLayout()
        self.global_btn = QPushButton("AUTO-REPLY: ...")
        self.global_btn.clicked.connect(self._toggle_global)
        self.pass_btn = QPushButton("SET PASSWORD")
        self.pass_btn.clicked.connect(self._set_password)
        self.refresh_btn = QPushButton("REFRESH")
        self.refresh_btn.clicked.connect(self.reload)
        for b in (self.global_btn, self.pass_btn, self.refresh_btn):
            b.setStyleSheet(
                f"background:transparent; color:{C.TEXT}; border:1px solid {C.BORDER_B}; padding:6px 10px; font-size:9px;"
            )
            top.addWidget(b)
        top.addStretch(1)
        layout.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("border:none; background:transparent;")
        body = QWidget()
        body.setStyleSheet("background:transparent;")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self._rows)
        body_layout.addStretch(1)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        hint = QLabel("Tip: voice se bhi bolo - 'Awais ko trusted me add karo' / 'auto-reply band karo'.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px;")
        layout.addWidget(hint)

        close = QPushButton("CLOSE")
        close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER}; padding:7px 14px;"
        )
        close.clicked.connect(self.hide)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

    def reload(self):
        from core import trust_store

        auto = trust_store.autoreply_settings()
        has_pw = trust_store.has_password()
        self.global_btn.setText(f"AUTO-REPLY: {'ON' if auto.get('enabled') else 'OFF'}")
        self.pass_btn.setText("CHANGE PASSWORD" if has_pw else "SET PASSWORD")
        self.info.setText(
            ("Password: set. " if has_pw else "Password: NOT set (pehli trust par set hoga). ")
            + f"Global auto-reply: {'ON' if auto.get('enabled') else 'OFF'}. "
            + "Trusted contacts ko message bina CONFIRM jata hai."
        )

        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        rows = trust_store.list_trusted()
        if not rows:
            empty = QLabel(
                f"Koi trusted contact nahi. {cfg.get_assistant_name()} se bolo: "
                "'is contact ko trusted me add karo'."
            )
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:10px;")
            self._rows_layout.addWidget(empty)
            return

        for row in rows:
            name = str(row.get("receiver") or "?")
            platform = str(row.get("platform") or "whatsapp")
            ar = row.get("autoreply") is not False
            card = QWidget()
            card.setStyleSheet(f"background:{C.PANEL2}; border:1px solid {C.BORDER}; border-radius:4px;")
            h = QHBoxLayout(card)
            h.setContentsMargins(10, 7, 10, 7)
            label = QLabel(
                f"<b>{name}</b>  <span style='color:{C.TEXT_DIM}'>{platform}</span>"
                f"<br><span style='color:{C.TEXT_DIM};font-size:9px'>auto-reply: {'ON' if ar else 'OFF'}</span>"
            )
            label.setStyleSheet(f"color:{C.TEXT}; font-size:10px; border:none;")
            h.addWidget(label, 1)

            tog = QPushButton("AR OFF" if ar else "AR ON")
            tog.setStyleSheet(
                f"background:transparent; color:{C.GREEN if ar else C.RED}; border:1px solid {C.BORDER}; padding:5px 8px; font-size:9px;"
            )
            tog.clicked.connect(lambda _=False, n=name, v=(not ar): self._toggle_contact(n, v))
            h.addWidget(tog)

            rm = QPushButton("REMOVE")
            rm.setStyleSheet(
                f"background:transparent; color:{C.RED}; border:1px solid {C.BORDER}; padding:5px 8px; font-size:9px;"
            )
            rm.clicked.connect(lambda _=False, n=name: self._remove_contact(n))
            h.addWidget(rm)
            self._rows_layout.addWidget(card)

    def _toggle_global(self):
        from core import trust_store
        cur = trust_store.autoreply_settings().get("enabled", True)
        trust_store.set_autoreply(not cur)
        self.reload()

    def _toggle_contact(self, name: str, enabled: bool):
        from core import trust_store
        trust_store.set_contact_autoreply(name, enabled)
        self.reload()

    def _remove_contact(self, name: str):
        from core import trust_store
        trust_store.remove(name)
        self.reload()

    def _set_password(self):
        from core import trust_store
        if trust_store.has_password():
            current, ok = QInputDialog.getText(
                self, "Change password", "Current password:", QLineEdit.EchoMode.Password
            )
            if not ok:
                return
            new, ok = QInputDialog.getText(
                self, "Change password", "New password (4+ chars):", QLineEdit.EchoMode.Password
            )
            if not ok:
                return
            ok2, msg = trust_store.set_password(new, current)
        else:
            new, ok = QInputDialog.getText(
                self, "Set password", "New password (4+ chars):", QLineEdit.EchoMode.Password
            )
            if not ok:
                return
            ok2, msg = trust_store.set_password(new)
        QMessageBox.information(self, "Trusted contacts", msg)
        self.reload()


class PluginOverlay(_Overlay):
    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(560, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        head = QLabel("PLUGINS")
        head.setStyleSheet(f"color:{C.PRI}; font-size:12px; letter-spacing:3px;")
        layout.addWidget(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("border:none; background:transparent;")
        body = QWidget()
        body.setStyleSheet("background:transparent;")
        body_layout = QVBoxLayout(body)
        body_layout.setSpacing(6)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)

        plugins = []
        with contextlib.suppress(Exception):
            plugins = self.ui.get_plugins() if callable(self.ui.get_plugins) else []
        if not plugins:
            empty = QLabel("No plugins found. Drop a .py file into plugins/.")
            empty.setStyleSheet(f"color:{C.TEXT_DIM};")
            body_layout.addWidget(empty)
        for plugin in plugins:
            row = QWidget()
            row.setStyleSheet(f"background:{C.PANEL2}; border:1px solid {C.BORDER}; border-radius:4px;")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(10, 7, 10, 7)
            label = QLabel(
                f"<b>{plugin.get('name')}</b> — {plugin.get('description', '')[:90]}"
                f"<br><span style='color:{C.TEXT_DIM};font-size:9px'>{plugin.get('file')}</span>"
            )
            label.setWordWrap(True)
            label.setStyleSheet(f"color:{C.TEXT}; font-size:10px; border:none;")
            state = QLabel("ACTIVE" if plugin.get("valid") else "ERROR")
            state.setStyleSheet(
                f"color:{C.GREEN if plugin.get('valid') else C.RED}; font-size:9px; border:none;"
            )
            row_layout.addWidget(label, 1)
            row_layout.addWidget(state)
            body_layout.addWidget(row)
        body_layout.addStretch(1)
        close = QPushButton("CLOSE")
        close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER}; padding:7px 14px;"
        )
        close.clicked.connect(self.hide)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)


# ── Toolkit overlay ──────────────────────────────────────────────────────────

_TOOL_GROUPS: list[tuple[str, set[str]]] = [
    (
        "CORE MEMORY",
        {
            "save_memory", "save_note", "list_notes", "delete_note",
            "recall_memory", "brain", "conversation", "undo",
        },
    ),
    (
        "VISION & SCREEN",
        {"screen_process", "close_camera", "look_at_screen", "screenshot_diff", "system_status"},
    ),
    (
        "WEB & RESEARCH",
        {
            "web_search", "browser_control", "weather_report", "flight_finder",
            "website_audit", "api_verify", "background_monitor", "manage_monitor",
        },
    ),
    (
        "FILES & CODE",
        {
            "file_reader", "file_manager", "code_helper", "run_tests", "dev_agent",
            "project_plan", "project_build", "project_fix", "project_verify",
        },
    ),
    (
        "COMMUNICATION",
        {"send_message", "gmail", "whatsapp_contact", "whatsapp_summary", "reminder"},
    ),
    (
        "BUSINESS / CRM",
        {
            "business_client", "business_draft", "business_send_draft", "business_save",
            "business_inbox", "business_followup", "business_export",
        },
    ),
    (
        "COMPUTER & SYSTEM",
        {
            "open_app", "computer_control", "computer_settings", "game_updater",
            "bots", "proactive", "safety", "shutdown_stonica", "system_monitor",
        },
    ),
]

_TOOL_IMPORTANT = {
    "save_memory", "recall_memory", "brain", "web_search", "browser_control",
    "look_at_screen", "file_reader", "file_manager", "code_helper", "gmail",
    "send_message", "whatsapp_summary", "business_inbox", "reminder",
    "open_app", "computer_control", "system_status",
}


def _tool_group_for(name: str) -> str:
    if name.startswith("mcp__"):
        return "MCP BRIDGES"
    for group, names in _TOOL_GROUPS:
        if name in names:
            return group
    return "OTHER TOOLS"


def _tool_group_rank(group: str) -> int:
    order = [name for name, _ in _TOOL_GROUPS] + ["MCP BRIDGES", "OTHER TOOLS"]
    return order.index(group) if group in order else len(order)


class ToolsOverlay(_Overlay):
    """Searchable capability catalogue — the Stonica equivalent of the
    reference HUD's agent cards and tool chips."""

    def __init__(self, ui: "StonicaUI", parent=None):
        super().__init__(parent)
        self.ui = ui
        self.setFixedSize(640, 580)
        self._rows: list[tuple[QWidget, str]] = []
        self._headers: list[tuple[QWidget, list[tuple[QWidget, str]]]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(9)

        head_row = QHBoxLayout()
        head = QLabel("TOOLKIT")
        head.setStyleSheet(f"color:{C.PRI}; font-size:13px; letter-spacing:4px;")
        head_row.addWidget(head)
        head_row.addStretch(1)
        self.count = QLabel("")
        self.count.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:2px;"
        )
        head_row.addWidget(self.count)
        layout.addLayout(head_row)

        sub = QLabel(
            f"Har capability jo {cfg.get_assistant_name()} live session me available hai. ● = core tool."
        )
        sub.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px;")
        layout.addWidget(sub)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search tools — gmail, files, code, screen…")
        self.search.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:1px solid {C.BORDER};"
            f"padding:8px 10px; border-radius:4px; font-size:11px;"
        )
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("border:none; background:transparent;")
        self.body = QWidget()
        self.body.setStyleSheet("background:transparent;")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(4)
        scroll.setWidget(self.body)
        self.scroll = scroll
        layout.addWidget(scroll, 1)

        close = QPushButton("CLOSE")
        close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:1px solid {C.BORDER};"
            f"padding:7px 14px;"
        )
        close.clicked.connect(self.hide)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)

        self.refresh()

    def showEvent(self, event):  # noqa: N802
        self.refresh()
        super().showEvent(event)

    def _clear(self):
        self._rows = []
        self._headers = []
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def refresh(self):
        self._clear()
        tools: list[dict] = []
        with contextlib.suppress(Exception):
            tools = self.ui.get_tools() if callable(self.ui.get_tools) else []

        grouped: dict[str, list[dict]] = {}
        for tool in tools:
            name = str(tool.get("name") or "").strip()
            if not name:
                continue
            grouped.setdefault(_tool_group_for(name), []).append(tool)

        online = sum(1 for tool in tools if tool.get("valid", True))
        self.count.setText(f"{online} ONLINE  /  {len(tools)} TOTAL")

        if not tools:
            empty = QLabel("No tools reported yet — the session is still booting.")
            empty.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:10px;")
            self.body_layout.addWidget(empty)
            self.body_layout.addStretch(1)
            return

        for group in sorted(grouped, key=_tool_group_rank):
            records = sorted(
                grouped[group], key=lambda t: (not t.get("valid", True), str(t.get("name")))
            )
            header = QLabel(f"{group}   ·   {len(records)}")
            header.setStyleSheet(
                f"color:{C.TEXT_DIM}; font-size:8px; letter-spacing:3px;"
                f"border:none; padding-top:8px;"
            )
            self.body_layout.addWidget(header)
            section_rows: list[tuple[QWidget, str]] = []
            for tool in records:
                row, haystack = self._make_row(tool)
                self.body_layout.addWidget(row)
                self._rows.append((row, haystack))
                section_rows.append((row, haystack))
            self._headers.append((header, section_rows))
        self.body_layout.addStretch(1)
        self._filter(self.search.text())

    def _make_row(self, tool: dict) -> tuple[QWidget, str]:
        name = str(tool.get("name") or "")
        desc = str(tool.get("description") or "").strip().replace("\n", " ")
        valid = bool(tool.get("valid", True))
        important = name in _TOOL_IMPORTANT
        shown = name.upper() if not name.startswith("mcp__") else (
            name.replace("mcp__", "").replace("__", " · ").upper()
        )

        row = QWidget()
        row.setStyleSheet(
            f"background:{C.PANEL2}; border:1px solid {C.BORDER}; border-radius:4px;"
        )
        outer = QVBoxLayout(row)
        outer.setContentsMargins(10, 6, 10, 7)
        outer.setSpacing(2)

        top = QHBoxLayout()
        top.setSpacing(8)
        name_label = QLabel(("● " if important else "") + shown)
        name_label.setStyleSheet(
            f"color:{C.PRI if important else C.TEXT_MED}; font-size:10px;"
            f"letter-spacing:1px; border:none;"
        )
        top.addWidget(name_label, 1)
        kind = str(tool.get("kind") or "").upper()
        if kind in ("MCP", "PLUGIN"):
            kind_label = QLabel(kind)
            kind_label.setStyleSheet(
                f"color:{C.ACC2 if kind == 'MCP' else C.ACC}; font-size:8px;"
                f"letter-spacing:1px; border:none; padding-right:6px;"
            )
            top.addWidget(kind_label)
        state = QLabel("ACTIVE" if valid else "ERROR")
        state.setStyleSheet(
            f"color:{C.GREEN if valid else C.RED}; font-size:8px;"
            f"letter-spacing:1px; border:none;"
        )
        top.addWidget(state)
        outer.addLayout(top)

        if desc:
            body = QLabel(desc[:180] + ("…" if len(desc) > 180 else ""))
            body.setWordWrap(True)
            body.setStyleSheet(
                f"color:{C.TEXT_DIM}; font-size:9px; border:none;"
            )
            outer.addWidget(body)

        haystack = f"{name} {desc} {kind}".lower()
        return row, haystack

    def _filter(self, text: str):
        needle = (text or "").strip().lower()
        for header, rows in self._headers:
            header_visible = False
            for row, haystack in rows:
                match = not needle or needle in haystack
                row.setVisible(match)
                header_visible = header_visible or match
            header.setVisible(header_visible)


# ── Main window ──────────────────────────────────────────────────────────────


class CommandInput(QLineEdit):
    """Command field with a walking dotted border while it has the caret.

    Hover shows a faint dotted frame; focus (the blinking caret) makes it
    brighter and animates the dashes, matching the uploader's HUD styling.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = False
        self._phase = 0.0
        self.setMouseTracking(True)
        self._timer = QTimer(self)
        self._timer.setInterval(55)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self._phase = (self._phase + 1.0) % 12.0
        self.update()

    def _sync(self):
        if self.hasFocus() or self._hover:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def enterEvent(self, event):  # noqa: N802
        self._hover = True
        self._sync()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._hover = False
        self._sync()
        super().leaveEvent(event)

    def focusInEvent(self, event):  # noqa: N802
        super().focusInEvent(event)
        self._sync()

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self._sync()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)

        # Base hairline so the field still has an edge at rest.
        p.setPen(QPen(qcol(C.BORDER_B, 255), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 4, 4)

        focused = self.hasFocus()
        if not (focused or self._hover):
            p.end()
            return

        accent = C.PRI
        if focused:
            # Soft halo, then an animated dotted frame around the caret field.
            for glow_width, glow_alpha in ((4.2, 14), (2.6, 26)):
                p.setPen(QPen(qcol(accent, glow_alpha), glow_width))
                p.drawRoundedRect(rect, 4, 4)
            pen = QPen(qcol(accent, 235), 1.6)
            pen.setDashPattern([2.6, 3.4])
            pen.setDashOffset(self._phase)
        else:
            pen = QPen(qcol(accent, 120), 1.2)
            pen.setDashPattern([2.2, 4.0])
            pen.setDashOffset(self._phase * 0.5)
        pen.setStyle(Qt.PenStyle.CustomDashLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawRoundedRect(rect, 4, 4)
        p.end()


class PulseDot(QWidget):
    """Small glowing status dot that pulses like a tactical HUD badge."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.color = C.PRI
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    def set_color(self, color: str) -> None:
        if color != self.color:
            self.color = color
            self.update()

    def _tick(self):
        if not self.isVisible():
            return
        self._phase = (self._phase + 0.07) % math.tau
        self.update()

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        pulse = 0.5 + 0.5 * math.sin(self._phase)
        scale = 0.85 + 0.15 * pulse
        glow = QRadialGradient(QPointF(cx, cy), 8.0 * scale)
        glow.setColorAt(0.0, qcol(self.color, int(150 + 80 * pulse)))
        glow.setColorAt(0.45, qcol(self.color, int(50 + 40 * pulse)))
        glow.setColorAt(1.0, qcol(self.color, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), 8.0 * scale, 8.0 * scale)
        p.setBrush(QBrush(qcol(self.color, int(210 + 45 * pulse))))
        p.drawEllipse(QPointF(cx, cy), 3.5 * scale, 3.5 * scale)
        p.end()


class FileDropZone(QWidget):
    """Prominent drop target with an animated marching-dash border.

    Everything is painted directly so the dotted frame, corner brackets and
    upload glyph stay crisp on any DPI and match the surrounding HUD.
    """

    file_selected = pyqtSignal(str)
    file_cleared = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMinimumHeight(118)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Drop any file here, or click to browse")
        self._hover = False
        self._mouse = False
        self._dash = 0.0
        self.current_file = ""
        self._filename = ""
        self._reading = False
        self._error = ""
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._animate)
        self._timer.start(50)

        self.close_btn = QToolButton(self)
        self.close_btn.setText("×")
        self.close_btn.setToolTip("Remove this file")
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.setStyleSheet(
            f"QToolButton {{ background:{C.PANEL2}; color:{C.TEXT_MED};"
            f" border:1px solid {C.BORDER_B}; border-radius:10px;"
            f" font-size:14px; font-weight:600; padding:0px; }}"
            f"QToolButton:hover {{ color:{C.RED}; border-color:{C.RED};"
            f" background:{C.PANEL}; }}"
        )
        self.close_btn.clicked.connect(self.clear_file)
        self.close_btn.hide()

    def _animate(self):
        if not self.isVisible():
            return
        # Advance the dash offset forever, so the border slowly walks around.
        self._dash = (self._dash + 1.1) % 12.0
        self.update()

    def _accent(self) -> str:
        if self._error:
            return C.RED
        if self._reading and self.current_file:
            return C.PRI
        return C.GREEN if self.current_file else C.PRI

    def enterEvent(self, event):  # noqa: N802
        self._mouse = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._mouse = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        accent = self._accent()
        hot = self._hover or self._mouse

        # ── tinted background ──────────────────────────────────────────────
        wash = QRadialGradient(rect.center(), max(rect.width(), rect.height()) * 0.9)
        wash.setColorAt(0.0, qcol(accent, 62 if hot else 16))
        wash.setColorAt(1.0, qcol(C.PANEL2 if hot else C.PANEL, 255))
        path = QPainterPath()
        path.addRoundedRect(rect, 7, 7)
        p.fillPath(path, QBrush(wash))

        # ── animated dotted border ─────────────────────────────────────────
        border = QPen(qcol(accent, 245 if hot else 170), 1.9 if hot else 1.6)
        border.setStyle(Qt.PenStyle.CustomDashLine)
        border.setDashPattern([3.0, 3.0])
        border.setDashOffset(self._dash)
        border.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(border)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 7, 7)

        # ── HUD corner brackets ────────────────────────────────────────────
        p.setPen(QPen(qcol(accent, 220), 1.6))
        inset, arm = 5.0, 9.0
        left, top = rect.left() + inset, rect.top() + inset
        right, bottom = rect.right() - inset, rect.bottom() - inset
        for x, y, dx, dy in (
            (left, top, 1, 1),
            (right, top, -1, 1),
            (left, bottom, 1, -1),
            (right, bottom, -1, -1),
        ):
            p.drawLine(QPointF(x, y), QPointF(x + dx * arm, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy * arm))

        cx = rect.center().x()
        cy = rect.top() + 28.0

        # ── upload / ready glyph ───────────────────────────────────────────
        p.setPen(
            QPen(
                qcol(accent, 245),
                1.8,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        if self._error:
            p.drawLine(QPointF(cx - 6.0, cy - 8.0), QPointF(cx + 6.0, cy + 4.0))
            p.drawLine(QPointF(cx + 6.0, cy - 8.0), QPointF(cx - 6.0, cy + 4.0))
        elif self.current_file:
            p.drawLine(QPointF(cx - 7.0, cy - 1.0), QPointF(cx - 2.0, cy + 4.0))
            p.drawLine(QPointF(cx - 2.0, cy + 4.0), QPointF(cx + 8.0, cy - 6.0))
        else:
            p.drawLine(QPointF(cx, cy + 2.0), QPointF(cx, cy - 8.0))
            p.drawLine(QPointF(cx, cy - 8.0), QPointF(cx - 4.5, cy - 3.5))
            p.drawLine(QPointF(cx, cy - 8.0), QPointF(cx + 4.5, cy - 3.5))
            p.drawLine(QPointF(cx - 8.0, cy + 3.0), QPointF(cx - 8.0, cy + 7.0))
            p.drawLine(QPointF(cx - 8.0, cy + 7.0), QPointF(cx + 8.0, cy + 7.0))
            p.drawLine(QPointF(cx + 8.0, cy + 7.0), QPointF(cx + 8.0, cy + 3.0))

        clip = rect.adjusted(8, 0, -8, 0)

        if self.current_file and self._reading:
            title = "READING FILE…"
        elif self._error:
            title = "READ FAILED"
        else:
            title = "FILE READY" if self.current_file else "DROP FILE HERE"

        title_font = QFont("Segoe UI")
        title_font.setPixelSize(10)
        title_font.setWeight(QFont.Weight.DemiBold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.6)
        p.setFont(title_font)
        p.setPen(qcol(accent, 245 if hot else 220))
        p.drawText(
            QRectF(clip.left(), rect.top() + 45.0, clip.width(), 16.0),
            Qt.AlignmentFlag.AlignCenter,
            title,
        )

        body_font = QFont("Segoe UI")
        body_font.setPixelSize(9)
        p.setFont(body_font)
        p.setPen(qcol(C.TEXT_MED if self.current_file else C.TEXT_DIM, 235))
        body_text = self._filename if self.current_file else "or click to browse"
        metrics = QFontMetricsF(body_font)
        body_text = metrics.elidedText(body_text, Qt.TextElideMode.ElideMiddle, clip.width())
        p.drawText(
            QRectF(clip.left(), rect.top() + 63.0, clip.width(), 14.0),
            Qt.AlignmentFlag.AlignCenter,
            body_text,
        )

        hint_font = QFont("Segoe UI")
        hint_font.setPixelSize(8)
        hint_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.8)
        p.setFont(hint_font)
        p.setPen(qcol(C.TEXT_DIM, 175))
        if self.current_file:
            hints = ["click to replace  ·  × to remove"]
        else:
            hints = ["TXT · PDF · DOC · PNG · JPEG", "XLS · XLSX · PPT · CSV · ZIP"]
        for index, hint in enumerate(hints):
            p.drawText(
                QRectF(clip.left(), rect.top() + 80.0 + index * 12.0, clip.width(), 12.0),
                Qt.AlignmentFlag.AlignCenter,
                hint,
            )
        p.end()

    def dragEnterEvent(self, event: QDragEnterEvent):  # noqa: N802
        if event.mimeData().hasUrls():
            self._hover = True
            self.update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):  # noqa: N802
        self._hover = False
        self.update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent):  # noqa: N802
        self._hover = False
        self.update()
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path:
                self.set_file(path)
                self.file_selected.emit(path)
                break

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Select file",
                "",
                "Supported files (*.txt *.pdf *.doc *.docx *.png *.jpg *.jpeg "
                "*.xls *.xlsx *.ppt *.pptx *.csv *.zip);;All files (*)",
            )
            if path:
                self.set_file(path)
                self.file_selected.emit(path)
        super().mousePressEvent(event)

    def resizeEvent(self, event):  # noqa: N802
        self.close_btn.move(max(4, self.width() - 28), 8)
        super().resizeEvent(event)

    def set_file(self, path: str):
        self.current_file = path
        self._filename = Path(path).name
        self._reading = False
        self._error = ""
        self.close_btn.move(max(4, self.width() - 28), 8)
        self.close_btn.show()
        self.setToolTip(f"{self._filename}\nClick to replace, or use × to remove")
        self.update()

    def set_reading(self, reading: bool):
        self._reading = bool(reading) and bool(self.current_file)
        if self._reading:
            self._error = ""
        self.update()

    def set_error(self, message: str):
        self._reading = False
        self._error = (message or "unreadable").strip()
        self.setToolTip(f"{self._filename}\n{self._error}\nClick to try another file")
        self.update()

    def clear_file(self):
        if not self.current_file:
            return
        self.current_file = ""
        self._filename = ""
        self._reading = False
        self._error = ""
        self.close_btn.hide()
        self.setToolTip("Drop any file here, or click to browse")
        self.update()
        self.file_cleared.emit()


class CursorReticle(QWidget):
    """A light dotted HUD reticle that follows the mouse."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(84, 84)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._pos = QPointF(-1000.0, -1000.0)
        self._target = QPointF(-1000.0, -1000.0)
        self._phase = 0.0
        self._hot = False
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)
        self.hide()

    # ── tracking ───────────────────────────────────────────────────────────

    def _follow(self):
        parent = self.parentWidget()
        if parent is None:
            return
        local = parent.mapFromGlobal(QCursor.pos())
        if parent.rect().contains(local):
            self._target = QPointF(local)
            if not self.isVisible():
                self._pos = QPointF(local)
                self.show()
            self.raise_()
        elif self.isVisible():
            self.hide()

    def _tick(self):
        if not self.isVisible():
            return
        parent = self.parentWidget()
        if parent is None:
            self.hide()
            return
        local = parent.mapFromGlobal(QCursor.pos())
        if not parent.rect().contains(local):
            self.hide()
            return
        self._target = QPointF(local)
        self._pos += (self._target - self._pos) * 0.45
        self.move(
            int(round(self._pos.x())) - self.width() // 2,
            int(round(self._pos.y())) - self.height() // 2,
        )
        widget = QApplication.widgetAt(QCursor.pos())
        self._hot = bool(
            widget is not None
            and widget.cursor().shape() == Qt.CursorShape.PointingHandCursor
        )
        self._phase = (self._phase + 0.7) % 10.0
        self.update()

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress):
            self._follow()
        return False

    # ── painting ───────────────────────────────────────────────────────────

    def paintEvent(self, _):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        center = QPointF(cx, cy)
        accent = C.TEXT if self._hot else C.PRI
        alpha = 215 if self._hot else 120
        radius = 14.0 if self._hot else 11.0

        # animated dotted ring
        ring = QPen(qcol(accent, alpha), 1.3)
        ring.setStyle(Qt.PenStyle.CustomDashLine)
        ring.setDashPattern([1.4, 2.2])
        ring.setDashOffset(self._phase)
        ring.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(ring)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, radius, radius)

        # rotating outer ticks
        angle = math.radians(self._phase * 12.0)
        p.setPen(
            QPen(
                qcol(accent, max(0, alpha - 45)),
                1.1,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        for i in range(4):
            a = angle + i * math.pi / 2.0
            start, end = radius + 4.0, radius + 8.0
            p.drawLine(
                QPointF(cx + math.cos(a) * start, cy + math.sin(a) * start),
                QPointF(cx + math.cos(a) * end, cy + math.sin(a) * end),
            )

        # faint cardinal crosshair
        p.setPen(QPen(qcol(accent, 90 if self._hot else 42), 1.0))
        for a in (0.0, math.pi / 2.0, math.pi, math.pi * 1.5):
            start, end = radius + 11.0, radius + 18.0
            p.drawLine(
                QPointF(cx + math.cos(a) * start, cy + math.sin(a) * start),
                QPointF(cx + math.cos(a) * end, cy + math.sin(a) * end),
            )

        # centre dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(accent, alpha)))
        p.drawEllipse(center, 1.5, 1.5)
        p.end()


class MainWindow(QMainWindow):
    _NOTES_FILE = Path(__file__).resolve().parent / "data" / "ui_notes.json"

    # Queued signals keep worker threads (tools, audio) off the Qt widgets.
    _log_sig = pyqtSignal(str)
    _content_sig = pyqtSignal(str, str)
    _state_sig = pyqtSignal(str)
    _confirm_sig = pyqtSignal(str, str)
    _confirm_hide_sig = pyqtSignal()
    _wake_install_sig = pyqtSignal(bool, str)
    _file_sig = pyqtSignal(str, str, str)

    def __init__(self):
        super().__init__()
        load_bundled_fonts()
        self.setWindowTitle(cfg.get_assistant_name())
        icon_path = _BRAND_DIR / "stonica.ico"
        if not icon_path.exists():
            icon_path = _BRAND_DIR / "stonica-logo.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setMinimumSize(1000, 640)
        width, height = 1280, 800
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = max(1000, min(width, available.width() - 24))
            height = max(640, min(height, available.height() - 48))
            self.resize(width, height)
            self.move(available.center() - self.rect().center())
        else:
            self.resize(width, height)
        self.setStyleSheet(f"background:{C.BG}; color:{C.TEXT};")

        self.assistant_name = cfg.get_assistant_name()
        self.muted = False
        self._metrics = _SysMetrics()
        self._last_state = "IDLE"
        self.current_file = ""

        # Callbacks the controller assigns.
        self.on_text_command = None
        self.on_interrupt = None
        self.on_voice_change = None
        self.on_audio_device_change = None
        self.on_push_to_talk = None
        self.ptt_hold = None
        self.on_wake_toggle = None
        self.on_wake_manual = None
        self.on_wake_install = None
        self.wake_get_state = None
        self.on_whatsapp_toggle = None
        self.whatsapp_get_state = None
        self.request_say = None
        self.get_plugins = None
        self.get_plugin_settings = None
        self.get_tools = None
        self.on_confirm = None
        self.on_setup_done = None

        self._log_sig.connect(self._apply_log)
        self._content_sig.connect(self._apply_content)
        self._state_sig.connect(self._apply_state)
        self._confirm_sig.connect(self._apply_confirm)
        self._confirm_hide_sig.connect(self._apply_hide_confirm)
        self._wake_install_sig.connect(self._apply_wake_install)
        self._file_sig.connect(self._apply_file_context)
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(1000)

        self.setup_overlay = None
        self.confirm_banner = None

    # ── construction ────────────────────────────────────────────────────────

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(10, 10, 10, 10)
        body.setSpacing(10)
        body.addWidget(self._build_left_panel(), 3)
        body.addWidget(self._build_centre(), 5)
        body.addWidget(self._build_right_panel(), 4)
        outer.addLayout(body, 1)

        outer.addWidget(self._build_footer())

        # Floating cursor reticle, painted above every HUD element but below
        # the modal overlays (which are direct children of the window).
        self.reticle = CursorReticle(root)
        self.reticle.raise_()

    def _build_header(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(48)
        bar.setStyleSheet(
            f"background:rgba(5, 11, 17, 0.92); border-bottom:1px solid {C.BORDER};"
        )
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 0, 10, 0)
        row.setSpacing(6)

        # ── Left: pulse dot + name + status + version + nav ──────────────────
        left = QHBoxLayout()
        left.setSpacing(8)
        left.setContentsMargins(0, 0, 0, 0)

        self.status_dot = PulseDot()
        self.status_dot.setFixedSize(8, 8)
        left.addWidget(self.status_dot)

        self.name_label = QLabel("STONICA")
        self.name_label.setStyleSheet(
            f"color:{C.TEXT}; font-family:'Orbitron','Segoe UI'; font-size:12px;"
            f"letter-spacing:0.2em; font-weight:600;"
        )
        left.addWidget(self.name_label)

        self.status_word = QLabel("// ONLINE")
        self.status_word.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-family:'JetBrains Mono','Consolas';"
            f"font-size:10px; letter-spacing:1px; font-weight:300;"
        )
        left.addWidget(self.status_word)

        self.version_pill = QLabel("v3.1.26")
        self.version_pill.setStyleSheet(
            f"color:{C.PRI}; border:1px solid {C.BORDER}; background:{C.PRI_GHO};"
            f"padding:1px 6px; border-radius:3px; font-size:9px;"
        )
        left.addWidget(self.version_pill)

        left.addSpacing(12)

        for text, tip in (
            ("Feedback", "Open the feedback portal"),
            ("Support", "Open support documentation"),
            ("Explore", "Open the agent hub"),
        ):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"background:transparent; color:{C.TEXT_MED}; border:none;"
                f"font-size:10px; padding:2px 6px; border-radius:3px;"
            )
            if text == "Explore":
                btn.clicked.connect(self._open_tools)
            elif text == "Feedback":
                btn.clicked.connect(
                    lambda: webbrowser.open(
                        "https://github.com/AwaisaA-ai/stonica-assistant/issues"
                    )
                )
            else:
                btn.clicked.connect(
                    lambda: webbrowser.open(
                        "https://github.com/AwaisaA-ai/stonica-assistant#readme"
                    )
                )
            left.addWidget(btn)

        row.addLayout(left)
        row.addStretch(1)

        # ── Right: floating mode, awareness, clock, theme, window controls ──
        right = QHBoxLayout()
        right.setSpacing(8)
        right.setContentsMargins(0, 0, 0, 0)

        # Floating mode pill
        self.float_btn = QPushButton("Floating")
        self.float_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.float_btn.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT_MED}; border:1px solid {C.BORDER};"
            f"padding:3px 8px; border-radius:4px; font-size:9px;"
        )
        self.float_btn.clicked.connect(self._cycle_float_mode)
        right.addWidget(self.float_btn)

        # Awareness switch
        aw_row = QHBoxLayout()
        aw_row.setSpacing(4)
        aw_row.setContentsMargins(0, 0, 0, 0)
        aw_label = QLabel("Awareness")
        aw_label.setStyleSheet(f"color:{C.TEXT_MED}; font-size:9px;")
        aw_row.addWidget(aw_label)
        self.aw_switch = QPushButton()
        self.aw_switch.setCheckable(True)
        self.aw_switch.setFixedSize(28, 16)
        self.aw_switch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aw_switch.setChecked(cfg.get_brief_enabled())
        self.aw_switch.setStyleSheet(
            f"QPushButton {{ background:rgba(255,255,255,0.08); border:1px solid {C.BORDER}; "
            f"border-radius:8px; padding:0px; }}"
            f"QPushButton:checked {{ background:{C.PRI}; border-color:{C.PRI}; }}"
        )
        self.aw_switch.toggled.connect(self._toggle_awareness)
        aw_row.addWidget(self.aw_switch)
        right.addLayout(aw_row)

        # Live clock
        self.clock = QLabel("00:00:00")
        self.clock.setStyleSheet(
            f"color:{C.TEXT_MED}; font-family:'JetBrains Mono','Consolas';"
            f"font-size:10px; letter-spacing:0.5px; padding:0 6px;"
        )
        right.addWidget(self.clock)

        # Theme switcher
        self.theme_btn = QPushButton("CYAN")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER};"
            f"padding:3px 8px; border-radius:4px; font-size:9px;"
        )
        self.theme_btn.clicked.connect(self._cycle_theme)
        right.addWidget(self.theme_btn)

        # Decorative window controls
        wc_row = QHBoxLayout()
        wc_row.setSpacing(2)
        wc_row.setContentsMargins(6, 0, 0, 0)
        wc_line = QFrame()
        wc_line.setFrameShape(QFrame.Shape.VLine)
        wc_line.setStyleSheet(f"color:{C.BORDER};")
        wc_row.addWidget(wc_line)
        for text, tip, slot in (
            ("—", "Minimize", self.showMinimized),
            ("□", "Fullscreen", self._toggle_fullscreen),
            ("×", "Close", self.close),
        ):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(26, 20)
            btn.setStyleSheet(
                f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:11px;"
            )
            btn.clicked.connect(slot)
            wc_row.addWidget(btn)
        right.addLayout(wc_row)

        row.addLayout(right)
        return bar

    def _panel(self, title: str) -> tuple[QWidget, QVBoxLayout]:
        frame = QWidget()
        frame.setStyleSheet(
            f"background:{C.PANEL}; border:1px solid {C.BORDER}; border-radius:6px;"
        )
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)
        label = QLabel(title)
        label.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-size:9px; letter-spacing:3px; border:none;"
        )
        layout.addWidget(label)
        return frame, layout

    def _build_left_panel(self) -> QWidget:
        frame = QWidget()
        frame.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # ── Connected Node Rail ──
        rail = QWidget()
        rail.setStyleSheet("background:transparent;")
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(0, 0, 0, 0)
        rail_layout.setSpacing(4)
        rail_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        node_defs = [
            ("MEMORY", C.PRI, "●", self._open_memory),
            ("SKILLS", C.GREEN, "●", self._open_tools),
            ("CHARACTER", C.RED, "●", self._open_memory),
            ("SETTINGS", C.TEXT_MED, "●", self._open_settings_menu),
            ("AGENT HUB", "#c084fc", "●", self._open_tools),
        ]
        for i, (name, color, glyph, slot) in enumerate(node_defs):
            btn = QPushButton(f"{glyph}  {name}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background:rgba(63,216,240,0.08); color:{color}; "
                f"border:1px solid rgba(63,216,240,0.45); border-radius:6px; "
                f"padding:6px 8px; font-family:'Orbitron','Segoe UI'; font-size:10px; "
                f"letter-spacing:0.16em; text-align:left; }}"
                f"QPushButton:hover {{ filter:brightness(1.18); }}"
            )
            btn.clicked.connect(slot)
            rail_layout.addWidget(btn)

            if i < len(node_defs) - 1:
                line = QLabel("│")
                line.setStyleSheet("color:rgba(63,216,240,0.45); font-size:10px;")
                line.setAlignment(Qt.AlignmentFlag.AlignCenter)
                rail_layout.addWidget(line)

        layout.addWidget(rail)

        # ── System Metrics Strip ──
        metrics_strip = QFrame()
        metrics_strip.setStyleSheet(
            f"background:{C.PANEL}; border:1px solid {C.BORDER}; border-radius:8px;"
        )
        metrics_layout = QGridLayout(metrics_strip)
        metrics_layout.setContentsMargins(10, 6, 10, 6)
        metrics_layout.setHorizontalSpacing(14)
        metrics_layout.setVerticalSpacing(4)

        self.metric_cpu = MetricBar("CPU", C.PRI)
        self.metric_ram = MetricBar("RAM", C.GREEN)
        self.metric_gpu = MetricBar("GPU", C.ACC)
        self.metric_temp = MetricBar("TEMP", C.ACC2)
        for index, metric in enumerate(
            (self.metric_cpu, self.metric_ram, self.metric_gpu, self.metric_temp)
        ):
            metrics_layout.addWidget(metric, index // 2, index % 2)

        layout.addWidget(metrics_strip)

        self.state_label = QLabel("STANDBY")
        self.state_label.setStyleSheet(
            f"color:{C.PRI}; font-family:'Kaushan Script','Segoe Script';"
            f"font-size:13px; letter-spacing:1px; border:none;"
        )
        layout.addWidget(self.state_label)

        # ── Quick actions ──
        quick_label = QLabel("QUICK ACTIONS")
        quick_label.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-size:8px; letter-spacing:2px; border:none;"
        )
        layout.addWidget(quick_label)
        quick_grid = QGridLayout()
        quick_grid.setSpacing(5)
        for index, (text, command) in enumerate(
            (
                ("SCREEN LOOK", "look at my screen and describe it"),
                ("MORNING BRIEF", "give me my morning briefing"),
                ("WHATS NEW", "what's new in the news today"),
                ("CLEAR LOG", "__clear_log__"),
            )
        ):
            btn = QPushButton(text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"background:{C.PANEL2}; color:{C.TEXT_MED}; border:1px solid {C.BORDER};"
                f"padding:6px 5px; font-size:8px; letter-spacing:1px; border-radius:3px;"
            )
            btn.clicked.connect(lambda _=False, c=command: self._quick(c))
            quick_grid.addWidget(btn, index // 2, index % 2)
        layout.addLayout(quick_grid)

        layout.addSpacing(6)
        tool_head = QHBoxLayout()
        tool_head.setSpacing(5)
        tool_label = QLabel("TOOLKIT")
        tool_label.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-size:8px; letter-spacing:2px; border:none;"
        )
        tool_head.addWidget(tool_label)
        tool_head.addStretch(1)
        self.tool_count = QLabel("—")
        self.tool_count.setStyleSheet(
            f"color:{C.GREEN}; font-size:8px; letter-spacing:1px; border:none;"
        )
        tool_head.addWidget(self.tool_count)
        tool_open = QPushButton("VIEW")
        tool_open.setCursor(Qt.CursorShape.PointingHandCursor)
        tool_open.setToolTip("Every capability, grouped and searchable")
        tool_open.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.PRI}; border:1px solid {C.BORDER};"
            f"padding:4px 8px; font-size:8px; letter-spacing:1px; border-radius:3px;"
        )
        tool_open.clicked.connect(self._open_tools)
        tool_head.addWidget(tool_open)
        layout.addLayout(tool_head)

        layout.addSpacing(6)
        upload_label = QLabel("FILE UPLOAD")
        upload_label.setStyleSheet(
            f"color:{C.TEXT_DIM}; font-size:8px; letter-spacing:2px; border:none;"
        )
        layout.addWidget(upload_label)
        self.file_drop = FileDropZone()
        self.file_drop.file_selected.connect(self._on_file_selected)
        self.file_drop.file_cleared.connect(self._on_file_cleared)
        layout.addWidget(self.file_drop)

        layout.addStretch(1)
        self.audio_state = QLabel("MIC / SYSTEM DEFAULT")
        self.audio_state.setWordWrap(True)
        self.audio_state.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:8px; border:none;")
        layout.addWidget(self.audio_state)

        return frame

    def _build_centre(self) -> QWidget:
        frame = QWidget()
        frame.setStyleSheet("background:transparent;")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # ── Core stage (upper) ──
        core_frame = QFrame()
        core_frame.setStyleSheet(
            f"background:{C.BG}; border:1px solid {C.BORDER}; border-radius:10px;"
        )
        core_layout = QVBoxLayout(core_frame)
        core_layout.setContentsMargins(12, 8, 12, 10)
        core_layout.setSpacing(0)

        # Style switcher pills - only the HUD styles that actually exist.
        pill_row = QHBoxLayout()
        pill_row.setContentsMargins(0, 0, 0, 2)
        pill_row.setSpacing(4)
        pill_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.core_pills = []
        for style_name in cfg.HUD_STYLES:
            pill = QPushButton(style_name.upper())
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            pill.setCheckable(True)
            pill.setStyleSheet(
                f"QPushButton {{ background:rgba(255,255,255,0.05); color:{C.TEXT_DIM}; "
                f"border:1px solid {C.BORDER}; border-radius:12px; padding:3px 10px; "
                f"font-family:'JetBrains Mono','Consolas'; font-size:9px; }}"
                f"QPushButton:checked {{ background:{C.PRI_GHO}; color:{C.PRI}; "
                f"border-color:{C.BORDER}; }}"
            )
            pill.clicked.connect(lambda _=False, s=style_name: self._set_core_style(s))
            self.core_pills.append(pill)
            pill_row.addWidget(pill)
        for pill in self.core_pills:
            pill.setChecked(pill.text().lower() == cfg.get_hud_style())
        core_layout.addLayout(pill_row)

        # Canvas area - the existing HUD centrepiece, unchanged.
        self.hud = HudCanvas()
        self.hud.assistant_name = self.assistant_name
        core_layout.addWidget(self.hud, 1)

        layout.addWidget(core_frame, 1)

        # ── Visual Hub (lower) ──
        vh_frame = QFrame()
        vh_frame.setStyleSheet(
            f"background:{C.PANEL}; border:1px solid {C.BORDER}; border-radius:10px;"
        )
        vh_layout = QVBoxLayout(vh_frame)
        vh_layout.setContentsMargins(12, 10, 12, 10)
        vh_layout.setSpacing(8)

        vh_header = QHBoxLayout()
        vh_header.setContentsMargins(0, 0, 0, 0)
        vh_dot = QLabel("●")
        vh_dot.setStyleSheet(f"color:{C.GREEN}; font-size:8px;")
        vh_header.addWidget(vh_dot)
        vh_title = QLabel("VISUAL HUB")
        vh_title.setStyleSheet(
            f"color:{C.TEXT}; font-family:'Orbitron','Segoe UI'; font-size:11px;"
            f"letter-spacing:0.2em; font-weight:600;"
        )
        vh_header.addWidget(vh_title)
        vh_header.addStretch(1)
        vh_status = QLabel("Ready")
        vh_status.setStyleSheet(
            f"color:{C.GREEN}; border:1px solid rgba(75,227,155,0.35); "
            f"background:rgba(75,227,155,0.1); padding:2px 6px; border-radius:3px; font-size:9px;"
        )
        vh_header.addWidget(vh_status)
        vh_layout.addLayout(vh_header)

        vh_tabs = QHBoxLayout()
        vh_tabs.setContentsMargins(0, 0, 0, 0)
        vh_tabs.setSpacing(2)
        vh_tab_bar = QWidget()
        vh_tab_bar.setStyleSheet(
            f"background:rgba(0,0,0,0.3); border:1px solid {C.BORDER}; border-radius:4px; padding:2px;"
        )
        vh_tab_layout = QHBoxLayout(vh_tab_bar)
        vh_tab_layout.setContentsMargins(3, 2, 3, 2)
        vh_tab_layout.setSpacing(2)
        self.vh_tab_web = QPushButton("VisualWeb")
        self.vh_tab_gesture = QPushButton("Gesture")
        for btn in (self.vh_tab_web, self.vh_tab_gesture):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:9px; padding:2px 8px;"
            )
        self.vh_tab_web.clicked.connect(lambda: self._set_vh_tab("web"))
        self.vh_tab_gesture.clicked.connect(lambda: self._set_vh_tab("gesture"))
        vh_tab_layout.addWidget(self.vh_tab_web)
        vh_tab_layout.addWidget(self.vh_tab_gesture)
        vh_tabs.addWidget(vh_tab_bar)
        vh_tabs.addStretch(1)
        vh_layout.addLayout(vh_tabs)

        # Visual Hub body: hologram + prompts
        vh_body = QHBoxLayout()
        vh_body.setContentsMargins(0, 0, 0, 0)
        vh_body.setSpacing(10)

        hologram = HologramWidget()
        vh_body.addWidget(hologram)

        prompts = QVBoxLayout()
        prompts.setContentsMargins(0, 0, 0, 0)
        prompts.setSpacing(4)
        self.vh_title = QLabel("What do you want to see?")
        self.vh_title.setStyleSheet(f"color:{C.TEXT}; font-size:11px; font-weight:600;")
        prompts.addWidget(self.vh_title)
        self.vh_sub = QLabel("Ask out loud. Stonica renders blueprints here as it explains.")
        self.vh_sub.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:9px;")
        self.vh_sub.setWordWrap(True)
        prompts.addWidget(self.vh_sub)

        prompt_defs = [
            ("Draw a SpaceX Starship blueprint", "01"),
            ("Show how a black hole bends light", "02"),
            ("Look inside a fusion reactor", "03"),
            ("Look at my screen", "04"),
        ]
        self.vh_prompt_btns = []
        for text, num in prompt_defs:
            btn = QPushButton(f"{num}  {text}")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{C.TEXT_MED}; "
                f"border:1px solid {C.BORDER}; border-radius:4px; padding:5px 8px; "
                f"font-size:9.5px; text-align:left; }}"
                f"QPushButton:hover {{ background:rgba(255,255,255,0.05); }}"
            )
            btn.clicked.connect(lambda _=False, t=text: self._send_vh_prompt(t))
            self.vh_prompt_btns.append(btn)
            prompts.addWidget(btn)

        # Live output preview
        self.vh_output_box = QFrame()
        self.vh_output_box.setStyleSheet(
            f"background:rgba(4,10,16,0.85); border:1px solid {C.BORDER}; border-radius:6px;"
        )
        out_layout = QVBoxLayout(self.vh_output_box)
        out_layout.setContentsMargins(8, 6, 8, 6)
        out_layout.setSpacing(3)
        out_head = QHBoxLayout()
        out_head.setContentsMargins(0, 0, 0, 0)
        out_title = QLabel("LIVE OUTPUT")
        out_title.setStyleSheet(
            f"color:{C.PRI}; font-family:'JetBrains Mono','Consolas'; font-size:9px; "
            f"letter-spacing:1px; border:none;"
        )
        out_head.addWidget(out_title)
        out_head.addStretch(1)
        out_close = QPushButton("×")
        out_close.setFixedSize(16, 16)
        out_close.setCursor(Qt.CursorShape.PointingHandCursor)
        out_close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:12px;"
        )
        out_close.clicked.connect(self.vh_output_box.hide)
        out_head.addWidget(out_close)
        out_layout.addLayout(out_head)
        self.vh_output = QTextEdit()
        self.vh_output.setReadOnly(True)
        self.vh_output.setFrameShape(QFrame.Shape.NoFrame)
        self.vh_output.setFixedHeight(40)
        self.vh_output.setStyleSheet(
            f"background:transparent; color:{C.TEXT_MED}; border:none; "
            f"font-family:'JetBrains Mono','Consolas'; font-size:9px; padding:0;"
        )
        out_layout.addWidget(self.vh_output)
        self.vh_output_box.hide()
        prompts.addWidget(self.vh_output_box)

        prompts.addStretch(1)
        vh_body.addLayout(prompts, 1)

        vh_layout.addLayout(vh_body)
        vh_frame.setFixedHeight(300)
        layout.addWidget(vh_frame, 0)

        # Content frame (used by show_content/hide_content from actions)
        self.content_frame = QWidget()
        self.content_frame.setStyleSheet(
            f"background:{C.PANEL}; border:1px solid {C.BORDER}; border-radius:6px;"
        )
        content_layout = QVBoxLayout(self.content_frame)
        content_layout.setContentsMargins(14, 10, 14, 10)
        self.content_title = QLabel("")
        self.content_title.setStyleSheet(
            f"color:{C.PRI}; font-size:10px; letter-spacing:2px; border:none;"
        )
        self.content_body = QTextEdit()
        self.content_body.setReadOnly(True)
        self.content_body.setFrameShape(QFrame.Shape.NoFrame)
        self.content_body.setStyleSheet(
            f"background:transparent; color:{C.TEXT}; border:none; font-size:11px;"
        )
        content_layout.addWidget(self.content_title)
        content_layout.addWidget(self.content_body)
        self.content_frame.setFixedHeight(150)
        self.content_frame.hide()
        layout.addWidget(self.content_frame, 0)

        return frame

    def _build_right_panel(self) -> QWidget:
        dock = QFrame()
        dock.setObjectName("rightDock")
        dock.setStyleSheet(
            f"#rightDock {{ background:{C.PANEL}; border:1px solid {C.BORDER}; border-radius:10px; }}"
        )
        layout = QVBoxLayout(dock)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._chat_widgets: list[QWidget] = []
        self._ui_notes: list[dict] = self._load_notes()

        # ── Tabs ──
        tab_bar = QWidget()
        tab_bar.setStyleSheet("background:transparent; border:none;")
        tab_row = QHBoxLayout(tab_bar)
        tab_row.setContentsMargins(14, 8, 10, 0)
        tab_row.setSpacing(0)

        self.tab_voice = QPushButton("VOICE")
        self.tab_notes = QPushButton("NOTES")
        for btn in (self.tab_voice, self.tab_notes):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{C.TEXT_DIM}; "
                f"border:none; border-bottom:2px solid transparent; "
                f"font-family:'Orbitron','Segoe UI'; font-size:10px; letter-spacing:0.2em; "
                f"font-weight:600; padding:0 10px; }}"
                f"QPushButton:hover {{ color:{C.TEXT}; }}"
            )
        self.tab_voice.clicked.connect(lambda: self._set_right_tab("voice"))
        self.tab_notes.clicked.connect(lambda: self._set_right_tab("notes"))
        tab_row.addWidget(self.tab_voice)
        tab_row.addWidget(self.tab_notes)
        tab_row.addStretch(1)
        for text, tip, slot in (
            ("CLR", "Clear conversation", self._clear_conversation),
            ("+", "New note", self._new_note),
        ):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedSize(24, 24)
            btn.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{C.TEXT_DIM}; border:none; "
                f"font-family:'JetBrains Mono','Consolas'; font-size:10px; padding:0; }}"
                f"QPushButton:hover {{ color:{C.PRI}; }}"
            )
            btn.clicked.connect(slot)
            tab_row.addWidget(btn)
        layout.addWidget(tab_bar)

        # ── VOICE tab content ──
        self.voice_panel = QWidget()
        self.voice_panel.setStyleSheet("background:transparent; border:none;")
        voice_layout = QVBoxLayout(self.voice_panel)
        voice_layout.setContentsMargins(0, 0, 0, 0)
        voice_layout.setSpacing(0)

        # Scrollable conversation area
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setStyleSheet("QScrollArea{background:transparent; border:none;}")
        self.chat_scroll.setFrameShape(QFrame.Shape.NoFrame)

        chat_container = QWidget()
        chat_container.setStyleSheet("background:transparent;")
        chat_layout = QVBoxLayout(chat_container)
        chat_layout.setContentsMargins(10, 10, 10, 10)
        chat_layout.setSpacing(8)
        chat_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Welcome state
        self.welcome_state = QWidget()
        self.welcome_state.setStyleSheet("background:transparent;")
        welcome_layout = QVBoxLayout(self.welcome_state)
        welcome_layout.setContentsMargins(0, 0, 0, 0)
        welcome_layout.setSpacing(6)
        welcome_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addStretch(1)

        avatar = QLabel("🎙")
        avatar.setStyleSheet(
            f"color:{C.PRI}; font-size:24px; background:rgba(63,216,240,0.12); "
            f"border-radius:8px; padding:6px; border:1px solid {C.BORDER};"
        )
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setFixedSize(44, 44)
        welcome_layout.addWidget(avatar, alignment=Qt.AlignmentFlag.AlignCenter)

        welcome_title = QLabel("SYSTEM READY")
        welcome_title.setStyleSheet(
            f"color:{C.TEXT}; font-family:'Orbitron','Segoe UI'; font-size:12px;"
            f"letter-spacing:0.2em; font-weight:600;"
        )
        welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addWidget(welcome_title)

        welcome_copy = QLabel(
            "Aapka personal AI assistant. Bataye main kaise madad kar sakta hoon?"
        )
        welcome_copy.setWordWrap(True)
        welcome_copy.setStyleSheet(f"color:{C.TEXT_MED}; font-size:10px; line-height:1.4;")
        welcome_copy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addWidget(welcome_copy)
        welcome_layout.addStretch(1)

        chat_layout.addWidget(self.welcome_state, 1)

        # Conversation messages
        self.chat_messages = QVBoxLayout()
        self.chat_messages.setContentsMargins(0, 0, 0, 0)
        self.chat_messages.setSpacing(6)
        self.chat_messages.setAlignment(Qt.AlignmentFlag.AlignTop)
        chat_wrap = QWidget()
        chat_wrap.setStyleSheet("background:transparent;")
        chat_wrap.setLayout(self.chat_messages)
        self.chat_wrap = chat_wrap
        chat_wrap.hide()
        chat_layout.addWidget(chat_wrap, 1)

        self.chat_scroll.setWidget(chat_container)
        voice_layout.addWidget(self.chat_scroll, 1)

        # File chip bar (hidden by default)
        self.file_chip_bar = QWidget()
        self.file_chip_bar.setStyleSheet("background:transparent;")
        chip_layout = QHBoxLayout(self.file_chip_bar)
        chip_layout.setContentsMargins(10, 0, 10, 6)
        chip_layout.setSpacing(6)
        chip = QFrame()
        chip.setStyleSheet(
            f"border:1px solid {C.BORDER}; background:{C.PRI_GHO}; border-radius:4px;"
        )
        chip_layout_inner = QHBoxLayout(chip)
        chip_layout_inner.setContentsMargins(6, 4, 6, 4)
        chip_layout_inner.setSpacing(6)
        chip_icon = QLabel("📄")
        chip_icon.setStyleSheet(f"color:{C.PRI}; font-size:10px; border:none;")
        chip_layout_inner.addWidget(chip_icon)
        self.file_chip_name = QLabel("notes.pdf")
        self.file_chip_name.setStyleSheet(
            f"color:{C.PRI}; font-family:'JetBrains Mono','Consolas'; font-size:9px; border:none;"
        )
        chip_layout_inner.addWidget(self.file_chip_name)
        chip_close = QPushButton("×")
        chip_close.setFixedSize(16, 16)
        chip_close.setCursor(Qt.CursorShape.PointingHandCursor)
        chip_close.setStyleSheet(
            f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:12px;"
        )
        chip_close.clicked.connect(self._remove_file_chip)
        chip_layout_inner.addWidget(chip_close)
        chip_layout.addWidget(chip)
        self.file_chip_bar.hide()
        voice_layout.addWidget(self.file_chip_bar)

        # Command bar: stop / input / mic / attach / send
        input_row = QHBoxLayout()
        input_row.setContentsMargins(10, 4, 10, 10)
        input_row.setSpacing(5)

        self.stop_btn = QPushButton("■")
        self.stop_btn.setFixedSize(30, 34)
        self.stop_btn.setToolTip(f"Stop the answer ({self.assistant_name} stops speaking)")
        self.stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_btn.setStyleSheet(
            f"QPushButton {{ background:{C.PANEL2}; color:{C.RED};"
            f" border:1px solid {C.BORDER_B}; border-radius:6px; font-size:11px; }}"
            f"QPushButton:hover {{ border-color:{C.RED}; background:{C.PANEL}; }}"
            f"QPushButton:disabled {{ color:{C.TEXT_DIM}; border-color:{C.BORDER}; }}"
        )
        self.stop_btn.clicked.connect(self._stop_response)
        self.stop_btn.setEnabled(False)
        input_row.addWidget(self.stop_btn)

        self.chat_input = CommandInput()
        self.chat_input.setPlaceholderText("Type to Stonica Voice…")
        self.chat_input.setStyleSheet(
            f"background:rgba(6,13,20,0.92); color:{C.TEXT}; border:none;"
            f"padding:8px 10px; border-radius:4px; font-size:11px;"
            f"selection-background-color:{C.PRI_GHO}; selection-color:{C.TEXT};"
        )
        self.chat_input.returnPressed.connect(self._send)
        input_row.addWidget(self.chat_input, 1)

        self.mic_btn = QPushButton("◉")
        self.mic_btn.setFixedSize(30, 34)
        self.mic_btn.setToolTip("Mute / unmute the microphone")
        self.mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mic_btn.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.PRI}; border:1px solid {C.BORDER_B};"
            f"border-radius:6px; font-size:14px;"
        )
        self.mic_btn.clicked.connect(self._toggle_mute)
        input_row.addWidget(self.mic_btn)

        attach_btn = QPushButton("📎")
        attach_btn.setFixedSize(30, 34)
        attach_btn.setToolTip("Attach a file")
        attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        attach_btn.setStyleSheet(
            f"background:transparent; color:{C.TEXT_MED}; border:1px solid {C.BORDER};"
            f"border-radius:6px; font-size:11px;"
        )
        attach_btn.clicked.connect(self._attach_file)
        input_row.addWidget(attach_btn)

        send_btn = QPushButton("→")
        send_btn.setFixedSize(30, 34)
        send_btn.setToolTip("Send")
        send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        send_btn.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER_B}; "
            f"border-radius:6px; font-size:12px; font-weight:600;"
        )
        send_btn.clicked.connect(self._send)
        input_row.addWidget(send_btn)

        voice_layout.addLayout(input_row)
        layout.addWidget(self.voice_panel, 1)

        # ── NOTES tab content ──
        self.notes_panel = QWidget()
        self.notes_panel.setStyleSheet("background:transparent; border:none;")
        self.notes_panel.hide()
        notes_layout = QVBoxLayout(self.notes_panel)
        notes_layout.setContentsMargins(10, 10, 10, 10)
        notes_layout.setSpacing(6)

        note_input_row = QHBoxLayout()
        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText("Write a quick note…")
        self.note_input.setStyleSheet(
            f"background:rgba(6,13,20,0.9); color:{C.TEXT}; border:1px solid {C.BORDER}; "
            f"border-radius:6px; padding:8px 12px; font-size:10px;"
        )
        self.note_input.returnPressed.connect(self._add_note)
        note_input_row.addWidget(self.note_input, 1)
        note_add = QPushButton("Add")
        note_add.setCursor(Qt.CursorShape.PointingHandCursor)
        note_add.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:1px solid {C.BORDER}; "
            f"border-radius:6px; padding:8px 14px; font-size:10px; font-weight:600;"
        )
        note_add.clicked.connect(self._add_note)
        note_input_row.addWidget(note_add)
        notes_layout.addLayout(note_input_row)

        self.notes_list = QVBoxLayout()
        self.notes_list.setContentsMargins(0, 0, 0, 0)
        self.notes_list.setSpacing(4)
        self.notes_list.setAlignment(Qt.AlignmentFlag.AlignTop)
        notes_layout.addLayout(self.notes_list, 1)
        layout.addWidget(self.notes_panel, 1)

        # Full activity log: kept for callers/debugging, not shown (the dock
        # shows the conversation; every line still lands here).
        self.log = LogWidget()
        self.log.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.TEXT}; border:none;"
            f"font-family:'Consolas','Cascadia Mono',monospace; font-size:10px; padding:8px;"
        )
        self.log.hide()
        layout.addWidget(self.log)

        self._set_right_tab("voice")
        self._render_notes()
        return dock

    def _build_footer(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(34)
        bar.setStyleSheet(f"background:rgba(5, 11, 17, 0.94); border-top:1px solid {C.BORDER};")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(4)

        self.wake_btn = QPushButton("WAKE WORD")
        self.ptt_btn = QPushButton("PUSH-TO-TALK")
        self.brief_btn = QPushButton("BRIEFING")
        self.auto_btn = QPushButton("AUTOSTART")
        self.whatsapp_btn = QPushButton("WHATSAPP")
        self.tools_btn = QPushButton("TOOLKIT")
        self._footer_btns = [
            self.wake_btn, self.ptt_btn, self.brief_btn,
            self.auto_btn, self.whatsapp_btn, self.tools_btn,
        ]
        for btn in self._footer_btns:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setCheckable(True)
            btn.setStyleSheet(
                f"QPushButton {{ background:transparent; color:{C.TEXT_DIM}; "
                f"border:1px solid {C.BORDER}; border-radius:12px; padding:3px 10px; "
                f"font-size:8px; letter-spacing:1px; }}"
                f"QPushButton:checked {{ background:{C.PRI_GHO}; color:{C.PRI}; "
                f"border-color:{C.BORDER}; }}"
            )
            row.addWidget(btn)
        row.addStretch(1)
        self.footer_hint = QLabel("Ctrl+Space · push-to-talk      Ctrl+M · mute")
        self.footer_hint.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:8px;")
        row.addWidget(self.footer_hint)

        self.wake_btn.clicked.connect(self._toggle_wake)
        self.ptt_btn.clicked.connect(self._toggle_ptt)
        self.brief_btn.clicked.connect(self._toggle_brief)
        self.auto_btn.clicked.connect(self._toggle_autostart)
        self.whatsapp_btn.clicked.connect(self._toggle_whatsapp)
        self.tools_btn.clicked.connect(self._open_tools)
        self._refresh_toggles()
        return bar

    def _cycle_float_mode(self):
        modes = ["Floating", "Docked", "Overlay"]
        idx = (getattr(self, "_float_idx", 0) + 1) % len(modes)
        self._float_idx = idx
        mode = modes[idx]
        self.float_btn.setText(mode)
        on_top = mode in ("Floating", "Overlay")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
        if mode == "Overlay":
            self.showFullScreen()
        else:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.show()
        self.write_log(f"SYS: Window mode set to {mode}.")

    def _toggle_awareness(self, checked: bool):
        cfg.save_brief_enabled(bool(checked))
        if getattr(self, "brief_btn", None) is not None:
            self.brief_btn.blockSignals(True)
            self.brief_btn.setChecked(bool(checked))
            self.brief_btn.blockSignals(False)
        self.write_log(f"SYS: Daily awareness {'enabled' if checked else 'disabled'}.")

    def _set_core_style(self, style_name: str):
        style_name = (style_name or "").strip().lower()
        if style_name not in cfg.HUD_STYLES:
            return
        cfg.save_hud_style(style_name)
        self.hud.hud_style = cfg.get_hud_style()
        self.hud.update()
        for pill in self.core_pills:
            pill.setChecked(pill.text().lower() == self.hud.hud_style)
        self.write_log(f"SYS: HUD core style set to {self.hud.hud_style}.")

    def _set_vh_tab(self, tab: str):
        is_web = tab == "web"
        self.vh_tab_web.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:none; font-size:9px; padding:2px 8px; border-radius:3px;"
            if is_web
            else f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:9px; padding:2px 8px;"
        )
        self.vh_tab_gesture.setStyleSheet(
            f"background:{C.PRI_GHO}; color:{C.PRI}; border:none; font-size:9px; padding:2px 8px; border-radius:3px;"
            if not is_web
            else f"background:transparent; color:{C.TEXT_DIM}; border:none; font-size:9px; padding:2px 8px;"
        )
        self.vh_title.setText("What do you want to see?" if is_web else "Hand Gesture Control")
        self.vh_sub.setText(
            "Ask out loud. Stonica renders blueprints here as it explains."
            if is_web
            else "Gesture control is not part of this build yet - VisualWeb prompts still work."
        )

    def _send_vh_prompt(self, text: str):
        if callable(self.on_text_command):
            self.on_text_command(text)
        else:
            self._append_chat_message(
                "system", f"{self.assistant_name} is not connected yet - nothing was sent."
            )

    def _set_right_tab(self, tab: str):
        is_voice = tab == "voice"
        self.voice_panel.setVisible(is_voice)
        self.notes_panel.setVisible(not is_voice)
        voice_color = C.PRI if is_voice else C.TEXT_DIM
        voice_border = C.PRI if is_voice else "transparent"
        notes_color = C.PRI if not is_voice else C.TEXT_DIM
        notes_border = C.PRI if not is_voice else "transparent"
        self.tab_voice.setStyleSheet(
            f"QPushButton {{ background:transparent; color:{voice_color}; "
            f"border:none; border-bottom:2px solid {voice_border}; "
            f"font-family:'Orbitron','Segoe UI'; font-size:10px; letter-spacing:0.2em; "
            f"font-weight:600; padding:0 10px; }}"
        )
        self.tab_notes.setStyleSheet(
            f"QPushButton {{ background:transparent; color:{notes_color}; "
            f"border:none; border-bottom:2px solid {notes_border}; "
            f"font-family:'Orbitron','Segoe UI'; font-size:10px; letter-spacing:0.2em; "
            f"font-weight:600; padding:0 10px; }}"
        )
        if not is_voice:
            self._render_notes()

    def _remove_file_chip(self):
        self.file_chip_bar.hide()
        if getattr(self, "file_drop", None) is not None:
            self.file_drop.clear_file()

    def _attach_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Attach a file",
            "",
            "Supported files (*.txt *.pdf *.doc *.docx *.png *.jpg *.jpeg "
            "*.xls *.xlsx *.ppt *.pptx *.csv *.zip);;All files (*)",
        )
        if path:
            self._on_file_selected(path)

    def _append_chat_message(self, role: str, text: str):
        text = (text or "").strip()
        if not text:
            return
        self.welcome_state.hide()
        self.chat_wrap.show()

        row = QWidget()
        row.setStyleSheet("background:transparent; border:none;")
        row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        col = QVBoxLayout(row)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)

        if role == "system":
            label = QLabel(text)
            label.setWordWrap(True)
            label.setStyleSheet(
                f"color:{C.TEXT_DIM}; font-family:'JetBrains Mono','Consolas'; "
                f"font-size:9px; border:none; padding-left:2px;"
            )
            col.addWidget(label)
        else:
            tag = QLabel("YOU" if role == "user" else self.assistant_name.upper())
            tag.setStyleSheet(
                f"color:{C.TEXT_DIM if role == 'user' else C.PRI}; "
                f"font-family:'JetBrains Mono','Consolas'; font-size:8px; "
                f"letter-spacing:1px; border:none;"
            )
            bubble = QFrame()
            bubble.setMaximumWidth(340)
            bubble.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
            bubble.setStyleSheet(
                f"background:{'rgba(255,255,255,0.06)' if role == 'user' else C.PRI_GHO}; "
                f"border:1px solid {'rgba(255,255,255,0.1)' if role == 'user' else C.BORDER}; "
                f"border-radius:8px;"
            )
            blayout = QVBoxLayout(bubble)
            blayout.setContentsMargins(8, 6, 8, 6)
            label = QLabel(text)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setStyleSheet(
                f"color:{'#ffffff' if role == 'user' else C.TEXT}; font-size:10px; border:none;"
            )
            blayout.addWidget(label)
            if role == "user":
                tag_row = QHBoxLayout()
                tag_row.addStretch(1)
                tag_row.addWidget(tag)
                col.addLayout(tag_row)
                bubble_row = QHBoxLayout()
                bubble_row.addStretch(1)
                bubble_row.addWidget(bubble)
                col.addLayout(bubble_row)
            else:
                col.addWidget(tag)
                bubble_row = QHBoxLayout()
                bubble_row.addWidget(bubble)
                bubble_row.addStretch(1)
                col.addLayout(bubble_row)

        col.addStretch(1)
        self.chat_messages.addWidget(row)
        self._chat_widgets.append(row)
        while len(self._chat_widgets) > 300:
            old = self._chat_widgets.pop(0)
            old.deleteLater()
        bar = self.chat_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _add_note(self):
        text = self.note_input.text().strip()
        if not text:
            return
        self.note_input.clear()
        self._ui_notes.insert(0, {"id": int(time.time() * 1000), "text": text})
        self._save_notes()
        self._render_notes()

    def _delete_note(self, note_id) -> None:
        self._ui_notes = [n for n in self._ui_notes if n.get("id") != note_id]
        self._save_notes()
        self._render_notes()

    def _new_note(self):
        self._set_right_tab("notes")
        self.note_input.setFocus()

    def _render_notes(self):
        if not hasattr(self, "notes_list"):
            return
        while self.notes_list.count():
            item = self.notes_list.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if not self._ui_notes:
            empty = QLabel("No quick notes yet.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"color:{C.TEXT_DIM}; font-size:10px; padding:18px; border:none;")
            self.notes_list.addWidget(empty)
            return
        for note in self._ui_notes:
            card = QFrame()
            card.setStyleSheet(
                f"background:rgba(6,13,20,0.75); border:1px solid {C.BORDER}; border-radius:4px;"
            )
            row = QHBoxLayout(card)
            row.setContentsMargins(8, 6, 6, 6)
            row.setSpacing(6)
            label = QLabel(str(note.get("text") or ""))
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setStyleSheet(f"color:{C.TEXT}; font-size:10px; border:none;")
            row.addWidget(label, 1)
            btn = QPushButton("×")
            btn.setFixedSize(18, 18)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(f"background:transparent; color:{C.RED}; border:none; font-size:12px;")
            btn.clicked.connect(lambda _=False, nid=note.get("id"): self._delete_note(nid))
            row.addWidget(btn)
            self.notes_list.addWidget(card)

    def _load_notes(self) -> list[dict]:
        try:
            data = json.loads(self._NOTES_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
        notes = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict) and str(item.get("text") or "").strip():
                notes.append(
                    {
                        "id": item.get("id") or int(time.time() * 1000),
                        "text": str(item["text"]).strip(),
                    }
                )
        return notes

    def _save_notes(self) -> None:
        try:
            self._NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
            self._NOTES_FILE.write_text(
                json.dumps(self._ui_notes, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as exc:
            self.write_log(f"SYS: notes could not be saved - {exc}")

    def _set_vh_output(self, text: str):
        text = (text or "").strip()
        if not text or getattr(self, "vh_output_box", None) is None:
            return
        self.vh_output.setPlainText(text)
        self.vh_output_box.show()

    def _clear_conversation(self):
        while self.chat_messages.count():
            item = self.chat_messages.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._chat_widgets = []
        self.welcome_state.show()
        self.chat_wrap.hide()
        self.log.clear()
        if getattr(self, "vh_output_box", None) is not None:
            self.vh_output_box.hide()

    def _quick(self, command: str):
        if command == "__clear_log__":
            self._clear_conversation()
            return
        if callable(self.on_text_command):
            self.on_text_command(command)

    def _on_file_selected(self, path: str) -> None:
        self.current_file = path
        self.file_drop.set_file(path)
        if getattr(self, "file_chip_bar", None) is not None:
            self.file_chip_name.setText(Path(path).name)
            self.file_chip_bar.show()
        name = Path(path).name
        self.file_drop.set_reading(True)
        self.write_log(f"FILE: reading {name}…")
        threading.Thread(
            target=self._file_reader_worker, args=(path,), daemon=True
        ).start()

    def _file_reader_worker(self, path: str) -> None:
        text = ""
        error = ""
        try:
            from actions.file_reader import file_reader

            text = str(file_reader({"path": path, "max_chars": 14000}) or "")
        except Exception as exc:  # noqa: BLE001
            error = str(exc) or exc.__class__.__name__
        self._file_sig.emit(path, text, error)

    def _apply_file_context(self, path: str, text: str, error: str) -> None:
        if path != self.current_file:
            return  # A newer file replaced this one while it was being read.
        self.file_drop.set_reading(False)
        name = Path(path).name
        if error:
            self.file_drop.set_error(error)
            self.write_log(f"FILE: could not read {name} — {error}")
            return
        text = (text or "").strip()
        readable = text.startswith(f"{name} (") and "\n\n" in text
        if not readable:
            detail = text.splitlines()[0] if text else "empty file"
            self.file_drop.set_error(detail)
            self.write_log(f"FILE: could not read {name} — {detail}")
            return
        self.write_log(f"FILE: read {name} ({len(text):,} chars)")
        if not callable(self.on_text_command):
            self.write_log(
                f"FILE: {self.assistant_name} is not connected yet — the file stays attached."
            )
            return
        msg = (
            f"[FILE_UPLOADED] path={path} | name={name}\n"
            "The file has already been read for you. Its extracted content is "
            "between the markers below. Use it to answer the user; never ask "
            "them to paste the contents.\n"
            "<<<FILE_CONTENT\n"
            f"{text}\n"
            "FILE_CONTENT>>>\n"
            "Reply with one short line confirming you have the file, unless the "
            "user has already asked something about it."
        )
        self.on_text_command(msg)

    def _on_file_cleared(self) -> None:
        if getattr(self, "file_chip_bar", None) is not None:
            self.file_chip_bar.hide()
        if not self.current_file:
            return
        name = Path(self.current_file).name
        self.current_file = ""
        self.write_log(f"FILE: removed {name}")

    def _send(self):
        text = self.chat_input.text().strip()
        if not text:
            return
        self.chat_input.clear()
        if callable(self.on_text_command):
            self.on_text_command(text)
        else:
            self._append_chat_message(
                "system", f"{self.assistant_name} is not connected yet - nothing was sent."
            )

    def _stop_response(self):
        if callable(self.on_interrupt):
            self.on_interrupt()
        self.write_log("SYS: stopped.")
        self.set_state("LISTENING")

    def _toggle_mute(self):
        self.muted = not self.muted
        self.mic_btn.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.RED if self.muted else C.PRI};"
            f"border:1px solid {C.BORDER_B}; border-radius:4px; font-size:16px;"
        )
        self.set_state("MUTED" if self.muted else "LISTENING")
        self.write_log("SYS: Microphone muted." if self.muted else "SYS: Microphone live.")

    def _toggle_wake(self):
        if not callable(self.on_wake_toggle):
            return
        state = self.wake_get_state() if callable(self.wake_get_state) else {}
        enabled = bool(state.get("enabled"))
        message = self.on_wake_toggle(not enabled)
        self.write_log(f"SYS: {message}")
        self._refresh_toggles()

    def _toggle_ptt(self):
        if callable(self.on_push_to_talk):
            enabled = not cfg.get_push_to_talk_enabled()
            message = self.on_push_to_talk(enabled)
            self.write_log(f"SYS: {message}")
            self._refresh_toggles()

    def _toggle_brief(self):
        enabled = not cfg.get_brief_enabled()
        cfg.save_brief_enabled(enabled)
        if getattr(self, "aw_switch", None) is not None:
            self.aw_switch.blockSignals(True)
            self.aw_switch.setChecked(enabled)
            self.aw_switch.blockSignals(False)
        self._refresh_toggles()

    def _toggle_autostart(self):
        from core import autostart

        if cfg.get_autostart_enabled():
            autostart.disable()
        else:
            autostart.enable()
        self._refresh_toggles()

    def _toggle_whatsapp(self):
        if not callable(self.on_whatsapp_toggle):
            return
        state = self.whatsapp_get_state() if callable(self.whatsapp_get_state) else {}
        message = self.on_whatsapp_toggle(not bool(state.get("enabled")))
        self.write_log(f"SYS: {message}")
        self._refresh_toggles()

    def _refresh_toggles(self):
        state = {}
        with contextlib.suppress(Exception):
            state = self.wake_get_state() if callable(self.wake_get_state) else {}
        self.wake_btn.setChecked(bool(state.get("enabled")))
        self.ptt_btn.setChecked(cfg.get_push_to_talk_enabled())
        self.brief_btn.setChecked(cfg.get_brief_enabled())
        self.auto_btn.setChecked(cfg.get_autostart_enabled())
        wa = {}
        with contextlib.suppress(Exception):
            wa = self.whatsapp_get_state() if callable(self.whatsapp_get_state) else {}
        self.whatsapp_btn.setChecked(bool(wa.get("enabled")))
        if getattr(self, "aw_switch", None) is not None:
            self.aw_switch.blockSignals(True)
            self.aw_switch.setChecked(cfg.get_brief_enabled())
            self.aw_switch.blockSignals(False)

    def _open_settings_menu(self):
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background:{C.PANEL}; color:{C.TEXT}; border:1px solid {C.BORDER_B}; }}"
            f"QMenu::item {{ padding:7px 22px; }}"
            f"QMenu::item:selected {{ background:{C.PRI_GHO}; color:{C.PRI}; }}"
        )
        for text, slot in (
            ("Toolkit", self._open_tools),
            ("Customise", self._open_customize),
            ("Memory", self._open_memory),
            ("Trusted contacts", self._open_trusted),
            ("Audio devices", self._open_audio),
            ("Plugins", self._open_plugins),
            ("Wake word setup", self._install_wake),
            ("Open config folder", self._open_config),
            ("Quit", self.close),
        ):
            action = QAction(text, menu)
            action.triggered.connect(slot)
            menu.addAction(action)
        menu.exec(self.cursor().pos())

    def _centre_overlay(self, overlay):
        overlay.adjustSize()
        geo = self.rect()
        overlay.move(
            geo.center().x() - overlay.width() // 2,
            geo.center().y() - overlay.height() // 2,
        )
        overlay.show()
        overlay.raise_()

    def _open_customize(self):
        if not hasattr(self, "customize_overlay"):
            self.customize_overlay = CustomizeOverlay(self.ui_ref, self)
        self._centre_overlay(self.customize_overlay)

    def _open_memory(self):
        if not hasattr(self, "memory_overlay"):
            self.memory_overlay = MemoryOverlay(self.ui_ref, self)
        self.memory_overlay.reload()
        self._centre_overlay(self.memory_overlay)

    def _open_audio(self):
        if not hasattr(self, "audio_overlay"):
            self.audio_overlay = AudioDeviceOverlay(self.ui_ref, self)
        self._centre_overlay(self.audio_overlay)

    def _open_plugins(self):
        self.plugin_overlay = PluginOverlay(self.ui_ref, self)
        self._centre_overlay(self.plugin_overlay)

    def _open_trusted(self):
        if not hasattr(self, "trusted_overlay"):
            self.trusted_overlay = TrustedContactsOverlay(self.ui_ref, self)
        self.trusted_overlay.reload()
        self._centre_overlay(self.trusted_overlay)

    def _open_tools(self):
        if getattr(self, "tools_overlay", None) is None:
            self.tools_overlay = ToolsOverlay(self.ui_ref, self)
        self._centre_overlay(self.tools_overlay)

    def _refresh_tool_count(self):
        tools = []
        with contextlib.suppress(Exception):
            tools = self.get_tools() if callable(self.get_tools) else []
        online = sum(1 for tool in tools if tool.get("valid", True))
        self.tool_count.setText(f"{online} LIVE" if tools else "—")

    def _install_wake(self):
        if not callable(self.on_wake_install):
            return
        if getattr(self, "_wake_install_busy", False):
            QMessageBox.information(
                self, "Wake word", "Setup is already running in the background."
            )
            return
        self._wake_install_busy = True
        self.write_log(
            "SYS: Wake word setup started - installing openwakeword and its models. "
            "This can take a few minutes."
        )
        threading.Thread(target=self._wake_install_worker, daemon=True).start()

    def _wake_install_worker(self):
        ok, message = False, "Wake word setup failed."
        try:
            ok, message = self.on_wake_install()
        except Exception as exc:
            message = f"Wake word setup failed: {exc}"
        self._wake_install_sig.emit(bool(ok), str(message))

    def _apply_wake_install(self, ok: bool, message: str):
        self._wake_install_busy = False
        self.write_log(f"SYS: {message}")
        self._refresh_toggles()
        QMessageBox.information(self, "Wake word", message)

    def _open_config(self):
        import subprocess

        with contextlib.suppress(Exception):
            subprocess.Popen(["explorer", str(Path(__file__).resolve().parent / "config")])

    def _cycle_theme(self):
        themes = UI_THEMES
        current = cfg.get_theme_name()
        index = next((i for i, t in enumerate(themes) if t["name"] == current), 0)
        nxt = themes[(index + 1) % len(themes)]
        self.ui_ref.preview_color(nxt["accent"])
        cfg.save_theme_name(nxt["name"])
        self.write_log(f"SYS: Theme {nxt['name']}.")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    # ── runtime updates ─────────────────────────────────────────────────────

    def _tick(self):
        now = time.localtime()
        self.clock.setText(time.strftime("%H:%M:%S", now))
        values = self._metrics.update()
        self.metric_cpu.set_value(values["cpu"], f"{values['cpu']:.0f}%")
        self.metric_ram.set_value(values["ram"], f"{values['ram']:.0f}%")
        self.metric_gpu.set_value(values["gpu"], f"{values['gpu']:.0f}%")
        self.metric_temp.set_value(
            min(100.0, values["temp"]), f"{values['temp']:.0f}°"
        )
        if not self._metrics.values.get("gpu"):
            self.metric_gpu.set_value(0, "n/a")
        self._refresh_tool_count()

    def set_state(self, state: str):
        self._state_sig.emit(state)

    def _apply_state(self, state: str):
        self._last_state = state
        labels = {
            "IDLE": "STANDBY",
            "LISTENING": "LISTENING",
            "THINKING": "PROCESSING",
            "SPEAKING": "SPEAKING",
            "SLEEPING": "ASLEEP",
            "MUTED": "MUTED",
        }
        self.state_label.setText(labels.get(state, state))
        self.status_word.setText(
            "// "
            + {"IDLE": "ONLINE", "SLEEPING": "ASLEEP", "MUTED": "MUTED"}.get(state, "ONLINE")
        )
        if getattr(self, "status_dot", None) is not None:
            self.status_dot.set_color(
                C.RED if state == "MUTED" else (C.TEXT_DIM if state == "SLEEPING" else C.PRI)
            )
        self.hud.set_state(state)
        if getattr(self, "stop_btn", None) is not None:
            self.stop_btn.setEnabled(state in ("SPEAKING", "THINKING"))

    def write_log(self, text: str):
        self._log_sig.emit(text)

    def _apply_log(self, text: str):
        if not hasattr(self, "log"):
            return
        self.log.append_log(text)
        clean = romanize((text or "").strip())
        if not clean:
            return
        low = clean.lower()
        name = (self.assistant_name or "").lower()
        if low.startswith("you:"):
            self._append_chat_message("user", clean[4:].strip())
        elif name and low.startswith(name + ":"):
            reply = clean[len(name) + 1:].strip()
            self._append_chat_message("assistant", reply)
            self._set_vh_output(reply)
        elif clean.startswith(("[Tool]", "FILE:")):
            self._append_chat_message("system", clean)

    def show_content(self, title: str, text: str):
        self._content_sig.emit(title or "", text or "")

    def _apply_content(self, title: str, text: str):
        self.content_title.setText((title or "").upper())
        self.content_body.setPlainText(text or "")
        self.content_frame.show()
        self._set_vh_output(text or "")
        self.hud.glance(0.0, 0.6)

    def hide_content(self):
        self.content_frame.hide()

    def apply_identity(self, name: str, user: str):
        # The assistant name is fixed, so whatever a caller passes is ignored.
        self.assistant_name = cfg.get_assistant_name()
        self.name_label.setText(self.assistant_name.upper())
        self.hud.assistant_name = self.assistant_name
        self.setWindowTitle(self.assistant_name)

    def refresh_hud_style(self):
        self.hud.hud_style = cfg.get_hud_style()
        self.hud.update()

    def show_confirm(self, title: str, detail: str):
        self._confirm_sig.emit(title, detail)

    def _apply_confirm(self, title: str, detail: str):
        if self.confirm_banner is not None:
            self.confirm_banner.deleteLater()
        banner = ConfirmBanner(title, detail, self)
        banner.answered.connect(self._answer_confirm)
        self.confirm_banner = banner
        banner.adjustSize()
        banner.move(
            self.rect().center().x() - banner.width() // 2,
            self.rect().height() - banner.height() - 70,
        )
        banner.show()
        banner.raise_()

    def hide_confirm(self):
        self._confirm_hide_sig.emit()

    def _apply_hide_confirm(self):
        if self.confirm_banner is not None:
            self.confirm_banner.hide()

    def _answer_confirm(self, accepted: bool):
        if callable(self.on_confirm):
            self.on_confirm(accepted)

    def show_setup(self):
        self.setup_overlay = SetupOverlay(self)
        self.setup_overlay.setGeometry(self.rect())
        self.setup_overlay.done.connect(self._setup_done)
        self.setup_overlay.show()
        self.setup_overlay.raise_()

    def _setup_done(self, key: str, name: str, user: str):
        cfg.save_api_keys(key)
        cfg.save_assistant_config(cfg.get_assistant_name(), user)
        self.apply_identity(cfg.get_assistant_name(), user)
        self.setup_overlay.hide()
        if callable(self.on_setup_done):
            self.on_setup_done()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if getattr(self, "setup_overlay", None) is not None:
            self.setup_overlay.setGeometry(self.rect())
        for name in (
            "customize_overlay",
            "memory_overlay",
            "audio_overlay",
            "plugin_overlay",
            "tools_overlay",
        ):
            overlay = getattr(self, name, None)
            if overlay is not None and overlay.isVisible():
                self._centre_overlay(overlay)


# ── Facade used by main.py ───────────────────────────────────────────────────


class _RootShim:
    def __init__(self, app: QApplication):
        self.app = app

    def mainloop(self):
        self.app.exec()

    def protocol(self, *_):
        pass


class StonicaUI:
    def __init__(self, face_path: str | None = None, size=None, show: bool = True):
        # Windows taskbar uses the AppUserModelID to decide which icon to show.
        # Without this, a python.exe process shows the Python icon.
        if sys.platform == "win32":
            with contextlib.suppress(Exception):
                import ctypes

                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    "Stonica.Desktop.Assistant"
                )

        self.app = QApplication.instance() or QApplication(sys.argv)
        self._ui_sound_filter = _UiSoundFilter(self.app)
        self.app.installEventFilter(self._ui_sound_filter)
        self.app.setApplicationName(cfg.get_assistant_name())
        icon_path = _BRAND_DIR / "stonica.ico"
        if not icon_path.exists():
            icon_path = _BRAND_DIR / "stonica-logo.png"
        if icon_path.exists():
            self.app.setWindowIcon(QIcon(str(icon_path)))
        apply_ui_accent(cfg.get_ui_color())
        self.win = MainWindow()
        self.win.ui_ref = self
        self.root = _RootShim(self.app)

        self.muted = False
        self.current_file = None
        self._on_text = None
        self._on_interrupt = None
        self._on_voice = None
        self._on_audio = None
        self._on_play_audio = None
        self._on_ptt = None
        self._ptt_hold = None
        self._on_wake_toggle = None
        self._on_wake_manual = None
        self._on_wake_install = None
        self._wake_get_state = None
        self._on_whatsapp_toggle = None
        self._whatsapp_get_state = None
        self._get_plugins = None
        self._get_plugin_settings = None
        self._get_tools = None
        self.request_say = None

        self.win.on_text_command = self._text
        self.win.on_interrupt = self._interrupt
        self.win.on_voice_change = self._voice
        self.win.on_audio_device_change = self._audio
        self.win.on_push_to_talk = self._ptt_toggle
        self.win.ptt_hold = self._ptt_state
        self.win.on_wake_toggle = self._wake_toggle
        self.win.on_wake_manual = self._wake_manual
        self.win.on_wake_install = self._wake_install
        self.win.wake_get_state = self._wake_state
        self.win.on_whatsapp_toggle = self._wa_toggle
        self.win.whatsapp_get_state = self._wa_state
        self.win.get_plugins = self._plugins
        self.win.get_plugin_settings = self._plugin_settings
        self.win.get_tools = self._tools
        self.win.on_confirm = self._confirm_answer
        self._confirm_callback = None

        self.win.assistant_name = cfg.get_assistant_name()
        if show:
            self.win.show()

    # text/voice callbacks
    def _text(self, text):
        if callable(self._on_text):
            self._on_text(text)

    def _interrupt(self):
        if callable(self._on_interrupt):
            self._on_interrupt()

    def _voice(self):
        if callable(self._on_voice):
            self._on_voice()

    def _audio(self):
        if callable(self._on_audio):
            self._on_audio()

    def _ptt_toggle(self, enabled):
        return self._on_ptt(enabled) if callable(self._on_ptt) else "Push-to-talk unavailable."

    def _ptt_state(self, held):
        if callable(self._ptt_hold):
            self._ptt_hold(held)

    def _wake_toggle(self, enabled):
        return self._on_wake_toggle(enabled) if callable(self._on_wake_toggle) else "Wake word unavailable."

    def _wake_manual(self):
        if callable(self._on_wake_manual):
            self._on_wake_manual()

    def _wake_install(self):
        return self._on_wake_install() if callable(self._on_wake_install) else (False, "unavailable")

    def _wake_state(self):
        return self._wake_get_state() if callable(self._wake_get_state) else {}

    def _wa_toggle(self, enabled):
        return self._on_whatsapp_toggle(enabled) if callable(self._on_whatsapp_toggle) else "WhatsApp unavailable."

    def _wa_state(self):
        return self._whatsapp_get_state() if callable(self._whatsapp_get_state) else {}

    def _plugins(self):
        return self._get_plugins() if callable(self._get_plugins) else []

    def _plugin_settings(self):
        return self._get_plugin_settings() if callable(self._get_plugin_settings) else []

    def _tools(self):
        return self._get_tools() if callable(self._get_tools) else []

    def _confirm_answer(self, accepted):
        if callable(self._confirm_callback):
            callback, self._confirm_callback = self._confirm_callback, None
            callback(bool(accepted))

    # public surface
    @property
    def muted(self) -> bool:  # type: ignore[override]
        return self.win.muted

    @muted.setter
    def muted(self, value: bool):  # type: ignore[override]
        self.win.muted = bool(value)
        self.win.mic_btn.setStyleSheet(
            f"background:{C.PANEL2}; color:{C.RED if value else C.PRI};"
            f"border:1px solid {C.BORDER_B}; border-radius:4px; font-size:16px;"
        )

    @property
    def current_file(self):
        return getattr(self.win, 'current_file', '')

    @current_file.setter
    def current_file(self, value):
        self.win.current_file = value or ''

    @property
    def on_text_command(self):
        return self._on_text

    @on_text_command.setter
    def on_text_command(self, cb):
        self._on_text = cb

    @property
    def on_interrupt(self):
        return self._on_interrupt

    @on_interrupt.setter
    def on_interrupt(self, cb):
        self._on_interrupt = cb

    @property
    def on_voice_change(self):
        return self._on_voice

    @on_voice_change.setter
    def on_voice_change(self, cb):
        self._on_voice = cb

    @property
    def on_audio_device_change(self):
        return self._on_audio

    @on_audio_device_change.setter
    def on_audio_device_change(self, cb):
        self._on_audio = cb

    @property
    def on_play_audio(self):
        return self._on_play_audio

    @on_play_audio.setter
    def on_play_audio(self, cb):
        self._on_play_audio = cb

    def play_audio(self, data: bytes) -> None:
        """Play raw PCM produced by a tool through the live playback queue."""
        if callable(self._on_play_audio):
            self._on_play_audio(data)

    @property
    def on_push_to_talk(self):
        return self._on_ptt

    @on_push_to_talk.setter
    def on_push_to_talk(self, cb):
        self._on_ptt = cb

    @property
    def ptt_hold(self):
        return self._ptt_hold

    @ptt_hold.setter
    def ptt_hold(self, cb):
        self._ptt_hold = cb

    @property
    def on_wake_toggle(self):
        return self._on_wake_toggle

    @on_wake_toggle.setter
    def on_wake_toggle(self, cb):
        self._on_wake_toggle = cb

    @property
    def on_wake_manual(self):
        return self._on_wake_manual

    @on_wake_manual.setter
    def on_wake_manual(self, cb):
        self._on_wake_manual = cb

    @property
    def on_wake_install(self):
        return self._on_wake_install

    @on_wake_install.setter
    def on_wake_install(self, cb):
        self._on_wake_install = cb

    @property
    def wake_get_state(self):
        return self._wake_get_state

    @wake_get_state.setter
    def wake_get_state(self, cb):
        self._wake_get_state = cb

    @property
    def on_whatsapp_toggle(self):
        return self._on_whatsapp_toggle

    @on_whatsapp_toggle.setter
    def on_whatsapp_toggle(self, cb):
        self._on_whatsapp_toggle = cb

    @property
    def whatsapp_get_state(self):
        return self._whatsapp_get_state

    @whatsapp_get_state.setter
    def whatsapp_get_state(self, cb):
        self._whatsapp_get_state = cb

    @property
    def get_plugins(self):
        return self._get_plugins

    @get_plugins.setter
    def get_plugins(self, cb):
        self._get_plugins = cb

    @property
    def get_plugin_settings(self):
        return self._get_plugin_settings

    @get_plugin_settings.setter
    def get_plugin_settings(self, cb):
        self._get_plugin_settings = cb

    @property
    def get_tools(self):
        return self._get_tools

    @get_tools.setter
    def get_tools(self, cb):
        self._get_tools = cb

    @property
    def assistant_name(self):
        return self.win.assistant_name

    def set_whatsapp_state(self, state: str):
        pass

    def set_audio_level(self, level: float):
        self.win.hud.set_audio_level(level)

    def glance(self, dx: float, dy: float, hold: float = 1.1):
        self.win.hud.glance(dx, dy, hold)

    def push_visemes(self, frames, hop: float, at: float):
        self.win.hud.push_visemes(frames, hop, at)

    def set_state(self, state: str):
        self.win.set_state(state)

    def write_log(self, text: str):
        self.win.write_log(text)

    def show_content(self, title: str, text: str):
        self.win.show_content(title, text)

    def show_quiz(self, topic: str, questions, grade=None):
        lines = [f"Quiz: {topic}", ""]
        for index, question in enumerate(questions or [], 1):
            lines.append(f"{index}. {question}")
        self.win.show_content("QUIZ", "\n".join(lines))

    def hide_quiz(self):
        self.win.hide_content()

    def show_review(self, title: str, summary: str, findings, unclear=None):
        lines = [summary, ""]
        for finding in findings or []:
            lines.append(f"- {finding}")
        self.win.show_content(title, "\n".join(lines))

    def show_confirm(self, title: str, detail: str, callback=None):
        self._confirm_callback = callback
        self.win.show_confirm(title, detail)

    def hide_confirm(self):
        self.win.hide_confirm()

    def prompt_reconfig(self):
        cfg.CONFIG_FILE.unlink(missing_ok=True)
        self.win.show_setup()

    def show_camera_frame(self, img_bytes: bytes):
        pass

    def start_camera_stream(self):
        pass

    def stop_camera_stream(self):
        pass

    def wait_for_api_key(self):
        from PyQt6.QtWidgets import QApplication

        self.win.show_setup()
        while not cfg.is_configured():
            QApplication.processEvents()
            time.sleep(0.05)

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        self.set_state("LISTENING")

    def preview_color(self, hex_color: str):
        old = current_palette()
        if not apply_ui_accent(hex_color):
            return
        new = current_palette()
        retheme_all_widgets(old, new)
        self.win.hud.update()
        self.win.setStyleSheet(f"background:{C.BG}; color:{C.TEXT};")
        cfg.save_ui_color(hex_color)

    def apply_identity(self, name: str, user: str):
        self.win.apply_identity(name, user)

    def refresh_hud_style(self):
        self.win.refresh_hud_style()


def main():
    ui = StonicaUI()
    ui.root.mainloop()
