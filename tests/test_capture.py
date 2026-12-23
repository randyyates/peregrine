"""The Linux backend's screen pipeline, fed by a test picture instead of the screen: a recording must not disturb it.

The real source is pipewiresrc, which answers a request to negotiate again by leaving the screen's stream and joining
it anew. On 2026-12-22 that left Peregrine's pictures stuck at the moment of a recording, twice."""
import os, time, unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    from PySide6 import QtWidgets
    from peregrine.backends.linux import desktop
except (ImportError, ValueError) as e:      # not Linux, or no GStreamer
    desktop, why = None, str(e)

SOURCE = "videotestsrc name=screen is-live=true pattern=ball ! video/x-raw,format=BGRx,width=640,height=360,framerate=30/1"


@unittest.skipIf(desktop is None, "needs GStreamer and PySide6")
class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        d = self.d = desktop.Desktop.__new__(desktop.Desktop)       # no D-Bus, no portal: only the pipeline
        d.size, d.frame_size, d.raw, d.frame_at, d.sink = (640, 360), (320, 180), None, 0.0, None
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

    def test_the_recording_has_moving_pictures_and_the_screenshots_go_on_after_it(self):
        clip = self.d.watch(0.5, None, lambda: False)
        self.assertEqual(len(clip), desktop.CLIP)
        self.assertGreater(sum(1 for _, jpeg in clip if jpeg), desktop.CLIP // 2)    # the ball moves in every picture
        after = time.monotonic()
        self.wait(lambda: self.d.frame_at > after + 0.2)
        before = self.d.jpeg
        self.wait(lambda: self.d.jpeg != before)

    def test_the_tap_closes_after_a_cancelled_recording(self):
        self.assertEqual(self.d.watch(1, None, lambda: True), [])
        self.assertTrue(self.d.pipe.get_by_name("tap").get_property("drop"))
        self.assertIsNone(self.d.raw)


if __name__ == "__main__":
    unittest.main()
