"""Pictures of the main display, through ScreenCaptureKit. Needs the Screen Recording permission."""
import subprocess, threading, time
import objc, Quartz, CoreMedia
import ApplicationServices
import ScreenCaptureKit as SC
from Foundation import NSObject
from ... import sight
from . import system

EDGE = 1536                                 # longest side of the frames Claude sees
CLIP, CLIP_EDGE = 12, 768                   # pictures in a recording, and their longest side: about 5000 tokens in all
RATE, QUALITY = 20, 0.75                    # frames a second at most, and their JPEG quality
SMALL = 2000                                # changed pixels that do not count as a change: a blinking cursor
FIRST = 5                                   # seconds to wait for the first picture
PERMIT = 30                                 # seconds for the user to answer, if macOS asks them again
QUIET = 3                                   # seconds without a word from the stream after which it may be dead
PANES = {"screen": ("Screen & System Audio Recording", "Privacy_ScreenCapture", "see the screen"),
         "input": ("Accessibility", "Privacy_Accessibility", "use the mouse and keyboard")}
CONTEXT = Quartz.CIContext.contextWithOptions_(None)
SPACE = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)


def allowed(what):
    return bool(Quartz.CGPreflightScreenCaptureAccess() if what == "screen" else ApplicationServices.AXIsProcessTrusted())


def show_settings(what):
    if what == "screen":
        Quartz.CGRequestScreenCaptureAccess()       # puts the app in that list, for the user to turn on
    else:                                           # the same
        ApplicationServices.AXIsProcessTrustedWithOptions({ApplicationServices.kAXTrustedCheckOptionPrompt: True})
    subprocess.run(["/usr/bin/open", f"x-apple.systempreferences:com.apple.preference.security?{PANES[what][1]}"])


def display():
    """The main display: (its place on the desktop, its size there, its size in pixels)."""
    it = Quartz.CGMainDisplayID()
    bounds, mode = Quartz.CGDisplayBounds(it), Quartz.CGDisplayCopyDisplayMode(it)
    return (bounds.origin.x, bounds.origin.y), (bounds.size.width, bounds.size.height), \
        (Quartz.CGDisplayModeGetPixelWidth(mode), Quartz.CGDisplayModeGetPixelHeight(mode))


def fit(size):
    scale = min(1, EDGE / max(size))
    return tuple(round(n * scale) // 2 * 2 for n in size)


def times(seconds):
    """When to take a recording's pictures: ten a second, as on every system."""
    return sight.times(seconds)


def jpeg(image, quality=QUALITY):
    return bytes(CONTEXT.JPEGRepresentationOfImage_colorSpace_options_(
        image, SPACE, {Quartz.kCGImageDestinationLossyCompressionQuality: quality}))


def answer(ask, what, wait=FIRST, late=lambda: None):
    """Wait for the one answer that ask(handler) gets, or raise RuntimeError. late(): called if it comes after that."""
    done, box, lock, given_up = threading.Event(), [], threading.Lock(), []

    def handler(*got):                      # must return nothing: PyObjC ends the program otherwise
        with lock:
            box.extend(got)
            done.set()
        if given_up:
            late()
    ask(handler)
    done.wait(wait)
    with lock:
        if not done.is_set():
            given_up.append(True)
            raise RuntimeError(f"macOS did not answer when asked to {what}")
    if box[-1] is not None:
        raise RuntimeError(f"macOS did not {what}: {box[-1].localizedDescription()}")
    return box[0]


class Output(NSObject):
    """What ScreenCaptureKit talks to. It calls from threads of its own."""
    def initWithStream_(self, stream):
        self = objc.super(Output, self).init()
        self.stream = stream
        return self

    def stream_didOutputSampleBuffer_ofType_(self, _, buf, kind):
        stream = self.stream
        if stream is None:
            return                          # stopped
        with objc.autorelease_pool():
            info = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(buf, False)
            status = info[0].get(SC.SCStreamFrameInfoStatus) if info else None
            if status == SC.SCFrameStatusIdle:
                stream.on_picture(None, 0)  # nothing new on the screen
            if status != SC.SCFrameStatusComplete:
                return
            changed = sum(r["Width"] * r["Height"] for r in info[0].get(SC.SCStreamFrameInfoDirtyRects) or [])
            stream.on_picture(Quartz.CIImage.imageWithCVPixelBuffer_(CoreMedia.CMSampleBufferGetImageBuffer(buf)), changed)

    def stream_didStopWithError_(self, _, error):
        stream = self.stream
        if stream is not None:
            stream.on_end(str(error.localizedDescription()) if error else "")


class Stream:
    """The main display as a stream of pictures of this size. on_picture(CIImage, how many pixels changed), with
    None for a sign of life when nothing did; on_end(why) if it ends by itself."""
    def __init__(self, size, on_picture, on_end):
        self.on_picture, self.on_end = on_picture, on_end
        content = answer(SC.SCShareableContent.getShareableContentWithCompletionHandler_, "show its displays")
        main = next((d for d in content.displays() if d.displayID() == Quartz.CGMainDisplayID()), None)
        if main is None:
            raise RuntimeError("the main display cannot be seen now")
        conf = SC.SCStreamConfiguration.alloc().init()
        conf.setWidth_(size[0])
        conf.setHeight_(size[1])
        conf.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, RATE))
        conf.setPixelFormat_(int.from_bytes(b"BGRA"))
        conf.setShowsCursor_(True)
        self.output = Output.alloc().initWithStream_(self)
        self.stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(
            SC.SCContentFilter.alloc().initWithDisplay_excludingWindows_(main, []), conf, self.output)
        ok, error = self.stream.addStreamOutput_type_sampleHandlerQueue_error_(self.output, SC.SCStreamOutputTypeScreen, None, None)
        if not ok:
            raise RuntimeError(f"macOS did not share the screen: {error.localizedDescription()}")
        try:
            answer(self.stream.startCaptureWithCompletionHandler_, "share the screen", PERMIT, self.stop)
        except RuntimeError:
            self.stop()
            raise

    def stop(self):
        def stopped(_):
            pass
        self.stream.stopCaptureWithCompletionHandler_(stopped)
        self.output.stream = None           # Python does not see this circle, and it would keep the last picture


class Screen:
    """opening: held while a stream is started or stopped, which may take long. lock: for what the stream's own threads
    change too, never held for long. turn: which stream is the present one; what others still send is ignored."""
    def __init__(self):
        self.opening, self.lock, self.stream, self.turn = threading.Lock(), threading.Lock(), None, 0
        self.jpeg, self.frame_at, self.heard = None, 0.0, 0.0       # heard: when the stream last gave a sign of life
        self.origin, self.size, self.pixels, self.frame_size = (0, 0), (0, 0), (0, 0), (0, 0)
        self.asked = set()                  # permissions whose settings were opened

    @property
    def connected(self):
        return self.stream is not None

    def need(self, what):
        if allowed(what):
            return
        for each in PANES:                  # all that is missing at once: the user goes there only once
            if each not in self.asked and not allowed(each):
                self.asked.add(each)
                show_settings(each)
        pane, _, purpose = PANES[what]
        raise RuntimeError(f"Peregrine may not {purpose} yet. {system.how_to_allow(pane)}")

    def open(self):
        with self.opening:
            if self.stream and time.monotonic() - self.heard < QUIET:
                return
            self._drop()                    # if there is one, its display may have slept without a word
            self.need("screen")
            self.need("input")
            with self.lock:
                self.turn += 1
                turn, self.jpeg = self.turn, None
            self.origin, self.size, self.pixels = display()
            self.frame_size = fit(self.size)
            stream = None
            try:
                stream = Stream(self.frame_size, lambda *a: self._picture(turn, *a), lambda why: self._ended(turn, why))
                end = time.monotonic() + FIRST
                while self.jpeg is None and self.turn == turn and time.monotonic() < end:
                    time.sleep(0.01)
                with self.lock:
                    if self.jpeg is None or self.turn != turn:
                        raise RuntimeError("no picture arrived from the screen")
                    self.stream = stream
            except BaseException:
                self._drop()
                if stream:
                    stream.stop()
                raise

    def _picture(self, turn, image, changed):
        if turn != self.turn:
            return
        self.heard = time.monotonic()
        if image is None:
            return
        picture = jpeg(image)
        with self.lock:
            if turn != self.turn:
                return                      # closed meanwhile
            if self.jpeg is None or changed > SMALL:
                self.frame_at = time.monotonic()
            self.jpeg = picture

    def _ended(self, turn, why):
        """The display went to sleep, or away, or the user stopped it from the menu bar: the next open() starts anew."""
        with self.lock:
            if turn != self.turn:
                return
            self.turn += 1
            self.stream = self.jpeg = None
        print(f"the screen is no longer shared: {why}", flush=True)

    def _drop(self):
        with self.lock:
            stream, self.stream, self.jpeg = self.stream, None, None
            self.turn += 1
        if stream:
            stream.stop()

    def close(self):
        """An open() that is still waiting, perhaps for the user, finds that its turn is over."""
        self._drop()

    def place(self):
        return {"origin": tuple(self.origin), "size": tuple(self.size), "frame": tuple(self.frame_size),
                "stream": (tuple(self.origin), tuple(self.size))}

    def view(self, rect, frame):
        """Only the whole main display can be shown here for now: the stream is made at the screenshots' size."""
        if rect is not None and tuple(rect) != (*self.origin, *self.size):
            raise ValueError("this Mac shows only the whole screen for now")

    def spot(self, area):
        """The view here is always the whole main display: an area of it stays where it is."""
        if area:
            (x, y, w, h), (fw, fh) = area, self.frame_size
            if min(fw, x + w) - max(0, x) < 8 or min(fh, y + h) - max(0, y) < 8:
                raise ValueError(f"{area} is not a part of the screen")
        return area

    def glimpse(self, area):
        """A small picture of the screen, or of the area of it, to tell whether it changes."""
        picture = self.jpeg
        if not picture or not area:
            return picture
        (x, y, w, h), (fw, fh) = area, self.frame_size
        x, y, right, bottom = max(0, x), max(0, y), min(fw, x + w), min(fh, y + h)
        if right - x < 8 or bottom - y < 8:
            raise ValueError(f"{area} is not a part of the screen")
        return self._cut(Quartz.CIImage.imageWithData_(picture), (x / fw, y / fh, (right - x) / fw, (bottom - y) / fh))

    def settle(self, cancelled, start=0.12, still=0.12, most=1.0):
        begin = time.monotonic()
        while not cancelled():
            now = time.monotonic()
            if now - begin >= most or (now - begin >= start and now - self.frame_at >= still):
                return
            time.sleep(0.01)

    def watch(self, seconds, area, cancelled):
        part = None
        if area:
            (x, y, w, h), (fw, fh) = area, self.frame_size
            x, y, right, bottom = max(0, x), max(0, y), min(fw, x + w), min(fh, y + h)
            if right - x < 8 or bottom - y < 8:
                raise ValueError(f"{area} is not a part of the screen")
            part = x / fw, y / fh, (right - x) / fw, (bottom - y) / fh
        raw, clip, last = [None], [], None

        def picture(image, _):
            raw[0] = image or raw[0]
        stream = Stream(self.pixels, picture, lambda why: None)     # at full size, only for now
        try:
            begin = time.monotonic()        # the sign that it is recording shows first
            while time.monotonic() < begin + (0.15 if raw[0] else 1):
                if cancelled():
                    return []
                time.sleep(0.01)
            start = time.monotonic()
            for t in times(seconds):
                while time.monotonic() < start + t:
                    if cancelled():
                        return []
                    time.sleep(0.005)
                at = time.monotonic() - start
                whole = raw[0] or (self.jpeg and Quartz.CIImage.imageWithData_(self.jpeg))
                if not whole:
                    raise RuntimeError("the screen is no longer shared. Ask again")
                now = self._cut(whole, part)
                clip.append((at, None if now == last else now))
                last = now
            return clip
        finally:
            stream.stop()
            raw[0] = None                   # 44 MB on a big display

    @staticmethod
    def _cut(image, part):
        with objc.autorelease_pool():
            size = image.extent().size
            w, h = size.width, size.height
            if part:                        # Core Image counts from the bottom
                x, y, pw, ph = part
                image = image.imageByCroppingToRect_(((x * w, (1 - y - ph) * h), (pw * w, ph * h)))
                w, h = pw * w, ph * h
            corner, scale = image.extent().origin, min(1, CLIP_EDGE / max(w, h))
            move = Quartz.CGAffineTransformMakeTranslation(-corner.x, -corner.y)
            image = image.imageByApplyingTransform_(Quartz.CGAffineTransformConcat(move, Quartz.CGAffineTransformMakeScale(scale, scale)))
            return jpeg(image.imageByCroppingToRect_(((0, 0), (int(w * scale + 0.01), int(h * scale + 0.01)))), 0.8)
