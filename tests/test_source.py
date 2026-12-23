"""The code compiles without warnings: an invalid escape such as "\\w" in a normal string is a SyntaxWarning that each start
prints, and a later Python will refuse it."""
import os, subprocess, unittest, warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SourceTest(unittest.TestCase):
    def test_no_syntax_warnings(self):
        files = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        if not files:
            self.skipTest("not in a git checkout")
        found = []
        for path in files:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                source = f.read()
            with warnings.catch_warnings(record=True) as seen:
                warnings.simplefilter("always", SyntaxWarning)
                compile(source, path, "exec")
            found += [f"{path}:{w.lineno}: {w.message}" for w in seen if issubclass(w.category, SyntaxWarning)]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
