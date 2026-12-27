"""Peregrine goes on as soon as the window in use has come to rest: a pretend screen, on a pretend clock."""
import unittest
from peregrine import planner
from peregrine.backends.linux.still import Watcher, differs, grid

W, H = 800, 400                             # two monitors of 400 x 400: the window in use is on the left one


class Frame:
    width, height, stride, offset = W, H, W * 4, 0

    def __init__(self, patches):
        rows = [bytearray(W * 4) for _ in range(H)]
        for x, y, w, h, shade in patches:
            for r in rows[y:y + h]:
                r[x * 4:(x + w) * 4] = bytes([shade]) * (w * 4)
        self.data = b"".join(rows)


class Screen:
    """events: [(time, [patches], {window changes})]: what is on the screen from then on."""
    def __init__(self, *events):
        self.now, self.events, self.frame, self.asked = 0.0, list(events), Frame([]), 0
        self.window = {"id": "a", "title": "A", "rect": (0, 0, 400, 400), "covers": []}
        self.watcher = Watcher(self.look, self.front, lambda: ((0, 0), (W, H)), lambda: self.now, self.sleep)

    def sleep(self, seconds):
        self.now += seconds
        while self.events and self.events[0][0] <= self.now:
            _, patches, window = self.events.pop(0)
            self.frame, self.window = Frame(patches), {**self.window, **window}

    def look(self):
        return self.frame

    def front(self):
        self.asked += 1
        return self.window

    def act(self, opened=None):
        self.watcher.mark()
        self.watcher.opened = opened

    def wait(self, seconds=3.0, cancelled=lambda: False):
        start = self.now
        self.watcher.wait(seconds, cancelled)
        return self.now - start

    def settle(self):
        start = self.now
        self.watcher.settle(lambda: False, 0.12, 0.12, 1.0)
        return self.now - start


PAGE, OTHER = (0, 0, 400, 300, 200), {"id": "b", "title": "B"}


def spinner(until, page=PAGE, begin=0.1):
    """A small sign that keeps turning, and then the page."""
    steps = [(begin + i * 0.1, [(10, 10, 16, 16, 50 + i)], {}) for i in range(int((until - begin) / 0.1))]
    return [*steps, (until, [page], {})]


class Timed(unittest.TestCase):
    def between(self, low, value, high):
        self.assertTrue(low <= value <= high, value)


class WaitTest(Timed):
    def test_it_ends_soon_after_the_window_has_changed(self):
        s = Screen((0.5, [PAGE], {}))
        s.act()
        self.between(0.9, s.wait(), 1.05)

    def test_what_came_before_the_wait_began_counts(self):
        s = Screen((0.02, [PAGE], {}))
        s.act()
        s.sleep(0.05)
        self.between(0.4, s.wait(), 0.5)

    def test_without_a_change_it_takes_all_of_its_time(self):
        s = Screen()
        s.act()
        self.between(1.5, s.wait(1.5), 1.55)
        s = Screen((0.1, [(100, 100, 2, 40, 255)], {}))        # a cursor
        s.act()
        self.between(1.5, s.wait(1.5), 1.55)

    def test_after_a_small_change_it_waits_a_little_longer(self):
        s = Screen((0.1, [(10, 10, 20, 10, 90)], {}))          # a box that is ticked
        s.act()
        self.between(1.1, s.wait(), 1.25)
        s = Screen((0.1, [(10, 10, 20, 10, 90)], {}), (0.9, [PAGE], {}))       # a button lights up, then the page comes
        s.act()
        self.between(1.3, s.wait(), 1.45)

    def test_it_goes_on_while_something_still_turns(self):
        s = Screen((0.05, [(0, 0, 400, 100, 9)], {}), *spinner(1.5))
        s.act()
        self.between(1.9, s.wait(), 2.1)

    def test_other_monitors_and_its_own_signs_do_not_count(self):
        film = [(0.1 * i, [PAGE, (400, 0, 400, 400, i), (100, 10, 200, 40, i)], {}) for i in range(1, 60)]
        s = Screen(*film)
        s.window["covers"] = [[100, 10, 200, 40]]
        s.act()
        self.between(0.4, s.wait(), 0.7)

    def test_an_app_that_opens(self):
        s = Screen((0.2, [PAGE], {}), (1.0, [], OTHER), (1.3, [(0, 0, 400, 400, 80)], {}))     # 0.2: still the window before it
        s.act("new")
        self.between(1.85, s.wait(), 2.1)
        s = Screen()
        s.act("there")                      # its window was up already, and in use
        self.between(0.4, s.wait(), 0.5)

    def test_a_second_wait_is_for_something_new(self):
        s = Screen((0.1, [PAGE], {}))
        s.act()
        s.wait()
        self.between(1.0, s.wait(1.0), 1.05)
        s = Screen((0.1, [PAGE], {}))
        s.act()
        s.settle()                          # the model has had a screenshot since
        self.between(1.0, s.wait(1.0), 1.05)

    def test_it_can_be_dropped(self):
        s = Screen()
        s.act()
        self.between(0.2, s.wait(3.0, lambda: s.now >= 0.2), 0.3)

    def test_without_a_picture_or_a_window(self):
        s = Screen()
        s.frame = None
        s.act()
        self.between(1.0, s.wait(1.0), 1.05)
        s.settle()
        s = Screen((0.3, [PAGE], {}))
        s.watcher.front = lambda: None      # KWin does not answer: all of the screen counts
        s.act()
        self.between(0.7, s.wait(), 0.9)


class SettleTest(Timed):
    def test_soon_when_nothing_moves(self):
        self.between(0.12, Screen().settle(), 0.2)

    def test_what_moves_elsewhere_holds_nothing_up(self):
        self.between(0.12, Screen(*[(0.05 * i, [(400, 0, 400, 400, i)], {}) for i in range(1, 30)]).settle(), 0.2)

    def test_until_the_window_is_at_rest(self):
        moving = [(0.05 * i, [(0, 0, 400, 20 * i, 90)], {}) for i in range(1, 11)]     # to 0.5
        self.between(0.6, Screen(*moving).settle(), 0.75)
        self.between(1.0, Screen(*[(0.05 * i, [(0, 0, 400, 400, i)], {}) for i in range(1, 60)]).settle(), 1.05)

    def test_a_small_sign_holds_it_up_only_briefly(self):
        self.between(0.4, Screen(*spinner(5)).settle(), 0.5)

    def test_a_window_that_comes_up(self):
        self.between(0.28, Screen((0.1, [PAGE], OTHER)).settle(), 0.6)

    def test_it_asks_for_the_window_seldom(self):
        s = Screen(*[(0.04 * i, [(0, 0, 400, 400, i)], {}) for i in range(1, 60)])
        s.settle()
        self.assertLess(s.asked, 9)


class GridTest(unittest.TestCase):
    def test_scaled_and_partly_off_the_screen(self):
        rows = grid(Frame([]), (-50, 100, 200, 300), [], (0, 0), (400, 200))       # two pixels for each unit
        self.assertEqual((len(rows), len(rows[0])), (50, 75))
        self.assertEqual(differs(rows, rows[1:]), 1.0)

    def test_the_board_itself_is_looked_at(self):
        look = lambda shade: grid(Frame([(0, 0, 400, 400, shade)]), (0, 0, 400, 400), [[0, 0, 800, 400]], (0, 0), (W, H))
        self.assertGreater(differs(look(1), look(2)), 0.02)

    def test_the_model_knows(self):
        self.assertIn("watches the window in use and goes on as soon as", planner.PROMPT)


if __name__ == "__main__":
    unittest.main()
