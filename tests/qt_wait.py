"""Let queued GUI events run without the optional QtTest bindings."""
from PySide6 import QtCore


def wait(ms):
    loop = QtCore.QEventLoop()
    QtCore.QTimer.singleShot(ms, loop.quit)
    loop.exec()
