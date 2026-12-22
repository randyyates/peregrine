"""Linux must go on saying and doing exactly what it did before the backends were split off. The files in
tests/data/linux were written from the code as it was then."""
import ast, json, os, unittest
from peregrine import actions, lessons, planner, schedule
from peregrine.backends import contract
from peregrine.backends.linux import system as linux

HERE = os.path.dirname(os.path.abspath(__file__))


def saved(name):
    with open(os.path.join(HERE, "data", "linux", name)) as f:
        return f.read()


class LinuxSameTest(unittest.TestCase):
    maxDiff = None

    def test_prompt(self):
        self.assertEqual(planner.instructions(linux.FACTS), saved("prompt.txt"))

    def test_teaching_guide_instructions(self):
        self.assertEqual(contract.fill(lessons.WRITE, linux.FACTS), saved("write.txt"))

    def test_script_instructions(self):
        self.assertEqual(contract.fill(schedule.AUTHOR, linux.FACTS), saved("author.txt"))

    def test_help(self):
        with open(os.path.join(os.path.dirname(HERE), "peregrine", "app.py")) as f:
            self.assertEqual(contract.fill(ast.get_docstring(ast.parse(f.read()), clean=False), linux.FACTS), saved("help.txt"))

    def test_instant(self):
        for phrase, lines in json.loads(saved("instant.json")).items():
            self.assertEqual(actions.instant(phrase, lambda name: False, linux.SHORTCUTS), lines, phrase)

    def test_the_texts_name_no_system_themselves(self):
        with open(os.path.join(os.path.dirname(HERE), "peregrine", "app.py")) as f:
            help_ = ast.get_docstring(ast.parse(f.read()), clean=False)
        for text in (planner.PROMPT, lessons.WRITE, schedule.AUTHOR, help_):
            for word in ("Linux", "KDE", "Meta+Space", "secret-tool", "ctrl+l"):
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
