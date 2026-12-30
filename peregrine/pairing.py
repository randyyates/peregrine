"""The window that pairs an iPhone: what peregrine --phone relay and pair do, without a terminal.

It only shows and asks. The work is done by peregrine/phone.py, through app.pairing(); what comes of it arrives in tell().
The relay's key and the code pass through here and nowhere else: not the log, the history or the conversation."""
import time
from PySide6 import QtCore, QtGui, QtWidgets

T, SIZE = QtCore.Qt, QtWidgets.QSizePolicy.Policy
QUIET = 4                                   # white modules around a QR code: scanners need them


class Code(QtWidgets.QWidget):
    """A QR code, black on white in either theme. The modules are whole pixels, or a camera sees them blurred."""
    def __init__(self):
        super().__init__(accessibleName="Pairing code")
        self.rows = ()
        self.setFixedSize(360, 360)

    def show_code(self, rows):
        self.rows = tuple(map(tuple, rows))
        self.update()

    def paintEvent(self, _):
        if not self.rows:
            return
        p, scale = QtGui.QPainter(self), self.devicePixelRatioF()
        whole, count = int(self.width() * scale), len(self.rows) + 2 * QUIET
        size = max(1, whole // count)
        p.scale(1 / scale, 1 / scale)
        side = size * count
        left = (whole - side) // 2
        p.fillRect(left, left, side, side, T.white)
        for y, row in enumerate(self.rows):
            for x, on in enumerate(row):
                if on:
                    p.fillRect(left + (x + QUIET) * size, left + (y + QUIET) * size, size, size, T.black)


class Pairing(QtWidgets.QDialog):
    """act(what, *values): "pair", "relay" (its address, its key, and whether to go on to a code), "change" (ask for them again)
    or "stop"."""
    def __init__(self, parent, act):
        super().__init__(parent)
        self.act, self.ends, self.name = act, 0, ""
        self.kept = ""                      # the address that is saved
        self.only = False                   # open for the relay's address and key alone, not to pair
        self.setWindowTitle("Pair iPhone")
        self.setMinimumWidth(420)
        text = lambda words="": QtWidgets.QLabel(words, textFormat=T.PlainText, wordWrap=True)
        self.pages = QtWidgets.QStackedWidget()
        self.wait = text("One moment…")

        self.relay = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(self.relay)
        form.addWidget(text("Your iPhone reaches Peregrine through your own relay. Enter its address and its key. The key is kept in the "
                            "system's keyring, and you can use the same ones on all your computers."))
        self.address = QtWidgets.QLineEdit(placeholderText="wss://…", accessibleName="The relay's address")
        self.key = QtWidgets.QLineEdit(echoMode=QtWidgets.QLineEdit.Password, placeholderText="64 characters", accessibleName="The relay's key")
        for label, field in (("Address:", self.address), ("Key:", self.key)):
            form.addWidget(QtWidgets.QLabel(label))
            form.addWidget(field)
            field.returnPressed.connect(self._send_relay)
        form.addStretch(1)

        self.scan = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(self.scan)
        self.how, self.left, self.code = text(), text(), Code()
        self.left.setAlignment(T.AlignCenter)
        column.addWidget(self.how)
        column.addWidget(self.code, 0, T.AlignHCenter)
        column.addWidget(self.left)

        self.done_text = text()
        for page in (self.wait, self.relay, self.scan, self.done_text):
            self.pages.addWidget(page)
        self.problem = QtWidgets.QLabel(textFormat=T.PlainText, wordWrap=True, visible=False)
        button = lambda label, do: QtWidgets.QPushButton(label, autoDefault=False, clicked=lambda: do())
        self.change = button("Relay…", lambda: self.act("change"))
        self.again = button("New code", self.start)
        self.next = button("Continue", self._send_relay)
        self.close_button = button("Cancel", self.close)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.change)
        row.addStretch(1)
        for b in (self.close_button, self.again, self.next):
            row.addWidget(b)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.pages, 1)
        layout.addWidget(self.problem)
        layout.addLayout(row)
        self.clock = QtCore.QTimer(self, interval=500)
        self.clock.timeout.connect(self._tick)
        self._turn(self.wait)

    def start(self):
        """A new code; the one before it no longer works."""
        self._begin(False, "pair")

    def ask_relay(self):
        """The relay's address and key alone."""
        self._begin(True, "change")

    def _begin(self, only, what):
        self.only = only
        self.setWindowTitle("iPhone relay" if only else "Pair iPhone")
        self.next.setText("Check and save" if only else "Continue")
        self._forget()
        self._turn(self.wait)
        self.act(what)

    def tell(self, now):
        """What app.pairing() and the connection report. Every key is there only if it matters: "ask" (the relay's address so far),
        "saved" (the relay took them) with "again" (a phone that must be paired anew, as it knows the old address),
        "code" (the QR code's rows), "ends", "name" (this Peregrine's) and "old" (a phone that is paired already); "done" (the
        phone that has paired), "gone" (another code took this one's place), "problem" (in words; "" once it is over)."""
        if not self.isVisible():
            return
        if "ask" in now:
            self._forget()
            self.address.setText(now["ask"])
            self.key.setPlaceholderText("Saved. Leave empty to keep it" if now["ask"] else "64 characters")
            self.kept = now["ask"]
            self._turn(self.relay)
            (self.key if now["ask"] else self.address).setFocus()
        elif "saved" in now:
            self._forget()
            self.done_text.setText("✓ The relay answered and accepted the key. Both are saved." + (
                f"\n\n{now['again']} still uses the old address: pair it again to reach this Peregrine." if now.get("again") else ""))
            self._turn(self.done_text)
        elif "code" in now:
            self.key.clear()                # it is saved
            self.ends = now["ends"]
            self.how.setText("On your iPhone, open the Peregrine app, tap + and point the camera at this code. It adds "
                             f"“{now['name']}”." + (f" {now['old']} stays paired until then, and is replaced by the new phone."
                                                     if now.get("old") else ""))
            self.code.show_code(now["code"])
            self._turn(self.scan)
            self._tick()
            self.clock.start()
        elif "done" in now:
            self._forget()
            self.done_text.setText(f"✓ Paired with {now['done']}. You can now talk to this Peregrine from that phone.")
            self._turn(self.done_text)
        elif "gone" in now and self.ends:
            self._over("This code no longer works: another one was made.")
        if "problem" in now:
            self._problem(now["problem"])

    def _turn(self, page):
        for other in (self.wait, self.relay, self.scan, self.done_text):        # as high as this page, not as the highest one
            other.setSizePolicy(other.sizePolicy().horizontalPolicy(), SIZE.Preferred if other is page else SIZE.Ignored)
        self.pages.setCurrentWidget(page)
        self._problem("")
        self.change.setVisible(page is self.scan)
        self.again.setVisible(page is self.scan)
        self.next.setVisible(page is self.relay)
        self.next.setEnabled(True)
        self.close_button.setText("Done" if page is self.done_text else "Cancel")
        self.adjustSize()

    def _problem(self, words):
        self.problem.setText(words)
        self.problem.setVisible(bool(words))
        self.next.setEnabled(True)
        if words and self.pages.currentWidget() is self.wait:
            self.wait.setText("That did not work.")
            self.again.setVisible(True)
        elif not words:
            self.wait.setText("One moment…")

    def _send_relay(self):
        if not self.next.isEnabled():
            return                          # Return, while it is asking the relay
        address, key = self.address.text().strip(), self.key.text()
        if not address or not key.strip() and address != self.kept:
            return self._problem("Enter the address and the key.")
        self._problem("Asking the relay…")
        self.next.setEnabled(False)
        self.act("relay", address, key, not self.only)

    def _tick(self):
        left = int(self.ends - time.time())
        if left <= 0:
            return self._over("This code has expired.")
        self.left.setText(f"It works once, for another {left // 60}:{left % 60:02}")

    def _over(self, why):
        self._forget()
        self.left.setText(f"{why} Press New code to go on.")

    def _forget(self):
        """Nothing secret stays in the window longer than it is needed."""
        self.clock.stop()
        self.ends = 0
        self.code.show_code(())
        self.key.clear()

    def done(self, result):                 # every way to close it leads through here
        paired = self.pages.currentWidget() is self.done_text
        self._forget()
        super().done(result)
        if not paired:
            self.act("stop")                # also a code that is only just being made
