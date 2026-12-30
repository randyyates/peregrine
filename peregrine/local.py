"""Understanding, on this computer alone, that a resting Peregrine is being called back. Uses Ollama if it is there."""
import json, os, urllib.request
from . import names

URL, MODEL = "http://127.0.0.1:11434/api/chat", os.environ.get("PEREGRINE_LOCAL", "qwen3:14b")
RULES = """Peregrine is a voice assistant on a computer. It is resting: the user told it to stop listening for a while. A microphone in the room hears many things: people talking to each other, phone calls, television, the user thinking aloud. Decide whether this one utterance is the user telling Peregrine, in whatever words, to come back, wake up or listen again, or calling on it for help now.
Answer "yes" only if it makes sense as words to a resting assistant. Talk to or about other people, places, plans, media or chores is "no". Telling it to keep resting is "no".
Examples: "okay, break's over" yes. "you can come back now" yes. "I need you again" yes. "Perry, you around?" yes. "Mom, are you around?" no. "he came back yesterday" no. "I have to get up at six" no. "open the window" no. "we should listen to that" no. "rest some more" no."""


def rules():
    """RULES, for an assistant that has a name of its own."""
    return RULES if not names.own else RULES.replace("Perry, you", f"{names.own}, you").replace("Mom, are", "Peregrine, are") + \
        f' The assistant\'s name is {names.own}. Others like it are in earshot: calling one by any other name, "Peregrine" included, is "no".'


def _ask(messages, timeout):
    body = {"model": MODEL, "stream": False, "think": False, "keep_alive": "10m", "messages": messages,
            "options": {"temperature": 0, "num_predict": 3, "num_ctx": 1024}}
    with urllib.request.urlopen(urllib.request.Request(URL, json.dumps(body).encode()), timeout=timeout) as r:
        return json.load(r).get("message", {}).get("content", "")


def warm():
    """Load the model before it is needed. False: there is none, so only the plain phrases work."""
    try:
        _ask([], 120)
        return True
    except (OSError, ValueError):
        return False


def called_back(text):
    try:
        answer = _ask([{"role": "system", "content": rules()}, {"role": "user", "content": f'Utterance: "{text}"\nyes or no?'}], 20)
    except (OSError, ValueError):
        return False
    return answer.strip().lower().startswith("yes")
