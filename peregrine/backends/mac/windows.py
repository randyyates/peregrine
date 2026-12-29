"""Peregrine's own windows on a Mac, and the shortcut that works everywhere."""
import ctypes, ctypes.util
import AppKit, objc
from Foundation import NSAppleEventManager, NSObject, NSProcessInfo
from PySide6 import QtCore, QtGui, QtWidgets

EVERYWHERE = AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary | \
    AppKit.NSWindowCollectionBehaviorStationary
SPACE, OPTION = 49, 0x0800                  # Carbon's numbers
KEPT = []                                   # what must live as long as Peregrine


def application():
    app = QtWidgets.QApplication(["peregrine"])
    QtGui.QFont.insertSubstitution("Noto Sans", app.font().family())
    app.setApplicationName("peregrine")
    app.setApplicationDisplayName("Peregrine")
    AppKit.NSApp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)     # in the menu bar, not in the Dock
    # macOS slows down programs that show no window; ours listens and keeps time.
    KEPT.append(NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
        AppKit.NSActivityUserInitiatedAllowingIdleSystemSleep, "Peregrine waits for you"))
    return app


def pill_top(y, menu, camera):
    """Where the pill goes: below the menu bar, and below the camera even if the menu bar hides itself."""
    return max(y, max(menu, camera) + 10)


class Prepare(QtCore.QObject):
    """Sets a window up when it is shown. Before that it has no native window, and making one early would come before
    Qt is told that the window is see-through."""
    def __init__(self, widget, kind):
        super().__init__(widget)
        self.kind = kind
        widget.installEventFilter(self)

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind == QtCore.QEvent.Show:
            objc.objc_object(c_void_p=int(widget.winId())).window().setCollectionBehavior_(EVERYWHERE)
        if self.kind == "pill" and kind in (QtCore.QEvent.Show, QtCore.QEvent.Move):
            y = pill_top(widget.y(), widget.screen().availableGeometry().top(), AppKit.NSScreen.screens()[0].safeAreaInsets().top)
            if y != widget.y():
                widget.move(widget.x(), round(y))
        return False


class Reopen(NSObject):
    def opened_reply_(self, event, reply):
        self.show()


def on_reopen(show):
    """Call show() when the user opens Peregrine.app while it runs: macOS then starts nothing, and tells the one there is."""
    it = Reopen.alloc().init()
    it.show = show
    KEPT.append(it)
    # Once Qt's loop runs: before that, AppKit would put its own handler in place of ours.
    QtCore.QTimer.singleShot(0, lambda: NSAppleEventManager.sharedAppleEventManager()
                             .setEventHandler_andSelector_forEventClass_andEventID_(
                                 it, "opened:reply:", int.from_bytes(b"aevt"), int.from_bytes(b"rapp")))


class Kind(ctypes.Structure):
    _fields_ = [("group", ctypes.c_uint32), ("kind", ctypes.c_uint32)]


class Name(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def register_shortcut(on_press):
    """Option+Space, wherever the user is. Returns whether macOS gave it to us."""
    carbon = ctypes.CDLL(ctypes.util.find_library("Carbon"))
    pointer = ctypes.POINTER(ctypes.c_void_p)
    carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
    carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, HANDLER, ctypes.c_uint32, ctypes.POINTER(Kind), ctypes.c_void_p, pointer]
    carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, Name, ctypes.c_void_p, ctypes.c_uint32, pointer]

    @HANDLER
    def pressed(_next, _event, _data):
        on_press()
        return 0
    target, handler, key = carbon.GetApplicationEventTarget(), ctypes.c_void_p(), ctypes.c_void_p()
    kind = Kind(int.from_bytes(b"keyb"), 5)             # kEventHotKeyPressed
    failed = carbon.InstallEventHandler(target, pressed, 1, ctypes.byref(kind), None, ctypes.byref(handler)) or \
        carbon.RegisterEventHotKey(SPACE, OPTION, Name(int.from_bytes(b"Pere"), 1), target, 0, ctypes.byref(key))
    KEPT.extend((pressed, handler, key))
    return not failed
