"""Custom widgets: drawing in every state, mouse dragging and keyboard editing."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from faneditor.gui.widgets import (  # noqa: E402
    GPU_COLOR,
    ColorWheel,
    CurveEditor,
    HeatScale,
    HistoryGraph,
    KeyboardPreview,
    Switch,
    charger_text,
)

CURVE = [[40, 0], [50, 10], [60, 20], [65, 30], [70, 45], [75, 60], [80, 80], [90, 100]]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def drawn(widget, w=400, h=260) -> bool:
    """Draw the widget offscreen; True if it produced an image."""
    widget.resize(w, h)
    return not widget.grab().isNull()


def move(widget, pos: QPoint) -> None:
    """Send a pointer move (QTest.mouseMove needs a shown window)."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    p = QPointF(pos)
    widget.mouseMoveEvent(
        QMouseEvent(
            QEvent.Type.MouseMove, p, p, p,
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
    )  # fmt: skip


def point_px(editor: CurveEditor, i: int) -> QPoint:
    return editor._to_px(*editor.points()[i]).toPoint()


# --------------------------------------------------------------------------- CurveEditor


def test_curve_editor_draws_in_every_state(app):
    e = CurveEditor()
    assert drawn(e)  # empty
    e.set_points(CURVE)
    e.set_current_temp(67.5)
    assert drawn(e)
    e.color = GPU_COLOR
    e._hover = 3
    e._keyboard_focus = True
    assert drawn(e)
    e.set_editable(False)
    e.set_current_temp(None)
    assert drawn(e)


def test_curve_editor_drag_moves_point_and_keeps_curve_rising(app):
    e = CurveEditor()
    e.resize(400, 260)
    e.set_points(CURVE)
    changes = []
    e.changed.connect(changes.append)

    start = point_px(e, 4)
    QTest.mousePress(e, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    move(e, start - QPoint(0, 400))  # far above the top: clamps to the next point
    QTest.mouseRelease(e, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)

    assert changes
    pts = e.points()
    assert pts[4][1] == CURVE[5][1]  # can't pass the point after it
    assert all(a[1] <= b[1] and a[0] <= b[0] for a, b in zip(pts, pts[1:], strict=False))
    assert e._drag is None


def test_curve_editor_hover_reports_point_then_clears(app):
    e = CurveEditor()
    e.resize(400, 260)
    e.set_points(CURVE)
    seen = []
    e.focused.connect(seen.append)
    move(e, point_px(e, 2))
    assert seen[-1] == tuple(CURVE[2])
    move(e, QPoint(5, 5))  # empty space
    assert seen[-1] is None
    move(e, point_px(e, 2))
    QApplication.sendEvent(e, QEvent(QEvent.Type.Leave))  # pointer leaves the graph
    assert seen[-1] is None


def test_curve_editor_read_only_ignores_mouse(app):
    e = CurveEditor()
    e.resize(400, 260)
    e.set_points(CURVE)
    e.set_editable(False)
    QTest.mousePress(e, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point_px(e, 1))
    assert e._drag is None
    QTest.keyClick(e, Qt.Key.Key_Up)
    assert e.points() == CURVE


def test_curve_editor_keyboard(app):
    e = CurveEditor()
    e.resize(400, 260)
    e.set_points(CURVE)
    QTest.keyClick(e, Qt.Key.Key_Right)  # select point 1
    QTest.keyClick(e, Qt.Key.Key_Up)
    assert e.points()[1] == [50, 11]
    QTest.keyClick(e, Qt.Key.Key_PageUp)
    assert e.points()[1] == [50, 20]  # clamped by the next point (60 °C, 20 %)
    QTest.keyClick(e, Qt.Key.Key_PageDown)
    assert e.points()[1] == [50, 10]
    QTest.keyClick(e, Qt.Key.Key_Down)
    assert e.points()[1] == [50, 9]
    QTest.keyClick(e, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert e.points()[1] == [51, 9]
    QTest.keyClick(e, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    assert e.points()[1] == [50, 9]
    QTest.keyClick(e, Qt.Key.Key_Left)
    assert e._selected == 0
    QTest.keyClick(e, Qt.Key.Key_A)  # other keys do nothing
    assert e.points()[0] == CURVE[0]


def test_curve_editor_focus_ring_only_from_keyboard(app):
    from PySide6.QtGui import QFocusEvent

    e = CurveEditor()
    e.focusInEvent(QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert e._keyboard_focus
    e.focusOutEvent(QFocusEvent(QFocusEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
    assert not e._keyboard_focus
    e.focusInEvent(QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.MouseFocusReason))
    assert not e._keyboard_focus


# --------------------------------------------------------------------------- ColorWheel


def test_color_wheel_drag_picks_hue_and_saturation(app):
    w = ColorWheel()
    w.resize(200, 200)
    live, picked = [], []
    w.colorChanged.connect(live.append)
    w.colorPicked.connect(picked.append)

    QTest.mousePress(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(190, 100))
    move(w, QPoint(100, 2))  # straight up from the centre, past the rim: hue 90, full saturation
    QTest.mouseRelease(w, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(100, 2))

    assert len(live) == 2 and len(picked) == 1
    assert picked[0].hsvHue() == 90 and picked[0].hsvSaturation() == 255

    move(w, QPoint(100, 100))  # not dragging any more: nothing changes
    assert len(live) == 2


def test_color_wheel_value_and_set_color(app):
    w = ColorWheel()
    w.set_color(QColor("#ff0000"))
    assert w.color().name() == "#ff0000"
    w.set_color(QColor("#808080"))  # grey has no hue: the old hue is kept
    assert w._hue == 0 and w._sat == 0
    got = []
    w.colorChanged.connect(got.append)
    w.set_value(400)
    assert w._val == 255 and got
    assert drawn(w, 200, 200)


# --------------------------------------------------------------------------- others


@pytest.mark.parametrize("mode", ["static", "breathing", "color_cycle", "strobe"])
def test_keyboard_preview_modes(app, mode, monkeypatch):
    import faneditor.gui.widgets as widgets

    monkeypatch.setattr(widgets, "animations_enabled", lambda: True)
    k = KeyboardPreview()
    k.show()
    k.set_state("#ff2a6d", mode, "fast", 2, 3)
    for _ in range(5):
        k._step()
    c = k._current()
    assert 0 <= c.alphaF() <= 1
    assert drawn(k)
    k.mousePressEvent(None)  # click replays the effect
    k.set_state("#ff2a6d", mode, "fast", 2, 3, lit=False)
    assert k._current().alphaF() == 0
    assert drawn(k)
    k.close()


def test_keyboard_preview_static_without_animations(app, monkeypatch):
    import faneditor.gui.widgets as widgets

    monkeypatch.setattr(widgets, "animations_enabled", lambda: False)
    k = KeyboardPreview()
    k.set_state("#00ff00", "breathing", "slow", 3, None)
    assert k.max_brightness == 3 and not k._timer.isActive()


def test_history_graph_draws_with_and_without_data(app):
    g = HistoryGraph([("CPU", None), ("GPU", GPU_COLOR)])
    assert drawn(g)
    for t in range(40, 100, 3):
        g.add("CPU", t)
        g.add("GPU", None if t % 2 else t - 5)
    assert drawn(g)


@pytest.mark.parametrize("value", [None, 20, 55, 80, 120])
def test_heat_scale_draws_any_value(app, value):
    for on_band in (False, True):
        h = HeatScale(on_band=on_band)
        h.set_value(value)
        assert drawn(h, 120, 12)


def test_switch_draws_and_toggles(app):
    from PySide6.QtGui import QFocusEvent

    s = Switch("Notifications")
    assert s.sizeHint().width() > 0 and s.minimumSizeHint().width() > 0
    assert drawn(s, 260, 30)
    QTest.mouseClick(s, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(10, 15))
    assert s.isChecked()
    s.focusInEvent(QFocusEvent(QFocusEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
    assert drawn(s, 260, 30)
    s.focusOutEvent(QFocusEvent(QFocusEvent.Type.FocusOut, Qt.FocusReason.TabFocusReason))
    s.setEnabled(False)
    assert drawn(s, 260, 30)


def test_charger_text():
    assert charger_text(None, "in", "out") == ""
    assert charger_text(True, "in", "out") == "in"
    assert charger_text(False, "in", "out") == "out"
