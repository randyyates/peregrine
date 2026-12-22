"""The parts of the Linux backend that need no Linux: its key codes."""
import unittest
from peregrine import actions
from peregrine.backends import contract
from peregrine.backends.linux import keys


class KeysTest(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(keys.codes(actions.chord("ctrl++")), [29, 13])
        self.assertEqual(keys.codes(actions.chord("ctrl+shift+t")), [29, 42, 20])
        self.assertEqual(keys.codes(actions.chord("cmd+space")), [125, 57])
        self.assertEqual(keys.codes(actions.chord("shift+del")), [42, 111])

    def test_every_key_name_has_a_code(self):
        for name in contract.KEY_NAMES:
            self.assertIsInstance(keys.codes([name])[0], int, name)

    def test_keystrokes(self):
        self.assertEqual(keys.keystrokes("aA!"), [(30, False), (30, True), (2, True)])
        self.assertIsNone(keys.keystrokes("é"))


if __name__ == "__main__":
    unittest.main()
