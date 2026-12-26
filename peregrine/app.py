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
subscription), anthropic:claude-sonnet-5-5, openai:ID, gemini:ID, ollama:ID.
  peregrine --models openai           list what a vendor offers
  peregrine --set-key openai          save its API key in [[keyring]]
  peregrine --use openai:ID           the agents' model, now and from now on

  peregrine --set voice=off           also subtitles=on|off, wake=on|off ("Hey Peregrine"),
                                      listen_at_start=on|off (listen as soon as Peregrine opens),
                                      history=on|off (save conversations),
                                      lock=on|off (whether the screen may lock while Peregrine runs),
                                      sleep=on|off (stop listening after 2 minutes of quiet; off: keep listening),
                                      wait=1100 (milliseconds of silence that end what you say, 300 to 3000),
                                      effort=low (or medium, high, xhigh, max: how much an agent thinks in a job),
                                      front_effort=low (the same for the one that hears you),
                                      panel=on|off, panel_place="top left" (the live view: a corner, and maybe a monitor),
                                      quieten=on|off (mute other sound while it speaks),
                                      pattern=crew (equal agents) or pair (one talks, others work; from the next start),
                                      talk_model=claude:haiku, talk_effort=low (the agent that talks, with pattern=pair),
                                      workers=5 (1 to 10: how many jobs may run at once, each with an agent),
                                      voice_name=bm_george, voice_speed=1.25

Ask it to do something later ("in an hour, ...", "every weekday at 8, ...") and it does so on its own. While a
task is scheduled, the computer does not sleep and the screen does not lock.
"""
import argparse, getpass, json, os, re, signal, subprocess, sys, threading, time
from . import actions, backends, keys, local, logs, paths, planner, prepare, schedule, sight
from .backends import contract
from .history import SHOWN, Apps, History, Personality, Phrases
from .journal import SECRETS, Masked
from .lessons import Lessons
from .rules import Rules
from .silence import Silence, wish
from .watcher import Reporter, Watcher
from .voice import NAME, SAMPLE, Hush, Interruption, Voice, events, murmur, phantom, stops, switch, without_echo, woken

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.expanduser("~/.local/state/peregrine/peregrine.log")
READY = "Peregrine is ready."               # in the log once it has started
START = 15                                  # seconds that this may take
SLEEP_AFTER = 120                           # seconds without speech until the microphone closes
REPLY_WITHIN = 15                           # the same, when it opened by itself for an answer to a report
WARN = 10                                   # seconds of warning on the pill before it stops listening
COLORS = {"off": "#7d8597", "listening": "#3ddc84", "hearing": "#3ddc84", "thinking": "#ffb02e", "acting": "#4c9aff",
          "recording": "#ff2d2d", "say": "#c58bff", "confirm": "#ff5c5c", "held": "#ff5c5c", "error": "#ff5c5c", "idle": "#3ddc84",
          "silent": "#7d8597"}

SILENT = "Silent. Say “Hey Peregrine” when you need me"

class Speech:
    """The speech worker. It starts on first use: it takes about 2 GB of GPU memory."""
    def __init__(self, on_event, wait=None):
        self.on_event, self.p, self.wait = on_event, None, wait      # wait: ms of silence that end a request

    def start(self):
        if self.p and self.p.poll() is None:
            return
        py = paths.PYTHON
        self.p = subprocess.Popen([py, "-u", f"{ROOT}/peregrine/stt_worker.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env={**os.environ, **backends.load("audio").worker_env(py)})
        threading.Thread(target=self._read, args=(self.p,), daemon=True).start()
        if self.wait:
            self.tell(f"wait {self.wait}")

    def _read(self, p):
        for line in p.stdout:
            for e in events(line):
                self.on_event(e)
        self.on_event({"ev": "died"})

    def listen(self, on):
        if on:
            self.start()
        self.tell("on" if on else "off")

    def tell(self, word):
        if self.p and self.p.poll() is None:
            self.p.stdin.write(word + "\n")
            self.p.stdin.flush()


def parse_setting(text):
    name, _, value = text.partition("=")
    kind = type(keys.DEFAULTS.get(name))
    if name == "model" or name not in keys.DEFAULTS:
        raise ValueError("Settings: voice, subtitles, listen_at_start, wake, history, lock, sleep, wait, effort, talk_model, talk_effort, workers, voice_name, voice_speed, "
                         "pattern, front_effort, panel, panel_place, quieten")
    if name == "talk_model":
        planner.split(value)
    if name == "pattern" and value not in ("crew", "pair"):
        raise ValueError("pattern is crew (equal agents) or pair (one talks, others work)")
    if name in ("effort", "talk_effort", "front_effort") and value not in keys.EFFORTS:
        raise ValueError(f"{name} is one of: {', '.join(keys.EFFORTS)}")
    if kind is bool:
        if value not in ("on", "off"):
            raise ValueError(f"{name} is on or off")
        return name, value == "on"
    if name == "workers":
        if not value.isdigit() or not 1 <= int(value) <= keys.MOST_WORKERS:
            raise ValueError(f"workers is how many jobs may run at once, from 1 to {keys.MOST_WORKERS}")
        return name, int(value)
    if kind is int:
        if not value.isdigit() or not 300 <= int(value) <= 3000:
            raise ValueError(f"{name} is in milliseconds, from 300 to 3000")
        return name, int(value)
    if kind is float:
        if not 0.5 <= float(value) <= 2:
            raise ValueError(f"{name} is between 0.5 and 2")
        return name, float(value)
    return name, value


# ---- the terminal side ----
def start_in_background(link, *flags):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    logs.set_aside(LOG)                     # the run before's log, kept in ~/peregrine-logs in the background
    if os.path.exists(LOG):
        os.unlink(LOG)                      # apps it launched earlier may still write to the old one
    with os.fdopen(os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "w") as log:
        p = subprocess.Popen([f"{ROOT}/run-peregrine", "--serve", *flags], stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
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
    sys.stdout, sys.stderr = Masked(Stamped(sys.stdout)), Masked(Stamped(sys.stderr))
    desk = backends.load("desktop")
    shortcut = words()["shortcut"]
    app = desk.application()                # before Qt is loaded here: a backend may have to prepare for that
    from PySide6 import QtCore, QtWidgets
    from .board import scale_for
    from .crew import Crew, Member
    from .duo import Talker, Worker
    from .gui import Overlay, Panel, Pill, panel_spot, Subtitles, Tray, Window, icon
    app.setApplicationName("peregrine")
    app.setApplicationDisplayName(f"Peregrine {paths.version()}")     # Qt adds it to titles that do not end in it
    app.setWindowIcon(icon())
    app.setQuitOnLastWindowClosed(False)

    class Bridge(QtCore.QObject):           # carries events from other threads to Qt's
        status = QtCore.Signal(str, str)
        said = QtCore.Signal(str)
        window = QtCore.Signal()
        hears = QtCore.Signal()
        subtitle = QtCore.Signal(str, bool)
        quiet = QtCore.Signal(str, str)
        watches = QtCore.Signal(list)
        schedules = QtCore.Signal(list)
        setting = QtCore.Signal(str, object)
        cleared = QtCore.Signal()
        rows = QtCore.Signal(object)        # what the live view shows: see crew.Crew.overview
        monitor = QtCore.Signal(str)        # the one with the window in use
        draw = QtCore.Signal(object)        # a mark on the screen, or "clear": see Overlay

    bridge, st = Bridge(), {"on": False, "paused": False, "ready": False, "open": False, "heard": time.monotonic(), "used": time.monotonic(),
                                "talking": 0.0,         # when the microphone last picked up a voice
                                "typed": False,         # the last request, not spoken
                                "brief": False, "reply": False}     # listening for an answer to a report only; about to
    conf, silence = keys.settings(), Silence()
    history = History(conf["history"])
    personality, apps, rules = Personality(history), Apps(history), Rules(history)
    lessons = Lessons(lambda prompt, text: planner.once(keys.settings()["model"], prompt, text))
    planner.Planner.talk_note = staticmethod(lambda: personality.note() + history.note())
    planner.Planner.note = staticmethod(lambda: personality.note() + apps.note() + lessons.note() + history.note())
    run = lambda f: (lambda *x: threading.Thread(target=f, args=x, daemon=True).start())

    def show(state, text):
        if state == "pause":                # the model understood that it should stop listening
            return run(pause)()
        if state == "silent-mode":
            return run(silent)(text == "on")
        if state == "hush":
            return voice.stop()
        if state == "continue":
            return None if voice.hold else carry_on()
        if state == "idle" and agent.working():
            st["idle"] = text               # shown when all of the request is over, if nothing was said
            return None
        if state == "finished":
            if agent.working() or agent.job:
                return None
            if st.get("idle"):
                show("idle", st.pop("idle"))
        if state in ("say", "confirm", "idle"):
            st["idle"] = ""
        if state in ("say", "confirm", "said", "error") and not getattr(agent.journal.told, "by", False):
            agent._note(state, text)        # said by the app itself, or to it
        spoken, text = text, SECRETS.hide(text)
        if state != "finished":
            print(f"[{state}] {text}", flush=True)
        try:
            history.add(state, text)
            personality.new += state == "said"
        except OSError as e:                # a full disk must not stop the assistant
            print(f"history not saved: {e}", flush=True)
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
                if st["on"] and time.monotonic() - st["talking"] < 0.4:
                    voice.wait()            # never start while the user is talking
                    agent.told = ""
                voice.say(spoken, conf["voice_name"], conf["voice_speed"], quick=state == "say")
                speech.tell("partials")     # so that the user can cut in
            elif conf["subtitles"] and not (silence.on and st["typed"]):
                bridge.subtitle.emit(text, False)
        elif state == "thinking":
            if aloud():
                voice.wake()

    def aloud():
        return conf["voice"] and st["speech"] and not silence.on

    def on_voice(e):
        if e["ev"] == "start" and "made" in e:
            print(f"voice: first sound made in {e['made']} ms, then waited {e['waited']} ms for the sound to open", flush=True)
        if e["ev"] == "start" and st.get("voiced"):
            print(f"voice began {(time.monotonic() - st.pop('voiced')) * 1000:.0f} ms after you stopped talking", flush=True)
        if e["ev"] == "start" and conf["subtitles"]:
            bridge.subtitle.emit(e["text"], True)
        elif e["ev"] == "done":
            ear.forget()                    # what it made of this reply says nothing about the next
            speech.tell("whole")
            bridge.subtitle.emit("", False)
        elif e["ev"] == "error":
            show("error", e["text"])

    def carry_on():
        rest = voice.rest()
        if rest and aloud():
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

    def sample():
        """Another voice was chosen: let it be heard. What Peregrine is saying goes on in it; otherwise it says a few words."""
        if aloud() and not voice.hold:
            voice.say(unsaid() or SAMPLE, conf["voice_name"], conf["voice_speed"])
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
        """For the model: what the user has heard of its last reply, if they did not hear all of it."""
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

    def setting(text):
        if text in ("silent=on", "silent=off"):         # for now only: never saved
            return silent(text == "silent=on")
        try:
            name, value = parse_setting(text)
            if name == "panel_place":
                panel_spot(value, overlay.named)
        except ValueError as e:
            return show("error", str(e))
        conf.update(keys.save(**{name: value}))
        if name == "history":
            history.on = value
        if name == "voice" and st["speech"]:
            voice.warm() if value else voice.stop()
        if name == "voice_name":
            sample()
        if name == "wake" and not st["on"] and st["speech"]:
            speech.listen(value or st["paused"])
        if name == "lock":
            awake()
        if name == "sleep":
            st["heard"] = time.monotonic()  # either way, the two minutes start again from now
        if name == "workers":
            agent._start_next()             # there may be room now
        if name == "panel_place":
            conf.update(keys.save(panel=True))
            bridge.setting.emit("panel", True)
        if name == "pattern":
            show("idle", "The agents work that way from the next start")
        if name == "front_effort" and equal:
            agent.fresh()
            show("idle", f"Reasoning effort while you speak: {value}")
        if name == "wait":
            speech.wait = value
            speech.tell(f"wait {value}")
        if name == "effort" and change_model("work", conf["model"], value):
            show("idle", f"Reasoning effort for the work: {value}")
        if name == "talk_effort" and not equal and change_model("talk", conf["talk_model"], value):
            show("idle", f"Reasoning effort for talking: {value}")
        if name == "talk_model" and not equal and change_model("talk", value, conf["talk_effort"]):
            show("idle", f"Talking with {value}")
        bridge.setting.emit(name, value)

    def clear_history():
        agent.stop("")
        watcher.forget()
        reporter.clear()
        history.clear()
        logs.forget()                       # the logs kept from runs before have them too
        if os.path.exists(LOG):
            os.truncate(LOG, 0)             # it has the words too
        personality.new, voice.cut, agent.lines, agent.works = 0, None, [], []
        agent.missed.clear()
        agent.journal.clear()
        agent.fresh()                       # the models forget as well
        if not equal:
            with agent.planner.lock:
                agent.planner.close()
            agent.planner.warm()
        bridge.cleared.emit()
        show("idle", "History cleared")

    def grow():
        try:
            if personality.grow(lambda prompt, text: planner.once(keys.settings()["model"], prompt, text)):
                agent.planner.tell(personality.note())
                print("personality updated", flush=True)
        except Exception as e:              # it can wait until after the next conversation
            print(f"personality not updated: {e}", flush=True)

    def change_model(role, spec, effort):
        try:
            old = new = planner.make(spec, None, effort, "crew" if equal else role)      # or this says why it cannot be used
        except Exception as e:
            return show("error", str(e))
        if role == "work":                  # new jobs get it; those that run go on as they are
            crew.update(spec=spec, effort=effort)
            agent.fresh()
        else:
            old, agent.planner = agent.planner, new

        def close():
            with old.lock:                  # let a running turn finish
                old.close()
        run(close)()
        return True

    def use(spec):
        if change_model("work", spec, conf["effort"]):
            conf.update(keys.save(model=spec))
            show("idle", f"Working with {spec}")

    def toggle():
        if voice.speaking:
            reporter.hush()
            return voice.stop()
        if agent.on_screen() or agent.question:
            return agent.stop("Stopped")
        if silence.on:
            return silent(False)
        listen(not st["on"])

    def pause():
        """Ignore everything but what ends this: "Hey Peregrine" if wake is on, a phrase, or being asked back in other words.
        The microphone stays open; nothing leaves this machine."""
        if not st["on"]:
            return                          # a typed request: the microphone is closed already
        loud()
        st.update(on=False, paused=True)    # first, so that nothing said meanwhile counts
        show("say", "I'll rest, then. Just ask when you want me back.")
        show("off", "Resting. Ask me back, or say “start listening”")
        if not local.warm():
            show("off", "Resting. Say “Hey Peregrine” or “start listening”" if conf["wake"] else "Resting. Say “start listening”")

    def loud():
        """No longer silent, whatever comes instead."""
        silence.stop()
        bridge.setting.emit("silent", False)

    def silent(on):
        """Hear, but say and do nothing until called by name: for calls."""
        if not on:
            return listen(True) if silence.on else loud()
        if not st["speech"]:
            loud()
            return show("error", st.get("no_speech") or "Speech is still being set up. Type your request meanwhile")
        if not silence.on:
            agent.stop("", sides=False)
            silence.start()
            st["silent"] = time.monotonic()
            voice.stop()
            voice.release()
            st.update(on=True, paused=False, brief=False, reply=False, heard=time.monotonic())
            speech.listen(True)
        bridge.setting.emit("silent", True)
        show("silent", SILENT)

    def overhear(text):
        """Silent, and something was said."""
        if wish(text) is False:
            return silent(False)
        asked = silence.hear(text)
        if asked is None:
            return
        st["typed"] = False
        if not asked:
            return show("say", "Yes?")
        if not agent.question and (told := silence.told()):
            agent.overheard(told)
        request(asked)

    def called(text):
        """Resting, and something was said. Only this computer looks at it."""
        if local.called_back(text) and st["paused"]:
            listen(True)
            if NAME.search(text):
                return agent.final(text)
            show("said", text)
            show("say", "I'm listening.")

    def request(text, early=False):
        """Something the user said to it, or typed."""
        what = switch(text)
        if wish(text) is not None:
            show("said", text)
            return silent(wish(text))
        if not what:
            return agent.final(text, early)
        show("said", text)
        if what == "pause":
            return pause()
        if not st["on"]:
            listen(True)
        show("say", "I'm listening.")

    def quiet(pause=3):
        """A good moment to speak up unasked: nobody has talked for that many seconds."""
        now = time.monotonic()
        return not (voice.speaking or voice.hold or agent.busy() or st["reply"]) and \
            now - max(voice.ended, st["talking"]) > pause and not (st["on"] and now - st["heard"] < pause)

    def report(text, needs_answer, full=""):
        """Something that it kept an eye on has happened. full: all of it, if the text says less."""
        agent.overheard(f"You reported, about what you keep an eye on: {text}" + (f" (What you know of it: {full[:1500]})" if full else ""))
        if not silence.on and not desktop.engaged(speech.p and speech.p.pid):
            agent.told_user(text)
            show("say", text)
            st["reply"] = needs_answer      # the microphone opens when it has been said: see tick()
            return
        print(f"[reported silently] {text}", flush=True)
        try:
            history.add("say", text)
        except OSError as e:
            print(f"history not saved: {e}", flush=True)
        bridge.quiet.emit("say", text)      # the window only: others may see the screen
        desktop.notify(text)

    def aside(text):
        """What a scheduled task says: kept and shown, but not said aloud; the report at the end is."""
        print(f"[aside] {text}", flush=True)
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
            def carry_out():
                name = schedule.short(task["text"], 60)
                agent.outside[name] = time.monotonic()
                agent.journal.add("scheduled", f"a scheduled task began, by {how}: {name}")
                try:
                    finish(schedule.carry_out(task, claude_model(), rules=rules.texts()))
                finally:
                    agent.outside.pop(name, None)
                    agent.journal.add("scheduled", f"a scheduled task ended: {name}")
            run(carry_out)()
            return None
        if desktop.locked():
            return "the screen was locked"
        if not quiet():
            return "you were busy with me"
        print(f"scheduled, on the screen: {task['text']}", flush=True)
        return agent.scheduled(task, finish)

    def awake():
        """No sleep while anything is scheduled; no screen lock then either, or ever if the user turned it off."""
        busy = scheduler.busy()
        desktop.hold("sleep", "Peregrine has scheduled tasks" if busy else "")
        desktop.hold("lock", "Peregrine has scheduled tasks" if busy else "" if conf["lock"] else "Screen locking is off in Peregrine")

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
            bridge.quiet.emit("idle", f"{n} report{'s' if n != 1 else ''} waiting. Say “next” to hear one" if n else "No reports waiting")

    def listen(on, brief=False, why=""):
        """brief: for an answer to a report. The screen is shared only if there is one. why: said on the pill when it stops."""
        if on and not st["speech"]:
            return show("error", st.get("no_speech") or "Speech is still being set up. Type your request meanwhile")
        if silence.on:
            loud()
        st.update(on=on, paused=False, brief=brief, reply=False, heard=time.monotonic())
        speech.listen(on or conf["wake"])
        voice.release()
        if not on:
            agent.stop("", sides=False)     # what needs no screen goes on
            show("off", why)
            return desktop.close()          # no screen sharing while asleep
        show("listening", "Listening" if st["ready"] else "Loading speech recognition…")
        if not brief:
            run(connect)()
            if equal:
                run(agent.wake)()           # what waited for this goes on

    def connect():
        try:
            desktop.connect()
        except Exception as e:
            show("error", str(e))

    def on_speech(e):
        kind, text = e["ev"], e.get("text") or ""
        if kind == "ready":
            st["ready"] = True
            return
        if kind == "open":
            if not st["open"] and st["on"]:
                show("silent", SILENT) if silence.on else show("listening", "Listening")
            st["open"] = True
            return bridge.hears.emit()
        if kind == "died":                  # for example, another program took the GPU's memory
            st["ready"] = st["open"] = False
            if voice.hold:
                carry_on()
            show("error", "Speech recognition stopped. Starting it again")
            time.sleep(3)
            if st["on"] or st["paused"] or conf["wake"]:
                st["heard"] = time.monotonic()
                speech.listen(True)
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
        if silence.on:                      # nothing is planned ahead, printed or saved
            if kind == "final" and text and not phantom(text):
                overhear(text)
            return
        own = voice.recent(e.get("since", 0)) if kind in ("partial", "maybe", "final") else ""
        if kind == "partial":               # only while Peregrine is talking
            if not voice.speaking:
                ear.forget()
            elif st["on"] and ear.check(text, own):
                cut_in(text)
            elif not st["on"]:              # asleep or resting: the room may talk, but "stop" still works
                st["stops"] = st.get("stops", 0) + 1 if stops(text, own) else 0
                if st["stops"] == 2:
                    voice.stop()
                    reporter.hush()
            return
        early = "unheard" if voice.unheard else voice.speaking or voice.hold or time.monotonic() - voice.ended < 0.8
        asking = agent.asking if agent.question else agent.offered()
        if kind in ("maybe", "final") and asking and early is True:      # cutting in on the question itself is an answer to it
            early = not (voice.answering(e["since"] + 0.5, True) or
                         voice.answers(e.get("ended", time.monotonic()), asking))
        if kind in ("maybe", "final"):
            quiet = stops(text, own) and (voice.speaking or voice.hold)
            heard, text = text, without_echo(text, own, e.get("since", 0), voice.stopped(), voice.hold, e.get("ended"))
            if kind == "final" and text != heard:   # what was taken for its own voice, to check later
                print(f"taken for its own voice: {heard!r} -> {text!r} (it said: {own!r})", flush=True)
            if quiet and not actions.STOP.fullmatch(actions.plain(text)):
                if voice.speaking:
                    cut_in(text) if st["on"] else voice.stop()
                if kind == "final":         # only the talking had to stop
                    voice.release()
                    reporter.hush()
                    agent.overheard(f"The user said: {text}")
                return
            if phantom(text):
                text = ""
            if (own or voice.hold) and murmur(text) and not voice.answering(e["since"] + 0.5, agent.question):
                if kind == "final":         # it talks on; the model learns of it with the next request
                    print(f"a murmur: {text}", flush=True)
                    if st["on"]:
                        st["heard"] = time.monotonic()      # the user is there: the two minutes start again
                        show("said", text)
                        agent.overheard(f"The user said, while you were talking: {text}")
                    if voice.hold:
                        carry_on()
                return
            if text and voice.speaking and (st["on"] or quiet):
                cut_in(text) if st["on"] else voice.stop()
            if kind == "final" and voice.hold:
                if not text:                # a noise, or its own voice after all
                    return carry_on()
                voice.release()
            if not text:
                return
        if not st["on"]:                    # asleep or resting: its name wakes it, and nothing leaves this machine
            if st["paused"] and kind == "final" and switch(text) == "resume":
                return request(text)
            rest = woken(text, st["paused"]) if kind == "final" and conf["wake"] else None
            if rest is None:
                if st["paused"] and kind == "final" and text:
                    run(called)(text)       # perhaps it was asked back in other words
                return
            listen(True)
            heard, text = text, rest
            if not text:
                show("said", heard)
                return show("say", "Yes?")
        st["heard"] = time.monotonic()
        if kind == "maybe" and (switch(text) or wish(text) is not None):
            return                          # nothing to plan
        if kind == "maybe":
            print(f"heard in {e['ms']} ms: {text}", flush=True)
            if text:
                show("hearing", text)
            if text and conf["voice"]:
                voice.wake()
            agent.maybe(text)
        elif kind == "resume":
            agent.resume()
        elif kind == "final":
            request(text, early=early)

    desk.start()
    started = threading.Event()
    later = lambda f: run(when(started, f))
    def typed(text):
        st["typed"] = True
        request(text)

    desktop = desk.Desktop({"Ask": later(typed), "Toggle": later(toggle), "Use": later(use), "Set": later(setting),
                       "Stop": later(lambda: agent.stop("Stopped")), "Window": bridge.window.emit, "ClearHistory": later(clear_history),
                       "Quit": lambda: st.update(quit=True), "takeover": later(lambda: agent.takeover())})
    try:                                    # without a model of the user's own: the Opus with the highest version
        newest = planner.newest_opus(planner.available([])[0])
        if newest:
            keys.DEFAULTS["model"] = newest
            conf = keys.settings()
    except Exception as e:
        print(f"no live model list: {e}", flush=True)
    def first(role, spec, effort, spare):
        try:
            return planner.make(spec, None, effort, role)
        except Exception as e:              # a missing key must not stop the app from opening
            st["problem"] = f"{e}. Using {spare}"
            return planner.make(spare, None, effort, role)

    find = lambda q: apps.about(q) + history.recall(q)
    equal = conf["pattern"] != "pair"       # until the next start
    crew = {"spec": conf["model"], "effort": conf["effort"]}      # what the work agents run on
    shared = {}                             # what they all have, known a little later

    def hire(screen):
        kind, role, effort = (Member, "crew", conf["front_effort"]) if equal else (Worker, "work", crew["effort"])
        worker = kind(screen, first(role, crew["spec"], effort, "claude:sonnet"), show, find, Phrases(history),
                        hints=apps.about, remember=apps.learn, aside=aside, draw=bridge.draw.emit,
                        screens=lambda: overlay.named, lessons=lessons, setting=setting)
        vars(worker).update(shared)
        return worker

    agent = Crew(desktop, hire, show, find, saying, lambda: conf["workers"], lambda: (conf["front_effort"], conf["effort"])) if equal else \
        Talker(desktop, hire, first("talk", conf["talk_model"], conf["talk_effort"], "claude:haiku"), show, find, saying,
                   lambda text, cancelled: schedule.background({"text": text, "approved": False}, claude_model(), cancelled,
                                                               rules=rules.texts(), effort=conf["effort"]),
                   lambda: conf["workers"])
    agent.lost, agent.setting = lost, setting
    agent.hold = lambda work: silence.on and work.given < st.get("silent", 0)      # what was asked for since then, by name, is answered
    reporter = Reporter(quiet, lambda prompt, text: [] if silence.on else planner.once(keys.settings()["model" if equal else "talk_model"], prompt, text), report,
                        rules, lambda of, age: watcher.still(of, age), lambda: kept("reports.json"), waiting)
    watcher = Watcher(reporter.put, bridge.watches.emit, lambda: kept("watches.json"))
    watcher.forgotten = reporter.forget
    agent.rules, agent.reports = rules, reporter
    agent.user_talking = lambda: voice.hold or time.monotonic() - st["talking"] < 0.7
    agent.talking = lambda: voice.speaking or voice.hold or time.monotonic() - st["talking"] < 1
    scheduler = schedule.Scheduler(begin, reporter.put, lambda: (bridge.schedules.emit(scheduler.entries()), awake()),
                                                     scripting=scripting)
    shared.update(watcher=watcher, rules=rules, scheduler=scheduler, talking=agent.talking, fit=lambda: fit())
    for worker in agent.crew:
        vars(worker).update(shared)
    if equal:
        agent.file = lambda: kept("tasks.json")
        agent.restore()
    speech, voice, ear = Speech(on_speech, conf["wait"]), Voice(on_voice), Interruption()
    others = Hush(voice, lambda: conf["quieten"] and aloud(), backends.load("audio"))

    def speak_and_hear():
        if conf["voice"]:
            voice.warm()
        if conf["wake"]:
            speech.listen(True)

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
    if st["speech"]:
        speak_and_hear()
    desk.register_shortcut(desktop, "Start or stop listening", run(toggle))

    earlier = history.last(SHOWN)
    pill, subtitles, panel = Pill(app, COLORS), Subtitles(app), Panel(app, conf["panel"], conf["panel_place"])
    bridge.rows.connect(panel.change)
    bridge.monitor.connect(panel.use)
    bridge.setting.connect(panel.option)

    def follow():
        """Tell the live view which monitor is in use."""
        while True:
            time.sleep(1)
            try:
                if panel.on and panel.rows and desktop.connected:
                    window = desktop.active()
                    monitor = window and sight.monitor_of(window[1:], agent.front._monitors(desktop.place()))
                    if monitor:
                        bridge.monitor.emit(monitor[0])
            except Exception as e:          # KWin may be restarting
                print(f"live view: {e!r}", flush=True)
    if equal:
        agent.view = bridge.rows.emit
        run(follow)()
    bridge.subtitle.connect(subtitles.change)
    overlay = Overlay(app)
    bridge.draw.connect(overlay.apply)
    window = Window(COLORS, run(typed), run(toggle), run(use), run(setting), conf, run(clear_history), run(watcher.forget),
                    run(scheduler.remove), run(preview), models=planner.available)
    window.restore(earlier)
    tray = Tray(window, run(toggle), app.quit, COLORS, run(setting))
    for part in (pill, window, tray):
        bridge.status.connect(part.change)
    bridge.quiet.connect(window.change)
    bridge.watches.connect(window.watching)
    bridge.schedules.connect(window.scheduled)
    bridge.said.connect(window.said)
    bridge.cleared.connect(window.chat.clear)
    bridge.window.connect(window.bring_up)
    bridge.hears.connect(window.opened)
    bridge.setting.connect(window.set_option)
    bridge.setting.connect(tray.set_option)
    if st.get("problem"):
        show("error", st["problem"])
    watcher.start()
    reporter.start()
    scheduler.start()
    fit()
    started.set()
    if not st["speech"]:
        run(set_up)()
    elif conf["listen_at_start"]:
        window.wait_for_ears()
        QtCore.QTimer.singleShot(60000, window.opened)      # the first time, speech recognition is downloaded: type meanwhile
        run(listen)(True)
    if a.window:
        window.bring_up()

    def cover():
        """Where the live view may change: that is nothing that happens on the screen."""
        if not desktop.connected or not panel.isVisible():
            desktop.covered = None
            return
        place = desktop.place()
        (x, y, w, h), _ = panel.reserved()
        k = scale_for([g[1:] for g in overlay.named], *place.get("stream", (place["origin"], place["size"]))) or 1.0
        desktop.covered = x / k, y / k, w / k, h / k

    def tick():
        if st.get("quit"):                  # Qt must be told from its own thread
            return app.quit()
        now = time.monotonic()
        cover()
        if not voice.unheard:
            st["waiting"] = now
        elif now - st.get("waiting", now) > 15:     # a television or a song, not the user
            carry_on()
        if st["reply"] and not voice.speaking:
            st["reply"] = False
            if st["on"]:
                st["heard"] = max(st["heard"], now - SLEEP_AFTER + REPLY_WITHIN)
            elif st["speech"] and not st["paused"]:     # resting: it hears when it is called anyway
                run(listen)(True, True)
        if st["brief"] and not st["ready"]:
            st["heard"] = now               # speech recognition is still loading
        if silence.on and pill.isVisible() and not agent.busy() and now - st["used"] > 8:
            pill.hide()                     # others may see the screen
        due = sleep_due(now, st, conf["sleep"] and not silence.on, bool(voice.speaking or agent.busy()))
        if due == "warn":
            st["warned"] = st["heard"]
            pill.change("idle", f"Going to sleep in {WARN} seconds. Say anything to keep me listening")
        if due == "sleep":
            wake = f"Say “Hey Peregrine” or press {shortcut}" if conf["wake"] else f"Press {shortcut}"
            run(listen)(False, False, "" if st["brief"] else f"Stopped listening after {SLEEP_AFTER // 60} quiet minutes. {wake}")
        elif not st["on"] and not agent.busy():
            if personality.due() and now - st["used"] > 20:
                personality.new = 0
                run(grow)()
            if pill.isVisible() and now - st["used"] > 8:
                pill.hide()
            if desktop.connected and now - st["used"] > 60:
                desktop.close()             # typed requests must not leave the screen shared

    timer = QtCore.QTimer()
    timer.timeout.connect(tick)
    timer.start(500)                        # also lets Python see Ctrl+C
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    print(f"{READY} Press {shortcut} and talk.", flush=True)
    app.exec()
    others.over()
    desktop.watch_pointer(False)
    desktop.close()
    agent.close()
    for p in list(schedule.RUNNING):
        schedule.stop(p)
    for worker in (speech.p, voice.p):
        if worker:
            worker.kill()
    sys.stdout.flush()
    os._exit(0)
