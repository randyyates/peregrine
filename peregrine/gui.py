"""The pill at the top of the screen, the marks Peregrine draws over it, the window and the tray icon."""
import bisect, html, math, os, threading, time
from PySide6 import QtCore, QtGui, QtWidgets
from . import actions, backends, chatgpt, keys, names, paths, whose
from .board import curve, samples, scale_for
from .monitors import spoken
from .pairing import Pairing
from .voice import VOICES

T = QtCore.Qt
ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "icons")


def icon():
    i = QtGui.QIcon()
    for name in os.listdir(ICONS):
        i.addFile(os.path.join(ICONS, name))
    return i


NEAR, BACK, EDGE = 40, 50, 10               # pixels the pill keeps from the pointer, more before it returns, and from the screen's edges


def dodge(area, size, home, at, pointer):
    """Where the pill goes, as (x, y). area: the screen as (x, y, w, h); home: its usual place; at: where it is or is going;
    pointer: (x, y), or None if unknown. It goes aside along its own row, to the side that is nearer to it, and below or
    above the pointer only if it is too long for either side."""
    (w, h), left, top = size, area[0] + EDGE, area[1] + EDGE
    right, bottom = area[0] + area[2] - EDGE - w, area[1] + area[3] - EDGE - h
    fits = lambda p: left <= p[0] <= right and top <= p[1] <= bottom
    if pointer is None:
        return home
    px, py = pointer
    gap = lambda p: math.hypot(max(p[0] - px, 0, px - p[0] - w), max(p[1] - py, 0, py - p[1] - h))
    if gap(home) >= (NEAR if at == home else NEAR + BACK):
        return home
    if fits(at) and gap(at) >= NEAR:
        return at
    beside = [p for p in ((math.floor(px - NEAR - w), home[1]), (math.ceil(px + NEAR), home[1])) if fits(p)]
    over = [p for p in ((home[0], math.ceil(py + NEAR)), (home[0], math.floor(py - NEAR - h))) if fits(p)]
    return min(beside or over or [home], key=lambda p: math.dist(p, at))


class Pill(QtWidgets.QWidget):
    """What Peregrine does, at the top of the screen. It slides out of the pointer's way, and back once that has gone.
    follow: see Desktop.follow_pointer. It is only followed while the pill shows."""
    moved = QtCore.Signal(float, float, float)
    PACE = 0.35                             # how much of the way is left behind in each 16 ms

    def __init__(self, app, colors, follow=None):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "pill")
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.app, self.colors, self.state, self.text = app, colors, "off", ""
        self.logo = icon().pixmap(26, 26)
        self.setFont(QtGui.QFont("Noto Sans", 12))
        self.follow, self.wanted, self.followed, self.turn = follow, False, False, threading.Lock()
        self.home = self.target = self.place = (0, 0)
        self.pointer = None
        self.moved.connect(self.avoid)      # it comes from another thread
        self.slide = QtCore.QTimer(self, interval=16)
        self.slide.timeout.connect(self.step)

    def change(self, state, text):
        if state == "finished":
            return
        if state in ("off", "resting") and not text:
            return self.hide()          # with words, such as why it stopped listening, it says so first
        metrics = QtGui.QFontMetrics(self.font())
        area = self.app.primaryScreen().geometry()
        self.state = state
        self.text = metrics.elidedText(" ".join(text.split()), T.ElideRight, min(1400, area.width() - 2 * EDGE - 88))
        w = metrics.horizontalAdvance(self.text) + 88
        shown, at_home = self.isVisible(), self.place == self.target == self.home
        self.home = area.x() + (area.width() - w) // 2, self.home[1] if shown else area.y() + EDGE
        if not shown or at_home:
            self.target = self.place = self.home
        x = max(area.x() + EDGE, min(self.place[0], area.x() + area.width() - EDGE - w))
        self.place = x, self.place[1]
        self.setGeometry(round(x), round(self.place[1]), w, 42)
        self.show()
        if not shown and self.y() != self.home[1]:      # a Mac puts it below its menu bar
            self.home = self.target = self.place = self.home[0], self.y()
        self.aim()
        self.update()

    def avoid(self, x, y, wide):
        """The pointer is there, in the desktop's units; wide: how many of them all monitors span, or 0 if they are Qt's."""
        if not self.isVisible():
            return
        spans = [s.geometry() for s in self.app.screens()]
        left, top = min(g.x() for g in spans), min(g.y() for g in spans)
        k = (max(g.x() + g.width() for g in spans) - left) / wide if wide else 1
        self.pointer = (left + x * k, top + y * k) if wide else (x, y)
        self.aim()

    def aim(self):
        area = self.app.primaryScreen().geometry().getRect()
        self.target = dodge(area, (self.width(), self.height()), self.home, self.target, self.pointer)
        if self.target != self.place:
            self.slide.start()

    def step(self):
        dx, dy = self.target[0] - self.place[0], self.target[1] - self.place[1]
        if math.hypot(dx, dy) < 1.5:
            self.place = self.target
            self.slide.stop()
        else:
            self.place = self.place[0] + dx * self.PACE, self.place[1] + dy * self.PACE
        self.move(round(self.place[0]), round(self.place[1]))

    def showEvent(self, _):
        self.watch(True)

    def hideEvent(self, _):
        self.slide.stop()
        self.pointer = None                 # it may be anywhere when the pill shows again
        self.watch(False)

    def watch(self, on):
        self.wanted = on
        if self.follow:
            threading.Thread(target=self._watch, daemon=True).start()       # the desktop may take a moment to answer

    def _watch(self):
        with self.turn:                     # whichever comes last sees what is wanted in the end
            if self.wanted == self.followed:
                return
            on = self.wanted
            try:
                self.follow(self.moved.emit if on else None)
                self.followed = on
            except Exception as e:          # then it stays where it is
                print(f"the pill cannot follow the pointer: {e}", flush=True)

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(T.NoPen)
        recording = self.state == "recording"           # unmistakable: all of it is red
        p.setBrush(QtGui.QColor(200, 16, 24) if recording else QtGui.QColor(20, 20, 24, 235))
        p.drawRoundedRect(self.rect(), 21, 21)
        p.drawPixmap(12, 8, self.logo)
        p.setBrush(QtGui.QColor("white" if recording else self.colors[self.state]))
        p.drawEllipse(46, 16, 10, 10)
        p.setPen(QtGui.QColor("white"))
        p.drawText(self.rect().adjusted(66, 0, -16, 0), T.AlignVCenter, self.text)


def contrast(a, b):
    """How well two opaque colours stand out from each other, from 1 to 21, as WCAG counts it."""
    def light(c):
        return sum(k * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
                   for k, v in ((0.2126, c.redF()), (0.7152, c.greenF()), (0.0722, c.blueF())))
    low, high = sorted((light(a), light(b)))
    return (high + 0.05) / (low + 0.05)


def clear(color, on):
    """The colour, made as much darker, or lighter on a dark background, as it takes for a dot in it to be seen there."""
    color, light = QtGui.QColor(color), on.lightness() >= 128
    for _ in range(30):
        if contrast(color, on) >= 3.5:
            break
        color = color.darker(108) if light else color.lighter(108)
    return color.name()


def dark():
    """Whether the window is dark now."""
    return QtWidgets.QApplication.palette().window().color().lightness() < 128


def faint():
    """For words that matter less. The systems' own grey for hints is too faint to read: macOS gives it a contrast of 1.8."""
    return "#b0b6c2" if dark() else "#484e5a"


def look(widget, style):
    """Give a widget a style sheet, in which FAINT is faint()."""
    widget.look = style
    widget.setStyleSheet(style.replace("FAINT", faint()))


def restyle(*widgets):
    """The theme has changed: style sheets keep the old one's colours until they are set again."""
    for widget in widgets:
        if style := getattr(widget, "look", ""):
            widget.setStyleSheet("")
            look(widget, style)


class Theme(QtCore.QObject):
    """How the window looks: light, dark, or as the system, also when that changes while Peregrine runs. The system draws it, except
    where Qt cannot tell it to. The pill, the subtitles and what is drawn on the screen are always light on dark: they lie over anything."""
    P = QtGui.QPalette
    WHOLE = {"light": {P.Window: "#ececec", P.WindowText: "#1b1b1f", P.Base: "#ffffff", P.AlternateBase: "#f4f4f6", P.Text: "#1b1b1f", P.Button: "#f4f4f6",
                       P.ButtonText: "#1b1b1f", P.ToolTipBase: "#ffffff", P.ToolTipText: "#1b1b1f", P.Highlight: "#2563eb",
                       P.HighlightedText: "#ffffff", P.Link: "#094fd1"},
             "dark": {P.Window: "#26272b", P.WindowText: "#eeeef2", P.Base: "#18191c", P.AlternateBase: "#202125", P.Text: "#eeeef2", P.Button: "#37383e",
                      P.ButtonText: "#eeeef2", P.ToolTipBase: "#37383e", P.ToolTipText: "#eeeef2", P.Highlight: "#2563eb",
                      P.HighlightedText: "#ffffff", P.Link: "#7ab0ff"}}

    def __init__(self, app, name="system"):
        super().__init__(app)
        self.app = app
        self.choose(name)

    def set_option(self, name, value):
        if name == "theme":
            self.choose(value)

    def choose(self, name):
        hints, scheme = self.app.styleHints(), T.ColorScheme
        want = {"light": scheme.Light, "dark": scheme.Dark}.get(name, scheme.Unknown)
        if hasattr(hints, "setColorScheme"):            # from Qt 6.8 on
            hints.setColorScheme(want)
        # Where that works nothing may be set by hand: on macOS a palette that lacks a colour turns the buttons on show black.
        if want != scheme.Unknown and hints.colorScheme() != want:
            palette = self.P()
            for role, color in self.WHOLE[name].items():
                palette.setColor(role, QtGui.QColor(color))
            for role in (self.P.WindowText, self.P.Text, self.P.ButtonText):
                palette.setColor(self.P.Disabled, role, QtGui.QColor("#8a8f9a"))
            self.app.setPalette(palette)
        elif self.app.palette().resolveMask():          # one was set by hand before
            self.app.setPalette(self.P())


class Splash(QtWidgets.QWidget):
    """Shows that Peregrine is starting, from its first moment until it can hear and speak. It lies over the other windows; clicks and keys go
    through."""
    closed = QtCore.Signal()

    def __init__(self, app):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.need, self.ready = None, set()     # need: what it waits for, once that is known
        logo = QtWidgets.QLabel(alignment=T.AlignCenter)
        logo.setPixmap(icon().pixmap(128, 128))
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(56, 40, 56, 44)
        layout.setSpacing(14)
        layout.addWidget(logo)
        layout.addWidget(QtWidgets.QLabel("<b style='font-size:20pt; color:white'>Peregrine</b>", alignment=T.AlignCenter))
        layout.addWidget(QtWidgets.QLabel("<span style='color:#dfe3ea'>Getting ready to listen…</span>", alignment=T.AlignCenter))
        layout.addWidget(QtWidgets.QProgressBar(minimum=0, maximum=0, textVisible=False, minimumWidth=220), 0, T.AlignHCenter)
        backends.load("desktop").prepare_window(self, "pill")
        self.adjustSize()
        area = app.primaryScreen().geometry()
        self.move(area.center() - self.rect().center())
        self.show()

    def wait_for(self, *need):
        """Close as soon as each of these was told with got()."""
        self.need = set(need)
        self._look()

    def got(self, what):
        self.ready.add(what)
        self._look()

    def change(self, state, text):
        if state in ("error", "off", "resting", "stopped"):
            self.done()                         # there is nothing to wait for, and the words are to be seen

    def done(self):
        self.wait_for()

    def _look(self):
        if self.need is not None and self.need <= self.ready and self.isVisible():
            self.close()
            self.closed.emit()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(T.NoPen)
        p.setBrush(QtGui.QColor(20, 20, 24, 240))
        p.drawRoundedRect(self.rect(), 24, 24)


class HeldButton(QtWidgets.QWidget):
    """Something waits to be said until the user's video is paused: a big button in the middle of the left edge of the monitor that
    Peregrine works on. It blinks gently, and never fades so far that it could be missed. Clicking it does not take the keyboard.
    where: gives the name of the monitor with Peregrine's own desktop, or None for the whole desktop."""
    clicked = QtCore.Signal()
    SIZE, PERIOD, FAINT = (132, 168), 2.4, 0.45         # pixels; seconds from bright to bright; how faint it gets in between

    def __init__(self, app, where=lambda: None):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "sign")
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.app, self.where, self.n, self.began, self.raised = app, where, 0, 0.0, 0.0
        self.logo = icon().pixmap(56, 56)
        self.setFont(QtGui.QFont("Noto Sans", 12, QtGui.QFont.DemiBold))
        self.setCursor(T.PointingHandCursor)
        self.setAccessibleName("Hear what Peregrine has to say")
        self.resize(*self.SIZE)
        self.timer = QtCore.QTimer(self, interval=50)
        self.timer.timeout.connect(self.blink)

    def change(self, n):
        """So many things wait."""
        self.n = n
        if not n or self.where() is None:
            self.timer.stop()
            return self.hide()
        if not self.isVisible():
            self.began = time.monotonic()
        if not self.place():
            return self.hide()
        self.show()
        self.raise_()
        self.timer.start()
        self.update()

    def place(self):
        """Monitors come and go, and Peregrine may move to another."""
        where = self.where()
        screen = next((s for s in self.app.screens() if s.name() == where), None)
        if screen is None:
            return False
        area = screen.geometry()
        at = QtCore.QPoint(area.x(), area.y() + (area.height() - self.height()) // 2)
        if self.pos() != at:
            self.move(at)
        return True

    def light(self, now):
        """From FAINT to 1, in a smooth wave that begins bright."""
        return self.FAINT + (1 - self.FAINT) * (1 + math.cos(2 * math.pi * (now - self.began) / self.PERIOD)) / 2

    def blink(self):
        if not self.place():
            return self.hide()
        if time.monotonic() - self.raised > self.PERIOD:
            self.raised = time.monotonic()
            self.raise_()                   # a board or a mark may have been put over it
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == T.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setOpacity(self.light(time.monotonic()))
        p.setPen(QtGui.QPen(QtGui.QColor("white"), 3))
        p.setBrush(QtGui.QColor("#7a3fc4"))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(-24, 2, -2, -2), 24, 24)       # flush with the edge
        p.drawPixmap((self.width() - 56) // 2, 22, self.logo)
        p.setPen(QtGui.QColor("white"))
        p.drawText(QtCore.QRect(0, 86, self.width() - 4, 66), T.AlignCenter, "Click to\nhear me" + (f" ({self.n})" if self.n > 1 else ""))


class Subtitles(QtWidgets.QWidget):
    """What Peregrine says, near the bottom of the screen."""
    def __init__(self, app):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "subtitles")
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.app, self.text = app, ""
        self.setFont(QtGui.QFont("Noto Sans", 22, QtGui.QFont.Medium))
        self.timer = QtCore.QTimer(singleShot=True)
        self.timer.timeout.connect(self.hide)

    def change(self, text, spoken):
        """spoken: the seconds that the voice takes for it; stay until it ends. 0: stay long enough to read."""
        if not text:
            return self.timer.start(900)
        self.text = " ".join(text.split())
        area = self.app.primaryScreen().geometry()
        box = QtGui.QFontMetrics(self.font()).boundingRect(
            0, 0, round(area.width() * 0.6), 2000, T.AlignCenter | T.TextWordWrap, self.text)
        w, h = box.width() + 56, box.height() + 28
        self.setGeometry(area.x() + (area.width() - w) // 2, area.y() + area.height() - h - 110, w, h)
        self.timer.start(max(30000, round(spoken * 1000) + 5000) if spoken else 2000 + 350 * len(self.text.split()))
        self.show()
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(T.NoPen)
        p.setBrush(QtGui.QColor(10, 12, 18, 215))
        p.drawRoundedRect(self.rect(), 16, 16)
        p.setPen(QtGui.QColor("white"))
        p.drawText(self.rect().adjusted(28, 14, -28, -14), T.AlignCenter | T.TextWordWrap, self.text)


def on_desktop(mark, k):
    """A mark's numbers, in screenshot pixels, as Qt desktop coordinates: the screenshot's width spans the stream's whole
    width, whether that is one monitor or several side by side."""
    (ox, oy), (sw, sh), (fw, fh) = mark["origin"], mark["size"], mark["frame"]
    kx, ky = sw * k / fw, sh * k / fh
    to = {"x": lambda n: (ox + n * sw / fw) * k, "y": lambda n: (oy + n * sh / fh) * k, "r": lambda n: n * kx, "n": lambda n: n,
          "w": lambda n: n * kx, "h": lambda n: n * ky}         # a size, unlike a place, does not depend on where the monitor is
    axes = actions.DRAW[mark["kind"]][0].rstrip("+") * 16
    return [to[a](n) for n, a in zip(mark["numbers"], axes)]


class Pane(QtWidgets.QWidget):
    """The overlay on one monitor: it paints whatever of the marks falls on it."""
    def __init__(self, overlay):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "overlay")
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.overlay = overlay

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.translate(-self.x(), -self.y())   # the marks are in desktop coordinates
        self.overlay.paint(p)


class Badge(QtWidgets.QWidget):
    """A small sign at the top-left of what Peregrine can draw on, saying which monitors those are. Drag it out of the way."""
    def __init__(self, overlay):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "sign")
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.overlay, self.text, self.grab_at = overlay, "", None
        self.logo = icon().pixmap(20, 20)
        self.setFont(QtGui.QFont("Noto Sans", 10))
        self.setCursor(T.OpenHandCursor)
        self.setToolTip("Peregrine draws here. Drag to move")

    def place(self, text, region):
        self.text = text
        w = QtGui.QFontMetrics(self.font()).horizontalAdvance(text) + 52
        self.resize(w, 30)
        dx, dy = self.overlay.badge_at
        self.move(round(region.x() + min(dx, region.width() - w)), round(region.y() + min(dy, region.height() - 30)))
        self.show()
        self.raise_()
        self.update()

    def mousePressEvent(self, e):
        self.grab_at = e.globalPosition() - QtCore.QPointF(self.pos())
        self.setCursor(T.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self.grab_at is not None:
            to = (e.globalPosition() - self.grab_at).toPoint()
            self.move(to)
            region = self.overlay.region    # kept from then on, for as long as Peregrine runs
            self.overlay.badge_at = (max(0.0, to.x() - region.x()), max(0.0, to.y() - region.y()))

    def mouseReleaseEvent(self, e):
        self.grab_at = None
        self.setCursor(T.OpenHandCursor)

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(QtGui.QPen(QtGui.QColor(Overlay.INKS["amber"]), 1.5))
        p.setBrush(QtGui.QColor(20, 20, 24, 220))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        p.drawPixmap(8, 5, self.logo)
        p.setPen(QtGui.QColor("white"))
        p.drawText(self.rect().adjusted(34, 0, -10, 0), T.AlignVCenter, self.text)


def region_name(screens, region):
    """Which monitors the region is, in words: "both monitors", "the left monitor", "DP-1"."""
    inside = [name for name, g in screens if QtCore.QRectF(g).intersected(region).width() > 1]
    if len(inside) == len(screens) > 1:
        return "both monitors" if len(screens) == 2 else "all monitors"
    if len(inside) == 1 and len(screens) == 2:
        return spoken(inside[0], [(name, *g.getRect()) for name, g in screens])
    return ", ".join(inside) or "the screen"


class BoardPane(QtWidgets.QWidget):
    """The board itself, on one monitor: a dark slate that hides what is below it. It takes the user's clicks, so that
    nothing hidden is clicked by mistake, but never the keyboard. Peregrine puts it aside to use the apps below."""
    SLATE = QtGui.QColor("#1b2226")

    def __init__(self):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowDoesNotAcceptFocus)
        backends.load("desktop").prepare_window(self, "board")
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.setToolTip("Peregrine's board. Say “put the board aside” or “close the board”")

    def paintEvent(self, _):
        QtGui.QPainter(self).fillRect(self.rect(), self.SLATE)


class Overlay(QtCore.QObject):
    """Marks over the screen that point things out (see actions.DRAW), each in one of the INKS and BRUSHES, on whichever
    monitors the screenshots show: one, or all of them. Clicks and keys go through to the windows below. Each mark fades
    away by itself after LIFE seconds; clear() takes all away."""
    LIFE, FADE, GROW, PING = 20.0, 1.5, 0.3, 2.4        # seconds
    INKS = {"amber": "#ffb02e", "red": "#ff4d4d", "green": "#3ddc84", "blue": "#4c9aff", "purple": "#b57bff", "white": "#ffffff"}
    WIDTHS = {"thin": 3, "": 5, "thick": 9}
    HALO = QtGui.QColor(0, 0, 0, 150)

    def __init__(self, app):
        super().__init__()
        self.app, self.marks, self.leaving = app, [], None     # leaving: when clear() began to fade them all out
        self.panes, self.region, self.screens = [], QtCore.QRectF(), []     # region: what the screenshots show
        self.font = QtGui.QFont("Noto Sans", 15, QtGui.QFont.Medium)
        self.badge, self.badge_at = None, (12.0, 48.0)     # below the top edge's menu bars, by default
        self.board, self.slates = None, []  # the board: {"rect", "name", "glass", "aside"}; its panes
        self.named = []                     # the monitors as (name, x, y, w, h), primary first: read from other threads
        self.remember_screens()
        self.timer = QtCore.QTimer(self, interval=33)       # owned by the overlay: it can never outlive it
        self.timer.timeout.connect(self.tick)

    def remember_screens(self):
        primary = self.app.primaryScreen()
        ordered = sorted(self.app.screens(), key=lambda s: s is not primary)
        self.named = [(s.name(), *s.geometry().getRect()) for s in ordered]

    def apply(self, mark):
        """mark: {"kind": "clear"}, a kind from actions.DRAW with its numbers in screenshot pixels, its label, its style,
        and where the screenshots come from: origin, size and frame (see Desktop.place). Or the board: {"kind": "board",
        "rect" in screenshot pixels, "name", "glass", and the same three}, or "board-off", "board-aside", "board-back"."""
        if mark["kind"] == "clear":
            return self.clear()
        if mark["kind"] in ("board-off", "board-aside", "board-back"):
            self._board(mark["kind"])
            if "hidden" in mark:
                # Let queued paint events reach the compositor before input.
                QtCore.QTimer.singleShot(32, mark["hidden"].set)
            return
        self.remember_screens()
        named = [(s.name(), s.geometry()) for s in self.app.screens()]
        screens = [g for _, g in named]
        (ox, oy), (sw, sh) = mark.get("stream", (mark["origin"], mark["size"]))     # all that is shared, not only the view
        k = scale_for([g.getRect() for g in screens], (ox, oy), (sw, sh)) or 1.0
        region = QtCore.QRectF(ox * k, oy * k, sw * k, sh * k)
        if self.marks and region != self.region:
            self.marks = []                 # what is shared changed: the old marks would land in the wrong place
        self.region, self.screens = region, [QtCore.QRectF(g) for g in screens]
        if mark["kind"] == "board":
            rect = QtCore.QRectF(*on_desktop({**mark, "kind": "rect", "numbers": mark["rect"]}, k))
            rect = rect.intersected(self._limit(rect, mark, k))
            self.marks, self.leaving = [], None         # a new board is a clean one
            self.board = {"rect": rect, "name": mark["name"], "glass": mark["glass"], "aside": False}
        else:
            style = {"ink": "amber", "brush": "solid", "width": "", **(mark.get("style") or {})}
            shape = on_desktop(mark, k)
            self.marks.append({"kind": mark["kind"], "shape": shape, "limit": self._limit(self._extent(mark["kind"], shape), mark, k), "label": mark["label"], "style": style,
                               "at": time.monotonic(), "keep": bool(self.board)})     # what is on the board stays
            self.leaving = None
        if self.board and self.board["aside"]:
            self.board["aside"] = False     # drawing on it brings it back
        self._show()

    @staticmethod
    def _extent(kind, shape):
        """The area that the numbers of a mark span."""
        axes = actions.DRAW[kind][0]
        if axes == "xywh":
            return QtCore.QRectF(*shape)
        points = list(zip(shape[::2], shape[1::2])) if axes in ("xyxy", "xy+") else [shape[:2]]
        xs, ys = [x for x, _ in points], [y for _, y in points]
        return QtCore.QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def _limit(self, extent, mark, k):
        """Where a mark has to stay: the monitor it lies on, else those that the screenshot shows; and on the board, if it begins there."""
        (ox, oy), (sw, sh), (fw, _) = mark["origin"], mark["size"], mark["frame"]
        slack = sw * k / fw + 1             # a screenshot's pixel can be several of the screen's
        within = lambda g, room: g.left() - room <= extent.left() and extent.right() <= g.right() + room and \
            g.top() - room <= extent.top() and extent.bottom() <= g.bottom() + room         # contains() is never true of a line
        shown = [g for g in self.screens if g.intersects(self.region)]
        view = QtCore.QRectF(ox * k, oy * k, sw * k, sh * k).adjusted(slack, slack, -slack, -slack)
        on = next(([g] for room in (0, slack) for g in shown if within(g, room)), None) or [g for g in shown if g.intersects(view)]
        limit = QtCore.QRectF()
        for g in on:
            limit = limit.united(g)
        limit = limit.intersected(self.region) if on else self.region
        board = self.board and mark["kind"] != "board" and self.board["rect"]
        if board and board.adjusted(-slack, -slack, slack, slack).contains(extent.topLeft()) and board.intersects(limit):
            limit = limit.intersected(board)
        return limit

    def _show(self):
        screens = [QtCore.QRectF(g) for g in self.screens]
        board = self.board
        self._cover([g.toRect() for g in screens if self.region.intersects(g)] if not (board and board["aside"]) else [])
        slates = [] if not board or board["glass"] or board["aside"] else \
            [g.intersected(board["rect"]).toRect() for g in screens if g.intersects(board["rect"])]
        while len(self.slates) < len(slates):
            self.slates.append(BoardPane())
        for slate, area in zip(self.slates, slates):
            slate.setGeometry(area)
            slate.show()
        for slate in self.slates[len(slates):]:
            slate.hide()
        for pane in self.panes:             # the marks over the board
            if pane.isVisible():
                pane.raise_()
        named = [(n, QtCore.QRect(x, y, w, h)) for n, x, y, w, h in self.named]
        self.badge = self.badge or Badge(self)
        if board:
            text = f"Peregrine's board: {board['name']}" + (" (put aside)" if board["aside"] else "")
            self.badge.place(text, board["rect"])
        elif self.marks:
            self.badge.place(f"Peregrine draws on {region_name(named, self.region)}", self.region)
        self.timer.start()
        self.update()

    def _board(self, kind):
        if not self.board:
            return
        if kind == "board-off":
            self.board, self.marks, self.leaving = None, [], None
        else:
            self.board["aside"] = kind == "board-aside"
        self._show()
        if not self.board and not self.marks:
            self._cover([])

    def _cover(self, areas):
        """A pane on each monitor the screenshots show, and none elsewhere."""
        while len(self.panes) < len(areas):
            self.panes.append(Pane(self))
        for pane, area in zip(self.panes, areas):
            if pane.geometry() != area:
                pane.setGeometry(area)
            pane.show()
        for pane in self.panes[len(areas):]:
            pane.hide()
        if not areas and self.badge and not self.board:
            self.badge.hide()

    def isVisible(self):
        return any(pane.isVisible() for pane in self.panes)

    def close(self):
        """Stop, and take every window of it away."""
        self.timer.stop()
        for window in [*self.panes, *self.slates, *([self.badge] if self.badge else [])]:
            window.hide()
            window.deleteLater()
        self.panes, self.slates, self.badge, self.marks, self.board = [], [], None, [], None

    def update(self):
        for pane in self.panes:
            if pane.isVisible():
                pane.update()

    def clear(self):
        if self.marks and not self.leaving:
            self.leaving = time.monotonic()

    def opacity(self, mark, now):
        age = now - mark["at"]
        out = min(1.0, (now - self.leaving) / 0.3) if self.leaving else \
            0.0 if mark.get("keep") else max(0.0, (age - self.LIFE + self.FADE) / self.FADE)
        return min(1.0, age / self.GROW) * (1 - out)

    def tick(self):
        now = time.monotonic()
        self.marks = [m for m in self.marks if self.opacity(m, now) > 0 or now - m["at"] < self.GROW]
        if not self.marks:
            self.leaving = None
            self.timer.stop()
            if self.board:
                return self.update()        # an empty board stays up
            return self._cover([])
        if self.leaving or any(now - m["at"] < self.GROW or now - m["at"] > self.LIFE - self.FADE or
                               m["kind"] == "ping" and now - m["at"] < self.PING for m in self.marks):
            self.update()                   # still only while something moves

    def paint(self, p):
        """Everything, in desktop coordinates. Each pane shows its own part of it."""
        p.setFont(self.font)
        now = time.monotonic()
        self.placed = []                    # labels painted so far: the next one keeps clear of them
        lit = [m for m in self.marks if m["kind"] == "spotlight"]
        if lit:                             # one dark layer with a hole for each: spotlights never darken each other
            dark = QtGui.QPainterPath()
            for m in lit:
                around = QtGui.QPainterPath()
                around.addRect(m["limit"])
                dark = dark.united(around)
            for m in lit:
                hole = QtGui.QPainterPath()
                self.style, self.limit, self.ink = m["style"], m["limit"], QtGui.QColor("black")
                hole.addRoundedRect(self._area(m["shape"], 8), 12, 12)
                dark = dark.subtracted(hole)
            p.setOpacity(max(self.opacity(m, now) for m in lit))
            p.fillPath(dark, QtGui.QColor(0, 0, 0, 150))
        if self.board and not self.board["aside"]:      # its edge, so that it is clear where the board ends
            p.setOpacity(1.0)
            pen = QtGui.QPen(QtGui.QColor(self.INKS["amber"]), 2, T.DashLine if self.board["glass"] else T.SolidLine)
            p.setPen(pen)
            p.setBrush(T.NoBrush)
            p.drawRoundedRect(self.board["rect"].adjusted(1, 1, -1, -1), 6, 6)
        for m in self.marks:
            alpha = self.opacity(m, now)
            if alpha <= 0:
                continue
            p.setOpacity(alpha)
            self.ink = QtGui.QColor(self.INKS.get(m["style"]["ink"], self.INKS["amber"]))
            self.style, self.text, self.limit = m["style"], m["label"], m["limit"]
            grow = 1 + 0.35 * (1 - min(1.0, (now - m["at"]) / self.GROW)) ** 2      # comes in a little larger, then settles
            p.save()
            p.setClipRect(self.limit)       # nothing reaches onto the monitor or the windows beside it
            box = getattr(self, "_" + m["kind"])(p, m["shape"], grow, now - m["at"])
            if m["label"] and m["kind"] not in ("write", "box", "plot"):     # those show their text themselves
                self._tag(p, m["label"], box, m["kind"], m["shape"])
            p.restore()

    def _bounds(self, point):
        """The monitor a label at point belongs on, so that it is never cut in two at the edge between monitors."""
        for screen in self.screens:
            if screen.contains(point) and self.region.intersects(screen):
                return screen.intersected(self.region)
        return self.region

    # ---- brushes ----
    def _pens(self, fill):
        """The pens one stroke is drawn with, from the outside in, for the brush of the mark being painted."""
        brush, w = self.style["brush"], self.WIDTHS.get(self.style["width"], 5)
        ink = QtGui.QColor(self.ink)
        if brush == "marker":               # a broad, see-through highlighter: no outline
            ink.setAlpha(110)
            return [QtGui.QPen(ink, w * 3.5, T.SolidLine, T.FlatCap if not fill else T.RoundCap, T.RoundJoin)]
        if brush == "glow":
            pens = []
            for extra, a in ((16, 35), (10, 60), (5, 110)):
                c = QtGui.QColor(self.ink)
                c.setAlpha(a)
                pens.append(QtGui.QPen(c, w + extra, T.SolidLine, T.RoundCap, T.RoundJoin))
            return pens + [QtGui.QPen(ink, w, T.SolidLine, T.RoundCap, T.RoundJoin)]
        pens = []
        for color, width in ((self.HALO, w + 4), (ink, w)):
            pen = QtGui.QPen(color, width, T.SolidLine, T.RoundCap, T.RoundJoin)
            if brush == "dashed" and not fill:
                pen.setDashPattern([3, 2.2])
                pen.setCapStyle(T.FlatCap)
            elif brush == "dotted" and not fill:
                pen.setDashPattern([0.01, 2.0])
            pens.append(pen)
        return pens

    def _stroke(self, p, draw, fill=None, solid=False):
        """solid: the shape itself is filled (an arrowhead, a badge), so dashes would only break it up."""
        for pen in self._pens(solid):
            p.setPen(pen)
            p.setBrush(T.NoBrush)
            draw()
        if fill:
            p.setPen(T.NoPen)
            p.setBrush(fill)
            draw()

    def _tint(self, alpha):
        c = QtGui.QColor(self.ink)
        c.setAlpha(alpha)
        return c

    # ---- shapes: each draws itself and returns the area its label goes by ----
    def _circle(self, p, shape, grow, age):
        x, y, r = shape
        r = max(14.0, r) * grow
        self._stroke(p, lambda: p.drawEllipse(QtCore.QPointF(x, y), r, r))
        return QtCore.QRectF(x - r, y - r, 2 * r, 2 * r)

    def _area(self, shape, pad, below=0):
        """The rectangle of a shape with a size, pad larger on each side, cut so that all four of its edges can be seen. below: what else
        needs room under it."""
        x, y, w, h = shape
        rect = QtCore.QRectF(x - pad, y - pad, w + 2 * pad, h + 2 * pad)
        edge = max(pen.widthF() for pen in self._pens(False)) / 2
        seen = rect.intersected(self.limit.adjusted(edge, edge, -edge, -edge - below))
        return seen if seen.width() > 1 and seen.height() > 1 else rect

    def _highlight(self, p, shape, grow, age):
        rect = self._area(shape, 4 + 10 * (grow - 1))
        self._stroke(p, lambda: p.drawRoundedRect(rect, 8, 8), self._tint(55))
        return rect

    def _rect(self, p, shape, grow, age):
        rect = self._area(shape, 4 + 10 * (grow - 1))
        self._stroke(p, lambda: p.drawRoundedRect(rect, 6, 6))
        return rect

    def _spotlight(self, p, shape, grow, age):
        rect = self._area(shape, 8)
        self._stroke(p, lambda: p.drawRoundedRect(rect, 12, 12))
        return rect

    def _reach(self, grow):
        return min(1.0, (2 - grow) ** 3) if grow > 1 else 1.0      # lines shoot out from their start

    def _line(self, p, shape, grow, age):
        x1, y1, x2, y2 = shape
        f = self._reach(grow)
        end = QtCore.QPointF(x1 + (x2 - x1) * f, y1 + (y2 - y1) * f)
        self._stroke(p, lambda: p.drawLine(QtCore.QPointF(x1, y1), end))
        return QtCore.QRectF(QtCore.QPointF(min(x1, x2), min(y1, y2)), QtCore.QPointF(max(x1, x2), max(y1, y2)))

    def _arrow(self, p, shape, grow, age):
        x1, y1, x2, y2 = shape
        length = math.hypot(x2 - x1, y2 - y1)
        if length < 1:
            return self._circle(p, [x2, y2, 14], grow, age)
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        reach = self._reach(grow)
        tip = QtCore.QPointF(x2 - ux * 6, y2 - uy * 6)               # stops just short of what it points at
        tip = QtCore.QPointF(x1 + (tip.x() - x1) * reach, y1 + (tip.y() - y1) * reach)
        head = min(26.0, length * 0.4) * (1.3 if self.style["width"] == "thick" else 1)
        wing = lambda side: QtCore.QPointF(tip.x() - ux * head - side * uy * head * 0.55, tip.y() - uy * head + side * ux * head * 0.55)
        neck = QtCore.QPointF(tip.x() - ux * head * 0.8, tip.y() - uy * head * 0.8)
        self._stroke(p, lambda: p.drawLine(QtCore.QPointF(x1, y1), neck))
        triangle = QtGui.QPolygonF([tip, wing(1), wing(-1)])
        self._stroke(p, lambda: p.drawPolygon(triangle), self.ink, solid=True)
        return QtCore.QRectF(QtCore.QPointF(x1, y1), QtCore.QSizeF(0, 0))           # the label goes at the tail

    def _path(self, p, shape, grow, age):
        """A freehand stroke through the points, rounded off between them."""
        points = [QtCore.QPointF(shape[i], shape[i + 1]) for i in range(0, len(shape) - 1, 2)]
        path = QtGui.QPainterPath(points[0])
        for a, b in zip(points[1:-1], points[2:]):
            path.quadTo(a, (a + b) / 2)
        path.lineTo(points[-1])
        f = self._reach(grow)
        if f < 1:
            path = QtGui.QPainterPath(path)
            cut = QtGui.QPainterPath(points[0])
            for i in range(1, 41):
                t = f * i / 40
                cut.lineTo(path.pointAtPercent(t))
            path = cut
        self._stroke(p, lambda: p.drawPath(path))
        return QtGui.QPolygonF(points).boundingRect()

    def _cross(self, p, shape, grow, age):
        x, y, r = shape
        r = max(12.0, r) * grow
        self._stroke(p, lambda: (p.drawLine(QtCore.QPointF(x - r, y - r), QtCore.QPointF(x + r, y + r)),
                                 p.drawLine(QtCore.QPointF(x - r, y + r), QtCore.QPointF(x + r, y - r))))
        return QtCore.QRectF(x - r, y - r, 2 * r, 2 * r)

    def _check(self, p, shape, grow, age):
        x, y, r = shape
        r = max(12.0, r) * grow
        tick = QtGui.QPolygonF([QtCore.QPointF(x - r, y), QtCore.QPointF(x - r * 0.3, y + r * 0.7), QtCore.QPointF(x + r, y - r * 0.8)])
        self._stroke(p, lambda: p.drawPolyline(tick))
        return QtCore.QRectF(x - r, y - r, 2 * r, 2 * r)

    def _number(self, p, shape, grow, age):
        """A numbered badge, for steps in order."""
        x, y, n = shape
        text = str(round(n))
        r = max(17.0, QtGui.QFontMetricsF(self.font).horizontalAdvance(text) / 2 + 9) * grow
        self._stroke(p, lambda: p.drawEllipse(QtCore.QPointF(x, y), r, r), self.ink, solid=True)
        p.setPen(QtGui.QColor("#14141a") if self.style["ink"] in ("amber", "green", "white") else QtGui.QColor("white"))
        p.drawText(QtCore.QRectF(x - r, y - r, 2 * r, 2 * r), T.AlignCenter, text)
        return QtCore.QRectF(x - r, y - r, 2 * r, 2 * r)

    def _ping(self, p, shape, grow, age):
        """Rings that spread out from a point, three times, then a dot that stays."""
        x, y = shape
        if age < self.PING:
            phase = (age % 0.8) / 0.8
            ring = self._tint(round(255 * (1 - phase)))
            p.setPen(QtGui.QPen(ring, 4))
            p.setBrush(T.NoBrush)
            p.drawEllipse(QtCore.QPointF(x, y), 10 + 50 * phase, 10 + 50 * phase)
        self._stroke(p, lambda: p.drawEllipse(QtCore.QPointF(x, y), 7, 7), self.ink, solid=True)
        return QtCore.QRectF(x - 14, y - 14, 28, 28)

    # ---- for the board: text, labelled boxes and plots ----
    SIZES = {"small": 13, "": 18, "large": 26, "title": 38}

    def _font(self, size=None):
        f = QtGui.QFont("Noto Sans", self.SIZES.get(self.style.get("size", "") if size is None else size, 18))
        f.setWeight(QtGui.QFont.Bold if self.style.get("size") == "title" and size is None else QtGui.QFont.Medium)
        return f

    def _words(self, p, rect, text, flags, font, color=None):
        """Text that can be read on any background: a dark edge round light letters."""
        p.setFont(font)
        path = QtGui.QPainterPath()
        lines = QtGui.QFontMetricsF(font)
        y = rect.top()
        for line in self._wrap(text, font, rect.width()):
            w = lines.horizontalAdvance(line)
            x = rect.left() + (rect.width() - w) / 2 if flags & T.AlignHCenter else rect.left()
            path.addText(QtCore.QPointF(x, y + lines.ascent()), font, line)
            y += lines.lineSpacing()
        if flags & T.AlignVCenter:
            path.translate(0, (rect.height() - (y - rect.top())) / 2)
        p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 200), 4, T.SolidLine, T.RoundCap, T.RoundJoin))
        p.setBrush(T.NoBrush)
        p.drawPath(path)
        p.setPen(T.NoPen)
        p.setBrush(color or self.ink)
        p.drawPath(path)
        p.setFont(self.font)
        return QtCore.QRectF(rect.left(), rect.top(), rect.width(), y - rect.top())

    def _wrap(self, text, font, width):
        metrics, out = QtGui.QFontMetricsF(font), []
        for para in text.split("\n"):
            line = ""
            for word in para.split(" "):
                trial = f"{line} {word}" if line else word
                if line and metrics.horizontalAdvance(trial) > width:
                    out.append(line)
                    line = word
                else:
                    line = trial
            out.append(line)
        return out

    def _room(self, x, y):
        """How far text starting at x, y may run before it wraps: to the board's edge, or the monitor's."""
        edge = self.board["rect"] if self.board and self.board["rect"].contains(QtCore.QPointF(x, y)) else \
            self._bounds(QtCore.QPointF(x, y))
        return max(80.0, edge.right() - x - 12)

    def _write(self, p, shape, grow, age):
        x, y = shape
        return self._words(p, QtCore.QRectF(x, y, self._room(x, y), 10000), self.text, T.AlignLeft, self._font())

    def _box(self, p, shape, grow, age):
        rect = self._area(shape, 0)
        self._stroke(p, lambda: p.drawRoundedRect(rect, 10, 10), QtGui.QColor(20, 24, 28, 200))
        if self.text:
            self._words(p, rect.adjusted(10, 6, -10, -6), self.text, T.AlignHCenter | T.AlignVCenter, self._font(""),
                        QtGui.QColor("white"))
        return rect

    def _plot(self, p, shape, grow, age):
        """Axes, the curve of the formula over its range of x, and the formula itself in the corner."""
        rect = self._area(shape, 0, 24)     # the ends of the axis are named below it
        low, high = self.style.get("range", (-10.0, 10.0))
        points, (bottom, top) = samples(curve(self.text), low, high)
        to = lambda x, y: QtCore.QPointF(rect.left() + (x - low) / (high - low) * rect.width(),
                                         rect.bottom() - (y - bottom) / (top - bottom) * rect.height())
        dim = QtGui.QColor(255, 255, 255, 110)
        p.setPen(QtGui.QPen(dim, 1.5))
        p.setBrush(T.NoBrush)
        ax = to(0, 0)
        x0 = min(max(ax.x(), rect.left()), rect.right())
        y0 = min(max(ax.y(), rect.top()), rect.bottom())
        p.drawLine(QtCore.QPointF(rect.left(), y0), QtCore.QPointF(rect.right(), y0))
        p.drawLine(QtCore.QPointF(x0, rect.top()), QtCore.QPointF(x0, rect.bottom()))
        small = self._font("small")
        p.setFont(small)
        p.setPen(dim)
        n = lambda v: f"{v:.3g}"
        p.drawText(QtCore.QRectF(rect.left(), y0 + 2, 80, 20), T.AlignLeft, n(low))
        p.drawText(QtCore.QRectF(rect.right() - 80, y0 + 2, 80, 20), T.AlignRight, n(high))
        p.drawText(QtCore.QRectF(x0 + 4, rect.top(), 80, 20), T.AlignLeft, n(top))
        p.drawText(QtCore.QRectF(x0 + 4, rect.bottom() - 20, 80, 20), T.AlignLeft, n(bottom))
        path, last = QtGui.QPainterPath(), None
        reach = self._reach(grow)
        for x, y in points[:max(2, round(len(points) * reach))]:
            if y is None or not bottom - (top - bottom) <= y <= top + (top - bottom):
                last = None                 # a gap, or far off: lift the pen
                continue
            q = to(x, min(max(y, bottom), top))
            if last is None or abs(y - last) > (top - bottom) * 0.9:
                path.moveTo(q)              # a jump across an asymptote is not part of the curve
            else:
                path.lineTo(q)
            last = y
        p.save()
        p.setClipRect(rect.adjusted(-4, -4, 4, 4))
        self._stroke(p, lambda: p.drawPath(path))
        p.restore()
        self._words(p, QtCore.QRectF(rect.left() + 6, rect.top() + 4, rect.width() - 12, 40), "y = " + self.text,
                    T.AlignLeft, small, QtGui.QColor("white"))
        return rect

    def _label(self, p, shape, grow, age):
        return QtCore.QRectF(shape[0], shape[1], 0, 0)

    def _tag(self, p, text, near, kind, shape):
        """The label in a dark pill: on its point, behind the tail of an arrow, beside a number, or under (else over) the rest."""
        size = QtGui.QFontMetricsF(self.font).size(0, text) + QtCore.QSizeF(28, 14)
        edge = self._bounds(near.center())
        edge = edge.intersected(self.limit) if edge.intersects(self.limit) else edge
        x, y = near.center().x() - size.width() / 2, near.center().y() - size.height() / 2
        if kind == "arrow":                 # carry on the line backwards, so that the pill never covers it
            x1, y1, x2, y2 = shape
            length = math.hypot(x2 - x1, y2 - y1) or 1
            ux, uy = (x2 - x1) / length, (y2 - y1) / length
            reach = 6 + min(size.width() / 2 / max(abs(ux), 1e-6), size.height() / 2 / max(abs(uy), 1e-6))
            x, y = x - ux * reach, y - uy * reach
        elif kind == "number":              # beside the badge: on its right, or its left if the screen ends there
            x = near.right() + 8 if near.right() + 8 + size.width() <= edge.right() - 4 else near.left() - 8 - size.width()
        elif kind != "label":
            y = near.bottom() + 10
            if y + size.height() > edge.bottom() - 4:
                y = near.top() - 10 - size.height()
        fit = lambda x, y: QtCore.QRectF(max(edge.left() + 4, min(x, edge.right() - size.width() - 4)),
                                         max(edge.top() + 4, min(y, edge.bottom() - size.height() - 4)), size.width(), size.height())
        rect, step = fit(x, y), size.height() + 6
        for n in range(1, 9):               # labels side by side would cover each other: stack them, above first
            if not any(rect.intersects(other) for other in self.placed):
                break
            rect = fit(x, y + (-1 if n % 2 else 1) * step * ((n + 1) // 2))
        self.placed.append(rect)
        p.setPen(QtGui.QPen(self.ink, 2))
        p.setBrush(QtGui.QColor(10, 12, 18, 225))
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        p.setPen(QtGui.QColor("white"))
        p.drawText(rect, T.AlignCenter, text)


class Chat(QtWidgets.QScrollArea):
    """The conversation: the user's bubbles on the right, Peregrine's on the left, its steps as small notes.
    To measure a message takes a millisecond or two. So while the window is resized only those in view are measured anew at
    each step, and the others once it has come to rest, a few at a time. Until 0.17.2 all were, up to 500 at every step."""
    KEEP = 500
    REST, BATCH = 120, 0.008                # ms without a resize before the others are measured, and seconds of that at a time
    LOOKS = {"you": "background: #2563eb; color: white", "peregrine": "background: rgba(127, 127, 127, 60); color: palette(text)",
             "alert": "background: rgba(255, 92, 92, 60); border: 1px solid #ff5c5c; color: palette(text)"}

    def __init__(self):
        super().__init__(widgetResizable=True, horizontalScrollBarPolicy=T.ScrollBarAlwaysOff)
        self.items, self.speaker, self.follow = [], None, True
        self.anchor, self.placing = None, False     # while the user reads further up: (the message at the top, how far below it is)
        self.late = QtCore.QTimer(self, singleShot=True)
        self.late.timeout.connect(self._catch_up)
        inside = QtWidgets.QWidget()
        inside.setMinimumWidth(1)           # as wide as the view, also while a message out of view is still too wide for it
        self.column = QtWidgets.QVBoxLayout(inside)
        self.column.setSpacing(4)
        self.column.addStretch(1)           # a short conversation sits at the bottom
        self.setWidget(inside)
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(self._place)

    def _scrolled(self, value):
        self.follow = value >= self.verticalScrollBar().maximum()
        if not self.placing:
            self.anchor = None if self.follow else self._top()
            if self.late.isActive():
                self._fit_seen()

    def _top(self):
        """The first message in view, and how far below the top it begins: 0 or less, unless there is a gap."""
        value = self.verticalScrollBar().value()
        first = max(0, bisect.bisect_right(self.items, value, key=lambda label: label.y()) - 1)
        if first + 1 < len(self.items) and self.items[first].y() + self.items[first].height() <= value:
            first += 1                      # the view begins in the gap below that one
        return (self.items[first], self.items[first].y() - value) if self.items else None

    def _place(self, *_):
        """The heights have changed: stay at the end, or at the message the user reads."""
        bar, self.placing = self.verticalScrollBar(), True
        if self.follow:
            bar.setValue(bar.maximum())
        elif self.anchor:
            bar.setValue(self.anchor[0].y() - self.anchor[1])
        self.placing = False

    def message(self, speaker, text, alert=False):
        if speaker != self.speaker:
            self._add("You" if speaker == "you" else "Peregrine", speaker, "font-weight: bold; color: palette(text); padding: 8px 4px 0 4px")
        self._add(text, speaker, self.LOOKS["alert" if alert else speaker] + "; border-radius: 12px; padding: 8px 12px")
        self.follow = True                  # a new message always brings the view down
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())         # the layout grows later: rangeChanged does the rest

    def note(self, text):
        """A step or a result. It does not pull the view down while the user reads further up."""
        self._add(text, "peregrine", "color: FAINT; padding: 0 12px")

    def divide(self, text):
        self._add(text, None, "color: FAINT; padding: 12px 4px 4px 4px")

    def clear(self):
        while self.items:
            old = self.items.pop()
            self.column.removeWidget(old)
            old.deleteLater()
        self.speaker = self.anchor = None

    def _add(self, text, speaker, style):
        label = QtWidgets.QLabel(text, textFormat=T.PlainText, wordWrap=True,
                                 textInteractionFlags=T.TextSelectableByMouse)
        look(label, f"QLabel {{ {style} }}")
        label.natural = label.limit = None  # its width on one line, and the widest it could be when it was last measured
        self.speaker = speaker
        self.items.append(label)
        self.column.addWidget(label, 0, T.AlignRight if speaker == "you" else T.AlignLeft)
        self._fit(label)
        if len(self.items) > self.KEEP:
            old = self.items.pop(0)
            if self.anchor and self.anchor[0] is old:
                self.anchor = None
            self.column.removeWidget(old)
            old.deleteLater()

    def _fit(self, label):
        """As wide as its text, up to most of the window. QLabel alone wraps far too early."""
        limit = round(self.viewport().width() * 0.8)
        if label.limit == limit:
            return
        before, label.limit = label.limit, limit
        if label.natural is None:
            label.ensurePolished()
            label.setWordWrap(False)
            label.natural = label.sizeHint().width()
            label.setWordWrap(True)
            policy = label.sizePolicy()     # its size is set here: the layout need not ask each for its height at every width
            policy.setHeightForWidth(False)
            label.setSizePolicy(policy)
        elif label.natural <= min(before, limit):
            return                          # on one line before and now
        wide = min(label.natural, limit)
        label.setMinimumSize(0, 0)          # an earlier fixed height would limit heightForWidth
        label.setMaximumSize(16777215, 16777215)
        label.setFixedSize(wide, label.heightForWidth(wide))

    def _fit_seen(self):
        """Fit the messages in view."""
        high, top = self.viewport().height(), None if self.follow else self._top()
        if top:
            seen = self.items[self.items.index(top[0]):]
            high -= min(0, top[1])          # the part of the first one that is out of view comes on top
            self.anchor = self.anchor or top
        else:
            seen = reversed(self.items)
        for label in seen:
            self._fit(label)
            high -= label.height()
            if high < 0:
                break

    def _catch_up(self):
        """Fit the rest, for a moment at a time, so that the window keeps up with the mouse meanwhile."""
        self._fit_seen()
        end = time.monotonic() + self.BATCH
        for label in reversed(self.items):
            self._fit(label)
            if time.monotonic() > end:
                return self.late.start(0)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.FontChange:
            for label in self.items:
                label.natural = label.limit = None
            self.late.start(0)
        if event.type() == QtCore.QEvent.PaletteChange:     # style sheets keep the old theme's colours
            restyle(*self.items)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_seen()                    # a higher window shows more of them
        if event.size().width() != event.oldSize().width():
            self.late.start(self.REST)


class Voices(QtWidgets.QScrollArea):
    """The voices to choose from, each with a button to hear it first. choose(voice), preview(voice)."""
    def __init__(self, chosen, choose, preview):
        super().__init__(widgetResizable=True, horizontalScrollBarPolicy=T.ScrollBarAlwaysOff)
        self.choose, self.preview, self.rows = choose, preview, {}      # voice: (its radio button, its preview button)
        self.grid = QtWidgets.QGridLayout()
        self.grid.setColumnStretch(0, 1)
        inside = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(inside)
        column.addLayout(self.grid)
        column.addStretch(1)
        self.setWidget(inside)
        for accent, letter in (("British", "b"), ("American", "a")):
            self.grid.addWidget(QtWidgets.QLabel(f"<b>{accent}</b>"), self.grid.rowCount(), 0)
            for voice in VOICES:
                if voice[0] == letter:
                    self._add(voice, voice[3:].capitalize(), f"{accent}, {'female' if voice[1] == 'f' else 'male'}")
        self.setFixedHeight(190)
        self.show_chosen(chosen)

    def _add(self, voice, name, kind=""):
        radio, button, row = QtWidgets.QRadioButton(name), QtWidgets.QPushButton("▶ Preview"), self.grid.rowCount()
        button.setAccessibleName(f"Preview {name}")
        radio.clicked.connect(lambda: self.choose(voice))
        button.clicked.connect(lambda: self.preview(voice))
        for column, widget in enumerate((radio, QtWidgets.QLabel(kind), button)):
            self.grid.addWidget(widget, row, column)
        self.rows[voice] = radio, button

    def show_chosen(self, voice):
        if voice not in self.rows:          # one that the list does not have, set by name
            self._add(voice, voice)
        self.rows[voice][0].setChecked(True)

    def showEvent(self, event):
        super().showEvent(event)
        chosen = next(radio for radio, _ in self.rows.values() if radio.isChecked())
        QtCore.QTimer.singleShot(0, lambda: self.ensureWidgetVisible(chosen, 0, 60))


class Models(QtWidgets.QComboBox):
    """The models to choose from, fetched afresh each time the list opens (and once at the start), in a thread: every
    model the accounts can use now. Each shows its name and its vendor:model; a vendor:model can also be typed."""
    fetched = QtCore.Signal(object)

    def __init__(self, current, use, fetch):
        super().__init__(editable=True, insertPolicy=QtWidgets.QComboBox.NoInsert)
        self.fetch, self.busy, self.default = fetch, False, None
        self.setToolTip("Every model your accounts can use, fetched when the list opens. Or type vendor:model, for example "
                        "openai:ID: see peregrine --help for keys")
        self.setMinimumContentsLength(24)
        self.fetched.connect(self._fill)
        self.textActivated.connect(lambda text: use(self.spec(text)))
        self.setCurrentText(current)
        self.refresh()

    def spec(self, text):
        """What to use for a line of the list or a typed text: "Opus 5.6 — claude:opus" is claude:opus."""
        i = self.findText(text)
        return self.itemData(i) if i >= 0 and self.itemData(i) else text.strip()

    def choose(self, spec):
        """Show the model in use, chosen here or elsewhere."""
        i = self.findData(spec)
        self.setCurrentIndex(i) if i >= 0 else self.setCurrentText(spec)

    def refresh(self):
        if self.busy:
            return
        self.busy = True

        def run():
            try:
                found = self.fetch()
            except Exception as e:
                found = ([], [str(e)])
            self.fetched.emit(found)
        threading.Thread(target=run, daemon=True).start()

    def _fill(self, found):
        self.busy = False
        models, problems = found
        if not models:
            if problems:
                self.setToolTip("The list could not be fetched: " + "; ".join(problems))
            return
        from . import planner
        self.default = planner.newest_opus(models)
        current, was_open = self.currentText(), self.view().isVisible()
        shown = self.spec(current)
        lines = []
        for m in models:
            label = m["spec"] if m["name"] == m["spec"] else f"{m['name']} — {m['spec']}"
            if m["spec"] == self.default:
                label += " (default)"
            lines.append((label, m["spec"]))
        fresh = lines != [(self.itemText(i), self.itemData(i)) for i in range(self.count())]
        self.blockSignals(True)
        if fresh:
            self.clear()
            for line in lines:
                self.addItem(*line)
        i = self.findData(shown)
        if i >= 0:
            self.setCurrentIndex(i)
        else:
            self.setCurrentText(current)        # typed, or not offered now: kept as it is
        self.blockSignals(False)
        if problems:
            self.setToolTip(self.toolTip().split("\n")[0] + "\nNot reached: " + "; ".join(problems))
        if was_open and fresh:                  # the open list grows to its new length, without fetching again. Not hidden first:
            super().showPopup()                 # macOS fades a hidden list out, and takes the one shown again with it

    def showPopup(self):
        self.refresh()
        super().showPopup()


class TaskList(QtWidgets.QFrame):
    """What Peregrine has been given to do, each task with its state and a way to move it or take it off. act(what, n): "up",
    "down", "remove" (n may be "done": the finished ones) or "go". open(n): how many are open has changed."""
    COLORS = {"waiting": "#7d8597", "now": "#ffb02e", "handed": "#c58bff", "needs": "#ff5c5c", "done": "#3ddc84"}
    MOST = 230                              # pixels of tasks shown at once, or two fifths of a taller window; the rest is scrolled to
    EMPTY = "Nothing to do. Tasks you give me appear here"

    def __init__(self, act, open_=lambda n: None):
        super().__init__(objectName="tasks")
        self.act, self.open, self.dots = act, open_, []
        self.setStyleSheet("#tasks { background: rgba(127, 127, 127, 30); border-radius: 12px } #tasks QScrollArea, #tasks #rows { background: transparent }")
        self.why = QtWidgets.QLabel(textFormat=T.PlainText, wordWrap=True)
        look(self.why, "color: FAINT")
        self.go = QtWidgets.QPushButton("Go on")
        self.go.clicked.connect(lambda: self.act("go", 0))
        self.tidy = QtWidgets.QPushButton("Clear done")
        self.tidy.clicked.connect(lambda: self.act("remove", "done"))
        self.inside = QtWidgets.QWidget(objectName="rows")
        self.column = QtWidgets.QVBoxLayout(self.inside)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(6)
        self.scroll = QtWidgets.QScrollArea(widgetResizable=True, frameShape=QtWidgets.QFrame.NoFrame, horizontalScrollBarPolicy=T.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.inside)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("<b>Tasks</b>"))
        top.addWidget(self.why, 1)
        top.addWidget(self.go)
        top.addWidget(self.tidy)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 8)
        layout.addLayout(top)
        layout.addWidget(self.scroll)
        self.show_tasks([], "")

    def show_tasks(self, rows, held):
        at, self.dots = self.scroll.verticalScrollBar().value(), []
        while self.column.count():
            old = self.column.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for i, r in enumerate(rows):
            ends = i == 0, i + 1 == len(rows) or rows[i + 1]["state"] == "done"
            row = self._row(r, ends)
            self.column.addWidget(row)
            row.show()                      # now, or fit() would not count it
        self.why.setText(held if rows else self.EMPTY)
        self.go.setVisible(bool(held))
        self.tidy.setVisible(any(r["state"] == "done" for r in rows) and not held)
        self.scroll.setVisible(bool(rows))
        self.fit()
        self.scroll.verticalScrollBar().setValue(at)
        self.open(sum(r["state"] != "done" for r in rows))

    def _row(self, r, ends):
        """ends: whether it is the first, and the last, of the open ones."""
        row, words = QtWidgets.QWidget(), QtWidgets.QVBoxLayout()
        line = QtWidgets.QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        dot = QtWidgets.QLabel("✓" if r["state"] == "done" else "●", alignment=T.AlignHCenter | T.AlignTop)
        dot.color = self.COLORS[r["state"]]
        self.dots.append(dot)
        dot.setStyleSheet(f"color: {self._dot(dot.color)}")
        dot.setFixedWidth(18)
        name = QtWidgets.QLabel(f"{r['n']}. {r['name']}", textFormat=T.PlainText, wordWrap=True)
        says = QtWidgets.QLabel(r["says"], textFormat=T.PlainText, wordWrap=True)
        look(says, "color: FAINT")
        font = says.font()
        font.setPointSizeF(font.pointSizeF() * 0.9)
        says.setFont(font)
        if r["state"] == "done":
            look(name, "color: FAINT")
        words.setSpacing(0)
        words.addWidget(name)
        if r["state"] != "done":            # the tick says it
            words.addWidget(says)
        line.addWidget(dot, 0, T.AlignTop)
        line.addLayout(words, 1)
        for what, sign, tip, on in (("up", "↑", "Move up", not ends[0]), ("down", "↓", "Move down", not ends[1]), ("remove", "✕", "Remove", True)):
            if r["state"] == "done" and what != "remove":
                continue
            button = QtWidgets.QToolButton(text=sign, toolTip=tip, accessibleName=f"{tip}: {r['name']}", autoRaise=True, enabled=on)
            button.clicked.connect(lambda _=False, what=what: self.act(what, r["n"]))
            line.addWidget(button, 0, T.AlignTop)
        return row

    def recolor(self):
        """The theme has changed. The words in here have their colours through the style sheet of the whole list."""
        style = self.styleSheet()
        self.setStyleSheet("")
        self.setStyleSheet(style)
        restyle(*self.findChildren(QtWidgets.QLabel))
        for dot in self.dots:
            dot.setStyleSheet(f"color: {self._dot(dot.color)}")

    @staticmethod
    def _dot(color):
        return clear(color, QtWidgets.QApplication.palette().window().color())

    def fit(self):
        """As high as its tasks, up to a point."""
        wide = self.scroll.viewport().width()
        self.scroll.setFixedHeight(min(max(self.MOST, self.window().height() * 2 // 5), max(self.column.heightForWidth(wide), self.column.minimumSize().height())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


EARS = (("listen", "Listen", "#3ddc84", "#14141a", "Listen to everything you say"),
        ("pause", "Pause", "#f2c14e", "#14141a", "Stop listening until you say “{}” or “start listening”"),
        ("off", "Off", "#c4202a", "white", "Switch listening off. Nothing you say starts it again, only a click here. Typing still works"))
MODES = {"listening": "listen", "resting": "pause", "stopped": "off", "off": None, "silent": None}      # by state: which of these is on


class Recognition(QtWidgets.QWidget):
    """Persistent recognition device, independent of listening mode and chat status."""
    def __init__(self):
        super().__init__()
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(10, 2, 10, 8)
        self.badge = QtWidgets.QLabel()
        self.description = QtWidgets.QLabel(wordWrap=True, textFormat=T.PlainText)
        self.description.setMinimumWidth(120)
        self.retry = QtWidgets.QPushButton("Switch to GPU", accessibleName="Switch speech recognition to GPU")
        self.retry.setToolTip("Try the GPU now. CPU recognition stays available while the model loads.")
        self.retry.clicked.connect(self.pending)
        row.addWidget(self.badge)
        row.addWidget(self.description, 1)
        row.addWidget(self.retry)
        self.hide()                       # no worker until the first listen

    def pending(self):
        self.retry.setEnabled(False)
        self.description.setText("Speech recognition · Trying GPU…")

    def update_device(self, event):
        state = event["state"]
        if state == "unavailable":
            self.badge.clear()
            self.badge.hide()
            self.retry.hide()
            self.setToolTip("")
            self.description.setText("Speech recognition unavailable. The worker stopped.")
            self.show()
            return
        cpu = event["device"] == "cpu"
        self.badge.setText("CPU" if cpu else "GPU")
        self.badge.setStyleSheet("font-weight: bold; padding: 3px 7px; border-radius: 5px; color: #14141a; background: "
                                 + ("#f2c14e" if cpu else "#3ddc84"))
        self.badge.show()
        self.setToolTip(f'{event["model"]} · {event["device"].upper()} · {event["precision"]}')
        self.retry.setVisible(event["can_retry"])
        self.retry.setEnabled(state != "trying")
        if state == "trying":
            self.pending()
        elif state == "failed":
            self.description.setText("Speech recognition · GPU switch failed. " + event["reason"])
        elif state == "restored":
            self.description.setText("Speech recognition switched to GPU.")
        elif cpu and not event["can_retry"]:
            self.description.setText("Speech recognition · CPU only on this computer")
        else:
            self.description.setText("Speech recognition · CPU fallback" if cpu else "Speech recognition")
        self.show()


BY_NAME = "For several Peregrines in one room, each with a name of its own. It ignores all speech that does not call it: also “stop”, a " \
    "yes or no to its question, and what you add after its reply. “All of you” calls them all. Say “{0}, open my mail” or “What time is it, {0}?”. What it ignores " \
    "is not saved, and stays on this computer unless you then talk to several at once. Typing is not affected"


class Window(QtWidgets.QWidget):
    """Two pages: the conversation, and the settings behind the gear."""
    def __init__(self, colors, ask, listen, use, setting, conf, clear, forget=lambda name: None, unschedule=lambda key: None,
                 preview=lambda voice: None, models=lambda: ([], []), tasks=lambda what, n: None, accounts=lambda what, value="": None,
                 pairing=lambda what, *values: None):
        super().__init__()
        self.pairing = pairing              # "pair", "relay", "change", "stop" or "unpair" an iPhone; phone() is told how that went
        self.models = models                # fetches the live model list: see Models
        self.accounts = accounts            # "in", "out" (of ChatGPT) or "key" and an OpenAI API key; account() is told how that went
        self.stop_watching, self.unschedule = forget, unschedule
        self.recoloring = QtCore.QTimer(self, singleShot=True, interval=0)
        self.recoloring.timeout.connect(self._recolor)
        self.told = None                    # what the status line says: (state, text)
        self.colors, self.ask, self.deaf = colors, ask, None        # deaf: what the status says while it is paused or off
        self.resize(460, 560)
        body = QtWidgets.QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.pages = QtWidgets.QStackedLayout()
        body.addLayout(self.pages, 1)
        self.recognition = Recognition()
        body.addWidget(self.recognition)
        self.pages.addWidget(self._conversation(listen, setting, conf["task_list"], tasks))
        self.pages.addWidget(self._settings(conf, use, setting, clear, preview))
        self._named(names.tidy(conf["name"]))
        self._recolor()
        self.box.setFocus()

    SILENT = "For calls: Peregrine hears, but says and does nothing until you say “{}”. What it heard in the last ten minutes goes to the " \
             "model with what you then ask, and is not saved"

    def _named(self, name):
        """It has that name, or none (""): the user sees which one this is, and what wakes it."""
        self.called, phrase, program = name, names.phrase(name), f"Peregrine {paths.version()}"
        self.setWindowTitle(f"{name} · {program}" if name else program)     # in the title itself: every system shows that
        self.title.setText(f"<b style='font-size:20pt'>{html.escape(name or 'Peregrine')}</b>" + ("&nbsp; Peregrine" if name else ""))
        self.ears["pause"].setToolTip(next(tip for how, *_, tip in EARS if how == "pause").format(phrase))
        self.options["wake"].setText(f"Wake on “{phrase}”")
        self.options["name_only"].setToolTip(BY_NAME.format(name or "Peregrine"))
        self.options["silent"].setToolTip(self.SILENT.format(phrase))
        if self.name.text() != name:
            self.name.setText(name)
        self.poor.setText(names.warning(name))
        self.poor.setVisible(bool(self.poor.text()))

    def _conversation(self, listen, setting, listed, tasks):
        logo, self.title = QtWidgets.QLabel(), QtWidgets.QLabel()
        logo.setPixmap(icon().pixmap(72, 72))
        self.status = QtWidgets.QLabel(f"Press {backends.load('system').FACTS['shortcut']} and talk, or type below")
        self.status.setWordWrap(True)
        self.gear = QtWidgets.QToolButton(text="⚙\ufe0e", toolTip="Settings", accessibleName="Settings", autoRaise=True)
        font = self.gear.font()
        font.setPointSizeF(font.pointSizeF() * 1.7)
        self.gear.setFont(font)
        self.gear.clicked.connect(lambda: self.pages.setCurrentIndex(1))
        self.list_button = QtWidgets.QToolButton(toolTip="Show or hide the task list", accessibleName="Task list", autoRaise=True, checkable=True, checked=listed)
        self.list_button.setFont(font)
        self.list_button.clicked.connect(lambda on: (self.tasks.setVisible(on), setting(f"task_list={'on' if on else 'off'}")))
        self.tasks = TaskList(tasks, lambda n: self.list_button.setText("☰\ufe0e" + (f" {n}" if n else "")))
        self.tasks.setVisible(listed)
        self.chat, self.last = Chat(), None
        self.box = QtWidgets.QLineEdit(placeholderText="Ask Peregrine to do something…")
        self.box.returnPressed.connect(self.send)
        self.ears, switch = {}, QtWidgets.QHBoxLayout()         # one of them is on, and shows whether it listens
        switch.setSpacing(4)
        for how, label, back, ink, tip in EARS:
            b = self.ears[how] = QtWidgets.QPushButton(label, checkable=True, toolTip=tip)
            look(b, f"QPushButton {{ padding: 6px; border: 1px solid rgba(127, 127, 127, 120); border-radius: 6px }}"
                            f"QPushButton:hover {{ border-color: {back} }} QPushButton:focus {{ border: 2px solid palette(highlight); padding: 5px }}"
                            f"QPushButton:checked {{ background: {back}; color: {ink}; font-weight: bold }}")
            b.clicked.connect(lambda _=False, how=how: (self._ears(self.mode), listen(how)))    # it is on once the app says so
            switch.addWidget(b, 1)
        self.mode = None
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        top, words, bottom = QtWidgets.QHBoxLayout(), QtWidgets.QVBoxLayout(), QtWidgets.QHBoxLayout()
        words.addWidget(self.title)
        words.addWidget(self.status)
        top.addWidget(logo)
        top.addLayout(words, 1)
        top.addWidget(self.list_button, 0, T.AlignTop)
        top.addWidget(self.gear, 0, T.AlignTop)
        bottom.addWidget(self.box, 1)
        layout.addLayout(top)
        layout.addLayout(switch)
        layout.addWidget(self.tasks)
        layout.addWidget(self.chat, 1)
        layout.addLayout(bottom)
        return page

    def _settings(self, conf, use, setting, clear, preview):
        self.options = {}

        def check(option, label, tip="", on=None):
            box = self.options[option] = QtWidgets.QCheckBox(label, checked=conf[option] if on is None else on, toolTip=tip)
            box.clicked.connect(lambda on: setting(f"{option}={'on' if on else 'off'}"))
            return box

        def line(*widgets):
            row = QtWidgets.QHBoxLayout()
            for widget in widgets:
                row.addWidget(widget)
            row.addStretch(1)
            return row

        self.phones = QtWidgets.QLabel("No iPhone is paired.", textFormat=T.PlainText, wordWrap=True)
        self.pair, self.unpair = QtWidgets.QPushButton("Pair iPhone…"), QtWidgets.QPushButton("Remove…", visible=False)
        self.pair.setToolTip("Talk to this Peregrine from the Peregrine app on your iPhone, wherever you are")
        self.pair.clicked.connect(self._pair)
        self.relay = QtWidgets.QPushButton("Relay…")
        self.relay.setToolTip("The address and the key of the relay through which your iPhone reaches this Peregrine")
        self.relay.clicked.connect(lambda: (self.scanning.open(), self.scanning.ask_relay()))
        self.unpair.clicked.connect(lambda: self.sure_unpair() and self.pairing("unpair"))
        self.scanning = Pairing(self, self.pairing)
        self.back = QtWidgets.QPushButton("‹ Back")
        self.back.clicked.connect(self.show_conversation)
        self.name = QtWidgets.QLineEdit(names.tidy(conf["name"]), placeholderText="Peregrine", maxLength=names.MOST, accessibleName="Name")
        self.name.setToolTip("What this Peregrine is called, on this computer only. It wakes to “Hey” and this name, or the name alone, "
                             "instead of “Hey Peregrine”. It does not change the voice. Empty: Peregrine")
        self.name.editingFinished.connect(lambda: names.tidy(self.name.text()) != self.called and setting(f"name={names.tidy(self.name.text())}"))
        self.poor = QtWidgets.QLabel(textFormat=T.PlainText, wordWrap=True, visible=False)      # why that name wakes it badly
        self.voices = Voices(conf["voice_name"], lambda voice: setting(f"voice_name={voice}"), preview)
        self.speed = QtWidgets.QDoubleSpinBox(minimum=actions.SLOWEST, maximum=actions.FASTEST, singleStep=0.05, decimals=2, suffix=" ×",
                                              value=conf["voice_speed"], keyboardTracking=False, accessibleName="Speaking speed")
        self.speed.setToolTip(f"How fast Peregrine speaks; {keys.DEFAULTS['voice_speed']} is normal. You can also say “speak faster”, "
                              "“speak a bit slower” or “speak at your normal speed”")
        self.pacing = QtCore.QTimer(self, singleShot=True, interval=300)       # several clicks on its arrows are one change
        self.pacing.timeout.connect(lambda: setting(f"voice_speed={round(self.speed.value(), 2)}"))
        self.speed.valueChanged.connect(lambda _: self.pacing.start())
        self.wait = QtWidgets.QSpinBox(minimum=300, maximum=3000, singleStep=100, suffix=" ms", value=conf["wait"],
                                       keyboardTracking=False)
        self.wait.setToolTip("How long a silence ends what you say. After half a sentence it waits 0.6 s longer, after "
                             "“yes”, “no” or “stop” no more than 0.65 s")
        self.wait.valueChanged.connect(lambda ms: setting(f"wait={ms}"))
        self.match = QtWidgets.QComboBox(accessibleName="How sure to be that it is your voice")
        self.match.setToolTip("Relaxed: you are rarely missed, but a voice like yours may get through. Strict: the other way round")
        for name, label in (("relaxed", "Relaxed"), ("normal", "Normal (default)"), ("strict", "Strict")):
            self.match.addItem(label, name)
        self.match.setCurrentIndex(self.match.findData(conf["voice_match"]))
        self.match.activated.connect(lambda i: setting(f"voice_match={self.match.itemData(i)}"))
        self.teach = QtWidgets.QPushButton()
        self.teach.clicked.connect(lambda: setting("enrol=off" if self.teaching else "enrol=on"))
        self.sentence = QtWidgets.QLabel(textFormat=T.PlainText, wordWrap=True, visible=False)
        only_me = check("only_me", "Act only on my voice", "Other people, videos and Peregrine's own voice are ignored. Teach it your voice "
                        "first. The comparison and your voice profile stay on this computer", conf["only_me"] and whose.enrolled())
        self._taught(whose.enrolled())
        self.model = Models(conf["model"], use, self.models)
        self.effort = QtWidgets.QComboBox(accessibleName="Reasoning effort")
        self.effort.setToolTip("How much the model thinks before it acts. Low is the quickest; higher levels are slower and use more of "
                               "your plan, and can do better on hard tasks. A change starts a new conversation with the model")
        for level in keys.EFFORTS:
            self.effort.addItem({"low": "Low (default)", "xhigh": "Extra high"}.get(level, level.capitalize()), level)
        self.effort.setCurrentIndex(self.effort.findData(conf["effort"]))
        self.effort.activated.connect(lambda i: setting(f"effort={self.effort.itemData(i)}"))
        model = QtWidgets.QHBoxLayout()
        model.addWidget(self.model, 1)
        model.addWidget(QtWidgets.QLabel("Effort:"))
        model.addWidget(self.effort)
        self.plan = QtWidgets.QLabel(textFormat=T.RichText, wordWrap=True, openExternalLinks=True)
        self.sign, self.key = QtWidgets.QPushButton("Continue with ChatGPT"), QtWidgets.QPushButton("OpenAI API key…")
        self.key.setToolTip("Another way to use OpenAI's models: a key from platform.openai.com, billed by use. It is kept in the system's keyring")
        self.sign.clicked.connect(lambda: self.accounts("out" if self.signed else "in"))
        self.key.clicked.connect(self._ask_key)
        self.signed, self.using = "", conf["model"]
        self.account({})
        self.where = QtWidgets.QComboBox(accessibleName="Where Peregrine works")
        self.where.setToolTip("On a desktop of its own Peregrine has its own mouse and keyboard, full screen on the monitor you pick, while "
                              "you go on with yours on the other. For a password there, move your mouse onto that monitor and type it in")
        self.where.addItem("Your desktop, sharing mouse and keyboard (default)", "")
        screens = sorted(QtWidgets.QApplication.screens(), key=lambda s: s.geometry().x())
        named = [(s.name(), *s.geometry().getRect()) for s in screens]
        if backends.load("desktop").OWN_DESKTOP and len(named) > 1:
            for s in screens:
                make = f" ({s.manufacturer()} {s.model()})".replace("( ", "(") if s.model() else ""
                self.where.addItem(f"A desktop of its own, on {spoken(s.name(), named)}{make}", s.name())
        self._place(conf["desktop"])
        self.where.activated.connect(lambda i: setting(f"desktop={self.where.itemData(i)}"))
        self.theme = QtWidgets.QComboBox(accessibleName="Theme")
        self.theme.setToolTip("How this window looks. You can also say “switch your theme to dark”")
        for name, label in zip(actions.THEMES, ("Follow the system (default)", "Light", "Dark")):
            self.theme.addItem(label, name)
        self.theme.setCurrentIndex(max(0, self.theme.findData(conf["theme"])))
        self.theme.activated.connect(lambda i: setting(f"theme={self.theme.itemData(i)}"))
        self.forget = QtWidgets.QPushButton("Clear history…")
        self.forget.clicked.connect(lambda: self.sure() and clear())
        self.watches, self.schedules = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
        self.busy = QtWidgets.QWidget(visible=False)            # shown only when there is something in it
        busy = QtWidgets.QVBoxLayout(self.busy)
        busy.setContentsMargins(0, 0, 0, 0)

        inside = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(inside)
        for title, parts in (
                ("Name", [line(QtWidgets.QLabel("Name of this Peregrine:"), self.name), self.poor]),
                ("iPhone", [self.phones, line(self.pair, self.relay, self.unpair)]),
                ("Voice", [line(check("voice", "Speak aloud"), check("subtitles", "Subtitles")),
                           line(QtWidgets.QLabel("Speaking speed:"), self.speed), self.voices]),
                ("Listening", [
                    check("listen_at_start", "Start listening when Peregrine opens", "Off: Peregrine opens without listening, until you "
                          "press Listen or the shortcut"),
                    check("wake", "Wake on “Hey Peregrine”", "Keeps the microphone open. Audio stays on this computer"),
                    check("name_only", "Answer only when called by name", BY_NAME),
                    check("sleep", "Stop listening after 2 quiet minutes", "Off: Peregrine keeps listening until you turn this on "
                          "again, or say “you can stop listening by yourself”. Speech is recognised on this computer either way"),
                    check("silent", "Silent mode", on=False),
                    line(QtWidgets.QLabel("Wait after you stop talking:"), self.wait),
                    only_me, line(self.teach, QtWidgets.QLabel("Match:"), self.match), self.sentence]),
                ("Model", [model, self.plan, line(self.sign, self.key)]),
                ("Where Peregrine works", [self.where]),
                ("Appearance", [line(QtWidgets.QLabel("Theme:"), self.theme)]),
                ("Privacy and screen", [
                    line(check("history", "Save history", "Conversations are kept on this computer. What Peregrine recalls goes to the "
                               "model you chose"), self.forget),
                    check("lock", "Screen lock", "Let the screen lock when idle. While a task is scheduled it never locks, so that "
                          "Peregrine can use the screen")]),
                ("Watching and scheduled", [self.watches, self.schedules])):
            into = busy if title.startswith("Watching") else column
            into.addWidget(QtWidgets.QLabel(f"<b>{title}</b>"))
            for part in parts:
                into.addLayout(part) if isinstance(part, QtWidgets.QLayout) else into.addWidget(part)
            into.addSpacing(10)
        column.addWidget(self.busy)
        column.addStretch(1)
        scroll = QtWidgets.QScrollArea(widgetResizable=True, frameShape=QtWidgets.QFrame.NoFrame,
                                       horizontalScrollBarPolicy=T.ScrollBarAlwaysOff)
        scroll.setWidget(inside)
        scroll.setMinimumWidth(inside.minimumSizeHint().width() + scroll.verticalScrollBar().sizeHint().width())
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.addLayout(line(self.back, QtWidgets.QLabel("<b style='font-size:16pt'>Settings</b>")))
        layout.addWidget(scroll, 1)
        return page

    def show_conversation(self):
        self.pages.setCurrentIndex(0)
        self.box.setFocus()

    def keyPressEvent(self, event):
        if event.key() == T.Key_Escape and self.pages.currentIndex():
            return self.show_conversation()
        super().keyPressEvent(event)

    def send(self):
        text = self.box.text().strip()
        if text:
            self.box.clear()
            self.showMinimized()            # give the focus back to the app being used
            QtCore.QTimer.singleShot(150, lambda: self.ask(text))

    def sure(self):
        return QtWidgets.QMessageBox.question(
            self, "Clear history", "Delete every saved conversation, and the personality and ways of saying yes it has learned? This cannot be undone.") == QtWidgets.QMessageBox.Yes

    def restore(self, messages):
        """Put back earlier conversations, as (time, kind, text)."""
        day = None
        for t, kind, text in messages:
            if day != (day := time.strftime("%A %d %B", time.localtime(t))):
                self.chat.divide(day)
            self.chat.message("you" if kind == "said" else "peregrine", text, alert=kind in ("confirm", "error"))
        if messages:
            self.chat.divide("Peregrine restarted")

    def said(self, text):
        self.last = text
        self.chat.message("you", text)

    def _ears(self, mode):
        self.mode = mode
        for how, b in self.ears.items():
            b.setChecked(how == mode)

    def change(self, state, text):
        if state == "finished":
            if not self.deaf:
                return
            state, text = self.deaf         # a typed request is done: say again that it does not hear
        if state in MODES:
            self._ears(MODES[state])
            self.ears["listen"].setText("End silent mode" if state == "silent" else "Listen")
            text = text or {"off": "Not listening. Click Listen to start", "resting": f"Paused. Say “{names.phrase(self.called)}” to start"}.get(state, "")
            self.deaf = (state, text) if state in ("resting", "stopped") else None
        self.told = state, text or state.capitalize()
        self._tell()
        if text and state in ("say", "confirm", "error"):
            self.chat.message("peregrine", text, alert=state != "say")
        elif text and state in ("acting", "recording", "held", "idle"):
            if self.last and text.startswith(self.last + "  ·  "):
                text = "Done" + text[len(self.last):]       # do not repeat the user's words as Peregrine's
            self.chat.note("→ " + text if state == "acting" else text)

    def _tell(self):
        state, text = self.told
        dot = clear(self.colors[state], QtWidgets.QApplication.palette().window().color())
        self.status.setText(f"<span style='color:{dot}'>●</span> " + text.replace("&", "&amp;").replace("<", "&lt;"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange:
            self.recoloring.start()         # as soon as Qt has given every widget its new colours

    def _recolor(self):
        """What does not take the colours of another theme by itself."""
        restyle(*self.ears.values())
        self.tasks.recolor()
        hint = self.box.palette()
        hint.setColor(QtGui.QPalette.PlaceholderText, QtGui.QColor(faint()))
        self.box.setPalette(hint)
        self.name.setPalette(hint)
        self._plan()
        if self.told:
            self._tell()

    def watching(self, labels):
        """What it keeps an eye on, each with a way to end that."""
        self._rows(self.watches, [(label, f"Keeping an eye on {label}") for label in labels], "Stop watching", self.stop_watching)

    def scheduled(self, entries):
        """Its scheduled tasks, as (id, label), each with a way to cancel it."""
        self._rows(self.schedules, entries, "Cancel", self.unschedule)

    def _rows(self, column, entries, verb, end):
        while column.count():
            old = column.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for key, label in entries:
            row = QtWidgets.QWidget()
            line = QtWidgets.QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            text = QtWidgets.QLabel(label, textFormat=T.PlainText, wordWrap=True)
            line.addWidget(text, 1)
            if not label.startswith("Running now: "):
                button = QtWidgets.QPushButton(verb)
                button.clicked.connect(lambda _=False, key=key: end(key))
                line.addWidget(button)
            column.addWidget(row)
        self.busy.setVisible(bool(self.watches.count() or self.schedules.count()))

    def _taught(self, known):
        """The switch works once Peregrine knows the user's voice."""
        self.teaching, self.known = False, known
        self.options["only_me"].setEnabled(known)
        self.teach.setText("Teach it my voice again…" if known else "Teach it my voice…")

    def lesson(self, text, on):
        """What the user is to read aloud, or how that ended."""
        self.sentence.setText(text)
        self.sentence.show()
        self._taught(self.known)
        self.teaching = on
        if on:
            self.teach.setText("Stop")

    def set_option(self, name, value):
        if name == "enrolled":
            self._taught(value)
        if name == "voice_match":
            self.match.setCurrentIndex(self.match.findData(value))
        if name in self.options:
            self.options[name].setChecked(value)
        if name == "task_list":
            self.list_button.setChecked(value)
            self.tasks.setVisible(value)
        if name == "effort":
            self.effort.setCurrentIndex(self.effort.findData(value))
        if name == "model":
            self.using = value
            self.model.choose(value)
            self._plan()
        if name == "desktop":
            self._place(value)
        if name == "name":
            self._named(value)
        if name == "theme":
            self.theme.setCurrentIndex(self.theme.findData(value))
        if name == "voice_name":
            self.voices.show_chosen(value)
        if name == "voice_speed" and not self.pacing.isActive():     # else the user is changing it right now
            self.speed.blockSignals(True)
            self.speed.setValue(value)
            self.speed.blockSignals(False)
        if name == "wait" and self.wait.value() != value:
            self.wait.blockSignals(True)    # set elsewhere: do not save it again
            self.wait.setValue(value)
            self.wait.blockSignals(False)

    def account(self, now):
        """now: "plan" (the ChatGPT account signed in, or ""), "key" (there is an OpenAI API key), "new" (just signed in), "changed", or "busy"
        while the browser is open for the sign-in, or "problem"."""
        self.sign.setEnabled(not now.get("busy"))
        if now.get("busy"):
            return self.plan.setText("Sign in and allow Peregrine to use your plan in the browser window that has opened…")
        self.signed = now.get("plan", "")
        self.sign.setText("Sign out of ChatGPT" if self.signed else "Continue with ChatGPT")
        self.key.setText("OpenAI API key: saved…" if now.get("key") else "OpenAI API key…")
        self._plan()
        if now.get("changed"):
            self.model.refresh()
        if now.get("new"):
            box = self.welcome = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Information, "You're using your ChatGPT plan", "Pick GPT-6.3 Astra or another "
                "model of your plan in the model list. Requests to it count towards your plan's limits, which you can see in ChatGPT's settings.", parent=self)
            box.addButton("Got it", QtWidgets.QMessageBox.AcceptRole)
            box.setAttribute(T.WA_DeleteOnClose)
            box.open()

    def _plan(self):
        manage = f"<a href='{chatgpt.USAGE}' style='color: {'#7ab0ff' if dark() else '#094fd1'}'>Manage usage</a>"
        if self.signed and self.using.startswith("chatgpt:"):
            text = f"Using ChatGPT plan ({self.signed.replace('&', '&amp;').replace('<', '&lt;')}). {manage}"
        elif self.signed:
            text = f"Signed in to ChatGPT ({self.signed.replace('&', '&amp;').replace('<', '&lt;')}): your plan's models are in the list. {manage}"
        else:
            text = ("To use OpenAI's models with your ChatGPT plan, sign in. Peregrine uses the plan for what you ask and, in the background, for your "
                    "scheduled tasks and its own notes. What you say and pictures of your screen then go to OpenAI.")
        self.plan.setText(text)

    def _ask_key(self):
        key, ok = QtWidgets.QInputDialog.getText(self, "OpenAI API key", "Your key from platform.openai.com. Its use is billed separately from ChatGPT. "
                                                 "Leave it empty to remove a saved one.", QtWidgets.QLineEdit.Password)
        if ok:
            self.accounts("key", key.strip())

    def _pair(self):
        self.scanning.open()
        self.scanning.start()

    def phone(self, now):
        """now: "paired" (the phone's name, or ""), "connected" and "why" it cannot be reached, and what Pairing.tell() takes."""
        if "paired" in now:
            name = now["paired"]
            self.paired_phone = name
            self.unpair.setVisible(bool(name))
            self.phones.setText(("No iPhone is paired." + ("" if now.get("relay", True) else " The relay's address and key are not set yet.")) if not name else f"Paired with {name}. " + (
                "It is connected now." if now["connected"] else "It cannot reach this Peregrine now: " + (
                    "the relay refused it. Press Relay… and check the key." if "refused" in now["why"] else f"{now['why']}.") if now["why"] else
                "The app is not open on it now."))
        self.scanning.tell(now)

    def sure_unpair(self):
        return QtWidgets.QMessageBox.question(
            self, "Remove iPhone", f"Remove {self.paired_phone}? It can then no longer reach this Peregrine until you pair it again. Your other "
            "computers stay paired with it.") == QtWidgets.QMessageBox.Yes

    def _place(self, monitor):
        if self.where.findData(monitor) < 0:        # that monitor is not connected now
            self.where.addItem(f"A desktop of its own, on the monitor {monitor}", monitor)
        self.where.setCurrentIndex(self.where.findData(monitor))

    def bring_up(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        backends.load("desktop").to_front(self)
        self.box.setFocus()

    def closeEvent(self, event):            # its close button: keep running in the tray
        if event.spontaneous():
            event.ignore()                  # not when Peregrine quits: Qt closes every window then, and one that refuses can stop it
        self.hide()
        self.show_conversation()


class Tray(QtWidgets.QSystemTrayIcon):
    def __init__(self, window, listen, quit_, colors, setting=lambda text: None):
        super().__init__(icon())
        self.window, self.colors, self.state, self.mode = window, colors, None, "off"
        self.menu = QtWidgets.QMenu()
        self.menu.addAction("Open Peregrine", window.bring_up)
        self.ears = {how: self.menu.addAction(label, lambda how=how: (self._ears(), listen(how))) for how, label in (
            ("listen", "Listen"), ("pause", "Pause (your voice starts it again)"), ("off", "Off (only a click starts it again)"))}
        for action in self.ears.values():
            action.setCheckable(True)
        self.menu.addSeparator()
        self.silent = self.menu.addAction("Silent mode")
        self.silent.setCheckable(True)
        self.silent.triggered.connect(lambda on: setting(f"silent={'on' if on else 'off'}"))
        self.menu.addSeparator()
        self.menu.addAction("Quit", quit_)
        self.setContextMenu(self.menu)
        self.setToolTip("Peregrine")
        self.activated.connect(lambda why: window.bring_up() if why == self.ActivationReason.Trigger else None)
        self.show()

    def set_option(self, name, value):
        if name == "silent":
            self.silent.setChecked(value)

    def _ears(self):
        for how, action in self.ears.items():
            action.setChecked(how == MODES[self.mode])

    def change(self, state, _text):
        if state == "finished" and self.mode in ("resting", "stopped"):
            state = self.mode               # a typed request is done: show again that it does not hear
        if state in ("finished", self.state):
            return
        self.state = state
        if state in MODES:
            self.mode = state
            self._ears()
            self.ears["listen"].setText("End silent mode" if state == "silent" else "Listen")
            self.setToolTip({"listening": "Peregrine: listening", "resting": "Peregrine: paused", "stopped": "Peregrine: listening is off",
                             "silent": "Peregrine: silent"}.get(state, "Peregrine: not listening"))
        pic = icon().pixmap(64, 64)
        if state != "off":
            p = QtGui.QPainter(pic)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QPen(QtGui.QColor("#14141a"), 4))
            p.setBrush(QtGui.QColor(self.colors[state]))
            p.drawEllipse(38, 38, 22, 22)
            p.end()
        self.setIcon(QtGui.QIcon(pic))
