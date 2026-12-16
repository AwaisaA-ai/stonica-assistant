"""
The holographic head.

A real mesh, projected and drawn with QPainter in software: no OpenGL, no
shaders, no GPU driver to disagree with. The wireframe carries the shape; the
features carry the expression. The mouth is driven by viseme frames from
core/viseme.py, so it closes on m/b/p and spreads on i — not a jaw flapping to
a volume meter.
"""

from __future__ import annotations

import math
import random

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)

from core.avatar_mesh import get_head_mesh


def _rate(dt: float, tau: float) -> float:
    """Exponential approach factor for a time constant, frame-rate independent."""
    return 1.0 - math.exp(-max(0.0, dt) / max(1e-4, tau))


def _with_alpha(col: QColor, a: float) -> QColor:
    out = QColor(col)
    out.setAlpha(max(0, min(255, int(a))))
    return out


class HoloAvatar:
    def __init__(self) -> None:
        mesh = get_head_mesh()
        self._verts = mesh["verts"]
        self._edges = mesh["edges"]
        self._landmarks = mesh["landmarks"]

        self._t = 0.0
        self.yaw = 0.0
        self.pitch = 0.0
        self.roll = 0.0
        self.energy = 0.0
        self.speaking = False
        self.state = "IDLE"

        self._mouth_open = 0.0
        self._mouth_wide = 0.0
        self._mouth_target = (0.0, 0.0)

        self._blink = 0.0
        self._next_blink = 2.0
        self._brow = 0.0
        self._brow_target = 0.0

        self._gaze = [0.0, 0.0]
        self._gaze_target = [0.0, 0.0]
        self._glance_until = 0.0
        self._fixation = 0.0

        self._sway_phase = random.random() * math.tau

    # ── animation ───────────────────────────────────────────────────────────

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        self._gaze_target = [max(-1.0, min(1.0, dx)), max(-1.0, min(1.0, dy))]
        self._glance_until = self._t + hold

    def step(
        self,
        dt: float,
        *,
        state: str = "IDLE",
        level: float = 0.0,
        speaking: bool = False,
        mouth_open: float | None = None,
        mouth_wide: float | None = None,
    ) -> None:
        dt = max(0.0, min(0.1, dt))
        self._t += dt
        self.state = state
        self.speaking = speaking
        self.energy += (max(0.0, min(1.0, level)) - self.energy) * _rate(dt, 0.12)

        if mouth_open is not None:
            self._mouth_target = (
                max(0.0, min(1.0, mouth_open)),
                max(-1.0, min(1.0, mouth_wide or 0.0)),
            )
        elif not speaking:
            self._mouth_target = (0.0, 0.0)

        self._mouth_open += (self._mouth_target[0] - self._mouth_open) * _rate(dt, 0.045)
        self._mouth_wide += (self._mouth_target[1] - self._mouth_wide) * _rate(dt, 0.06)

        # Blink: a fast close, a slightly slower open, at an irregular interval.
        self._next_blink -= dt
        if self._next_blink <= 0.0 and self._blink <= 0.0:
            self._next_blink = random.uniform(2.2, 6.0)
        if self._next_blink <= 0.0:
            self._blink += dt * 9.0
            if self._blink >= 1.0:
                self._blink = 1.0
                self._next_blink = random.uniform(0.05, 0.12)
        elif self._blink > 0.0:
            self._blink -= dt * 6.0
            self._blink = max(0.0, self._blink)

        asleep = state == "SLEEPING"
        thinking = state == "THINKING"
        listening = state == "LISTENING"

        # Gaze: away while thinking, at the user while listening, small saccades
        # otherwise. This is the fastest status indicator the app has.
        if self._t > self._glance_until:
            if thinking:
                self._gaze_target = [-0.55, -0.35]
            elif listening:
                self._gaze_target = [0.0, 0.0]
            elif asleep:
                self._gaze_target = [0.0, 0.55]
            else:
                self._fixation -= dt
                if self._fixation <= 0.0:
                    self._fixation = random.uniform(0.6, 2.0)
                    self._gaze_target = [
                        random.uniform(-0.25, 0.25),
                        random.uniform(-0.18, 0.18),
                    ]
        self._gaze[0] += (self._gaze_target[0] - self._gaze[0]) * _rate(dt, 0.10)
        self._gaze[1] += (self._gaze_target[1] - self._gaze[1]) * _rate(dt, 0.10)

        self._brow_target = 0.55 if thinking else (0.15 if listening else 0.0)
        self._brow += (self._brow_target - self._brow) * _rate(dt, 0.18)

        # Idle sway plus a small nod on loud syllables.
        sway = math.sin(self._t * 0.55 + self._sway_phase)
        self.yaw = sway * 0.055 + self._gaze[0] * 0.10
        self.pitch = math.sin(self._t * 0.42 + self._sway_phase) * 0.028
        self.pitch += math.sin(self._t * 7.0) * 0.012 * self.energy if speaking else 0.0
        self.roll = math.sin(self._t * 0.31) * 0.02

        if asleep:
            self._blink = max(self._blink, 0.86)

    # ── painting ────────────────────────────────────────────────────────────

    def paint(self, p: QPainter, rect: QRectF, palette: dict) -> None:
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = rect.width(), rect.height()
        if w < 20 or h < 20:
            p.restore()
            return

        primary = QColor(palette.get("PRI", "#e5b654"))
        accent = QColor(palette.get("ACC", "#d4642a"))
        bright = QColor(palette.get("ACC2", "#f5dfa0"))

        scale = min(w, h) * 0.44
        cx, cy = rect.center().x(), rect.center().y() + h * 0.02

        # Soft halo behind the head.
        glow = QRadialGradient(QPointF(cx, cy), scale * 1.35)
        glow.setColorAt(0.0, _with_alpha(primary, 34 + int(26 * self.energy)))
        glow.setColorAt(0.55, _with_alpha(primary, 10))
        glow.setColorAt(1.0, _with_alpha(primary, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), scale * 1.35, scale * 1.45)

        # Project the mesh.
        yaw, pitch, roll = self.yaw, self.pitch, self.roll
        cy_, sy_ = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        cr, sr = math.cos(roll), math.sin(roll)

        projected = []
        for x, y, z in self._verts:
            x1 = x * cy_ + z * sy_
            z1 = -x * sy_ + z * cy_
            y2 = y * cp - z1 * sp
            z2 = y * sp + z1 * cp
            x3 = x1 * cr - y2 * sr
            y3 = x1 * sr + y2 * cr
            depth = 1.0 / (1.0 + z2 * 0.30)
            projected.append(
                (cx + x3 * scale * depth, cy - y3 * scale * depth, z2)
            )

        # Wireframe: front edges bright, back edges faint.
        for a, b in self._edges:
            xa, ya, za = projected[a]
            xb, yb, zb = projected[b]
            depth = (za + zb) * 0.5
            alpha = 150 - depth * 70
            if alpha < 10:
                continue
            p.setPen(QPen(_with_alpha(primary, alpha * 0.55), 1.0))
            p.drawLine(QPointF(xa, ya), QPointF(xb, yb))

        # Scanlines across the head.
        p.setPen(QPen(_with_alpha(bright, 16), 1.0))
        top = cy - scale * 1.02
        bottom = cy + scale * 1.08
        y = top
        while y < bottom:
            half = scale * 0.72 * math.sqrt(max(0.0, 1.0 - ((y - cy) / (scale * 1.05)) ** 2))
            if half > 2:
                p.drawLine(QPointF(cx - half, y), QPointF(cx + half, y))
            y += 9.0

        # Features, positioned from projected landmarks.
        lm = self._landmarks
        lx, ly, _ = projected[lm["left_eye"]]
        rx, ry, _ = projected[lm["right_eye"]]
        nx, ny, _ = projected[lm["nose"]]
        mx, my, _ = projected[lm["mouth"]]
        blx, bly, _ = projected[lm["brow_l"]]
        brx, bry, _ = projected[lm["brow_r"]]

        eye_w = scale * 0.20
        eye_h = scale * 0.105 * (1.0 - 0.92 * self._blink)
        for ex, ey in ((lx, ly), (rx, ry)):
            if eye_h > 1.0:
                p.setPen(QPen(_with_alpha(bright, 210), 1.4))
                p.setBrush(QBrush(_with_alpha(primary, 60)))
                p.drawEllipse(QPointF(ex, ey), eye_w * 0.5, eye_h * 0.5)
                # Pupil follows the gaze.
                px = ex + self._gaze[0] * eye_w * 0.14
                py = ey - self._gaze[1] * eye_h * 0.18
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(_with_alpha(bright, 220)))
                p.drawEllipse(QPointF(px, py), eye_w * 0.13, eye_h * 0.22)
            else:
                p.setPen(QPen(_with_alpha(bright, 170), 1.2))
                p.drawLine(
                    QPointF(ex - eye_w * 0.5, ey),
                    QPointF(ex + eye_w * 0.5, ey),
                )

        # Brows ride the phrase.
        lift = scale * (0.02 + 0.035 * self._brow)
        p.setPen(QPen(_with_alpha(primary, 170), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for ex, ey, side in ((blx, bly, -1), (brx, bry, 1)):
            path = QPainterPath()
            path.moveTo(ex - eye_w * 0.52, ey + lift * 0.4)
            path.quadTo(ex, ey - lift, ex + eye_w * 0.52, ey + lift * 0.25)
            p.drawPath(path)

        # Nose: a short centre line and two nostril ticks.
        p.setPen(QPen(_with_alpha(primary, 110), 1.2))
        p.drawLine(QPointF(nx, ny - scale * 0.10), QPointF(nx, ny + scale * 0.05))
        p.drawLine(
            QPointF(nx - scale * 0.035, ny + scale * 0.055),
            QPointF(nx + scale * 0.035, ny + scale * 0.055),
        )

        # Mouth: width from the viseme, opening from the audio.
        mouth_w = scale * (0.17 + 0.055 * max(0.0, self._mouth_wide))
        if self._mouth_wide < 0:
            mouth_w *= 1.0 + 0.22 * self._mouth_wide
        mouth_h = scale * (0.012 + 0.075 * self._mouth_open)
        p.setPen(QPen(_with_alpha(bright, 200), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(QBrush(_with_alpha(primary, 40 + int(80 * self._mouth_open))))
        path = QPainterPath()
        path.moveTo(mx - mouth_w, my)
        path.quadTo(mx, my - mouth_h * 0.55, mx + mouth_w, my)
        path.quadTo(mx, my + mouth_h, mx - mouth_w, my)
        p.drawPath(path)

        # Jaw line for a little structure.
        p.setPen(QPen(_with_alpha(primary, 60), 1.0))
        chin_x, chin_y, _ = projected[lm["chin"]]
        p.drawLine(QPointF(lx, ly + scale * 0.16), QPointF(chin_x, chin_y))
        p.drawLine(QPointF(rx, ry + scale * 0.16), QPointF(chin_x, chin_y))

        p.restore()
