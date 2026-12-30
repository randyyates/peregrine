"""What Peregrine would say while the user watches a video: it waits here, and a button on its desktop blinks for as long as anything
does. The user pauses the video and clicks it, and hears all of it, once. See HeldButton in gui.py for the button."""
import json, threading, time
from collections import namedtuple

NOTE = "[While the user watches a video, the app holds back what you say, and shows a blinking button on your desktop by itself. They hear it " \
       "when they click that. This is how their rules on speaking during a video are kept: say what you have to say as usual. Draw no button " \
       "yourself, and leave their video as it is unless they ask.]\n"
PASSING = ("Yes?", "I'm listening.")        # only of use at that moment: never said later
# job: the request it belongs to, or None. question: what the agent waits on, if it asks for approval. reply: the microphone opens after it
Item = namedtuple("Item", "text state job question at reply")


class Held:
    """changed(n) is told how many wait, whenever that changes, in the right order; it must not call back."""
    def __init__(self, changed=lambda n: None, clock=time.monotonic):
        self.changed, self.clock = changed, clock
        self.lock, self.items = threading.RLock(), []
        self.waited = None, 0.0             # the last question that was heard late, and by how many seconds

    def __len__(self):
        return len(self.items)

    def add(self, text, state="say", job=None, question=None):
        with self.lock:
            self.items.append(Item(text, state, job, question, self.clock(), False))
            self.changed(len(self.items))

    def follows(self, job):
        """Something of the same request waits: what comes after it waits too, or the user would hear the end first."""
        with self.lock:
            return job is not None and any(i.job is job for i in self.items)

    def reply(self, text):
        """The microphone is to open after this. False if it does not wait here."""
        with self.lock:
            if not self.items or self.items[-1].text != text:
                return False
            self.items[-1] = self.items[-1]._replace(reply=True)
            return True

    def take(self):
        """All that waits, to be said now: whoever comes second gets nothing."""
        with self.lock:
            items, self.items = self.items, []
            for i in items:
                if i.question is not None:
                    self.waited = i.question, self.clock() - i.at
            if items:
                self.changed(0)
            return items

    def drop(self, fits=lambda item: True):
        """Those will not be said any more. Returns their texts."""
        with self.lock:
            gone = [i for i in self.items if fits(i)]
            self.items = [i for i in self.items if not fits(i)]
            if gone:
                self.changed(len(self.items))
            return [i.text for i in gone]

    def holds(self, question):
        """The user has not heard that question yet."""
        with self.lock:
            return question is not None and any(i.question is question for i in self.items)

    def patience(self, question, waits):
        """How long a question waits for its answer, as Agent.waits has it: the time before the user could hear it does not count."""
        with self.lock:
            if self.holds(question):
                return float("inf"), float("inf")
            silence, most = waits
            return silence, most + (self.waited[1] if question is not None and self.waited[0] is question else 0)

    def note(self):
        """For the model: what the user has not heard."""
        with self.lock:
            texts = [i.text for i in self.items]
        return f"The user is or was watching a video, so this waits until they click the button, and they have not heard it yet: " \
               f"{json.dumps(texts, ensure_ascii=False)}. They will: do not repeat it unless they ask" if texts else ""
