"""Linux must go on saying and doing exactly what it did before the backends were split off. The files in
tests/data/linux were written from the code as it was then."""
import ast, json, os, unittest
from peregrine import actions, lessons, planner, schedule

HERE = os.path.dirname(os.path.abspath(__file__))


def saved(name):
    with open(os.path.join(HERE, "data", "linux", name)) as f:
        return f.read()


class LinuxSameTest(unittest.TestCase):
    maxDiff = None

    def test_prompt(self):
        self.assertEqual(planner.PROMPT, saved("prompt.txt"))

    def test_teaching_guide_instructions(self):
        self.assertEqual(lessons.WRITE, saved("write.txt"))

    def test_script_instructions(self):
        self.assertEqual(schedule.AUTHOR, saved("author.txt"))

    def test_help(self):
        with open(os.path.join(os.path.dirname(HERE), "peregrine", "app.py")) as f:
            self.assertEqual(ast.get_docstring(ast.parse(f.read()), clean=False), saved("help.txt"))

    def test_instant(self):
        for phrase, lines in json.loads(saved("instant.json")).items():
            self.assertEqual(actions.instant(phrase, lambda name: False), lines, phrase)


if __name__ == "__main__":
    unittest.main()
