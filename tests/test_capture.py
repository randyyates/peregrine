"""The Linux backend's screen pipeline, fed by a test picture instead of the screen.

The real source is pipewiresrc, which answers a request to negotiate again by leaving the screen's stream and joining
it anew. On 2026-12-22 that left Peregrine's pictures stuck at the moment of a recording, twice. The pipeline now has
nothing that could ask.

It also lends only three buffers, and sends nothing while none is free. On 2026-12-23 the pictures stopped for good
when Peregrine held two of them (the newest frame, and one more during a recording): see LentTest."""
import os, threading, time, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    from PySide6 import QtGui, QtWidgets
    from peregrine.backends.linux import desktop
    from peregrine import sight
except (ImportError, ValueError) as e:      # not Linux, or no GStreamer
    desktop, why = None, str(e)

# Two "monitors" side by side, 640x360 each, with a ball moving about.
SOURCE = "videotestsrc name=screen is-live=true pattern=ball ! video/x-raw,format=BGRx,width=1280,height=360,framerate=30/1"


def picture(jpeg):
    return QtGui.QImage.fromData(jpeg)


def bare(source):
    """A Desktop with no D-Bus and no portal: only the pipeline, on source."""
    d = desktop.Desktop.__new__(desktop.Desktop)
    d.size, d.origin, d.frame_at, d.sink = (1280, 360), (0, 0), 0.0, None
    d.rect, d.frame_size = (0, 0, 1280, 360), (640, 180)
    d.made, d.made_lock = None, desktop.threading.Lock()
    d.connect_lock, d.tries, d.refused = threading.RLock(), 0, ""
    d._frames()
    d.source = source
    d._play(source)
    return d


@unittest.skipIf(desktop is None, "needs GStreamer and PySide6")
class PrefetchTest(unittest.TestCase):
    def test_reuses_pixels_but_checks_current_frame_and_view(self):
        from unittest.mock import Mock
        from tests.test_still import Frame
        d = desktop.Desktop.__new__(desktop.Desktop)
        d._frames()
        d.origin, d.size, d.frame_size, d.rect = (0, 0), (800, 400), (800, 400), (0, 0, 800, 400)
        d.source, d.still = "test", Mock()
        d.made, d.made_lock = None, threading.Lock()
        d.newest = Mock(return_value=Frame([]))
        d._cut = Mock(side_effect=[b"initial", b"changed", b"crop"])
        d.prefetch()
        d.prefetch()
        self.assertTrue(d.preparing.acquire(timeout=2))
        d.preparing.release()
        d.newest.assert_called_once_with(check=False)
        current = d.newest.return_value = Frame([])
        picture, seen = d.picture()
        d.newest.assert_called_with(check=True)
        self.assertIs(seen[1], current)
        self.assertEqual(picture, b"initial")
        d.newest.return_value = Frame([(100, 100, 20, 20, 255)])
        self.assertEqual(d.jpeg, b"changed")
        d.rect = (0, 0, 400, 400)
        self.assertEqual(d.jpeg, b"crop")
        d.newest.return_value = None
        self.assertEqual(d.picture(), (None, None))


@unittest.skipIf(desktop is None, "needs GStreamer and PySide6")
class CaptureTest(unittest.TestCase):
    def test_pointer_on_an_isolated_canvas(self):
        from types import SimpleNamespace
        from peregrine.agent import Agent
        from peregrine.backends.linux.still import Watcher
        from tests.test_still import Frame
        d = desktop.Desktop.__new__(desktop.Desktop)
        d.origin, d.size, d.frame_size, d.rect = (0, 0), (800, 400), (800, 400), (0, 0, 800, 400)
        d.session, d.node = "/canvas", 7
        events = []
        d._call = lambda *args: events.append(args[-1].unpack())
        canvas = Frame([])
        d.still = Watcher(lambda: canvas, lambda: None, lambda: (d.origin, d.size))
        agent = SimpleNamespace(desktop=d, seen=(d.still.seen(), canvas))
        check = lambda points: Agent._check(agent, "drag", points, {"blind": False}, False)
        stroke = [100, 200, 200, 200, 200, 300]
        check(stroke)
        d.run("drag", stroke, lambda: False)
        self.assertEqual([e[-1] for e in events if len(e) == 4], [1, 0])
        self.assertIn(("/canvas", {}, 7, 200., 200.), events)
        self.assertEqual(events[-2][-2:], (200., 300.))
        # A painted first segment trips the stale check on a separate second drag.
        canvas = Frame([(100, 194, 100, 12, 255)])
        with self.assertRaisesRegex(ValueError, "changed there"):
            check(stroke[2:])
        events.clear()
        with self.assertRaises(ValueError):
            d.run("drag", stroke + [800, 300], lambda: False)
        self.assertEqual(events, [])
        d.run("drag", stroke, lambda: len(events) >= 4)
        self.assertEqual(len(events), 5)
        self.assertEqual(events[-1][-1], 0)
        events.clear()
        d.session, d.node = "/new", 8
        d.run("click", [55, 65, "x2"], lambda: False)
        self.assertEqual(events[0], ("/new", {}, 8, 55., 65.))
        self.assertEqual([e[-1] for e in events[1:]], [1, 0, 1, 0])

    def test_cropping_with_row_padding_and_short_final_stride(self):
        from types import SimpleNamespace
        d = SimpleNamespace(size=(128, 100), origin=(0, 0))
        data = bytes(range(256)) * 204
        f = SimpleNamespace(data=data, width=128, height=100, offset=8, stride=520)
        for x, y, w, h in [(0, 0, 128, 100), (4, 5, 52, 70), (60, 60, 68, 40)]:
            packed = b"".join(data[8+r*520+x*4:8+r*520+(x+w)*4] for r in range(y, y+h))
            tight = SimpleNamespace(data=packed, width=w, height=h, offset=0, stride=w*4)
            target = SimpleNamespace(size=(w, h), origin=(0, 0))
            self.assertEqual(desktop.Desktop._cut(d, f, (x, y, w, h), (32, 24)),
                             desktop.Desktop._cut(target, tight, (0, 0, w, h), (32, 24)))


    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        d = self.d = bare(self.source())
        self.addCleanup(lambda: d.pipe.set_state(Gst.State.NULL))
        self.asked = []
        source = d.pipe.get_by_name("screen").get_static_pad("src")
        source.add_probe(Gst.PadProbeType.EVENT_UPSTREAM, lambda pad, info: (
            self.asked.append(info.get_event().type), Gst.PadProbeReturn.OK)[1])
        self.wait(lambda: d.jpeg is not None)

    def source(self):
        return SOURCE

    def wait(self, done, most=5):
        end = time.monotonic() + most
        while not done():
            self.assertLess(time.monotonic(), end, "the pictures stopped")
            time.sleep(0.02)

    def test_a_recording_never_asks_the_source_to_negotiate_again(self):
        for area in (None, (0, 0, 160, 90)):
            self.d.watch(0.3, area, lambda: False)
        time.sleep(0.2)
        self.assertNotIn(Gst.EventType.RECONFIGURE, self.asked)
        self.assertEqual(self.d.formats, 1)

    def test_frames_come_about_ten_a_second(self):
        seen, start = [], time.monotonic()
        while time.monotonic() < start + 1.5:
            if not seen or self.d.raw is not seen[-1]:
                seen.append(self.d.raw)
            time.sleep(0.005)
        self.assertLessEqual(len(seen), 1.5 * desktop.FPS + 2)
        self.assertGreaterEqual(len(seen), 1.5 * desktop.FPS - 4)       # and the machine keeps up

    def test_a_screenshot_is_made_only_when_asked_and_once_for_each_frame(self):
        self.assertIs(self.d.jpeg, self.d.jpeg)
        self.assertEqual((picture(self.d.jpeg).width(), picture(self.d.jpeg).height()), (640, 180))

    def test_a_view_of_one_monitor_is_at_its_real_size(self):
        self.d.view((640, 0, 640, 360), (640, 360))
        shot = picture(self.d.jpeg)
        self.assertEqual((shot.width(), shot.height()), (640, 360))
        self.assertEqual(self.d.place(), {"origin": (640, 0), "size": (640, 360), "frame": (640, 360),
                                          "stream": ((0, 0), (1280, 360))})
        self.d.view(None, (640, 180))
        self.assertEqual(self.d.rect, (0, 0, 1280, 360))
        with self.assertRaises(ValueError):
            self.d.view((2000, 0, 100, 100), (100, 100))

    def test_clicks_in_a_view_land_in_it(self):
        sent = []
        self.d._notify = lambda what, sig, *args: sent.append(args)
        self.d.node = 7
        self.d.view((640, 0, 640, 360), (320, 180))       # the right monitor, at half size
        self.d._move(160, 90)
        self.assertEqual(sent[-1], (7, 640 + 320, 180))
        self.assertEqual(self.d.expected, (960, 180))
        with self.assertRaises(ValueError):
            self.d._move(400, 10)

    def test_the_recording_is_ten_a_second_and_the_screenshots_go_on_after_it(self):
        clip = self.d.watch(1.0, None, lambda: False)
        self.assertEqual(len(clip), len(sight.times(1.0)))
        self.assertGreaterEqual(len(clip), 10)
        self.assertGreater(sum(1 for _, jpeg in clip if jpeg), len(clip) // 2)    # the ball moves in most pictures
        evenly = [b - a for (a, _), (b, _) in zip(clip, clip[1:]) if b - a > 0.05]
        self.assertLess(max(evenly), 0.16)
        after = time.monotonic()
        self.wait(lambda: self.d.frame_at > after + 0.2)
        before = self.d.jpeg
        self.wait(lambda: self.d.jpeg != before)

    def test_a_recorded_area_is_cut_from_the_view(self):
        self.d.view((640, 0, 640, 360), (640, 360))
        clip = self.d.watch(0.3, (0, 0, 320, 180), lambda: False)
        first = picture(next(j for _, j in clip if j))
        self.assertEqual((first.width(), first.height()), (320, 180))
        with self.assertRaises(ValueError):
            self.d.watch(0.3, (700, 0, 50, 50), lambda: False)

    def test_a_cancelled_recording_gives_nothing(self):
        self.assertEqual(self.d.watch(1, None, lambda: True), [])

    def test_a_screen_silent_for_long_is_asked_again(self):
        """No frame for STALE seconds: before the screenshot the stream is opened anew, and the picture is new."""
        old = self.d.raw
        self.d.heard -= desktop.STALE + 1
        played = []
        play = self.d._play
        self.d._play = lambda source: (played.append(source), play(source))
        shot = self.d.jpeg
        self.assertEqual(played, [SOURCE])
        self.assertIsNotNone(shot)
        self.assertIsNot(self.d.raw, old)
        self.assertEqual(self.d.blind, "")
        self.assertEqual(self.d.jpeg, shot)                     # and only once: it sends again

    def test_a_screen_that_sends_nothing_gives_no_picture_and_says_why(self):
        """Not even after the stream and then the whole share are opened anew: no old picture, but a reason."""
        self.assertIsNotNone(self.d.jpeg)
        self.d.source = SOURCE + " ! valve drop=true"           # a screen that has stopped sending
        self.d.heard -= desktop.STALE + 1
        shared = []
        self.d._unshare = lambda: shared.append("closed")

        def connect():
            shared.append("opened")
            raise RuntimeError("no picture arrived from the screen")
        self.d.connect = connect
        start = time.monotonic()
        self.assertIsNone(self.d.jpeg)
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(shared, ["closed", "opened"])
        self.assertIn("no picture", self.d.blind)

    def test_frames_are_kept_by_this_computers_clock(self):
        """The frame limiter: about FPS a second while pictures are wanted, about IDLE a second otherwise, whatever the
        stream's timestamps say."""
        def count(seconds, wanted):
            seen, end = [], time.monotonic() + seconds
            while time.monotonic() < end:
                if wanted:
                    self.d.wanted_at = time.monotonic()
                if not seen or self.d.raw is not seen[-1]:
                    seen.append(self.d.raw)
                time.sleep(0.005)
            return len(seen)
        self.assertGreaterEqual(count(1.5, True), 1.5 * desktop.FPS - 4)
        self.d.wanted_at = 0
        time.sleep(0.3)
        self.assertLessEqual(count(2.5, False), 2.5 * desktop.IDLE + 2)
        self.assertIsNotNone(self.d.pending)                    # the newest waits in its buffer, for a second at most
        newest = self.d.newest(check=False)                     # and is taken at once when a picture is asked for
        self.assertIsNone(self.d.pending)
        self.assertIs(self.d.raw, newest)

    def test_a_spot_stays_where_it_is_when_the_view_changes(self):
        spot = self.d.spot((0, 0, 320, 180))
        self.d.view((640, 0, 640, 360), (640, 360))
        self.assertEqual(self.d._area(spot), tuple(spot))
        self.assertNotEqual(self.d._area((0, 0, 320, 180)), tuple(spot))
        with self.assertRaises(ValueError):
            self.d.spot((5000, 0, 50, 50))

    def test_a_glimpse_is_small_and_tells_a_change(self):
        a = self.d.glimpse(None)
        self.assertLessEqual(max(picture(a).width(), picture(a).height()), desktop.GLIMPSE)
        time.sleep(0.5)
        self.assertTrue(sight.changed(a, self.d.glimpse(None)))          # the ball moved


@unittest.skipIf(desktop is None, "needs GStreamer and PySide6")
class LentTest(unittest.TestCase):
    """A source that, like the screen's stream, has three buffers to lend and sends no frame while none is free."""
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        Gst.init(None)
        caps = Gst.Caps.from_string("video/x-raw,format=BGRx,width=1280,height=360,framerate=0/1")
        self.pool = Gst.BufferPool()
        config = self.pool.get_config()
        Gst.BufferPool.config_set_params(config, caps, 1280 * 360 * 4, 3, 3)
        self.pool.set_config(config)
        self.pool.set_active(True)
        self.sent, self.stop = [], threading.Event()
        self.d = bare(f"appsrc name=screen is-live=true format=time do-timestamp=true caps={caps.to_string().replace(' ', '')}")
        self.addCleanup(self.close)
        threading.Thread(target=self.send, daemon=True).start()
        end = time.monotonic() + 5
        while self.d.raw is None and self.d.pending is None:
            self.assertLess(time.monotonic(), end, "no first frame")
            time.sleep(0.01)

    def send(self):
        """60 frames a second, each into a buffer of the pool if one is free, as the screen does."""
        src, params, k = self.d.pipe.get_by_name("screen"), Gst.BufferPoolAcquireParams(), 0
        params.flags = Gst.BufferPoolAcquireFlags.DONTWAIT
        while not self.stop.is_set():
            ret, buf = self.pool.acquire_buffer(params)
            if ret == Gst.FlowReturn.OK:
                k += 1
                buf.memset(0, k % 250, 1280 * 4 * 8)            # a change at the top
                src.emit("push-buffer", buf)
                self.sent.append(time.monotonic())
            time.sleep(1 / 60)

    def close(self):
        self.stop.set()
        time.sleep(0.05)
        self.d.pipe.set_state(Gst.State.NULL)

    def longest_gap(self, seconds, use):
        start = time.monotonic()
        while time.monotonic() < start + seconds:
            use()
        times = [t for t in self.sent if t >= start] + [time.monotonic()]
        return max(b - a for a, b in zip([start] + times, times))

    def test_pictures_kept_and_recordings_never_starve_the_screen(self):
        """What froze the real screen: frames kept by Peregrine while it records, and two more held besides."""
        held = []

        def use():
            self.d.jpeg
            self.d.glimpse(None)
            clip = self.d.watch(0.5, None, lambda: False)
            held[:] = [self.d.raw, self.d.newest(check=False)] + [j for _, j in clip]
        self.assertLess(self.longest_gap(3, use), 0.5)
        self.assertLess(self.longest_gap(1, lambda: time.sleep(0.01)), 0.5)        # and after it, without pictures


if __name__ == "__main__":
    unittest.main()
