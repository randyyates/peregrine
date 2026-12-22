"""Pictures of the main display, through ScreenCaptureKit. Needs the Screen Recording permission."""
import subprocess, threading, time
import objc, Quartz, CoreMedia
import ApplicationServices
import ScreenCaptureKit as SC
from Foundation import NSObject

EDGE = 1536                                 # longest side of the frames Claude sees
CLIP, CLIP_EDGE = 12, 768                   # pictures in a recording, and their longest side: about 5000 tokens in all
RATE, QUALITY = 20, 0.75                    # frames a second at most, and their JPEG quality
SMALL = 2000                                # changed pixels that do not count as a change: a blinking cursor
FIRST = 5                                   # seconds to wait for the first picture
PANES = {"screen": ("Screen & System Audio Recording", "Privacy_ScreenCapture", "see the screen"),
         "input": ("Accessibility", "Privacy_Accessibility", "use the mouse and keyboard")}
CONTEXT = Quartz.CIContext.contextWithOptions_(None)
SPACE = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)


def allowed(what):
    return bool(Quartz.CGPreflightScreenCaptureAccess() if what == "screen" else ApplicationServices.AXIsProcessTrusted())


def show_settings(what):
    if what == "screen":
        Quartz.CGRequestScreenCaptureAccess()       # puts the app in that list, for the user to turn on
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
    """When to take a recording's pictures."""
    even = CLIP - 2
    out = [seconds * i / (even - 1) for i in range(even)]
    # Two more straight after the middle one. Evenly spaced pictures alone can hide flicker, or take it for movement.
    return sorted(out + [out[even // 2] + 0.035, out[even // 2] + 0.07])


def jpeg(image, quality=QUALITY):
    return bytes(CONTEXT.JPEGRepresentationOfImage_colorSpace_options_(
        image, SPACE, {Quartz.kCGImageDestinationLossyCompressionQuality: quality}))


def answer(ask, what):
    """Wait for the one answer that ask(handler) gets, or raise RuntimeError."""
    done, box = threading.Event(), []

    def handler(*got):                      # must return nothing: PyObjC ends the program otherwise
        box.extend(got)
        done.set()
    ask(handler)
    if not done.wait(FIRST):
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
        with objc.autorelease_pool():
            info = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(buf, False)
            if not info or info[0].get(SC.SCStreamFrameInfoStatus) != SC.SCFrameStatusComplete:
                return                      # nothing new on the screen
            changed = sum(r["Width"] * r["Height"] for r in info[0].get(SC.SCStreamFrameInfoDirtyRects) or [])
            self.stream.on_picture(Quartz.CIImage.imageWithCVPixelBuffer_(CoreMedia.CMSampleBufferGetImageBuffer(buf)), changed)

    def stream_didStopWithError_(self, _, error):
        self.stream.on_end(str(error.localizedDescription()) if error else "")


class Stream:
    """The main display as a stream of pictures of this size. on_picture(CIImage, how many pixels changed); on_end(why)
    if it ends by itself."""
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
        answer(self.stream.startCaptureWithCompletionHandler_, "share the screen")

    def stop(self):
        def stopped(_):
            pass
        self.stream.stopCaptureWithCompletionHandler_(stopped)


class Screen:
    def __init__(self):
        self.lock, self.stream, self.turn = threading.RLock(), None, 0      # turn: which stream is the present one
        self.jpeg, self.frame_at = None, 0.0
        self.origin, self.size, self.pixels, self.frame_size = (0, 0), (0, 0), (0, 0), (0, 0)
        self.asked = set()                  # permissions whose settings were opened

    @property
    def connected(self):
        return self.stream is not None

    def need(self, what):
        if allowed(what):
            return
        if what not in self.asked:
            self.asked.add(what)
            show_settings(what)
        pane, _, purpose = PANES[what]
        raise RuntimeError(f"Peregrine may not {purpose} yet. In System Settings, Privacy & Security, {pane}, allow the app you "
                           "start Peregrine from, such as Terminal. Then quit that app and start Peregrine again")

    def open(self):
        with self.lock:
            if self.stream:
                return
            self.need("screen")
            self.need("input")
            self.origin, self.size, self.pixels = display()
            self.frame_size, self.jpeg = fit(self.size), None
            self.turn += 1
            turn = self.turn
            stream = Stream(self.frame_size, lambda *a: self._picture(turn, *a), lambda why: self._ended(turn, why))
            end = time.monotonic() + FIRST
            while self.jpeg is None:
                if time.monotonic() > end or self.turn != turn:
                    self.turn += 1
                    stream.stop()
                    raise RuntimeError("no picture arrived from the screen")
                time.sleep(0.01)
            self.stream = stream

    def _picture(self, turn, image, changed):
        if turn != self.turn:
            return
        picture = jpeg(image)
        if turn != self.turn:
            return                          # closed meanwhile
        if self.jpeg is None or changed > SMALL:
            self.frame_at = time.monotonic()
        self.jpeg = picture

    def _ended(self, turn, why):
        """The display went to sleep, or away, or the user stopped it from the menu bar: the next connect() starts anew."""
        if turn == self.turn:
            print(f"the screen is no longer shared: {why}", flush=True)
            self.turn += 1
            self.stream = self.jpeg = None

    def close(self):
        with self.lock:
            stream, self.stream = self.stream, None
            self.turn += 1
            if stream:
                stream.stop()

    def place(self):
        return {"origin": tuple(self.origin), "size": tuple(self.size), "frame": tuple(self.frame_size)}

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
            raw[0] = image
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
                now = self._cut(raw[0] or Quartz.CIImage.imageWithData_(self.jpeg), part)
                clip.append((at, None if now == last else now))
                last = now
            return clip
        finally:
            stream.stop()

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
