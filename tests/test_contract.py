"""Every backend must offer what peregrine/backends/contract says, under the same names and with the same arguments."""
import ast, os, subprocess, sys, unittest
from peregrine import backends
from peregrine.backends import contract

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKENDS = os.path.join(ROOT, "peregrine", "backends")
PARTS = ("desktop", "system", "audio")


def shape(source):
    """{name: argument names, or None for a value} of a module's functions, classes' methods and attributes, values."""
    out = {}
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = [a.arg for a in node.args.args]
        elif isinstance(node, ast.ClassDef):
            out[node.name] = None
            for sub in ast.walk(node):
                if isinstance(sub, ast.FunctionDef):
                    out.setdefault(f"{node.name}.{sub.name}", [a.arg for a in sub.args.args])
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub in node.body:
                    out[f"{node.name}.{sub.target.id}"] = None
                elif isinstance(sub, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                    for t in ast.walk(sub):
                        if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self" and isinstance(t.ctx, ast.Store):
                            out.setdefault(f"{node.name}.{t.attr}", None)
                        elif isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store) and sub in node.body:
                            out.setdefault(f"{node.name}.{t.id}", None)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for t in ast.walk(node):
                if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                    out[t.id] = None
    return out


def gaps(wanted, source):
    """What a backend's source lacks of the contract's: a list of sentences."""
    want, have, out = shape(wanted), shape(source), []
    for name, args in want.items():
        if name.split(".")[-1].startswith("_") and not name.endswith(".__init__"):
            continue
        if name not in have:
            out.append(f"{name} is missing")
        elif args is not None and have[name] != args:
            out.append(f"{name} takes {have[name]}, the contract says {args}")
    return out


def read(*path):
    with open(os.path.join(BACKENDS, *path)) as f:
        return f.read()


def names():
    return sorted(d for d in os.listdir(BACKENDS)
                  if os.path.isdir(os.path.join(BACKENDS, d)) and d not in ("contract", "__pycache__"))


class CheckTest(unittest.TestCase):
    def test_the_check_itself(self):
        wanted = "X: int\nclass D:\n    jpeg: bytes\n    def run(self, verb, args): ...\ndef start(): ...\n"
        good = "X = 1\nclass D:\n    def __init__(self):\n        self.jpeg = None\n    def run(self, verb, args):\n        pass\ndef start():\n    pass\n"
        self.assertEqual(gaps(wanted, good), [])
        self.assertEqual(gaps(wanted, good.replace("verb, args", "verb")), ["D.run takes ['self', 'verb'], the contract says ['self', 'verb', 'args']"])
        self.assertEqual(gaps(wanted, good.replace("def start", "def begin")), ["start is missing"])
        self.assertEqual(gaps(wanted, good.replace("self.jpeg", "self.png")), ["D.jpeg is missing"])
        self.assertEqual(gaps(wanted, good.replace("X = 1", "")), ["X is missing"])

    def test_every_backend_has_every_name(self):
        for name in names():
            for part in PARTS:
                with self.subTest(backend=name, part=part):
                    self.assertEqual(gaps(read("contract", part + ".py"), read(name, part + ".py")), [])

    def test_the_contract_has_all_three_parts(self):
        for part in PARTS:
            self.assertTrue(shape(read("contract", part + ".py")), part)


class LoadTest(unittest.TestCase):
    def test_missing_backend_says_so(self):
        with self.assertRaisesRegex(backends.Missing, "does not run on nosuch yet"):
            backends.load("system", "nosuch")

    def test_the_setting_chooses(self):
        old = os.environ.get("PEREGRINE_BACKEND")
        os.environ["PEREGRINE_BACKEND"] = "nosuch"
        try:
            self.assertEqual(backends.name(), "nosuch")
        finally:
            os.environ.pop("PEREGRINE_BACKEND") if old is None else os.environ.update(PEREGRINE_BACKEND=old)

    def test_this_system_has_a_name(self):
        self.assertIn(backends.detect(), ("linux", "mac", "windows"))

    def test_loads_as_top_level_package(self):
        """The speech workers run as scripts inside peregrine/: the folder must not hide Python's own modules."""
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import backends, platform; platform.system(); "
                "print(backends.detect())")
        out = subprocess.run([sys.executable, "-c", code, os.path.join(ROOT, "peregrine")], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), backends.detect())

    def test_key_names(self):
        self.assertIn("ctrl", contract.KEY_NAMES)
        self.assertEqual(contract.ALIASES["cmd"], "meta")
        self.assertTrue(set(contract.ALIASES.values()) <= contract.KEY_NAMES)
        self.assertFalse(set(contract.ALIASES) & contract.KEY_NAMES)


if __name__ == "__main__":
    unittest.main()
