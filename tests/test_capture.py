"""The Linux backend's screen pipeline, fed by a test picture instead of the screen.

The real source is pipewiresrc, which answers a request to negotiate again by leaving the screen's stream and joining
it anew. On 2026-12-22 that left Peregrine's pictures stuck at the moment of a recording, twice. The pipeline now has
nothing that could ask: it keeps the newest frame as it is, and pictures are cut from it when wanted."""
import os, time, unittest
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


@unittest.skipIf(desktop is None, "needs GStreamer and PySide6")
class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        d = self.d = desktop.Desktop.__new__(desktop.Desktop)       # no D-Bus, no portal: only the pipeline
        d.size, d.origin, d.frame_at, d.sink = (1280, 360), (0, 0), 0.0, None
        d.rect, d.frame_size = (0, 0, 1280, 360), (640, 180)
        d.made, d.made_lock = None, desktop.threading.Lock()
        d._play(SOURCE)
        self.addCleanup(d.pipe.set_state, Gst.State.NULL)
        self.asked = []
        source = d.pipe.get_by_name("screen").get_static_pad("src")
        source.add_probe(Gst.PadProbeType.EVENT_UPSTREAM, lambda pad, info: (
            self.asked.append(info.get_event().type), Gst.PadProbeReturn.OK)[1])
        self.wait(lambda: d.jpeg is not None)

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

    def test_frames_come_at_most_ten_a_second(self):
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

    def test_a_glimpse_is_small_and_tells_a_change(self):
        a = self.d.glimpse(None)
        self.assertLessEqual(max(picture(a).width(), picture(a).height()), desktop.GLIMPSE)
        time.sleep(0.5)
        self.assertTrue(sight.changed(a, self.d.glimpse(None)))          # the ball moved


if __name__ == "__main__":
    unittest.main()
