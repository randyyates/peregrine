"""The pill at the top of the screen, the window and the tray icon."""
import os, time
from PySide6 import QtCore, QtGui, QtWidgets

T = QtCore.Qt
ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "icons")


def icon():
    i = QtGui.QIcon()
    for name in os.listdir(ICONS):
        i.addFile(os.path.join(ICONS, name))
    return i


class Pill(QtWidgets.QWidget):
    def __init__(self, app, colors):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.app, self.colors, self.state, self.text = app, colors, "off", ""
        self.logo = icon().pixmap(26, 26)
        self.setFont(QtGui.QFont("Noto Sans", 12))

    def change(self, state, text):
        if state == "finished":
            return
        if state == "off":
            return self.hide()
        metrics = QtGui.QFontMetrics(self.font())
        self.state, self.text = state, metrics.elidedText(" ".join(text.split()), T.ElideRight, 1400)
        area = self.app.primaryScreen().geometry()
        w = metrics.horizontalAdvance(self.text) + 88
        self.setGeometry(area.x() + (area.width() - w) // 2, area.y() + 10, w, 42)
        self.show()
        self.update()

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


class Subtitles(QtWidgets.QWidget):
    """What Peregrine says, near the bottom of the screen."""
    def __init__(self, app):
        super().__init__(None, T.ToolTip | T.FramelessWindowHint | T.WindowStaysOnTopHint |
                         T.BypassWindowManagerHint | T.WindowTransparentForInput | T.WindowDoesNotAcceptFocus)
        self.setAttribute(T.WA_TranslucentBackground)
        self.setAttribute(T.WA_ShowWithoutActivating)
        self.app, self.text = app, ""
        self.setFont(QtGui.QFont("Noto Sans", 22, QtGui.QFont.Medium))
        self.timer = QtCore.QTimer(singleShot=True)
        self.timer.timeout.connect(self.hide)

    def change(self, text, spoken):
        """spoken: stay until the voice ends. Otherwise stay long enough to read."""
        if not text:
            return self.timer.start(900)
        self.text = " ".join(text.split())
        area = self.app.primaryScreen().geometry()
        box = QtGui.QFontMetrics(self.font()).boundingRect(
            0, 0, round(area.width() * 0.6), 2000, T.AlignCenter | T.TextWordWrap, self.text)
        w, h = box.width() + 56, box.height() + 28
        self.setGeometry(area.x() + (area.width() - w) // 2, area.y() + area.height() - h - 110, w, h)
        self.timer.start(30000 if spoken else 2000 + 350 * len(self.text.split()))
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


class Chat(QtWidgets.QScrollArea):
    """The conversation: the user's bubbles on the right, Peregrine's on the left, its steps as small notes."""
    KEEP = 500
    LOOKS = {"you": "background: #2563eb; color: white", "peregrine": "background: rgba(127, 127, 127, 60); color: palette(text)",
             "alert": "background: rgba(255, 92, 92, 60); border: 1px solid #ff5c5c; color: palette(text)"}

    def __init__(self):
        super().__init__(widgetResizable=True, horizontalScrollBarPolicy=T.ScrollBarAlwaysOff)
        self.items, self.speaker, self.follow = [], None, True
        inside = QtWidgets.QWidget()
        self.column = QtWidgets.QVBoxLayout(inside)
        self.column.setSpacing(4)
        self.column.addStretch(1)           # a short conversation sits at the bottom
        self.setWidget(inside)
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(lambda v: setattr(self, "follow", v >= bar.maximum()))
        bar.rangeChanged.connect(lambda *_: self.follow and bar.setValue(bar.maximum()))

    def message(self, speaker, text, alert=False):
        if speaker != self.speaker:
            self._add("You" if speaker == "you" else "Peregrine", speaker, "font-weight: bold; color: palette(text); padding: 8px 4px 0 4px")
        self._add(text, speaker, self.LOOKS["alert" if alert else speaker] + "; border-radius: 12px; padding: 8px 12px")
        self.follow = True                  # a new message always brings the view down
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())         # the layout grows later: rangeChanged does the rest

    def note(self, text):
        """A step or a result. It does not pull the view down while the user reads further up."""
        self._add(text, "peregrine", "color: palette(placeholder-text); padding: 0 12px")

    def divide(self, text):
        self._add(text, None, "color: palette(placeholder-text); padding: 12px 4px 4px 4px")

    def clear(self):
        while self.items:
            old = self.items.pop()
            self.column.removeWidget(old)
            old.deleteLater()
        self.speaker = None

    def _add(self, text, speaker, style):
        label = QtWidgets.QLabel(text, textFormat=T.PlainText, wordWrap=True,
                                 textInteractionFlags=T.TextSelectableByMouse)
        label.setStyleSheet(f"QLabel {{ {style} }}")
        self.speaker = speaker
        self.items.append(label)
        self.column.addWidget(label, 0, T.AlignRight if speaker == "you" else T.AlignLeft)
        self._fit(label)
        if len(self.items) > self.KEEP:
            old = self.items.pop(0)
            self.column.removeWidget(old)
            old.deleteLater()

    def _fit(self, label):
        """As wide as its text, up to most of the window. QLabel alone wraps far too early."""
        label.ensurePolished()
        label.setWordWrap(False)
        wide = label.sizeHint().width()
        label.setWordWrap(True)
        wide = min(wide, round(self.viewport().width() * 0.8))
        label.setMinimumSize(0, 0)          # an earlier fixed height would limit heightForWidth
        label.setMaximumSize(16777215, 16777215)
        label.setFixedSize(wide, label.heightForWidth(wide))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.PaletteChange:     # style sheets keep the old theme's colours
            for label in self.items:
                style = label.styleSheet()
                label.setStyleSheet("")
                label.setStyleSheet(style)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            for label in self.items:
                self._fit(label)


class Window(QtWidgets.QWidget):
    def __init__(self, colors, ask, toggle, use, setting, conf, clear, forget=lambda name: None, unschedule=lambda key: None):
        super().__init__()
        self.stop_watching, self.unschedule = forget, unschedule
        self.colors, self.ask, self.listening = colors, ask, False
        self.setWindowTitle("Peregrine")
        self.resize(460, 520)
        logo, name = QtWidgets.QLabel(), QtWidgets.QLabel("<b style='font-size:20pt'>Peregrine</b>")
        logo.setPixmap(icon().pixmap(72, 72))
        self.status = QtWidgets.QLabel("Press Meta+Space and talk, or type below")
        self.status.setWordWrap(True)
        self.chat, self.last = Chat(), None
        self.box = QtWidgets.QLineEdit(placeholderText="Ask Peregrine to do something…")
        self.box.returnPressed.connect(self.send)
        self.button = QtWidgets.QPushButton("Listen")
        self.button.clicked.connect(lambda: toggle())
        self.model = QtWidgets.QComboBox(editable=True)
        self.model.addItems(["claude:sonnet", "claude:haiku", "claude:opus"])
        self.model.setToolTip("vendor:model, for example openai:ID. See peregrine --help for keys and model lists")
        self.model.setCurrentText(conf["model"])
        self.model.textActivated.connect(use)
        self.options, row = {}, QtWidgets.QHBoxLayout()
        for option, label in (("voice", "Speak"), ("subtitles", "Subtitles"), ("wake", "Wake on “Hey Peregrine”"),
                              ("history", "Save history"), ("lock", "Screen lock")):
            check = self.options[option] = QtWidgets.QCheckBox(label, checked=conf[option])
            check.clicked.connect(lambda on, n=option: setting(f"{n}={'on' if on else 'off'}"))
            row.addWidget(check)
        self.options["history"].setToolTip("Conversations are kept on this computer. What Peregrine recalls goes to the model you chose")
        self.wait = QtWidgets.QSpinBox(minimum=300, maximum=3000, singleStep=100, suffix=" ms", value=conf["wait"],
                                       keyboardTracking=False)
        self.wait.setToolTip("How long a silence ends what you say. After half a sentence it waits 0.6 s longer, after "
                             "“yes”, “no” or “stop” no more than 0.65 s")
        self.wait.valueChanged.connect(lambda ms: setting(f"wait={ms}"))
        self.forget = QtWidgets.QPushButton("Clear history…")
        self.forget.clicked.connect(lambda: self.sure() and clear())
        self.options["wake"].setToolTip("Keeps the microphone open. Audio stays on this computer")
        self.options["lock"].setToolTip("Let the screen lock when idle. While a task is scheduled it never locks, so that "
                                        "Peregrine can use the screen")
        top, words, bottom = QtWidgets.QHBoxLayout(), QtWidgets.QVBoxLayout(), QtWidgets.QHBoxLayout()
        words.addWidget(name)
        words.addWidget(self.status)
        top.addWidget(logo)
        top.addLayout(words, 1)
        bottom.addWidget(self.box, 1)
        bottom.addWidget(self.button)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.chat, 1)
        self.watches, self.schedules = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
        layout.addLayout(self.watches)
        layout.addLayout(self.schedules)
        layout.addLayout(bottom)
        layout.addLayout(row)
        pause = QtWidgets.QHBoxLayout()
        pause.addWidget(QtWidgets.QLabel("Wait after you stop talking:"))
        pause.addWidget(self.wait)
        pause.addStretch(1)
        layout.addLayout(pause)
        last = QtWidgets.QHBoxLayout()
        last.addWidget(self.model, 1)
        last.addWidget(self.forget)
        layout.addLayout(last)
        self.box.setFocus()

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

    def change(self, state, text):
        if state == "finished":
            return
        if state in ("listening", "off"):
            self.listening = state == "listening"
            self.button.setText("Stop listening" if self.listening else "Listen")
        self.status.setText(f"<span style='color:{self.colors[state]}'>●</span> " +
                            (text or ("Not listening" if state == "off" else state.capitalize()))
                            .replace("&", "&amp;").replace("<", "&lt;"))
        if text and state in ("say", "confirm", "error"):
            self.chat.message("peregrine", text, alert=state != "say")
        elif text and state in ("acting", "recording", "held", "idle"):
            if self.last and text.startswith(self.last + "  ·  "):
                text = "Done" + text[len(self.last):]       # do not repeat the user's words as Peregrine's
            self.chat.note("→ " + text if state == "acting" else text)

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

    def set_option(self, name, value):
        if name in self.options:
            self.options[name].setChecked(value)
        if name == "wait" and self.wait.value() != value:
            self.wait.blockSignals(True)    # set elsewhere: do not save it again
            self.wait.setValue(value)
            self.wait.blockSignals(False)

    def bring_up(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.box.setFocus()

    def closeEvent(self, event):            # keep running in the tray
        event.ignore()
        self.hide()


class Tray(QtWidgets.QSystemTrayIcon):
    def __init__(self, window, toggle, quit_, colors):
        super().__init__(icon())
        self.window, self.colors, self.state = window, colors, None
        self.menu = QtWidgets.QMenu()
        self.menu.addAction("Open Peregrine", window.bring_up)
        self.listen = self.menu.addAction("Start listening", lambda: toggle())
        self.menu.addSeparator()
        self.menu.addAction("Quit", quit_)
        self.setContextMenu(self.menu)
        self.setToolTip("Peregrine")
        self.activated.connect(lambda why: window.bring_up() if why == self.ActivationReason.Trigger else None)
        self.show()

    def change(self, state, _text):
        if state in ("finished", self.state):
            return
        self.state = state
        if state in ("listening", "off"):
            self.listen.setText("Stop listening" if state == "listening" else "Start listening")
        pic = icon().pixmap(64, 64)
        if state != "off":
            p = QtGui.QPainter(pic)
            p.setRenderHint(QtGui.QPainter.Antialiasing)
            p.setPen(QtGui.QPen(QtGui.QColor("#14141a"), 4))
            p.setBrush(QtGui.QColor(self.colors[state]))
            p.drawEllipse(38, 38, 22, 22)
            p.end()
        self.setIcon(QtGui.QIcon(pic))
