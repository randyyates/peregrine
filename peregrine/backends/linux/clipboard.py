"""Pasting text that a US keyboard cannot type, without losing or giving away what the user had on the clipboard."""
import threading


class Paster:
    """get and set read and write the clipboard. The user's own text comes back after a while: an app that is slow to
    paste would otherwise get that instead of what it was sent."""
    def __init__(self, get, set_, after=2.0):
        self.get, self.set, self.after = get, set_, after
        self.lock, self.timer = threading.RLock(), None
        self.old = self.ours = None         # the user's text, and what we put in its place

    def paste(self, text, press):
        """press() presses ctrl+v."""
        with self.lock:
            now = self.get()
            if self.timer:
                self.timer.cancel()
            if self.ours is None or now != self.ours:       # else ours is still there from just before: old stays
                self.old = now
            self.ours = text
            timer = self.timer = threading.Timer(self.after, lambda: self.finish(timer))
            timer.daemon = True
            timer.start()
            self.set(text)
            press()

    def finish(self, timer=None):
        """Put the user's text back now, unless something else was copied meanwhile. timer: the one that asks; an
        earlier paste's, which went off just as the next one began, is too late."""
        with self.lock:
            if self.ours is None or timer not in (None, self.timer):
                return
            self.timer.cancel()
            old, ours, self.old, self.ours, self.timer = self.old, self.ours, None, None, None
            try:
                if self.get() == ours:
                    self.set(old)
            except Exception as e:
                print(f"could not put the clipboard back: {e}", flush=True)
