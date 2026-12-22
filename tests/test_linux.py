"""The parts of the Linux backend that need no Linux: its key codes."""
import unittest
from peregrine import actions
from peregrine.backends import contract
from peregrine.backends.linux import keys, system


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


class FactsTest(unittest.TestCase):
    def test_facts_and_shortcuts_are_complete(self):
        self.assertEqual(sorted(system.FACTS), sorted(contract.FACT_KEYS))
        self.assertEqual(sorted(system.SHORTCUTS), sorted(contract.MEANINGS))
        for keys_ in system.SHORTCUTS.values():
            keys.codes(actions.chord(keys_))


if __name__ == "__main__":
    unittest.main()
