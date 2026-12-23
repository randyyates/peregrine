"""The system part: facts, the keyring, running programs. Imports only the standard library when loaded."""

FACTS: dict = {}                            # contract.FACT_KEYS -> words
SHORTCUTS: dict = {}                        # contract.MEANINGS -> keys, such as "ctrl+t"


def key_codes(names):
    """This system's codes for keys named as in contract.KEY_NAMES, in order. Raises KeyError for a name it lacks."""


def secret_get(vendor):
    """The API key saved for a vendor, or None."""


def secret_set(vendor, key):
    """Save a vendor's API key in the keyring; an empty key removes it."""


def processes():
    """{pid: (parent pid, start, [argv])} of the user's running programs. start is a text that differs between two
    programs that had the same pid one after the other."""


def alive(pid):
    """Whether a program with this pid is running."""


def log_of(pid):
    """The file the program writes its output or errors to, or ""."""


def records(since, until):
    """What the system itself recorded between two times (time.time()) about Peregrine and what it works through,
    such as the screen sharing: {name: text}, a name being one word such as "peregrine". {} if it keeps none."""


class Holds:
    """Follows programs to their end. A key is "pid start", as processes() gives them."""

    def hold(self, key):
        """Start following; False if that program is gone already."""

    def state(self, key):
        """"running", "ended", or "ended N" where N is its exit code, if that can be known."""

    def let_go(self, key):
        """Stop following."""
