"""Apps by the names people say, and the windows on the screen."""
import os, threading
import AppKit, Quartz
from Foundation import NSURL
from ... import actions

FOLDERS = ["/Applications", "/System/Applications", os.path.expanduser("~/Applications")]
FINDER = "/System/Library/CoreServices/Finder.app"      # the one app that is in none of them
WAIT = 5                                    # seconds for macOS to say whether an app opened


def installed():
    """The path of every app in the folders and the folders in those."""
    yield FINDER
    for folder in FOLDERS:
        for depth in (folder, *sorted(e.path for e in _entries(folder) if e.is_dir() and not e.name.endswith(".app"))):
            yield from sorted(e.path for e in _entries(depth) if e.name.endswith(".app"))


def _entries(folder):
    try:
        return list(os.scandir(folder))
    except OSError:
        return []


def names(path):
    name = os.path.basename(path).removesuffix(".app")
    return {actions.plain(name), actions.plain(name.replace(".", " "))}     # zoom.us


def find_app(name):
    want, loose = actions.plain(name), None
    if not want:
        return None
    for path in installed():
        said = names(path)
        if want in said:
            return path
        if len(want) > 3 and any(want in n.split() for n in said):
            loose = loose or path
    return loose


def open_app(name):
    path = find_app(name)
    if path is None:
        raise ValueError(f"no app called {name}")
    done, box = threading.Event(), []

    def handler(app, error):                # must return nothing: PyObjC ends the program otherwise
        box.append(error)
        done.set()
    AppKit.NSWorkspace.sharedWorkspace().openApplicationAtURL_configuration_completionHandler_(
        NSURL.fileURLWithPath_(path), AppKit.NSWorkspaceOpenConfiguration.configuration(), handler)
    if done.wait(WAIT) and box[0] is not None:
        raise RuntimeError(f"{name} did not open: {box[0].localizedDescription()}")


def on_screen():
    """The windows to be seen, front first."""
    return Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []


def window(name):
    want, best, top = actions.plain(name), None, 0
    for w in on_screen():
        if not want or w.get("kCGWindowLayer") != 0:     # others are menus, the Dock and the like
            continue
        app, title = actions.plain(w.get("kCGWindowOwnerName") or ""), actions.plain(w.get("kCGWindowName") or "")
        score = 3 * (want in app.split() or want == app) + 2 * (want in title) + (want in app)
        if score > top:
            best, top = w, score
    if best is None:
        return None
    b = best["kCGWindowBounds"]
    return best["kCGWindowOwnerName"], b["X"], b["Y"], b["Width"], b["Height"]
