"""Custom widgets: the draggable fan-curve editor and the live history graph.

Both draw with the current Qt palette, so they follow the desktop's light/dark theme.
"""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QSizePolicy, QWidget

from faneditor.core.models import FanCurve
from faneditor.core.validation import CURVE_TEMP_MAX_C, CURVE_TEMP_MIN_C

# Series colours for the history graph (not temperatures, so not from the heat ramp).
CPU_COLOR = None  # drawn in the text colour: the accent hue means "selected"


def charger_text(on_ac: object, plugged: str, battery: str) -> str:
    """Charger state in words; empty when unknown."""
    return "" if on_ac is None else (plugged if on_ac else battery)


GPU_COLOR = QColor("#8A6FDF")
WARN_COLOR = QColor("#ef4444")


def _muted(color: QColor, alpha: int) -> QColor:
    c = QColor(color)
    c.setAlpha(alpha)
    return c


SPEED_WORDS = ((0, "Off"), (25, "Quiet"), (50, "Medium"), (75, "Loud"), (100, "Max"))


def speed_word(percent: float) -> str:
    """Plain word for a fan speed: off, quiet, medium, loud or max."""
    if percent <= 2:
        return "off"
    if percent < 38:
        return "quiet"
    if percent < 63:
        return "medium"
    if percent < 90:
        return "loud"
    return "max"


class CurveEditor(QWidget):
    """8-point fan curve. Drag points; they can't pass their neighbours."""

    changed = Signal(list)  # [[temp, percent], ...]
    focused = Signal(object)  # (temp, percent) of the point being pointed at, or None

    HANDLE_R = 7
    PICK_R = 14
    MARGIN = (64, 14, 16, 46)  # left, top, right, bottom (room for word labels)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(420, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._points: list[list[int]] = []
        self._drag: int | None = None
        self._hover: int | None = None
        self._current_temp: float | None = None
        self._editable = True
        self._selected = 0  # point moved by the keyboard
        self._keyboard_focus = False
        self.color: QColor | None = CPU_COLOR
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Fan curve")
        self.setAccessibleDescription(
            "Left and Right pick a point. Up and Down change its fan speed; Page Up and "
            "Page Down by 10%. Shift with Left or Right changes its temperature."
        )
        self.setToolTip(self.accessibleDescription())

    # ---- data

    def set_points(self, pairs: list[list[int]] | None) -> None:
        self._points = [list(p) for p in pairs] if pairs else []
        self.update()

    def points(self) -> list[list[int]]:
        return [list(p) for p in self._points]

    def set_current_temp(self, temp: float | None) -> None:
        self._current_temp = temp
        self.update()

    def set_editable(self, editable: bool) -> None:
        self._editable = editable
        self._drag = self._hover = None
        self.update()

    # ---- geometry

    def _plot(self) -> QRectF:
        left, top, right, bottom = self.MARGIN
        return QRectF(left, top, self.width() - left - right, self.height() - top - bottom)

    def _to_px(self, temp: float, pct: float) -> QPointF:
        r = self._plot()
        span = CURVE_TEMP_MAX_C - CURVE_TEMP_MIN_C
        x = r.left() + (temp - CURVE_TEMP_MIN_C) / span * r.width()
        y = r.bottom() - pct / 100 * r.height()
        return QPointF(x, y)

    def _from_px(self, pos: QPointF) -> tuple[int, int]:
        r = self._plot()
        span = CURVE_TEMP_MAX_C - CURVE_TEMP_MIN_C
        temp = CURVE_TEMP_MIN_C + (pos.x() - r.left()) / max(r.width(), 1) * span
        pct = (r.bottom() - pos.y()) / max(r.height(), 1) * 100
        return round(temp), round(pct)

    def _pick(self, pos: QPointF) -> int | None:
        best, best_d = None, self.PICK_R**2
        # Search from the end so that stacked duplicate points pick the last (rightmost) one.
        for i in reversed(range(len(self._points))):
            p = self._to_px(*self._points[i])
            d = (p.x() - pos.x()) ** 2 + (p.y() - pos.y()) ** 2
            if d < best_d:
                best, best_d = i, d
        return best

    # ---- mouse

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._editable and event.button() == Qt.MouseButton.LeftButton:
            self._drag = self._pick(event.position())
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position()
        if self._drag is None:
            hover = self._pick(pos) if self._editable else None
            if hover != self._hover:
                self._hover = hover
                self.focused.emit(tuple(self._points[hover]) if hover is not None else None)
                self.setCursor(
                    Qt.CursorShape.OpenHandCursor
                    if hover is not None
                    else Qt.CursorShape.ArrowCursor
                )
                self.update()
            return
        self.move_point(self._drag, *self._from_px(pos))

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self.update()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._keyboard_focus = False
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self._editable or not self._points:
            super().keyPressEvent(event)
            return
        key, shift = event.key(), bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        i = self._selected = max(0, min(self._selected, len(self._points) - 1))
        temp, pct = self._points[i]
        self._keyboard_focus = True
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and shift:
            self.move_point(i, temp + (1 if key == Qt.Key.Key_Right else -1), pct)
        elif key == Qt.Key.Key_Left:
            self._selected = max(0, i - 1)
        elif key == Qt.Key.Key_Right:
            self._selected = min(len(self._points) - 1, i + 1)
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.move_point(i, temp, pct + (1 if key == Qt.Key.Key_Up else -1))
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.move_point(i, temp, pct + (10 if key == Qt.Key.Key_PageUp else -10))
        else:
            super().keyPressEvent(event)
            return
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._drag is None and self._hover is not None:
            self._hover = None
            self.focused.emit(None)
            self.update()
        super().leaveEvent(event)

    def move_point(self, i: int, temp: int, pct: int) -> None:
        """Move point ``i``, clamped so the curve never goes down. Emits ``changed``."""
        pts = self._points
        lo_t = pts[i - 1][0] if i > 0 else CURVE_TEMP_MIN_C
        hi_t = pts[i + 1][0] if i < len(pts) - 1 else CURVE_TEMP_MAX_C
        lo_p = pts[i - 1][1] if i > 0 else 0
        hi_p = pts[i + 1][1] if i < len(pts) - 1 else 100
        new = [max(lo_t, min(hi_t, temp)), max(lo_p, min(hi_p, pct))]
        if new != pts[i]:
            pts[i] = new
            self.update()
            self.changed.emit(self.points())
            self.focused.emit(tuple(new))

    # ---- painting

    def paintEvent(self, _event) -> None:  # noqa: N802
        from faneditor.gui.style import HEAT_STOPS, display_font, heat_color, tokens

        tk = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink, muted, line = QColor(tk.ink), QColor(tk.muted), QColor(tk.line)
        r = self._plot()

        small = QFont(self.font())
        small.setPointSizeF(8.5)
        p.setFont(small)

        # Fan-speed axis in words, so nobody has to interpret percentages.
        for pct, word in SPEED_WORDS:
            pt = self._to_px(CURVE_TEMP_MIN_C, pct)
            p.setPen(QPen(line, 1))
            p.drawLine(QPointF(r.left(), pt.y()), QPointF(r.right(), pt.y()))
            p.setPen(ink if self._editable or self._points else muted)
            p.drawText(
                QRectF(0, pt.y() - 9, r.left() - 10, 18),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                word,
            )
        # Temperature axis: degrees every 10, then "Cool ... Temperature ... Hot" below.
        for temp in range(CURVE_TEMP_MIN_C, CURVE_TEMP_MAX_C + 1, 10):
            pt = self._to_px(temp, 0)
            p.setPen(muted)
            p.drawText(
                QRectF(pt.x() - 20, r.bottom() + 5, 40, 16),
                Qt.AlignmentFlag.AlignHCenter,
                f"{temp}°",
            )
        p.setPen(ink)
        title_y = r.bottom() + 24
        p.drawText(
            QRectF(r.left(), title_y, r.width(), 18), Qt.AlignmentFlag.AlignHCenter, "Temperature"
        )
        p.setPen(muted)
        p.drawText(QRectF(r.left(), title_y, r.width(), 18), Qt.AlignmentFlag.AlignLeft, "Cool")
        p.drawText(QRectF(r.left(), title_y, r.width(), 18), Qt.AlignmentFlag.AlignRight, "Hot")

        if not self._points:
            p.setPen(muted)
            p.drawText(
                r, Qt.AlignmentFlag.AlignCenter, "The laptop is controlling this fan by itself"
            )
            self._draw_current(p, ink)
            return

        pts = [self._to_px(*pt) for pt in self._points]
        line_pts = [QPointF(r.left(), pts[0].y()), *pts, QPointF(r.right(), pts[-1].y())]

        # Area under the curve, coloured by temperature (cool -> hot along the x axis).
        from PySide6.QtGui import QLinearGradient

        grad = QLinearGradient(r.left(), 0, r.right(), 0)
        span = CURVE_TEMP_MAX_C - CURVE_TEMP_MIN_C
        for temp, color in HEAT_STOPS:
            c = QColor(color)
            c.setAlpha(70 if self._editable else 25)
            grad.setColorAt((temp - CURVE_TEMP_MIN_C) / span, c)
        area = QPainterPath(QPointF(r.left(), r.bottom()))
        for pt in line_pts:
            area.lineTo(pt)
        area.lineTo(QPointF(r.right(), r.bottom()))
        area.closeSubpath()
        p.fillPath(area, grad)

        stroke = ink if self._editable else muted
        p.setPen(
            QPen(
                stroke,
                2.2,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        p.drawPolyline(line_pts)

        self._draw_current(p, ink)

        if self._editable:
            for i, (pt, (temp, _)) in enumerate(zip(pts, self._points, strict=False)):
                active = i in (self._drag, self._hover)
                rad = self.HANDLE_R + (2 if active else 0)
                p.setPen(QPen(QColor(tk.panel), 2.5))
                p.setBrush(QColor(tk.accent) if active else heat_color(temp))
                p.drawEllipse(pt, rad, rad)

        if self._keyboard_focus and self.hasFocus() and self._editable:
            sel = pts[max(0, min(self._selected, len(pts) - 1))]
            p.setPen(QPen(QColor(tk.accent), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(sel, self.HANDLE_R + 5, self.HANDLE_R + 5)

        shown = self._drag if self._drag is not None else self._hover
        if shown is None and self._keyboard_focus and self.hasFocus():
            shown = self._selected
        if shown is not None:
            temp, pct = self._points[shown]
            pt = pts[shown]
            label = f"{pct}% at {temp}°C"
            p.setFont(display_font(10.5))
            w = p.fontMetrics().horizontalAdvance(label) + 18
            box = QRectF(pt.x() + 12, pt.y() - 34, w, 24)
            if box.right() > r.right():
                box.moveRight(pt.x() - 12)
            if box.top() < 0:
                box.moveTop(pt.y() + 12)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ink)
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(tk.panel))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def _draw_current(self, p: QPainter, ink: QColor) -> None:
        from faneditor.gui.style import heat_color

        t = self._current_temp
        if t is None:
            return
        r = self._plot()
        color = heat_color(t)
        t_clamped = max(CURVE_TEMP_MIN_C, min(CURVE_TEMP_MAX_C, t))
        x = self._to_px(t_clamped, 0).x()
        p.setPen(QPen(color, 1.5, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        from faneditor.gui.style import heat_text_color, tokens

        p.setPen(heat_text_color(t, tokens().panel))
        label = f"now {t:.0f}°"
        lx = x + 6 if x + 70 < r.right() else x - 64
        p.drawText(QRectF(lx, r.top(), 60, 16), Qt.AlignmentFlag.AlignLeft, label)
        if self._points:
            pct = FanCurve.from_pairs(self._points).percent_at(t)
            p.setBrush(color)
            p.setPen(QPen(QColor(self.palette().base().color()), 2))
            p.drawEllipse(self._to_px(t_clamped, pct), 5, 5)


class HistoryGraph(QWidget):
    """Rolling temperature lines. No frame: it sits directly on the page."""

    def __init__(
        self,
        series: list[tuple[str, QColor | None]],
        y_range=(30, 100),
        unit="°",
        samples=150,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.series = {name: (color, deque(maxlen=samples)) for name, color in series}
        self.samples = samples
        self.y_min, self.y_max = y_range
        self.unit = unit

    def add(self, name: str, value: float | None) -> None:
        self.series[name][1].append(value)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from faneditor.gui.style import tokens

        tk = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(34, 26, self.width() - 40, self.height() - 34)
        small = QFont(self.font())
        small.setPointSizeF(8.5)
        p.setFont(small)
        span = self.y_max - self.y_min
        for v in range(self.y_min, self.y_max + 1, 10):
            y = r.bottom() - (v - self.y_min) / span * r.height()
            p.setPen(QPen(QColor(tk.line), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            if (v - self.y_min) % 20 == 0:
                p.setPen(QColor(tk.muted))
                p.drawText(
                    QRectF(0, y - 8, r.left() - 6, 16),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    f"{v}°",
                )
        step = r.width() / max(self.samples - 1, 1)
        legend_x = r.left()
        p.setPen(QColor(tk.muted))
        p.drawText(QPointF(legend_x, 14), "Last 5 minutes")
        legend_x += p.fontMetrics().horizontalAdvance("Last 5 minutes") + 18
        for name, (color, values) in self.series.items():
            path = QPainterPath()
            started = False
            offset = self.samples - len(values)
            for i, v in enumerate(values):
                if v is None:
                    started = False
                    continue
                v = max(self.y_min, min(self.y_max, v))
                pt = QPointF(
                    r.left() + (offset + i) * step,
                    r.bottom() - (v - self.y_min) / span * r.height(),
                )
                if started:
                    path.lineTo(pt)
                else:
                    path.moveTo(pt)
                    started = True
            color = QColor(tk.ink) if color is None else color
            p.setPen(QPen(color, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(legend_x + 4, 10), 4, 4)
            p.setPen(QColor(tk.ink))
            p.drawText(QPointF(legend_x + 12, 14), name)
            legend_x += p.fontMetrics().horizontalAdvance(name) + 30


class Switch(QCheckBox):
    """On/off toggle. A QCheckBox underneath, so setChecked/toggled/isChecked all work."""

    TRACK_W, TRACK_H = 34, 18

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._keyboard_focus = False

    def focusInEvent(self, event) -> None:  # noqa: N802
        # Like :focus-visible: show the ring for keyboard focus, not after a click.
        self._keyboard_focus = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
            Qt.FocusReason.ShortcutFocusReason,
        )
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._keyboard_focus = False
        super().focusOutEvent(event)

    def sizeHint(self):  # noqa: N802
        from PySide6.QtCore import QSize

        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.text()) + 10 if self.text() else 0
        return QSize(self.TRACK_W + 4 + text_w, max(self.TRACK_H + 4, fm.height() + 4))

    def minimumSizeHint(self):  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _event) -> None:  # noqa: N802
        from faneditor.gui.style import tokens

        tk = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = (self.height() - self.TRACK_H) / 2
        track = QRectF(2, y, self.TRACK_W, self.TRACK_H)
        on = self.isChecked()
        if not self.isEnabled():
            p.setOpacity(0.45)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(tk.accent) if on else QColor(tk.line))
        p.drawRoundedRect(track, self.TRACK_H / 2, self.TRACK_H / 2)
        knob_d = self.TRACK_H - 4
        kx = track.right() - knob_d - 2 if on else track.left() + 2
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(kx, y + 2, knob_d, knob_d))
        if self._keyboard_focus and self.hasFocus():
            p.setPen(QPen(QColor(tk.accent), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            ring = track.adjusted(-2.5, -2.5, 2.5, 2.5)
            p.drawRoundedRect(ring, ring.height() / 2, ring.height() / 2)
            p.setPen(Qt.PenStyle.NoPen)
        if self.text():
            p.setPen(QColor(tk.ink))
            p.drawText(
                QRectF(self.TRACK_W + 12, 0, self.width(), self.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.text(),
            )


class ColorWheel(QWidget):
    """Hue/saturation disc. Drag anywhere on it; brightness comes from ``set_value``."""

    colorChanged = Signal(QColor)  # while dragging (for previews)
    colorPicked = Signal(QColor)  # on release (to store)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(180, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._hue, self._sat, self._val = 0, 0, 255
        self._dragging = False

    def color(self) -> QColor:
        return QColor.fromHsv(self._hue, self._sat, self._val)

    def set_color(self, color: QColor) -> None:
        h, s, v = color.hsvHue(), color.hsvSaturation(), color.value()
        self._hue = h if h >= 0 else self._hue  # greys have no hue; keep the old one
        self._sat, self._val = s, v
        self.update()

    def set_value(self, value: int) -> None:
        self._val = max(0, min(255, value))
        self.update()
        self.colorChanged.emit(self.color())

    def _geometry(self) -> tuple[QPointF, float]:
        r = min(self.width(), self.height()) / 2 - 8
        return QPointF(self.width() / 2, self.height() / 2), r

    def _pick(self, pos: QPointF) -> None:
        import math

        c, r = self._geometry()
        dx, dy = pos.x() - c.x(), c.y() - pos.y()
        self._hue = round(math.degrees(math.atan2(dy, dx))) % 360
        self._sat = round(min(math.hypot(dx, dy) / max(r, 1), 1.0) * 255)
        self.update()
        self.colorChanged.emit(self.color())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._pick(event.position())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging:
            self._pick(event.position())

    def mouseReleaseEvent(self, _event) -> None:  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.colorPicked.emit(self.color())

    def paintEvent(self, _event) -> None:  # noqa: N802
        import math

        from PySide6.QtGui import QConicalGradient, QRadialGradient

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, r = self._geometry()
        if not self.isEnabled():
            p.setOpacity(0.35)
        hue = QConicalGradient(c, 0)
        for i in range(7):
            hue.setColorAt(i / 6, QColor.fromHsv((i * 60) % 360, 255, 255))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(hue)
        p.drawEllipse(c, r, r)
        white = QRadialGradient(c, r)
        white.setColorAt(0, QColor(255, 255, 255, 255))
        white.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(white)
        p.drawEllipse(c, r, r)
        if self._val < 255:
            p.setBrush(QColor(0, 0, 0, 255 - self._val))
            p.drawEllipse(c, r, r)
        p.setPen(QPen(_muted(self.palette().text().color(), 60), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r, r)

        angle = math.radians(self._hue)
        dist = self._sat / 255 * r
        m = QPointF(c.x() + math.cos(angle) * dist, c.y() - math.sin(angle) * dist)
        p.setPen(QPen(QColor("white"), 3))
        p.setBrush(self.color())
        p.drawEllipse(m, 9, 9)
        p.setPen(QPen(QColor(0, 0, 0, 120), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(m, 10.5, 10.5)


def animations_enabled() -> bool:
    """False when the desktop asks for reduced motion (GNOME's 'Animations' switch)."""
    import shutil
    import subprocess

    if shutil.which("gsettings") is None:
        return True
    try:
        out = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "enable-animations"],
            capture_output=True,
            text=True,
            timeout=1,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return True
    return out != "false"


class KeyboardPreview(QWidget):
    """A small drawn keyboard that shows the colour, effect and brightness live."""

    def __init__(self, parent: QWidget | None = None) -> None:
        from PySide6.QtCore import QTimer

        super().__init__(parent)
        self.setMinimumSize(260, 96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.color = QColor("#ffffff")
        self.mode = "static"
        self.speed = "medium"
        self.brightness = 3
        self.max_brightness = 3
        self.lit = True
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._stop = QTimer(self)  # play for 5 s after a change, then hold still (WCAG 2.2.2)
        self._stop.setSingleShot(True)
        self._stop.timeout.connect(self._timer.stop)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to play the effect again")
        self.setAccessibleName("Keyboard lighting preview")

    def set_state(self, color, mode, speed, brightness, max_brightness, lit=True) -> None:
        changed = (QColor(color), mode, speed) != (self.color, self.mode, self.speed)
        self.color, self.mode, self.speed = QColor(color), mode, speed
        self.brightness, self.max_brightness, self.lit = brightness, max_brightness or 3, lit
        if changed:
            self.play()
        self.update()

    def play(self) -> None:
        if self.mode == "static" or not animations_enabled():
            self._timer.stop()
            self._phase = 0.25  # a representative still frame
            self.update()
            return
        self._timer.start(40)
        self._stop.start(5000)

    def mousePressEvent(self, _event) -> None:  # noqa: N802
        self.play()

    def _step(self) -> None:
        if self.mode != "static" and self.isVisible():
            rate = {"slow": 0.4, "medium": 0.8, "fast": 1.6}.get(self.speed, 0.8)
            self._phase = (self._phase + 0.04 * rate) % 1.0
            self.update()

    def _current(self) -> QColor:
        import math

        c = QColor(self.color)
        if self.mode == "color_cycle":
            c = QColor.fromHsv(int(self._phase * 360), 255, 255)
        level = 1.0
        if self.mode == "breathing":
            level = 0.15 + 0.85 * (0.5 - 0.5 * math.cos(self._phase * 2 * math.pi))
        elif self.mode == "strobe":
            level = 1.0 if (self._phase * 4) % 1.0 < 0.5 else 0.1
        level *= self.brightness / self.max_brightness if self.lit else 0
        c.setAlphaF(max(0.0, min(1.0, level)))
        return c

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(4, 4, self.width() - 8, self.height() - 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1b1c1f"))
        p.drawRoundedRect(body, 10, 10)
        glow = self._current()
        rows, cols, gap = 4, 14, 4
        kw = (body.width() - 16 - gap * (cols - 1)) / cols
        kh = (body.height() - 16 - gap * (rows - 1)) / rows
        for row in range(rows):
            for col in range(cols):
                x = body.left() + 8 + col * (kw + gap)
                y = body.top() + 8 + row * (kh + gap)
                w = kw
                if row == 3 and 4 <= col <= 9:  # space bar
                    if col != 4:
                        continue
                    w = kw * 6 + gap * 5
                key = QRectF(x, y, w, kh)
                p.setBrush(QColor("#2b2d31"))
                p.drawRoundedRect(key, 3, 3)
                fill = QColor(glow)
                fill.setAlphaF(glow.alphaF() * 0.55)  # backlight shining through the key
                p.setBrush(fill)
                p.drawRoundedRect(key, 3, 3)
                p.setPen(QPen(glow, 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(key.adjusted(0.7, 0.7, -0.7, -0.7), 3, 3)
                p.setPen(Qt.PenStyle.NoPen)


class HeatScale(QWidget):
    """The signature move: a temperature as a marker on a cool -> hot strip (30-100 °C)."""

    LO, HI = 30.0, 100.0

    def __init__(self, parent: QWidget | None = None, on_band: bool = False) -> None:
        super().__init__(parent)
        self.value: float | None = None
        self.on_band = on_band  # drawn on the dark readout band
        self.setFixedHeight(14)
        self.setMinimumWidth(80)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value: float | None) -> None:
        self.value = value
        tip = "" if value is None else f"{value:.0f} °C on a 30–100 °C scale"
        self.setToolTip(tip)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        from PySide6.QtGui import QLinearGradient

        from faneditor.gui.style import HEAT_STOPS, heat_color, tokens

        tk = tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = 6.0
        track = QRectF(1, (self.height() - h) / 2, self.width() - 2, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(tk.line))
        p.drawRoundedRect(track, h / 2, h / 2)
        if self.value is None:
            return
        # Thermometer: the heat ramp fills the track up to the current temperature.
        span = self.HI - self.LO
        frac = max(0.04, min(1.0, (self.value - self.LO) / span))
        fill = QRectF(track.left(), track.top(), track.width() * frac, h)
        grad = QLinearGradient(track.left(), 0, track.right(), 0)
        for temp, color in HEAT_STOPS:
            grad.setColorAt(max(0.0, min(1.0, (temp - self.LO) / span)), color)
        p.setBrush(grad)
        p.drawRoundedRect(fill, h / 2, h / 2)
        # A small cap in the current colour marks the exact reading.
        p.setBrush(heat_color(self.value))
        p.setPen(QPen(QColor(tk.inset if not self.on_band else tk.band), 2))
        p.drawEllipse(QPointF(fill.right() - h / 2, track.center().y()), h / 2 + 1.5, h / 2 + 1.5)
