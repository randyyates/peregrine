"""Peregrine: talk, and it uses the computer.

  peregrine              open the window (starts Peregrine if needed)
  peregrine "request"    do one thing from the terminal, and wait for it
  peregrine --listen     start or stop listening, like [[shortcut]]
  peregrine --stop       stop the current task
  peregrine --quit       shut Peregrine down
  peregrine --clear-history    delete every saved conversation
  peregrine --setup      set up speech now, in this terminal (otherwise done on first start)
  peregrine --version

Models are named vendor:model, for example claude:sonnet (your Claude
subscription), chatgpt:gpt-6.3-astra (your ChatGPT plan), anthropic:claude-sonnet-5-5, openai:ID, gemini:ID, ollama:ID.
  peregrine --sign-in                 sign in with ChatGPT in your browser, to use that plan (--sign-out ends it)
  peregrine --models openai           list what a vendor offers
  peregrine --set-key openai          save its API key in [[keyring]]
  peregrine --use openai:ID           switch, now and from now on

  peregrine --set voice=off           also subtitles=on|off, wake=on|off ("Hey Peregrine"),
                                      listen_at_start=on|off (listen as soon as Peregrine opens),
                                      history=on|off (save conversations),
                                      lock=on|off (whether the screen may lock while Peregrine runs),
                                      sleep=on|off (stop listening after 2 minutes of quiet; off: keep listening),
                                      wait=1100 (milliseconds of silence that end what you say, 300 to 3000),
                                      effort=low (or medium, high, xhigh, max: how much the model thinks before it acts),
                                      task_list=on|off (show the task list in the window),
                                      name=NAME (what this Peregrine is called: it wakes to that instead; empty: Peregrine),
                                      name_only=on|off (ignore all speech that does not call it by its name),
                                      theme=system (or light, dark: how the window looks),
                                      voice_name=bm_george, voice_speed=1.25 (0.5 to 2, or faster, slower, normal)

  peregrine --phone pair              reach this Peregrine from the iPhone app (--phone alone: what else it can do)

Ask it to do something later ("in an hour, ...", "every weekday at 8, ...") and it does so on its own. While a
task is scheduled, the computer does not sleep and the screen does not lock.
"""
import argparse, getpass, json, os, queue, re, signal, subprocess, sys, threading, time, traceback
from . import actions, address, backends, carry, chatgpt, keys, local, logs, names, paths, planner, prepare, schedule, whose
from .backends import contract
from .held import NOTE, PASSING, Held
from .history import SHOWN, Apps, History, KeyFacts, Personality, Phrases
from .lessons import Lessons
from .monitors import spoken
from .recollect import Recollection
from .rules import Rules
from .silence import Silence, wish
from .tasks import Tasks
from .watcher import Reporter, Watcher
from .voice import HUSH, QUIET, SAMPLE, Interruption, Voice, by_name, elsewhere, events, hushes, murmur, pace, phantom, stops, strip_echo, switch, theme, without_echo, woken

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.expanduser("~/.local/state/peregrine/peregrine.log")
READY = "Peregrine is ready."               # in the log once it has started
START = 15                                  # seconds that this may take
SLEEP_AFTER = 120                           # seconds without speech until the microphone closes
AWAY = 120                                  # seconds without anybody here: with the phone connected, Peregrine is quiet here
REPLY_WITHIN = 15                           # the same, when it opened by itself for an answer to a report
BETWEEN, ANSWER = 2, 10                     # quiet seconds before the next task on the list begins; after a question to the user
WARN = 10                                   # seconds of warning on the pill before it stops listening
COLORS = {"off": "#7d8597", "listening": "#3ddc84", "hearing": "#3ddc84", "thinking": "#ffb02e", "acting": "#4c9aff",
          "recording": "#ff2d2d", "say": "#c58bff", "confirm": "#ff5c5c", "held": "#ff5c5c", "error": "#ff5c5c", "idle": "#3ddc84",
          "silent": "#7d8597", "resting": "#f2c14e", "stopped": "#e5484d"}

SILENT = "Silent. Say “{}” when you need me"
RESTING = "Paused. Say “{}” or “start listening”"
LISTENING, BY_NAME = "Listening", "Listening for “{}”"     # the second: only for its name
PAUSED_BY_NAME = "Paused. Say “{}”"
STOPPED = "Off. Nothing you say starts it. Click Listen in Peregrine's window"

class Speech:
    """The speech worker. It starts on first use: it takes about 2 GB of GPU memory."""
    def __init__(self, on_event, wait=None):
        self.on_event, self.p, self.wait = on_event, None, wait      # wait: ms of silence that end a request
        self.name = ""                      # its own, if it has one: see names.py
        self.voice = False                  # compare what it hears with the user's voice

    def start(self):
        if self.p and self.p.poll() is None:
            return
        py = paths.PYTHON
        self.p = subprocess.Popen([py, "-u", f"{ROOT}/peregrine/stt_worker.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env={**os.environ, **backends.load("audio").worker_env(py)})
        threading.Thread(target=self._read, args=(self.p,), daemon=True).start()
        if self.wait:
            self.tell(f"wait {self.wait}")
        if self.name:
            self.tell(f"name {self.name}")
        if self.voice:
            self.tell("voice")

    def _read(self, p):
        for line in p.stdout:
            for e in events(line):
                if self.p is p:
                    self.on_event(e)
        if self.p is p:
            self.on_event({"ev": "died"})

    def listen(self, on):
        if on:
            self.start()
        self.tell("on" if on else "off")

    def tell(self, word):
        p = self.p
        if p and p.poll() is None:
            p.stdin.write(word + "\n")
            p.stdin.flush()
            return True
        return False


RELAY_SAID = {                              # what a try of the relay's address and key can end with, for the window
    "refused": "The relay answered, but refused this key. Check the key, and that the address is complete, with its end (/v1). Nothing was saved.",
    "strange": "Something answered at this address, but not as a relay does. Check the address. Nothing was saved.",
    "silent": "Nothing answered at this address. Check it, and the internet connection. Nothing was saved.",
    "missing": "The part for the iPhone app is missing. Run Peregrine's installer again."}


def parse_setting(text):
    name, _, value = text.partition("=")
    kind = type(keys.DEFAULTS.get(name))
    if name == "model" or name not in keys.DEFAULTS:
        raise ValueError("Settings: voice, subtitles, listen_at_start, wake, history, lock, sleep, wait, effort, voice_name, "
                         "voice_speed, only_me, voice_match, desktop, task_list, name, name_only, theme")
    if name == "name":
        return name, names.tidy(value)
    if name == "effort" and value not in keys.EFFORTS:
        raise ValueError(f"{name} is one of: {', '.join(keys.EFFORTS)}")
    if name == "theme" and value not in actions.THEMES:
        raise ValueError(f"{name} is one of: {', '.join(actions.THEMES)}")
    if name == "voice_match" and value not in whose.LIMITS:
        raise ValueError(f"{name} is one of: {', '.join(whose.LIMITS)}")
    if name == "desktop":
        return name, "" if value in ("", "shared") else value
    if kind is bool:
        if value not in ("on", "off"):
            raise ValueError(f"{name} is on or off")
        return name, value == "on"
    if kind is int:
        if not value.isdigit() or not 300 <= int(value) <= 3000:
            raise ValueError(f"{name} is in milliseconds, from 300 to 3000")
        return name, int(value)
    if name == "voice_speed":
        if value in actions.PACES:
            return name, actions.paced(value, keys.settings()[name], keys.DEFAULTS[name])
        try:
            speed = float(value)
        except ValueError:
            speed = 0
        if not actions.SLOWEST <= speed <= actions.FASTEST:
            raise ValueError(f"{name} is between {actions.SLOWEST} and {actions.FASTEST}, or one of: {', '.join(actions.PACES)}")
        return name, speed
    return name, value


def own_note(monitor, screens=()):
    """What the model should know when it has a desktop of its own."""
    where = spoken(monitor, screens)
    return monitor and (
        f"[You work on a desktop of your own, shown full screen on {where} of the user ({monitor}), with your own mouse, keyboard, "
        "clipboard and browser profile. The user works on their other monitor at the same time; their windows are on their desktop, out of "
        "your view and reach. When a password, a sign-in or an authorization prompt comes up, ask the user aloud to move their mouse to "
        f"{where} and type it in there themselves, then watch until it is done. A prompt for the administrator's "
        "password opens on the user's own desktop: ask them to answer it there. An app that allows only one copy of itself and is already "
        "open on the user's desktop opens its window there: tell the user when that happens.]\n")


# ---- the terminal side ----
def start_in_background(link, *flags):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    logs.set_aside(LOG)                     # the run before's log, kept in ~/peregrine-logs in the background
    if os.path.exists(LOG):
        os.unlink(LOG)                      # apps it launched earlier may still write to the old one
    with os.fdopen(os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "w") as log:
        argv, env = backends.load("desktop").background([f"{ROOT}/run-peregrine", "--serve", *flags], LOG)
        p = subprocess.Popen(argv, env={**os.environ, **env}, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + START
    while READY not in (log := read_log()):         # its link opens earlier, and it may still fail then
        if p.poll() is not None:
            why = f"it crashed ({signal.Signals(-p.returncode).name})" if p.returncode < 0 else last_error(log)
            sys.exit(f"Peregrine did not start{': ' if why else ''}{why}. See {LOG}")
        if time.monotonic() > end:
            if link.running():
                return                      # slow, but on its way
            sys.exit(f"Peregrine did not start. See {LOG}")
        time.sleep(0.1)


def read_log():
    try:
        with open(LOG, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def last_error(log):
    """The error that ended a run, from its log: what the last traceback is about, or else the last line."""
    lines = [re.sub(r"^\d\d:\d\d:\d\d\.\d{3} ", "", line) for line in log.splitlines() if line.strip()]
    starts = [i for i, line in enumerate(lines) if line.startswith("Traceback ")]
    told = [line for line in lines[starts[-1] + 1:] if not line.startswith(" ")] if starts else lines[-1:]
    return told[0].strip().rstrip(".") if told else ""


def ask(link, request):
    """Send a request and follow it on the terminal. Exit code 1 if it failed."""
    result = {"code": 0}

    def status(state, text):
        if state == "finished":
            return True
        if state == "error":
            result["code"] = 1
        print({"thinking": "…", "acting": "→", "recording": "●", "error": "error:"}.get(state, " "), text, flush=True)
        if state == "confirm":
            answer = input("  yes/no: ") if sys.stdin.isatty() else "no"
            link.send("Ask", answer.strip() or "no")
        return state == "idle"

    try:
        link.follow(status, lambda: (result.update(code=1), print("Peregrine quit")), lambda: link.send("Ask", request))
    except KeyboardInterrupt:
        link.send("Stop")
        result["code"] = 130
    return result["code"]


def words():
    """What this system calls things, for the help. A system without a backend still gets its help."""
    try:
        return backends.load("system").FACTS
    except backends.Missing:
        return {**dict.fromkeys(contract.FACT_KEYS, ""), "shortcut": "the shortcut", "keyring": "the keyring"}


def main():
    paths.user_path()                       # before anything runs claude or uv, or a script that does
    ap = argparse.ArgumentParser(prog="peregrine", description=contract.fill(__doc__, words()),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("request", nargs="?")
    ap.add_argument("--listen", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--quit", action="store_true")
    ap.add_argument("--clear-history", action="store_true")
    ap.add_argument("--serve", action="store_true", help="run in this terminal and show timings")
    ap.add_argument("--setup", action="store_true", help="set up the speech libraries and the voice now")
    ap.add_argument("--version", action="version", version=f"peregrine {paths.version()}")
    ap.add_argument("--window", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--use", metavar="VENDOR:MODEL")
    ap.add_argument("--set", metavar="NAME=VALUE")
    ap.add_argument("--models", metavar="VENDOR")
    ap.add_argument("--set-key", metavar="VENDOR")
    ap.add_argument("--sign-in", action="store_true")
    ap.add_argument("--sign-out", action="store_true")
    ap.add_argument("--phone", nargs="*", metavar="WHAT")
    a = ap.parse_args()
    if a.setup:
        try:
            return prepare.run()
        except RuntimeError as e:
            sys.exit(str(e))
    try:
        desk = backends.load("desktop")
    except backends.Missing as e:
        sys.exit(str(e))
    link = desk.Link()
    up = link.running()
    try:
        if a.models:
            return print("\n".join(planner.list_models(a.models)))
        if a.sign_in:
            print("Sign in with ChatGPT in your browser. Peregrine then uses your plan when you pick one of its models: for what you ask, and in the "
                  "background for your scheduled tasks and its own notes.")
            return print(f"Signed in: {chatgpt.sign_in()}. Pick a model in Settings, or with peregrine --use chatgpt:gpt-6.3-astra")
        if a.sign_out:
            done = chatgpt.sign_out()
            return print("Signed out" if done else "Signed out here. OpenAI could not be told: you can end the access in ChatGPT's settings")
        if a.phone is not None:
            from . import phone
            return sys.exit(phone.command(a.phone, link, up)) if a.phone else print(phone.HELP)
        if a.set_key:
            if not (planner.VENDORS.get(a.set_key) or (0, 0))[1]:
                sys.exit(f"{a.set_key} does not use a key")
            keys.set_key(a.set_key, getpass.getpass(f"{a.set_key} API key (empty removes it): ").strip())
            return print("Saved")
        if a.set:
            name, value = parse_setting(a.set)
            if up:
                link.send("Set", a.set)
            else:
                keys.save(**{name: value})
            return print(f"{name} is now {a.set.partition('=')[2]}")
        if a.use:
            vendor, _ = planner.split(a.use)
            if vendor != "claude":
                planner.endpoint(vendor)
            keys.save(model=a.use)
            if up:
                link.send("Use", a.use)
            return print(f"Using {a.use}")
    except (ValueError, RuntimeError, OSError, *desk.ERRORS) as e:
        sys.exit(str(e))
    if a.clear_history:
        if up:
            link.send("ClearHistory")
        else:
            History().clear()
            logs.forget()
            if os.path.exists(LOG):
                os.truncate(LOG, 0)
        return print("History cleared")
    if a.serve:
        return sys.exit("Peregrine is already running") if up else serve(a)
    try:
        if a.stop or a.quit:
            return link.send("Stop" if a.stop else "Quit") if up else print("Peregrine is not running")
        if not up:
            if a.request is None and not a.listen:
                return start_in_background(link, "--window")
            start_in_background(link)
        if a.request is not None:
            if not a.request.strip():
                sys.exit("the request is empty")
            return sys.exit(ask(link, a.request))
        if not up and a.listen and keys.settings()["listen_at_start"]:
            return                          # it listens already: this would end it
        link.send("Toggle" if a.listen else "Window")
    except desk.ERRORS as e:                # it quit, perhaps as it started: its log says why
        sys.exit(f"{e}. See {LOG}")


# ---- the desktop side ----
def no_speech(e, show, quietly):
    """Say that speech could not be set up. A system that has none yet is no error, and only the window says so: a status
    would end the request that the terminal is following."""
    if isinstance(e, backends.Missing):
        return quietly("idle", str(e))
    show("error", f"{e}. Then start Peregrine again, or run: peregrine --setup")


def when(ready, f):
    """f, but not before Peregrine has started: the link is up a little earlier."""
    def later(*args):
        ready.wait()
        f(*args)
    return later


def sleep_due(now, st, sleep, busy):
    """Whether to stop listening now ("sleep"), to warn that it will ("warn"), or neither (None). st: on, brief, heard,
    talking, warned. sleep: the user's setting; off keeps it listening. A short listen for a reply to a report always ends."""
    if not st["on"] or busy or not (sleep or st["brief"]):
        return None
    wait = SLEEP_AFTER if not st["brief"] else 2 * REPLY_WITHIN if now - st["talking"] < 2 else REPLY_WITHIN
    quiet = now - st["heard"]
    if quiet > wait:
        return "sleep"
    if not st["brief"] and quiet >= wait - WARN and st.get("warned") != st["heard"]:
        return "warn"
    return None


class Stamped:
    """Puts the time at the start of every line written to the log, so that what happened when can be read from it."""
    def __init__(self, out):
        self.out, self.fresh, self.lock = out, True, threading.Lock()

    def write(self, text):
        with self.lock:
            stamped = []
            for piece in text.splitlines(keepends=True):
                if self.fresh:
                    stamped.append(time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d} ")
                stamped.append(piece)
                self.fresh = piece.endswith("\n")
            return self.out.write("".join(stamped))

    def flush(self):
        self.out.flush()

    def __getattr__(self, name):
        return getattr(self.out, name)


def serve(a):
    sys.stdout, sys.stderr = Stamped(sys.stdout), Stamped(sys.stderr)
    desk = backends.load("desktop")
    shortcut = words()["shortcut"]
    app = desk.application()                # before Qt is loaded here: a backend may have to prepare for that
    from PySide6 import QtCore, QtWidgets
    from .agent import Agent
    from .gui import HeldButton, Overlay, Pill, Splash, Subtitles, Theme, Tray, Window, icon
    app.setApplicationName("peregrine")
    app.setApplicationDisplayName(f"Peregrine {paths.version()}")     # Qt adds it to titles that do not end in it
    app.setWindowIcon(icon())
    app.setQuitOnLastWindowClosed(False)
    splash = Splash(app)                    # until it can hear and speak: see below

    def meanwhile(f):
        """What f returns. The splash screen keeps moving while it works."""
        box = []

        def work():
            try:
                box.append((f(), None))
            except Exception as e:
                box.append((None, e))
        t = threading.Thread(target=work, daemon=True)
        t.start()
        while t.is_alive():
            app.processEvents()
            t.join(0.02)
        if box[0][1]:
            raise box[0][1]
        return box[0][0]

    class Bridge(QtCore.QObject):           # carries events from other threads to Qt's
        status = QtCore.Signal(str, str)
        recognition = QtCore.Signal(object)
        said = QtCore.Signal(str)
        window = QtCore.Signal()
        ready = QtCore.Signal(str)          # "ears" or "voice": see Splash
        subtitle = QtCore.Signal(str, float)     # and the seconds that saying it takes; 0: it is not said
        quiet = QtCore.Signal(str, str)
        watches = QtCore.Signal(list)
        schedules = QtCore.Signal(list)
        tasks = QtCore.Signal(list, str)    # the rows of the task list, and why it waits: see Tasks
        setting = QtCore.Signal(str, object)
        accounts = QtCore.Signal(object)    # how things stand with OpenAI: see accounts()
        phone = QtCore.Signal(object)       # the iPhone and its pairing: see pairing()
        lesson = QtCore.Signal(str, bool)   # what to read aloud, and whether it goes on: see whose.Lesson
        cleared = QtCore.Signal()
        held = QtCore.Signal(int)           # queued speech or a change of screen
        draw = QtCore.Signal(object)        # a mark on the screen, or "clear": see Overlay

    bridge, st = Bridge(), {"on": False, "paused": False, "ready": False, "open": False, "heard": time.monotonic(), "used": time.monotonic(),
                                "talking": 0.0,         # when the microphone last picked up a voice
                                "typed": False,         # the last request, not spoken
                                "brief": False, "reply": False,     # listening for an answer to a report only; about to
                                "phone": None,          # the iPhone app's connection: see peregrine/phone.py
                                "phone_last": False,    # the last words came from the phone
                                "local": time.monotonic()}      # when somebody last spoke or typed at this computer
    conf, silence, held = keys.settings(), Silence(), Held(bridge.held.emit)
    names.call(conf["name"])
    names.only, called_for = conf["name_only"], address.Address()
    dress = Theme(app, conf["theme"])
    st["stopped"] = conf.get("stopped", False)      # switched off with a click, and only a click ends that. No setting: --set has no way to it
    changing = threading.RLock()            # whether it listens, and what is shown of that: both together, or they could differ
    history = History(conf["history"])
    personality, facts, apps, rules = Personality(history), KeyFacts(history), Apps(history), Rules(history)
    recollection = Recollection(history)
    lessons = Lessons(lambda prompt, text: planner.once(keys.settings()["model"], prompt, text))
    planner.Planner.fast_note = staticmethod(lambda: names.note() + rules.note() + NOTE + personality.note())
    planner.Planner.note = staticmethod(lambda: own_note(conf["desktop"], overlay.named) + names.note() + rules.note() + NOTE + personality.note() +
                                        carry.index(history, apps, lessons))
    run = lambda f: (lambda *x: threading.Thread(target=f, args=x, daemon=True).start())
    turns = queue.SimpleQueue()
    in_turn = lambda f: (lambda *x: turns.put((f, x)))      # clicks and the shortcut: one after the other, so that the last one counts

    def take_turns():
        while True:
            f, args = turns.get()
            try:
                f(*args)
            except Exception:
                traceback.print_exc()

    def show(state, text):
        if state == "local":
            ended = st.pop("ended", None)
            if ended and time.monotonic() - ended < 30:
                print(f"local action {(time.monotonic() - ended)*1000:.0f} ms after you stopped talking", flush=True)
            return
        if state == "pause":                # the model understood that it should stop listening
            return run(pause)()
        if state == "silent-mode":
            return run(silent)(text == "on", True)
        if state == "task-list":
            if text == "on":                # asked for: the window may be closed
                bridge.window.emit()
            return run(setting)(f"task_list={text}")
        if state == "hush":
            return shut_up()
        if state == "continue":
            return None if voice.hold else carry_on()
        if state != "finished":
            print(f"[{state}] {text}", flush=True)
        to_phone(state, text)
        try:
            history.add(state, text)
            personality.new += state == "said"
            facts.new += state == "said"
        except OSError as e:                # a full disk must not stop the assistant
            print(f"history not saved: {e}", flush=True)
        if state in ("said", "say"):
            recollection.think()            # between requests, and between the steps of one
        if state in ("say", "acting", "confirm"):
            st["brief"] = False             # it was an answer: now this is a conversation
            ended = st.pop("ended", None)
            if ended and time.monotonic() - ended < 30:     # how long the user waited, all told
                print(f"first reply {(time.monotonic() - ended) * 1000:.0f} ms after you stopped talking", flush=True)
                if state == "say" and conf["voice"]:
                    st["voiced"] = ended
        if state == "said":                 # the user's words: only the conversation shows them
            return bridge.said.emit(text)
        st["used"] = time.monotonic()
        desktop.status(state, text)
        bridge.status.emit(state, text)
        if state in ("say", "confirm"):
            if aloud():
                if hold_back(text, state):
                    st.pop("voiced", None)
                    return
                if st["on"] and time.monotonic() - st["talking"] < 0.4:
                    voice.wait()            # never start while the user is talking
                    agent.told = ""
                voice.say(text, conf["voice_name"], conf["voice_speed"], quick=state == "say")
                speech.tell("partials")     # so that the user can cut in
            elif conf["subtitles"] and not (silence.on and st["typed"]):
                bridge.subtitle.emit(text, 0)
        elif state == "thinking":
            if aloud():
                voice.wake()

    def aloud():
        return conf["voice"] and st["speech"] and not silence.on and not phone_quiet()

    def button_screen():
        return conf["desktop"] or agent.screen

    def takeover():
        if conf["desktop"] and (len(held) or time.monotonic() - st.get("clicked", -9) < 5):
            return
        agent.takeover()

    def media_active():
        return desktop.video() or desktop.recording(speech.p and speech.p.pid)

    def hold_back(text, state="say"):
        if not (held.follows(agent.running) or media_active() or len(held) and button_screen() is None):
            return False
        if text in PASSING or text == QUIET:
            return True                     # the pill shows it, and later it would mean nothing
        held.add(text, state, agent.running, agent.question if state == "confirm" else None)
        agent.told_user("")                 # not heard yet, so no "yes" can be meant for it
        print("held back during playback or recording", flush=True)
        return True

    def say_held(clicked=False):
        # A poll or click queued before a mode switch can arrive after it.
        if not aloud() or clicked != (button_screen() is not None):
            return
        items = held.take()
        if not items:
            return
        st["heard"] = time.monotonic()
        if clicked:
            st["clicked"] = time.monotonic()
        at_computer()
        for i in items:
            voice.say(i.text, conf["voice_name"], conf["voice_speed"], quick=i.state == "say")
        speech.tell("partials")
        agent.told_user(items[-1].text)
        agent.missed.append("The queued speech is now being delivered")
        if any(i.reply for i in items):
            st["reply"] = True              # the microphone opens when it has been said: see tick()

    def check_media():
        try:
            if not media_active() and not voice.hold and time.monotonic() - st["talking"] > 0.4:
                say_held()
        finally:
            st["checking_media"] = False

    def drop_held():
        """The user wants quiet, or stopped what was going on: what waits is as over as what was being said."""
        gone = held.drop()
        if gone:
            agent.missed.append(f"This was held back during playback or recording and then dropped, so the user never heard it: {json.dumps(gone)}")

    # ---- the iPhone app: peregrine/phone.py ----
    asked = {}                              # the question's id at the phone: the agent's question it stands for

    def phone_quiet():
        """Not aloud here: the last words came from the phone, or it is connected and nobody has been here for 2 minutes."""
        p = st["phone"]
        return bool(p and p.is_paired and (st["phone_last"] or p.connected and time.monotonic() - st["local"] > AWAY))

    def at_computer():
        st["local"], st["phone_last"] = time.monotonic(), False

    def to_phone(state, text):
        p = st["phone"]
        if state == "held":                 # the command a question holds back: its detail
            st["held"] = text.removeprefix("Waiting for your approval: ")
        if not p:
            return
        if state in ("said", "say", "error"):
            p.message(state, text, request=st.get("phone_request") if state == "said" else None)
        elif state == "confirm":
            q = agent.question
            qid = p.ask_question(text, st.pop("held", ""))
            asked.clear()
            if q is not None:
                asked[qid] = q

    def tasks_changed(rows):
        needs = {r["n"] for r in rows if r.get("state") == "needs"}
        if st["phone"] and needs - st.get("needs", set()):
            st["phone"].push("needs")
        st["needs"] = needs
        if st["phone"]:
            st["phone"].tasks_changed()
        run(awake)()                        # not here: the list is locked while it calls this

    models = []                             # planner.available(), once fetched for the phone

    def phone_settings():
        """What the settings page has, for the phone (protocol 4.6): titles and order as there."""
        def one(name, group, title, kind, value=None, note="", **more):
            return {"name": name, "group": group, "title": title, "note": note, "kind": kind,
                    "value": conf.get(name) if value is None else value, **more}
        from .voice import VOICES
        out = [one("voice", "Voice", "Speak aloud", "switch"), one("subtitles", "Voice", "Subtitles", "switch"),
               one("voice_speed", "Voice", "Speaking speed", "number", min=actions.SLOWEST, max=actions.FASTEST, step=0.05),
               one("voice_name", "Voice", "Voice", "choice", choices=[
                   [v, f"{v[3:].capitalize()} ({'British' if v[0] == 'b' else 'American'}, {'female' if v[1] == 'f' else 'male'})"]
                   for accent in "ba" for v in VOICES if v[0] == accent]),
               one("listen_at_start", "Listening", "Start listening when Peregrine opens", "switch"),
               one("wake", "Listening", f"Wake on “{names.phrase()}”", "switch"),
               one("name_only", "Listening", "Answer only when called by name", "switch"),
               one("sleep", "Listening", "Stop listening after 2 quiet minutes", "switch"),
               one("silent", "Listening", "Silent mode", "switch", value=silence.on, note="For now only: it is not saved"),
               one("wait", "Listening", "Wait after you stop talking (ms)", "number", min=300, max=3000, step=100)]
        if whose.enrolled():
            out.append(one("only_me", "Listening", "Act only on my voice", "switch"))
        out.append(one("voice_match", "Listening", "Match", "choice",
                       choices=[["relaxed", "Relaxed"], ["normal", "Normal (default)"], ["strict", "Strict"]]))
        known = models or [{"spec": conf["model"], "name": conf["model"]}]
        out.append(one("model", "Model", "Model", "choice", choices=[[m["spec"], m.get("name") or m["spec"]] for m in known]))
        out.append(one("effort", "Model", "Effort", "choice",
                       choices=[[e, {"low": "Low (default)", "xhigh": "Extra high"}.get(e, e.capitalize())] for e in keys.EFFORTS]))
        if desk.OWN_DESKTOP and len(st.get("monitors", ())) > 1:
            out.append(one("desktop", "Where Peregrine works", "Desktop", "choice",
                           choices=[["", "Your desktop, sharing mouse and keyboard"]] + [[m, m] for m in st["monitors"]]))
        out.append(one("theme", "Appearance", "Theme", "choice",
                       choices=[[t, label] for t, label in zip(actions.THEMES, ("Follow the system (default)", "Light", "Dark"))]))
        out += [one("history", "Privacy and screen", "Save history", "switch"),
                one("lock", "Privacy and screen", "Screen lock", "switch", note="Let the screen lock when idle"),
                one("task_list", "Privacy and screen", "Show the task list in the window", "switch")]
        if not models and not st.get("fetching"):
            st["fetching"] = True
            run(fetch_models)()
        return out

    def fetch_models():
        try:
            models[:] = planner.available()[0]
            if st["phone"]:
                st["phone"].settings_changed()
        except Exception as e:
            print(f"models for the phone: {e!r}", flush=True)
        finally:
            st["fetching"] = False

    class PhoneHost:
        """What the phone may do: protocol 4.5. Each returns None, or why not in words."""
        @staticmethod
        def ask(text, rid, others):
            st["phone_last"], st["typed"] = True, True
            if others:
                agent.missed.append(f"Randy said the next request on his phone to you and at the same time to {' and '.join(others)}: "
                                    "other Peregrines, each on another of his computers. Do your part on this computer.")
            st["phone_request"] = rid       # the "said" it causes is these words
            try:
                if names.fits(actions.STOP, actions.plain(text)):
                    drop_held()
                if switch(text) or wish(text) is not None or hushes(text) or pace(text, False) or theme(text):
                    return request(text)
                with agent.lock:            # never the answer to a question: that is "answer"
                    if agent.question:
                        return "A question waits for its answer: answer it first."
                    agent.final(text)
            finally:
                st.pop("phone_request", None)

        @staticmethod
        def answer(qid, text, rid):
            st["phone_last"] = True
            with agent.lock:
                if asked.get(qid) is None or agent.question is not asked[qid]:
                    return "That question no longer waits."
                st["phone_request"] = rid
                try:
                    agent.final(text)
                finally:
                    st.pop("phone_request", None)

        @staticmethod
        def note(who, to, text):
            from . import phone
            me = phone.identity()["name"]
            whom = " and ".join(to) if to else "everyone in it"
            agent.missed[:] = [*agent.missed[-29:], f"In Randy's conversation on his phone with you ({me}) and his other Peregrines, "
                               f"which run on his other computers, {who} said to {whom}: {text}"]

        @staticmethod
        def set(name, value):
            if name == "model":
                run(use)(value)
            else:
                run(setting)(f"{name}={'on' if value is True else 'off' if value is False else value}")

        settings = staticmethod(lambda: phone_settings())
        # Reading aloud on the phone, in this Peregrine's voice, whether or not it speaks here.
        speaks = staticmethod(lambda: bool(st["speech"] and backends.load("audio").PACKS))
        speak = staticmethod(lambda rid, text, out: voice.make(rid, text, conf["voice_name"], conf["voice_speed"], out))
        hush = staticmethod(lambda rid: voice.drop(rid))
        # keep: whether the phone may keep the list for when this computer cannot be reached. Not if nothing may be saved here.
        tasks = staticmethod(lambda: {**tasks.sheet(), "keep": bool(history.on)})

        @staticmethod
        def connected(on):
            run(awake)()

    def start_phone():
        try:
            import cryptography, websockets.sync.client     # noqa: F401
        except ImportError as e:
            return print(f"no iPhone app: {e}", flush=True)
        from . import phone
        p = phone.Phone(PhoneHost())
        p.transcript.load([(kind, text, when) for when, kind, text in history.last(phone.KEEP)
                           if kind in ("said", "say", "confirm", "error")])
        st["phone"], p.changed = p, phone_state
        p.start()
        awake()

    def phone_state():
        """For the window: which phone is paired, and how the code it shows is doing. No key, token or code."""
        from . import phone
        p, room = st["phone"], st.get("pairing")
        now = {"paired": (p.paired or {}).get("name", ""), "connected": p.connected, "why": p.why, "relay": bool(p.relay)}
        if room and p.paired and p.paired["room"] == room:
            st.pop("pairing", None)
            now["done"] = now["paired"]
        elif room and (r := p.rooms.get("pending")) and r.room == room:
            now["problem"] = ("The relay refused this Peregrine. Press Relay… and check the address and the key." if "refused" in r.why else
                              "The relay cannot be reached. Check the internet connection and the relay's address. Peregrine keeps trying."
                              if r.why else "")
        elif room and not any((phone.load(what) or {}).get("room") == room for what in (phone.PENDING, phone.PAIRED)):
            st.pop("pairing", None)             # another code was made in a terminal, or the time is over
            now["gone"] = True
        bridge.phone.emit(now)

    def try_relay(p, url, key, then):
        """Saves the relay's address and key once the relay itself has taken them: what is wrong never replaces what works. An empty
        key is the saved one, but only for the address it was saved with: it is not sent anywhere else. then: go on to a code."""
        from . import phone
        kept = phone.load(phone.RELAY) or {}
        if not key.strip() and url == kept.get("url"):
            key = kept["key"]
        if not key.strip():
            return bridge.phone.emit({"problem": "Enter the key as well: this is another address than the saved one."})
        if problem := phone.relay_problem(url, key):
            return bridge.phone.emit({"problem": f"{problem}."})
        asked = st["trying"] = object()

        def ask():                          # on a thread of its own: it may take a while, and Cancel must still work
            try:
                said = phone.try_relay(url, key)
            except Exception:
                said = "missing"
            in_turn(pairing)("tried", asked, url, key, then, said)
        threading.Thread(target=ask, daemon=True, name="phone relay check").start()

    def pairing(what, *values):
        """What the window's iPhone buttons do, with the functions behind peregrine --phone. Whatever goes wrong is told in the window
        only, and without the system's own words for it: nothing about keys and codes may get into the log or the history."""
        from . import phone
        p = st["phone"]
        if not p:
            return bridge.phone.emit({"problem": "The part for the iPhone app is missing, or still starting. Try again in a moment, and "
                                                 "if that does not help, run Peregrine's installer again."})
        try:
            if what != "tried":
                st["trying"] = None         # whatever the relay still says to an earlier try no longer matters
            if what in ("stop", "change", "pair") and (room := st.pop("pairing", None)):
                phone.drop_code(room)
            if what == "relay":
                return try_relay(p, *values)
            if what == "tried":
                asked, url, key, then, said = values
                if st.get("trying") is not asked:
                    return                  # the window was closed, or asked for something else
                st["trying"] = None
                if said != "ok":
                    return bridge.phone.emit({"problem": RELAY_SAID[said]})
                before = (phone.load(phone.RELAY) or {}).get("url")
                phone.set_relay(url, key)
                if not then:
                    p.reload()
                    bridge.phone.emit({"saved": True, "again": (p.paired or {}).get("name", "") if before and before != url else ""})
                    return phone_state()
            if what == "unpair":
                phone.unpair()
            relay = phone.load(phone.RELAY)
            if what == "change" or what == "pair" and not relay:
                bridge.phone.emit({"ask": (relay or {}).get("url", "")})
            elif what in ("pair", "tried"):
                if names.tidy(conf["name"]):            # as the user called it: they are not asked twice
                    phone.change_identity(name=names.tidy(conf["name"]))
                code, room, ends = phone.new_code()
                rows = phone.qr(code)
                p.reload()                              # first: until then the code before it is still the one that waits there
                st["pairing"] = room
                bridge.phone.emit({"code": rows, "ends": ends, "name": phone.identity()["name"], "old": (p.paired or {}).get("name", "")})
                return phone_state()                    # the relay may have refused it already
        except ImportError:
            return bridge.phone.emit({"problem": "A part that draws the code is missing. Run Peregrine's installer again."})
        except Exception as e:
            print(f"pairing an iPhone: {type(e).__name__}", flush=True)
            return bridge.phone.emit({"problem": "Peregrine could not use the system's keyring. Unlock it and try again."})
        p.reload()
        run(awake)()

    def on_voice(e):
        if e["ev"] == "ready":
            return bridge.ready.emit("voice")
        if e["ev"] == "start" and "made" in e:
            print(f"voice: first sound made in {e['made']} ms, then waited {e['waited']} ms for the sound to open", flush=True)
        if e["ev"] == "start" and st.get("voiced"):
            print(f"voice began {(time.monotonic() - st.pop('voiced')) * 1000:.0f} ms after you stopped talking", flush=True)
        if e["ev"] == "start" and conf["subtitles"]:
            bridge.subtitle.emit(e["text"], e["secs"])
        elif e["ev"] == "done":
            ear.forget()                    # what it made of this reply says nothing about the next
            speech.tell("whole")
            bridge.subtitle.emit("", 0)
        elif e["ev"] == "error":
            show("error", e["text"])

    def shut_up():
        """The user told it to be quiet: what it was saying is dropped, and it says this and nothing else."""
        voice.stop()
        voice.release()
        drop_held()
        show("say", QUIET)

    def idle():
        return not (agent.job or agent.acting or agent.question)

    def carry_on():
        rest = voice.rest()
        if rest and aloud() and not hold_back(rest):
            print(f"carrying on: {rest}", flush=True)
            voice.say(rest, conf["voice_name"], conf["voice_speed"])
            speech.tell("partials")

    def unsaid():
        """Fall silent: what was left of an answer, without any sample before it, which is nothing that the model said."""
        if not voice.speaking:
            return ""
        voice.stop()
        rest, answer = voice.rest(), voice.text.removeprefix(SAMPLE).strip()
        return min(rest, answer, key=len)

    def sample(alone=True):
        """Another voice or speed was chosen: let it be heard. What Peregrine is saying goes on in it; otherwise it says a few
        words, if alone: nothing else will be said."""
        if aloud() and not voice.hold and (text := unsaid() or alone and SAMPLE):
            voice.say(text, conf["voice_name"], conf["voice_speed"])
            speech.tell("partials")

    def change_pace(text, how, cut):
        """The user said to speak faster or slower. cut: they cut in with it. What was left unsaid goes on at the new speed, from
        the word where it stopped; if there is nothing, or no difference to hear, a few words tell them."""
        show("said", text)
        agent.missed.append(f"The user said: {text} (done already)")
        before, rest = conf["voice_speed"], voice.rest() if cut else unsaid()
        setting(f"voice_speed={how}", False)
        same = conf["voice_speed"] == before
        if same or not rest:
            show("say", {"normal": "This is my normal speed.", True: "This is as fast as I can speak.", False: "This is as slowly as I can speak."}
                 ["normal" if how == "normal" else "fast" in how] if same or how == "normal" else
                 "I'll speak faster from now on." if "fast" in how else "I'll speak more slowly from now on.")
        if rest and aloud() and not hold_back(rest):
            voice.say(rest, conf["voice_name"], conf["voice_speed"])
            speech.tell("partials")

    def preview(name):
        """A few words in a voice that is not chosen. What Peregrine is saying waits for them."""
        if not st["speech"]:
            return show("error", st.get("no_speech") or "Speech is still being set up. Type your request meanwhile")
        if silence.on or voice.hold:
            return
        rest = unsaid()
        voice.say(SAMPLE, name, conf["voice_speed"])
        if rest:
            voice.say(rest, conf["voice_name"], conf["voice_speed"])
        speech.tell("partials")

    def cut_in(text):
        """The user talks over it: fall silent until they have finished."""
        print(f"the user cut in: {text}", flush=True)
        st["heard"] = time.monotonic()
        voice.stop(hold=True)
        agent.told = ""                     # tell the model, even if it was the same words as last time
        ear.forget()
        speech.tell("cut")

    def lost():
        """Its last reply was not heard at all: the user went on talking before the voice began."""
        return bool(voice.cut and not voice.cut[0] and voice.cut[1])

    def saying():
        """For the model: what the user has heard of its last replies, if they did not hear all of them."""
        return "\n".join(filter(None, (half_said(), held.note())))

    def half_said():
        if voice.speaking:
            return f"You are still saying this aloud: {json.dumps(voice.text)}. Your reply is heard after it: add only what is " \
                   "new, and do not repeat or rephrase any of it."
        if voice.cut:
            heard, rest = voice.cut[0], json.dumps(" ".join(voice.cut[1]))
            return f"You were cut off. The user had heard: {json.dumps(heard)}. Left unsaid: {rest}" if heard else \
                f"Your last reply was never heard, because the user went on talking before you could say it: {rest}. They do not know " \
                "any of it. Reply to what they say now and to that together: say again, in words that fit now, whatever of it still " \
                "matters, such as a result, a problem or a question, also when you only act on what they say. Leave out what their " \
                "words have settled. If they were not talking to you, write continue: then it is said as it was" if lost() else ""
        return ""

    def change_theme(text, name, cut):
        """The user said how the window should look. cut: they cut in with it; what was left unsaid goes on after a word on that."""
        show("said", text)
        agent.missed.append(f"The user said: {text} (done already)")
        rest = voice.rest() if cut else ""
        setting(f"theme={name}")
        show("say", "My window follows the system now." if name == "system" else f"My window is {name} now.")
        if rest and aloud() and not hold_back(rest):
            voice.say(rest, conf["voice_name"], conf["voice_speed"])
            speech.tell("partials")

    def setting(text, alone=True):
        if text == "phone=changed":         # peregrine --phone changed what is in the keyring
            if st["phone"]:
                st["phone"].reload()
            return run(awake)()
        """alone: nothing else will be said about it."""
        if text in ("silent=on", "silent=off"):         # for now only: never saved
            return silent(text == "silent=on")
        if text in ("enrol=on", "enrol=off"):
            return learn_voice() if text == "enrol=on" else lesson.stop()
        try:
            name, value = parse_setting(text)
        except ValueError as e:
            return show("error", str(e))
        if name == "desktop":
            return move(value)
        if name == "only_me" and value and not whose.enrolled():
            bridge.setting.emit(name, False)
            return show("error", "First teach Peregrine your voice, on the settings page")
        conf.update(keys.save(**{name: value}))
        if name == "history":
            history.on = value
            tasks.save()
            if st["phone"]:
                st["phone"].tasks_changed()     # whether it may keep the list
        if name == "voice" and st["speech"]:
            voice.warm() if value else voice.stop()
            if not value:
                drop_held()
        if name in ("voice_name", "voice_speed"):
            sample(alone)
        if name == "wake" and not st["on"] and st["speech"]:
            with changing:
                if not st["on"]:            # still
                    hear(value or st["paused"])
                    if not st["paused"] and not st["stopped"]:
                        show("resting" if value else "off", "")
        if name == "name_only":
            names.only = value
            called_for.forget()
            agent.discard_preview()
        if name == "name":
            names.call(value)
            speech.name = value
            speech.tell(f"name {value}")
        if name in ("name", "name_only"):
            with changing:                  # what is on the screen says how to call it
                if silence.on:
                    show("silent", SILENT.format(names.phrase()))
                elif st["paused"]:
                    show("resting", resting())
                elif st["on"] and st["open"] and idle() and not voice.speaking:
                    show("listening", listening())
                elif conf["wake"] and st["speech"] and not st["on"] and not st["stopped"]:
                    show("resting", "")
        if name == "lock":
            awake()
        if name == "sleep":
            st["heard"] = time.monotonic()  # either way, the two minutes start again from now
        if name == "wait":
            speech.wait = value
            speech.tell(f"wait {value}")
        if name == "only_me":
            tell_voices()
        if name == "effort" and change_model(conf["model"], value):
            show("idle", f"Reasoning effort: {value}")
        bridge.setting.emit(name, value)

    def tell_voices():
        """Compare voices from now on, or no longer. Without the model everybody counts until it is there."""
        speech.voice = conf["only_me"] and whose.enrolled()
        if speech.voice and not prepare.speaker_ready():
            try:
                prepare.fetch_speaker()
            except (RuntimeError, OSError) as e:
                return print(e, flush=True)
        speech.tell("voice" if speech.voice else "novoice")

    def learn_voice():
        """The user reads a few sentences aloud: see whose.Lesson."""
        if st["stopped"]:
            return bridge.lesson.emit(STOPPED, False)
        if not st["speech"]:
            return bridge.lesson.emit(st.get("no_speech") or "Speech is still being set up. Try again when it is ready", False)
        if not prepare.speaker_ready():
            bridge.lesson.emit("Downloading the model that tells voices apart (26 MB)…", True)
            try:
                prepare.fetch_speaker()
            except (RuntimeError, OSError) as e:
                return bridge.lesson.emit(str(e), False)
        agent.stop("")
        voice.stop()
        voice.release()
        st["lesson"] = st["on"] and not silence.on      # whether it was listening before
        listen(True)
        lesson.start()

    def learned(ok):
        if ok:
            conf.update(keys.save(only_me=True))
            bridge.setting.emit("enrolled", True)
            bridge.setting.emit("only_me", True)
        tell_voices()
        if not st["lesson"]:
            listen(False)

    def move(monitor):
        """Work on a desktop of its own on that monitor, or on the user's ("")."""
        old = conf["desktop"]
        if monitor == old:
            return
        agent.stop("")
        show("acting", f"Setting up my own desktop on {spoken(monitor, overlay.named)}" if monitor else "Closing my own desktop")
        try:
            desktop.move_to(monitor)
        except Exception as e:
            show("error", str(e))
            try:
                desktop.move_to(old)
            except Exception as e:
                print(f"not back on the desktop before: {e}", flush=True)
            monitor = old
        else:
            conf.update(keys.save(desktop=monitor))
            agent.screen = None
            agent.screen_changed()
            agent.missed.append(own_note(monitor, overlay.named).strip() or
                                "[You work on the user's own desktop again, and share its mouse and keyboard.]")
            show("idle", f"I now work on my own desktop, on {spoken(monitor, overlay.named)}" if monitor else "I now work on your desktop")
        bridge.setting.emit("desktop", monitor)
        if st["on"]:
            connect()

    def clear_history():
        agent.stop("")
        held.drop()
        called_for.forget()
        watcher.forget()
        reporter.clear()
        tasks.clear()
        history.clear()
        logs.forget()                       # the logs kept from runs before have them too
        if os.path.exists(LOG):
            os.truncate(LOG, 0)             # it has the words too
        with agent.planner.lock:
            agent.planner.close()           # the model forgets as well
        recollection.forget()
        agent.recent.forget()
        personality.new, facts.new, voice.cut, agent.missed, agent.dropped, agent.offer = 0, 0, None, [], "", ("", 0.0)
        agent.planner.warm()
        bridge.cleared.emit()
        if st["phone"]:
            st["phone"].cleared()
        show("idle", "History cleared")

    def grow():
        try:
            if personality.grow(lambda prompt, text: planner.once(keys.settings()["model"], prompt, text)):
                print("personality updated", flush=True)
                agent.planner.rest()        # it carries the new one from here on
        except Exception as e:              # it can wait until after the next conversation
            print(f"personality not updated: {e}", flush=True)

    noting = threading.Lock()

    def note_down():
        """Keep the key facts up to date between requests: a request looks up those that bear on it."""
        with noting:
            start = time.monotonic()
            try:
                if facts.grow(lambda prompt, text: planner.once(keys.settings()["model"], prompt, text)):
                    print(f"key facts updated in {time.monotonic() - start:.1f}s", flush=True)
            except Exception as e:          # the next time takes these messages along
                print(f"key facts not updated: {e}", flush=True)

    def change_model(spec, effort):
        try:
            new = planner.make(spec, None, effort)
        except Exception as e:
            return show("error", str(e))
        old, agent.planner = agent.planner, new

        def close():
            with old.lock:                  # let a running turn finish
                old.close()
        run(close)()
        return True

    def use(spec):
        if change_model(spec, conf["effort"]):
            conf.update(keys.save(model=spec))
            bridge.setting.emit("model", spec)
            show("idle", f"Using {spec}")

    def accounts(what="", value=""):
        """Sign in with ChatGPT or out, or save an OpenAI API key, and tell the window how things stand."""
        new = ""
        try:
            if what == "in":
                bridge.accounts.emit({"busy": True})
                new = chatgpt.sign_in(stop=lambda: st.get("quit"))
            elif what == "out" and not chatgpt.sign_out():
                show("error", "Signed out here. OpenAI could not be told: you can end the access in ChatGPT's settings")
            elif what == "key":
                keys.set_key("openai", value)
        except Exception as e:
            show("error", str(e))
        try:
            bridge.accounts.emit({"plan": chatgpt.account(), "key": bool(keys.get_key("openai", "OPENAI_API_KEY")), "new": bool(new), "changed": bool(what)})
        except Exception as e:              # no keyring
            bridge.accounts.emit({"problem": str(e)})

    def toggle():
        if voice.speaking:
            reporter.hush()
            return voice.stop()
        if agent.acting or agent.question:
            return stop()
        if silence.on:
            return silent(False)
        listen(not st["on"])

    def stop():
        agent.stop("Stopped")
        drop_held()

    def hear(on):
        """Open or close the microphone. Every way to open it leads through here: switched off, it stays closed."""
        with changing:
            speech.listen(on and not st["stopped"])
            if on and agent.running:
                agent.working(True)

    def ears(how):
        """The user clicked "listen", "pause" or "off". Nothing else ends "off"."""
        if how != "off" and not st["speech"]:
            return listen(True)             # says why not
        lesson.stop()
        if how != "listen":
            agent.stop("")
            voice.stop()
            voice.release()
            drop_held()
        with changing:
            st["stopped"] = how == "off"
            st["on"] = st["on"] or how == "pause"           # to pause also from asleep or off
        pause(aloud=False) if how == "pause" else listen(how == "listen")
        conf.update(keys.save(stopped=how == "off"))        # also after a restart

    def pause(aloud=True):
        """Ignore everything but what ends this: its name, a phrase, or being asked back in other words.
        The microphone stays open; nothing leaves this machine."""
        with changing:
            if not st["on"]:                # a typed request: the microphone is closed already
                return shut_up() if aloud else None
            loud()
            st.update(on=False, paused=True, brief=False, reply=False)      # first, so that nothing said meanwhile counts
            hear(True)
        if aloud:
            shut_up()
        with changing:
            if st["paused"]:                # still
                show("resting", resting())
        run(ask_back)()

    def resting():
        return (PAUSED_BY_NAME if names.only else RESTING).format(names.phrase())

    def listening():
        return BY_NAME.format(names.own or "Peregrine") if names.only else LISTENING

    def ask_back():
        if not names.only and local.warm():
            with changing:
                if st["paused"]:
                    show("resting", f"{RESTING.format(names.phrase())}, or ask me back in other words")

    def loud():
        """No longer silent, whatever comes instead."""
        silence.stop()
        bridge.setting.emit("silent", False)

    def silent(on, told=False):
        """Hear, but say and do nothing until called by name: for calls. told: the user said so, rather than clicked."""
        if not on:
            return listen(True) if silence.on else loud()
        if not st["speech"]:
            loud()
            return show("error", st.get("no_speech") or "Speech is still being set up. Type your request meanwhile")
        if st["stopped"]:
            loud()
            return show("stopped", STOPPED)
        if not silence.on:
            agent.stop("")
            if told:
                shut_up()                   # before it is silent, or this would not be heard
            silence.start()
            if not told:
                voice.stop()
            voice.release()
            drop_held()
            with changing:
                if st["stopped"]:           # switched off meanwhile
                    return loud()
                st.update(on=True, paused=False, brief=False, reply=False, heard=time.monotonic())
                hear(True)
        with changing:
            if silence.on:
                bridge.setting.emit("silent", True)
                show("silent", SILENT.format(names.phrase()))

    def overhear(text, mine=True):
        """Silent, and something was said."""
        if mine and wish(text) is False and not elsewhere(text) and (not names.only or address.addressed(text) is not None):
            return silent(False)
        asked = silence.hear(text, mine)
        if asked is None:
            return
        st["typed"] = False
        if not asked:
            return show("say", "Yes?")
        if not agent.question and (told := silence.told()):
            agent.missed.append(told)
        request(asked)

    def called(text):
        """Resting, and something was said that does not wake it by itself. Only this computer looks at it."""
        if elsewhere(text) or names.own and by_name(text):      # for another, or about it
            return
        if local.called_back(text) and st["paused"]:
            listen(True)
            if by_name(text):
                return agent.final(text)
            show("said", text)
            show("say", "I'm listening.")

    def request(text, early=False, cut=False):
        """Something the user said to it, or typed. cut: they cut in on it with that."""
        what = switch(text)
        if names.fits(actions.STOP, actions.plain(text)):
            drop_held()
        if how := pace(text, cut or voice.speaking):
            return change_pace(text, how, cut)
        if name := theme(text):
            return change_theme(text, name, cut)
        if wish(text) is not None:
            show("said", text)
            return silent(wish(text), True)
        if hushes(text) and idle():
            show("said", text)
            reporter.hush()
            agent.missed.append(f"The user said: {text}")
            return shut_up()
        if not what:
            return agent.final(text, early)
        show("said", text)
        if st["stopped"]:
            return show("stopped", STOPPED)
        if what == "pause":
            return pause()
        if not st["on"]:
            listen(True)
        show("say", "I'm listening.")

    def quiet(pause=3):
        """A good moment to speak up unasked: nobody has talked for that many seconds."""
        now = time.monotonic()
        return not (voice.speaking or voice.hold or agent.job or agent.acting or agent.question or st["reply"]) and \
            now - max(voice.ended, st["talking"]) > pause and not (st["on"] and now - st["heard"] < pause)

    def work_through():
        """Go on with the task list whenever all is quiet. What the user says, a report and a scheduled task come first."""
        while True:
            time.sleep(0.3)
            try:
                if agent.news and quiet(ANSWER if agent.offered().rstrip().endswith("?") else BETWEEN):
                    agent.tell()            # what came of a live watch: the user waits for it, so it goes first
                    continue
                st["working"] = bool(tasks.next()) and not silence.on and not st.get("locked")
                if not tasks.next() or silence.on or reporter.due() or scheduler.due():
                    st["locked"] = False
                    continue
                pause = ANSWER if agent.offered().rstrip().endswith("?") else BETWEEN
                if quiet(pause) and time.monotonic() - agent.offer[1] > pause:
                    st["locked"] = desktop.locked()
                    if not st["locked"]:
                        agent.go_on()
            except Exception as e:          # tried again in a moment
                print(f"task list: {e!r}", flush=True)

    def unwatch(label):
        """The button in the window."""
        if not agent.end_live(label):
            watcher.forget(label)

    def change_tasks(what, n):
        """The buttons of the list in the window."""
        try:
            if what == "remove":
                agent.take_off(n)
            elif what == "go":
                tasks.go()
            else:
                tasks.move(n, -1 if what == "up" else 1)
        except ValueError:                  # gone already
            pass

    def report(text, needs_answer, full=""):
        """Something that it kept an eye on has happened. full: all of it, if the text says less."""
        if st["phone"]:
            st["phone"].push("report")
        agent.missed[:] = [*agent.missed[-20:], f"You reported, about what you keep an eye on: {text}" +
                           (f" (What you know of it: {full[:1500]})" if full else "")]
        if not silence.on and (desktop.recording(speech.p and speech.p.pid) or not desktop.engaged(speech.p and speech.p.pid)):
            agent.told_user(text)
            show("say", text)
            st["reply"] = needs_answer and not held.reply(text)     # the microphone opens when it has been said: see tick()
            return
        print(f"[reported silently] {text}", flush=True)
        if st["phone"]:
            st["phone"].message("say", text)
        try:
            history.add("say", text)
        except OSError as e:
            print(f"history not saved: {e}", flush=True)
        bridge.quiet.emit("say", text)      # the window only: others may see the screen
        desktop.notify(text)

    def aside(text):
        """What a scheduled task says: kept and shown, but not said aloud; the report at the end is."""
        print(f"[aside] {text}", flush=True)
        if st["phone"]:
            st["phone"].message("say", text)
        try:
            history.add("say", text)
        except OSError as e:
            print(f"history not saved: {e}", flush=True)
        bridge.quiet.emit("say", text)

    def claude_model():
        spec = keys.settings()["model"]
        return spec.partition(":")[2] if spec.startswith("claude:") else "sonnet"

    def scripting(task):
        """A new background task: Claude Code writes a script for it, or finds one, so that each run is quick."""
        def write():
            name = schedule.short(task["text"], 60)
            print(f"writing a script for: {task['text']}", flush=True)
            bridge.quiet.emit("acting", f"Writing a script for the task: {name}")
            line, why = schedule.author(task, claude_model(), rules=rules.texts())
            print(f"script for {task['id']}: {line or 'none, ' + str(why)}", flush=True)
            if scheduler.set_script(task["id"], line, why):
                bridge.quiet.emit("idle", f"The task “{name}” will run the script {line}" if line else
                                  f"No script for “{name}”: {why}. Claude Code will do it each time")
        run(write)()

    fitting = threading.Lock()

    def fit():
        """Look whether the scheduled tasks still fit the rules, if either has changed since they were last compared."""
        def look():
            with fitting:
                try:
                    changed = scheduler.refit(rules.texts(), lambda prompt, text: planner.once(keys.settings()["model"], prompt, text))
                    if changed:
                        reporter.put(changed)
                except Exception as e:      # tried again when the next task is due
                    print(f"tasks not compared with the rules: {e!r}", flush=True)
        if not silence.on and scheduler.unfitted(rules.texts()):
            run(look)()

    def begin(task, finish):
        """A scheduled task is due. Returns why it cannot begin now, or None."""
        fit()                               # the user may have edited the note of the rules
        if silence.on:
            return "I was in silent mode"
        if task["background"]:
            how = f"the script {task['script']}" if task.get("script") else "Claude Code"
            print(f"scheduled, in the background, by {how}: {task['text']}", flush=True)
            bridge.quiet.emit("acting", f"Scheduled task, by {how}: {task['text']}")
            run(lambda: finish(schedule.carry_out(task, claude_model(), rules=rules.texts())))()
            return None
        if desktop.locked():
            return "the screen was locked"
        if not quiet():
            return "you were busy with me"
        print(f"scheduled, on the screen: {task['text']}", flush=True)
        return agent.scheduled(task, finish)

    def awake():
        """No sleep while anything is scheduled, or while a phone is paired: a sleeping computer cannot be reached. No screen
        lock then either, or while the user works through the task list from the phone, or ever if the user turned it off."""
        busy = scheduler.busy()
        p = st["phone"]
        paired = bool(p and p.is_paired)
        if not (paired and tasks.next()):
            st["backlog"] = False           # the task list that went on from the phone is done
        elif p.connected:
            st["backlog"] = True            # it goes on while the phone is there, and after the app is closed
        backlog = st.get("backlog", False)
        desktop.hold("sleep", "Peregrine has scheduled tasks" if busy else "The iPhone app can reach Peregrine" if paired else "")
        desktop.hold("lock", "Peregrine has scheduled tasks" if busy else "The task list goes on from the phone" if backlog else
                     "" if conf["lock"] else "Screen locking is off in Peregrine")

    def kept(name):
        """Where something is kept between runs, or None if nothing may be saved."""
        if not history.on:
            return None
        history._make()
        return os.path.join(history.hidden, name)

    def waiting(n):
        """So many reports wait for the user. The window says so: nothing is said aloud before its turn."""
        if n != st.get("reports", 0):
            st["reports"] = n
            bridge.quiet.emit("idle", f"{n} report{'s' if n != 1 else ''} waiting. Say “{names.own or 'Peregrine'}, next” to hear one" if names.only and n else f"{n} report{'s' if n != 1 else ''} waiting. Say “next” to hear one" if n else "No reports waiting")

    def listen(on, brief=False, why=""):
        """brief: for an answer to a report. The screen is shared only if there is one. why: said on the pill when it stops."""
        if on and not st["speech"]:
            return show("error", st.get("no_speech") or "Speech is still being set up. Type your request meanwhile")
        with changing:
            if on and st["stopped"]:
                return show("stopped", STOPPED)
            if silence.on:
                loud()
            st.update(on=on, paused=False, brief=brief, reply=False, heard=time.monotonic())
            hear(on or conf["wake"])
            if on:
                show("listening", listening() if st["ready"] else "Loading speech recognition…")
        voice.release()
        if not on:
            lesson.stop()
            agent.stop("")
            with changing:
                if st["on"] or st["paused"]:
                    return                  # called back meanwhile
                show(*("stopped", STOPPED) if st["stopped"] else ("resting" if conf["wake"] else "off", why))
            return desktop.close()          # no screen sharing while asleep
        if not brief:
            run(connect)()

    def connect():
        try:
            desktop.connect()
        except Exception as e:
            show("error", str(e))

    def retry_gpu():
        try:
            if speech.tell("gpu"):
                return
        except (OSError, ValueError):       # worker exited while we were writing
            pass
        bridge.recognition.emit({"state": "unavailable"})

    def for_me(text, e, final=False):
        """What is asked of it in what was said, "" if there is only its name, None if it is for others. Everything is for it, unless
        it answers only when called by name."""
        if not names.only or not text:
            return text
        return called_for.hear(text, e.get("since"), final, bool(agent.question or (agent.offered() or "").rstrip().endswith("?")), st["on"])

    def on_speech(e):
        kind, text = e["ev"], e.get("text") or ""
        if kind == "recognition":
            return bridge.recognition.emit(e)
        if kind in ("open", "died", "error", "final", "resume"):
            agent.discard_preview()
        elif kind == "maybe":
            agent.discard_preview(unless=for_me(text, e) or "")
        if kind == "ready":
            st["ready"] = True
            return
        if kind == "open":
            with changing:
                if not st["open"] and st["on"]:
                    show("silent", SILENT.format(names.phrase())) if silence.on else show("listening", listening())
            st["open"], gate.passed = True, False
            return bridge.ready.emit("ears")
        if kind == "died":                  # for example, another program took the GPU's memory
            bridge.recognition.emit({"state": "unavailable"})
            st["ready"] = st["open"] = False
            if voice.hold:
                carry_on()
            show("error", "Speech recognition stopped. Starting it again")
            time.sleep(3)
            if st["on"] or st["paused"] or conf["wake"]:
                st["heard"] = time.monotonic()
                hear(True)
            return
        if kind == "error":
            return show("error", text)
        if kind == "mic":
            return print(f"microphone: {e['name']}", flush=True)
        if kind == "wait":
            return print(f"a request ends after {e['ms']} ms of silence", flush=True)
        if kind == "final" and "waited" in e:
            st["ended"] = e["ended"]
            print(f"end of speech after {e['waited']} ms of silence", flush=True)
        if kind == "level":
            st["talking"] = time.monotonic()
            return
        if st["stopped"]:                   # said just before it was switched off
            return
        if lesson.hear(e):
            st["heard"] = time.monotonic()
            return
        if kind == "match":
            if (voice.speaking and st["on"] and not st["paused"] and not silence.on
                    and not lesson.on and not names.only and speech.voice
                    and time.monotonic() - e["at"] < 0.15 and whose.interrupt(e, conf)):
                cut_in("voice match")
            return
        if kind == "prefix":
            own = voice.recent(e["since"])
            text = "" if st["paused"] or silence.on else for_me(text, e) or ""
            agent.discard_preview(unless=text)
            if (not st["on"] or st["paused"] or silence.on or lesson.on or st.get("locked")
                    or own or voice.speaking or voice.hold or time.monotonic() - voice.ended < 0.8
                    or not text or phantom(text) or not gate.mine(e, conf) or switch(text)
                    or wish(text) is not None or hushes(text) or pace(text) or theme(text) or agent.question):
                return
            if not agent.job:
                recollection.think(text)
                # Limit speculation to one model request per continuous utterance.
                if st.get("previewed") != e["since"] and agent.preview(text):
                    st["previewed"] = e["since"]
            return
        own = voice.recent(e.get("since", 0)) if kind in ("partial", "maybe", "final") else ""
        mine = kind not in ("partial", "maybe", "final") or gate.mine(e, conf, own, interrupting=voice.speaking)
        if silence.on:                      # nothing is planned ahead, printed or saved
            text = without_echo(text, own, e.get("since", 0), voice.stopped(), voice.hold, e.get("ended")) if own and text else text
            if kind == "final" and text and not phantom(text):
                overhear(text, mine)
            return
        if not mine and (kind != "partial" or voice.speaking):      # somebody else, or its own voice
            if kind == "final":
                agent.resume()              # what was planned on a part of it would wait for its end for ever, and hold up all else
                if voice.hold:
                    carry_on()
            return
        if kind == "partial":
            if mine and st["on"] and not st["paused"] and not lesson.on and agent.job:
                words = for_me(strip_echo(text, own), e)
                if words:
                    agent.interrupt(words)
            if not voice.speaking:
                ear.forget()
            elif st["on"] and ear.check(text, own) and for_me(strip_echo(text, own), e) is not None:
                cut_in(text)
                gate.passed = True          # what follows in the same breath is the user's too
            elif not st["on"]:              # asleep or resting: the room may talk, but "stop" still works
                st["stops"] = st.get("stops", 0) + 1 if stops(text, own) and for_me(strip_echo(text, own), e) is not None else 0
                if st["stops"] == 2 and QUIET[:11] not in own:
                    voice.stop()
                    st["hushed"] = time.monotonic()         # it says so once they have finished
                    reporter.hush()
            return
        early = "unheard" if voice.unheard else voice.speaking or voice.hold or time.monotonic() - voice.ended < 0.8
        asking = agent.asking if agent.question else agent.offered()
        if kind in ("maybe", "final") and asking and early is True:      # cutting in on the question itself is an answer to it
            early = not (voice.answering(e["since"] + 0.5, True) or
                         voice.answers(e.get("ended", time.monotonic()), asking))
        if held.holds(agent.question):      # they cannot answer what they have not heard
            early = "unheard"
        by_name_only = names.only and kind in ("maybe", "final")
        if by_name_only:                    # before anything else looks at it, or prints it: the rest of the room is nobody's business
            text = without_echo(text, own, e.get("since", 0), voice.stopped(), voice.hold, e.get("ended"))
            asked, own = for_me(text, e, kind == "final"), ""       # its own voice is out of it already
            if not asked:
                if kind == "final":
                    agent.resume()          # what was planned on a part of it would wait for its end
                    if asked is None or not text:
                        return carry_on() if voice.hold else None
                    if st["on"] or st["paused"] or conf["wake"]:
                        voice.release()
                        if not st["on"]:
                            listen(True)
                        st["heard"] = time.monotonic()
                        show("said", names.own or "Peregrine")
                        if len(held) and button_screen() is None:
                            return say_held()
                        show("say", "Yes?")
                return
            text = asked
            if kind == "final" and called_for.context:      # said to several: the model judges whether that means the assistants
                agent.missed.append(called_for.context)
        if kind in ("maybe", "final"):
            quiet = stops(text, own) and (voice.speaking or voice.hold or time.monotonic() - st.get("hushed", -9) < 5)
            if quiet and QUIET[:11] in own and names.fits(HUSH, actions.plain(text)):
                return voice.release()      # its own "Shutting up", misheard, or somebody who says it again meanwhile
            heard, text = text, without_echo(text, own, e.get("since", 0), voice.stopped(), voice.hold, e.get("ended"))
            if kind == "final" and text != heard:   # what was taken for its own voice, to check later
                print(f"taken for its own voice: {heard!r} -> {text!r} (it said: {own!r})", flush=True)
            stop = bool(names.fits(actions.STOP, actions.plain(text)))
            if quiet and not (stop and st["on"]):
                if voice.speaking:
                    cut_in(text) if st["on"] else voice.stop()
                if not st["on"]:
                    st["hushed"] = time.monotonic()
                if kind == "final":         # only the talking had to stop
                    st["hushed"] = -9
                    if st["on"]:
                        st["heard"] = time.monotonic()
                        show("said", text)
                    reporter.hush()
                    shut_up()
                    agent.missed.append(f"The user said: {text}")
                return
            if phantom(text):
                text = ""
            if (own or voice.hold) and murmur(text) and not voice.answering(e["since"] + 0.5, agent.question):
                if kind == "final":         # it talks on; the model learns of it with the next request
                    print(f"a murmur: {text}", flush=True)
                    if st["on"]:
                        st["heard"] = time.monotonic()      # the user is there: the two minutes start again
                        show("said", text)
                        agent.missed.append(f"The user said, while you were talking: {text}")
                    if voice.hold:
                        carry_on()
                return
            if text and voice.speaking and (st["on"] or quiet):
                cut_in(text) if st["on"] else voice.stop()
            cut = voice.hold
            if kind == "final" and voice.hold:
                if not text:                # a noise, or its own voice after all
                    agent.resume()
                    return carry_on()
                voice.release()
            if not text:
                if kind == "final":
                    agent.resume()
                return
        if not st["on"]:                    # asleep or resting: its name wakes it, and nothing leaves this machine
            if st["paused"] and kind == "final" and switch(text) == "resume" and (by_name_only or not elsewhere(text)):
                return request(text)
            rest = woken(text, st["paused"]) if kind == "final" and (conf["wake"] or st["paused"]) else None
            if by_name_only and kind == "final" and (conf["wake"] or st["paused"]):
                rest = text                 # its name is off it already
            if rest is None:
                if st["paused"] and kind == "final" and text:
                    run(called)(text)       # perhaps it was asked back in other words
                return
            listen(True)
            heard, text = text, rest
            if not text:
                show("said", heard)
                if len(held) and button_screen() is None:
                    return say_held()
                return show("say", "Yes?")
        st["heard"] = time.monotonic()
        if kind == "maybe" and (switch(text) or pace(text, cut) or theme(text) or wish(text) is not None or hushes(text) and idle()):
            return                          # nothing to plan
        if kind == "maybe":
            print(f"heard in {e['ms']} ms: {text}", flush=True)
            if text:
                show("hearing", text)
            if text:
                recollection.think(text)    # beside the planning, which does not wait for it
            if text and conf["voice"]:
                voice.wake()
            agent.maybe(text)
        elif kind == "resume":
            agent.resume()
        elif kind == "final":
            at_computer()
            only_talk = quiet and stop and idle() and not (asking or "").rstrip().endswith("?")
            if len(held) and button_screen() is None and not (stop or hushes(text) or switch(text) or wish(text) is not None):
                if held.holds(agent.question):
                    say_held()
                    show("said", text)
                    return  # speech before a queued question cannot approve it
                say_held()
            request(text, early=early, cut=cut)
            if only_talk:                   # "stop", and there was nothing to stop but its talking
                shut_up()

    desk.start()
    started = threading.Event()
    later = lambda f: run(when(started, f))
    def typed(text):
        st["typed"] = True
        at_computer()
        request(text)

    desktop = desk.Desktop({"Ask": later(typed), "Toggle": in_turn(when(started, toggle)), "Use": later(use), "Set": later(setting),
                       "Stop": later(stop), "Window": bridge.window.emit, "ClearHistory": later(clear_history),
                       "Quit": lambda: st.update(quit=True), "takeover": later(takeover), "notice": lambda text: show("say", text)})
    if conf["desktop"]:
        try:
            meanwhile(lambda: desktop.move_to(conf["desktop"]))
        except Exception as e:              # tried again when it is needed
            st["problem"] = str(e)
    try:                                    # without a model of the user's own: the Opus with the highest version
        newest = planner.newest_opus(meanwhile(lambda: planner.available([])[0]))
        if newest:
            keys.DEFAULTS["model"] = newest
            conf = keys.settings()
    except Exception as e:
        print(f"no live model list: {e}", flush=True)
    try:
        first = planner.make(conf["model"], None, conf["effort"])
    except Exception as e:                  # a missing key must not stop the app from opening
        first = planner.make("claude:sonnet", None, conf["effort"])
        st["problem"] = f"{e}. Using claude:sonnet"
    agent = Agent(desktop, first, show, lambda q: carry.recall(q, history, apps, facts, tasks), Phrases(history),
                  saying, apps.about, apps.learn, aside=aside, draw=bridge.draw.emit,
                  screens=lambda: desktop.monitors() or overlay.named, lessons=lessons, setting=lambda text: setting(text, False))
    agent.lost = lost
    agent.sequences = lambda: kept("sequences.json")
    reporter = Reporter(quiet, lambda prompt, text: [] if silence.on else planner.once(keys.settings()["model"], prompt, text), report,
                        rules, lambda of, age: watcher.still(of, age), lambda: kept("reports.json"), waiting)
    watcher = agent.watcher = Watcher(reporter.put, file=lambda: kept("watches.json"))
    watched = lambda *_: bridge.watches.emit([*watcher.labels(), *(w.label for w in agent.lives)])
    agent.watching = watcher.changed = watched
    tasks = agent.tasks = Tasks(lambda rows, why: (bridge.tasks.emit(rows, why), tasks_changed(rows)), lambda: kept("task-list.json"))
    watcher.forgotten = lambda watches: (reporter.forget(watches), tasks.unwatched(watches))
    watcher.unsaid = reporter.unwatched
    watcher.happened = tasks.heard
    agent.recollection, agent.recent = recollection, carry.Exchanges(history)
    agent.rules, agent.reports, agent.fit = rules, reporter, lambda: fit()
    def working(on):
        try:
            speech.tell("working" if on else "idle")
        except (OSError, ValueError):
            pass  # the speech worker exited, and the command worker must keep running

    agent.working = working
    agent.talking = lambda: voice.speaking or voice.hold or held.holds(agent.question) or time.monotonic() - st["talking"] < 1
    scheduler = agent.scheduler = schedule.Scheduler(begin, reporter.put, lambda: (bridge.schedules.emit(scheduler.entries()), awake()),
                                                     scripting=scripting)
    scheduler.forgotten = reporter.unscheduled
    speech, voice, ear = Speech(on_speech, conf["wait"]), Voice(on_voice), Interruption()
    gate, lesson = whose.Gate(), whose.Lesson(speech.tell, bridge.lesson.emit, learned)
    speech.voice, speech.name = conf["only_me"] and whose.enrolled(), names.own

    def speak_and_hear():
        if speech.voice and not prepare.speaker_ready():
            threading.Thread(target=tell_voices, daemon=True).start()
        if conf["voice"]:
            voice.warm()
        if conf["wake"]:
            hear(True)

    def set_up():
        """The first start: the speech libraries and the voice. Typed requests work meanwhile, with subtitles."""
        try:
            prepare.run(lambda text: show("idle", text))
        except Exception as e:
            st["no_speech"] = str(e)
            return no_speech(e, show, bridge.quiet.emit)
        st["speech"] = True
        speak_and_hear()
        if conf["listen_at_start"]:
            listen(True)

    st["speech"] = prepare.ready()
    desk.register_shortcut(desktop, "Start or stop listening", in_turn(toggle))

    earlier = history.last(SHOWN)
    pill, subtitles = Pill(app, COLORS, desktop.follow_pointer), Subtitles(app)
    bridge.subtitle.connect(subtitles.change)
    overlay = Overlay(app)
    bridge.draw.connect(overlay.apply)
    button = HeldButton(app, button_screen)
    bridge.held.connect(button.change)
    agent.screen_changed = lambda: bridge.held.emit(len(held))
    button.clicked.connect(in_turn(lambda: say_held(True)))
    window = Window(COLORS, run(typed), in_turn(ears), run(use), run(setting), conf, run(clear_history), run(unwatch),
                    run(scheduler.remove), run(preview), models=planner.available, tasks=run(change_tasks), accounts=run(accounts),
                    pairing=in_turn(pairing))
    window.restore(earlier)
    tray = Tray(window, in_turn(ears), app.quit, COLORS, run(setting))
    for part in (pill, window, tray):
        bridge.status.connect(part.change)
    bridge.quiet.connect(window.change)
    bridge.watches.connect(window.watching)
    bridge.schedules.connect(window.scheduled)
    bridge.tasks.connect(window.tasks.show_tasks)
    bridge.said.connect(window.said)
    bridge.cleared.connect(window.chat.clear)
    bridge.window.connect(window.bring_up)
    bridge.ready.connect(splash.got)
    bridge.status.connect(splash.change)
    bridge.setting.connect(window.set_option)
    bridge.setting.connect(dress.set_option)
    bridge.setting.connect(tray.set_option)
    bridge.lesson.connect(window.lesson)
    bridge.accounts.connect(window.account)
    bridge.phone.connect(window.phone)
    bridge.recognition.connect(window.recognition.update_device)
    window.recognition.retry.clicked.connect(lambda: run(retry_gpu)())
    if st["speech"]:
        speak_and_hear()                   # connect the device indicator before the first worker event
    st["monitors"] = [s.name() for s in app.screens()]      # read on Qt's thread, for the phone's settings
    bridge.setting.connect(lambda name, value: st["phone"] and st["phone"].setting(name, value))
    agent.waits = (lambda plain: lambda: (600, 600) if st["phone"] and st["phone"].is_paired and (
        st["phone_last"] or st["phone"].connected or time.monotonic() - st["local"] > AWAY) else plain())(agent.waits)
    agent.waits = (lambda plain: lambda: held.patience(agent.question, plain()))(agent.waits)

    def unasked():
        held.drop(lambda i: i.question is not None and i.question is not agent.question)     # whatever ended it, it is not asked any more
        if st["phone"]:
            st["phone"].no_question()
    agent.unasked = unasked
    run(start_phone)()
    run(accounts)()
    if st.get("problem"):
        show("error", st["problem"])
    tasks.check(watcher.list)
    watcher.start()
    reporter.start()
    scheduler.start()
    run(work_through)()
    run(take_turns)()
    fit()
    started.set()
    if not st["speech"]:
        run(set_up)()
    elif st["stopped"]:
        show("stopped", STOPPED)
    elif conf["listen_at_start"]:
        splash.wait_for("ears", *(["voice"] if conf["voice"] else []))
        QtCore.QTimer.singleShot(60000, splash.done)        # the first time, speech recognition is downloaded: type meanwhile
        run(listen)(True)
    elif conf["wake"]:
        show("resting", "")
    if splash.need is None:
        splash.done()                       # it does not listen now: it is ready
    if a.window and splash.isVisible():
        splash.closed.connect(window.bring_up)
    elif a.window:
        window.bring_up()

    def tick():
        if st.get("quit"):                  # Qt must be told from its own thread
            return app.quit()
        now = time.monotonic()
        if len(held) and button_screen() is None and not st.get("checking_media"):
            st["checking_media"] = True
            run(check_media)()
        if not voice.unheard:
            st["waiting"] = now
        elif now - st.get("waiting", now) > 15:     # a television or a song, not the user
            carry_on()
        if st["reply"] and not voice.speaking:
            st["reply"] = False
            if st["on"]:
                st["heard"] = max(st["heard"], now - SLEEP_AFTER + REPLY_WITHIN)
            elif st["speech"] and not st["paused"] and not st["stopped"]:       # resting: it hears when it is called anyway
                run(listen)(True, True)
        if st["brief"] and not st["ready"]:
            st["heard"] = now               # speech recognition is still loading
        if silence.on and pill.isVisible() and not agent.job and not agent.question and now - st["used"] > 8:
            pill.hide()                     # others may see the screen
        if facts.due() and not (agent.job or agent.acting or silence.on or noting.locked()):
            facts.new = 0
            run(note_down)()
        due = sleep_due(now, st, conf["sleep"] and not silence.on, bool(voice.speaking or agent.job or agent.acting or agent.lives or agent.news or st.get("working")))
        if due == "warn":
            st["warned"] = st["heard"]
            pill.change("idle", f"Going to sleep in {WARN} seconds. Say {names.phrase() if names.only else 'anything'} to keep me listening")
        if due == "sleep":
            wake = f"Say “{names.phrase()}” or press {shortcut}" if conf["wake"] else f"Press {shortcut}"
            run(listen)(False, False, "" if st["brief"] else f"Stopped listening after {SLEEP_AFTER // 60} quiet minutes. {wake}")
        elif not st["on"] and not agent.job and not agent.acting and not agent.question:
            if personality.due() and now - st["used"] > 20:
                personality.new = 0
                run(grow)()
            if pill.isVisible() and now - st["used"] > 8:
                pill.hide()
            if desktop.connected and now - st["used"] > 60 and not (agent.lives or agent.news):
                desktop.close()             # typed requests must not leave the screen shared

    timer = QtCore.QTimer()
    timer.timeout.connect(tick)
    timer.start(500)                        # also lets Python see Ctrl+C
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    print(f"{READY} Press {shortcut} and talk.", flush=True)
    app.exec()
    pill.hide()
    button.hide()
    desktop.follow_pointer(None)
    desktop.watch_pointer(False)
    desktop.close()
    if conf["desktop"]:
        try:
            desktop.move_to("")
        except Exception as e:              # for example, a document there is not saved
            print(e, flush=True)
            desktop.notify(str(e))
    agent.planner.close()
    for p in list(schedule.RUNNING):
        schedule.stop(p)
    for worker in (speech.p, voice.p):
        if worker:
            worker.kill()
    sys.stdout.flush()
    os._exit(0)
