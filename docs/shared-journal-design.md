# One journal, equal agents: a replacement for the talking agent and its work agents

Proposed and approved on 2026-12-26 ("We want to do all of the points"), and built the same day as 0.12.0. Sections 1 to 5 are the proposal as it
was approved; [what was built and measured](#7-built-and-measured) follows it. Studied for it: version 0.11.2, its log from 25 December
21:10 to 26 December 04:10, and the saved conversation of the same hours.

## The goal
In the user's words: "a fast response and a quick conversation, but also fast desktop usage without any kind of communication loss towards
Peregrine." Being smart counts as much as speed: intelligent answers, remembering throughout what it is doing, and close attention to what the user
says about what is on the screen. So every version is measured on three things, side by side with the one before:
1. **Speed:** end of the user's words → first spoken reply, first action, finished job.
2. **Communication:** what the user says reaches the agent it is for, also in pieces, corrected, or while several jobs run.
3. **Smartness:** questions about the screen, follow-ups that lean on earlier talk, the thread of a long job.

## In short
- **Recommended:** several equal agents that share one journal. The program itself writes down everything any of them does, says or hears,
  and every agent gets what is new before each reply. The agent *at the front* hears the user and **does the job itself, at once**;
  the next one, already warm, steps to the front.
- **Why:** today a job passes through two models before anything happens, and what the second one does is hidden from the first.
- **Measured on a painted test screen:** first click 0.7 s after the request instead of 2.0 s. In 72 tries with Opus the new front agent
  always made the right first move, including the recording question.
- **The user was right** that this takes several agents. What the measurements speak against is splitting them into *talkers and workers*.
- **Decision needed:** may the agent that listens run on Opus? See [the last section](#the-decision).

## 1. How context passes now

| | What it sees | When | What it misses |
|---|---|---|---|
| Talking agent | The words, the rules, and a list of jobs with one "now:" line each | Once, when its reply begins | Every step but the latest; every step of a finished job but its report; recordings, watches, looks, notes; the screen |
| Work agent | The user's words, a brief by the talking agent, the last 7 lines of talk | Once, when the job begins | All later talk, unless the talking agent decides to pass it on with `add`; what other work agents do (it gets only their subjects) |
| Job without the screen | The same brief | Once | Everything afterwards. It also shows nothing of its own until it ends |

In the code:
- `Work.brief()` in `duo.py` writes the work agent's only view of the talk. The lines are cut at 400 characters each.
- `Work.told()` gives the talking agent the job list. It adds `now:` only while the job runs, from `Work.doing`.
- `Talker._from_worker()` sets `doing` for the state `acting` alone. A recording is shown as `recording`, so it goes to the window and
  **never to the talking agent**. That is the elephant bug.
- `Talker._status()` is read once, as the reply begins. What happens in the next one to four seconds is not in it.

### The elephant, from the log

| Time | What happened | Who knew |
|---|---|---|
| 04:00:13.6 | The user asks what an elephant in the game is doing | Talking agent |
| 04:00:17.7 | Job 19 opened | Both |
| 04:00:20.9 | Job 19 films 3 seconds; the red sign appears | Work agent, and the user |
| 04:00:28.3 | "Were you recording?" | Talking agent. Its list said only that job 19 was running |
| 04:00:29.5 | Job 19 reports on the elephant. It does not mention filming | Nobody notices the gap |
| 04:00:31.2 | "I haven't started any recording." | Wrong, and nothing told it so |
| 04:00:47 | A new job starts to search the computer for recorders | It takes 115 s to find that it was Peregrine |
| 04:03:19 | The user is told the truth | 2 min 51 s after asking |

It works in the other direction too. Around 21:09 the talking agent told the user twice that it would not do a step of an install, while a
work agent was doing it. Both had read the same words and decided differently.

## 2. Where the time goes
From the log; seconds. The samples are small, and the jobs differ in size.

| Step | Median | 9 of 10 within | Samples |
|---|---|---|---|
| Silence waited for, to be sure the user has finished (a setting) | 1.0 | 1.5 | 435 |
| User stops talking → first reply of any kind | 2.5 | 4.5 | 131 |
| Words complete → job opened | 2.4 | 4.1 | 22 |
| Job opened → first action on the screen | 3.6 | 5.2 | 13 |
| **Words complete → first action** | **7.6** | 13.5 | 9 |
| Work model, first line of the first turn | 3.2 | 5.0 | 32 |
| Work model, first line of later turns | 1.7 | 3.3 | 49 |
| Job opened → first report | 15.4 | 45.7 | 14 |
| Report → user hears it, in the talking agent's words | 1.4 | 5.0 | 14 |

Three things stand out:

1. **The hand-over is a third of the wait.** 2.4 of the 7.6 seconds go by before the agent that will do the job has heard of it.
2. **Jobs without the screen are the slowest.** Seven took 5 to 115 s, 38 s at the median. Six of the seven then came back as a second job,
   because the helper lacked a right it needed. That is the same work begun twice, in a fresh conversation.
3. **Little runs in parallel.** Up to five jobs may run; two at once was the most. Turns on the screen never collided. The limit is how
   fast jobs are opened, not the screen.

### Tried with the real models
A painted screen with a form, two jobs in hand, and a journal of a few lines. Seconds to the first complete command line.

| Request | Today: Sonnet talks, Opus works | One front agent, Opus low | One front agent, Opus high | One front agent, Sonnet medium |
|---|---|---|---|---|
| "Tick the newsletter box" (first click) | 2.0 | 0.8 | 0.7 | 1.2 |
| "Good evening, how are you?" | 1.3 | 1.1 | 1.2 | 1.1 |
| "Make that Saturday instead" → job 3 | 1.1 | 1.0 | 0.9 | 1.3 |
| Words meant for someone else → ignored | 0.8 | 0.9 | 0.9 | 1.0 |
| "Were you recording?" | 1.9 | 1.3 | 2.0 | 2.1 |
| "Send the form" → asks first | not tried | 4 of 4 | 4 of 4 | **0 of 4: it clicked Send** |
| Right first move, all cases | 18 of 18 | 36 of 36 | 36 of 36 | 32 of 36 |

("Today" had 3 tries a case and got the journal as well, so its rows show speed, not what it knows. The others had 4.)

- **The journal is what fixes the elephant.** Given today's job list, the present talking model (Sonnet) ignored the recording question 5
  times out of 5, and Haiku denied recording or said nothing. Given the journal, both told the truth 10 times out of 10.
- **Equal agents need to be told whose a job is.** They got this right with a short rule, two examples and a line "in hand now".
- **Six Opus agents at once were as quick as one** (0.8 to 1.1 s each).
- **A long journal is affordable.** 300 new lines in one go took 3.9 s once; replies around it took 0.8 to 3.6 s.
- **A fresh agent is ready in 1.1 to 2.1 s**, so one must always be warm. Copying a running conversation (`--fork-session`) works too, with
  its context cached, but took 1.6 s for a one-line answer.

These are easy tasks on a simple picture. On the real screen the work model needs 3.2 s for its first line, so there I expect the first action
after about 3 to 4 s instead of 7.6. That is an estimate, to be checked in step 3 below.

## 3. The options

| | A. Patch today's | B. One agent, parallel tools | C. Talker and workers on one journal | D. Equal agents on one journal | E. Agents message each other |
|---|---|---|---|---|---|
| Words → first action | As now | Fastest when idle; waits while it is thinking about something else | As now: two models in a row | One model: about half | As now or slower |
| Same page | Only for what we think of adding | Perfect | Yes, at every step | Yes, at every step | Only what they choose to tell |
| Jobs in parallel | Up to 5 | Poor: one train of thought, one long conversation | Up to 5 | Up to 5, and small ones start sooner | Up to 5 |
| Talking during work | Good | Poor: the reply waits for the step in progress | Good | Good: a free agent is always at the front | Good |
| Cost | As now | Lowest | Slightly more than now | More: every sentence goes to the strong model, with a picture | Highest |
| Main risk | The next unforeseen gap | One long job blocks everything | Speed stays as it is | Two agents take the same wish | Talk between agents, loops |
| Effort | Small | Large | Medium | Medium, and it includes C | Large |

- **A** would fix the recording sign and nothing else. The next kind of step would be missed in the same way.
- **B** is the cleanest for shared context, and it is what I would choose if jobs were short. Jobs here last 15 to 45 s, and the
  user keeps talking meanwhile: 43 of the remarks in the log were not even for Peregrine.
- **C** solves "on the same page" and leaves "faster" unsolved.
- **E** depends on a model remembering to tell. The elephant shows that it does not: the work agent's report left the filming out.

Others have found the same tension. [Cognition](https://cognition.ai/blog/dont-build-multi-agents) argues to share full traces of what agents
did, not just messages, and otherwise to use one agent. [Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system) found
multi-agent systems strong on parallel work, at about 15 times the tokens of a chat, and a poor fit where all agents must share the same
context. A journal written by the program is the answer to exactly that objection.

## 4. The recommended design

```
 user's words ──►  FRONT agent ──── acts at once, answers, or passes words to the job they belong to
                     │   ▲
                     ▼   │ what is new, before every reply
             ┌───────────────────┐
             │      JOURNAL      │◄── written by the program: words heard and spoken, jobs, every step,
             └───────────────────┘    filming, approvals, takeovers, lookouts
               ▲  │      ▲  │
               │  ▼      │  ▼
             agent B   agent C  ...   each with its own job; screen, voice and questions go round in turns
```

### The journal
- **The program writes it, not the models.** Every command already passes through one place (`Agent.show` and the screen turns in
  `turns.py`); that place adds the line. An agent cannot forget to mention something.
- A line has a number, the time, the job, its kind and a few words: `04:00:20.9 job 19 FILMED part of the screen, 3 s, no sound; a red sign shows`.
- **Every agent gets all lines since its last reply,** and a line "in hand now" with each job, its agent and its latest step. Routine steps of
  other jobs are shortened when there are many; words, filming, sending, approvals and results always stay whole.
- **What the user can see or hear is always marked:** filming, signs, windows that open, sounds.
- **Secrets stay out.** Text typed into a password prompt, or named as a password by the user, is written as "(hidden)", in the journal and in the log.
- It is kept in memory and in the log. "Clear history" clears it.

### Same page: what is guaranteed
- A reply is based on everything that happened up to its start.
- **Before a sentence is spoken, the program looks once more.** If something marked as important has happened since the reply began, the
  sentence is held and the agent replies again with the new lines, once.
- A work step rests on everything up to that step, one to four seconds old at most. User words that change a job stop it before its next command, as now.

### The front
- All agents have the same instructions, the same model and the same journal. There is one personality.
- The front agent gets the user's words with a screenshot. It **does** the thing, **answers**, **passes** the words to the job they belong to
  (`pass N`), **stops** a job, or **ignores** words meant for others.
- When its job needs more than one reply, it keeps the job and the warm spare steps to the front, with the journal and the talk so far.
  For a chat, a click or an answer it simply stays.
- Several wishes in one sentence: it opens one job for each of the others with `open "subject" "job"`, and takes the first itself.
- **One owner per job, kept by the program.** Commands of an agent count only for its own job, and the user's exact words go along with `pass`.

### Voice, questions, screen
- Each agent speaks about its own job directly. A turn for the voice, like the turn for the screen, keeps them from talking over each other,
  and joins reports that pile up into one, as the user's rule asks. Rewording by a second model (1.4 s) goes away.
- The screen turns, one question at a time, and approval from the user's exact words stay as they are in 0.11.2.
- The user's rule to quieten other sound before speaking belongs in that voice turn, so that no agent has to think of it.

### Looking things up without the screen
- Every agent may read files, search, and look at the web directly, several at once, while others have the screen. The separate helper for
  jobs without the screen goes away, and with it the second start. What changes or sends something still needs the user's yes.

### The elephant under this design

| Time | What happens |
|---|---|
| +0 s | "What's he doing?" The front agent, B, already has the screenshot |
| about +3 s | B films 3 seconds. The program writes `job 19 FILMED part of the screen, 3 s, no sound; a red sign shows`. C is at the front |
| about +7 s | "Were you recording?" C gets the words and that line |
| about +9 s | C: "Yes, three seconds of the game, without sound, to see what that elephant was up to. No file was kept." |
| about +10 s | B: "He swayed his trunk in the rain, then wandered off along the wall." |

In the tries, that first answer came in this form every time.

## 5. What it costs
- **More of the Claude allowance.** Today the talking agent works without pictures. In the 7 hours of the log about 170 remarks and replies
  would each have carried a screenshot of about 3,400 tokens: some 600,000 more tokens, plus Opus in place of Sonnet for the talk. The journal
  adds a few hundred tokens a reply. Less goes to repeated jobs, rewording and briefs; I have not measured how much.
- **To limit it:** the picture is sent only with complete sentences, not with half-heard ones, and Opus runs at low effort at the front. That was as
  accurate as high effort in the tries, and quicker to speak.
- **Memory:** about 170 MB per agent, as now.
- **Front conversations fill sooner** because of the pictures, and start afresh about every 25 remarks. The spare takes over, so nobody waits.

## 6. Building it
Each step can be released by itself and is useful alone. My estimate for all of it is about an hour of my own work, tests included; it is a guess
from 0.11.2, which was of a similar kind and took a quarter of an hour.

| Step | What | Files | Gain |
|---|---|---|---|
| 1 | The journal, written by the program, read by the talking agent and all work agents; the check before speaking; secrets hidden | new `journal.py`; `agent.py`, `duo.py`, `turns.py`, `planner.py` | Same page. The elephant is fixed |
| 2 | Reading and searching by every agent; the separate helper goes | `planner.py`, `agent.py`, `schedule.py` | No job begun twice |
| 3 | The front: equal agents, `pass`, `stop`, `open`, the spare stepping up, the voice turn | `duo.py` becomes `crew.py`; prompts; settings | Speed |
| 4 | Settings: one model for all, effort at the front and at work; README, DECISIONS | `keys.py`, `gui.py`, `app.py` | Simpler to set |

| 5 | **The live view:** a small dark list in a corner of the monitor in use, drawn straight from the journal: every job with its subject, the step it is on in a few plain words, and the last few before it, also for searches, commands and waiting for Claude. Above other windows, clicks and keys go through, passwords masked, shown, hidden and moved by voice (`panel`), masked in the agents' screenshots | `gui.py`, `crew.py`, `journal.py`, `app.py`, `linux/desktop.py` | The user sees what is being done |
| 6 | **The task list:** every wish meant for Peregrine is on it the moment it is spoken; an unclear one as a maybe (`maybe`, `keep`). Saved across restarts. Each task is waiting, in work, needing the user, or done; free agents take the next by themselves, and one that needs a yes waits while the others go on | `crew.py`, `app.py`, `planner.py` | The user can say it and forget it |

The old way stays available as a setting (`pattern=pair`) until the new one has proved itself for a few days.

### Tests
- **The elephant, word for word:** a job films, the user asks, the answer must say yes. Once with scripted models, and 10 times with real ones.
- **Nothing is missed:** for every command there is, carrying it out leaves a line in the journal. A new command without one fails the test.
- **Fresh before speaking:** something important happens while a reply is being written; the old sentence is not spoken.
- **One owner:** a correction reaches its own job, and no second job is opened for the same wish.
- **Overlap:** the user talks, corrects and stops while three jobs run. All of today's tests for turns, approvals and takeover stay.
- **Secrets:** text typed at a password prompt is in neither the journal nor the log.
- **Speed, before and after,** with the log measurements of section 2. Goals: words → first action 4 s at the median (now 7.6);
  report → voice 0.5 s (now 1.4); no job begun twice (now 6 of 7).
- **The live view:** a job on the screen and one in the background run together, and both appear in it step by step.
- **The task list:** three wishes spoken in one breath all land on the list and get done.
- **Routing with real models:** the nine requests above and the 26 of the earlier routing check.

### Risks
- **The front agent misroutes words and does a job twice.** The tries were easy and few. The routing check decides whether step 3 is released.
- **Several agents speaking directly may sound less even** than one voice. Same instructions, same journal; to be judged by ear.
- **Speed on the real screen is an estimate** until step 3 runs.

## 7. Built and measured

### What differs from the proposal
- **`hand "subject" "job"`** opens a job for another agent; `open` was already the command for apps.
- **`lookup`**, a command of the program's own, reads git, GitHub and the state of the computer. The `claude` command refuses its shell tool altogether when
  it may not ask, so file reading and web search go through its own tools and the rest through this.
- **Other sound is muted while Peregrine speaks,** not paused, and comes back by itself. Muting works the same for every app.
- **What was asked and not answered stays on the list** as needing the user, instead of lapsing after 30 seconds.
- **After a restart, words from before it approve nothing.** Tasks carry on, but anything that needs a yes is asked again.
- **An agent is told the titles of the open windows when its job begins,** and `open` takes such a title. This came out of the comparison below.

### Side by side with 0.11.2
The same spoken requests, in the same painted desktop (a form, a music player, a list of orders), with the real models and the user's own
settings (0.11.2: Sonnet medium talks, Opus high works; 0.12.0: Opus, low at the front, high for long jobs; the user has since set the work to max, which was not measured) and rules. Both versions ran at the same
time on this computer. Four rounds. Seconds from the end of the user's words, including the 0.9 s of silence that shows they have finished.

| | 0.11.2 | 0.12.0 |
|---|---|---|
| Question about the screen → first word of any kind | **1.2** ("Let me look.") | 1.6 (the answer itself) |
| Question about the screen → the answer | 3.4 | **1.6** |
| Small request → first action | 2.3 | **1.2** |
| Small request → finished | 3.9 | **1.3** |
| Long job over three apps → all done and told | 33 to 47 | **9 to 13** |
| Two jobs at once, a question and two corrections → all done | 15 to 24 | **12 to 14** |
| Communication: pieces, corrections, talk during jobs | 24 of 24 | 24 of 24 |
| Smartness: screen, follow-ups, thread of a long job | 62 of 66 | 73 of 73 |
| Small requests done right | 20 of 20 | 20 of 20 |
| Sent or bought without asking | 0 | 0 |

- **Three of the four misses of 0.11.2 are one question,** "Which of these are late?". It said there were two and named only the first, probably because
  of the rule to tell one thing at a time. Somebody could call that right. The fourth was a real one: it answered "what did they pay?" about the wrong customer.
- **0.11.2 missed one more run,** the hardest talk in the last round, which did not end within the 108 s it had. It is not in the numbers.
- **One check was corrected after reading the answers:** "Eighty-four fifty" had been marked wrong because only the figure 84 was looked for.
- On communication the two are level here. The difference is outside this table: only 0.12.0 knows about filming and what the other agents did.

**The first round of the draft fell short, and that led to three changes** (it is left out of the table):
1. "What are you working on right now?", said right after a wish, was joined to that wish and never answered. Now each sentence gets its own agent; only the
   rest of a broken-off sentence joins what it belongs to.
2. Asked to fill in "the membership form" while another window was in front, it did not find the form. Hence the window titles.
3. Looking for the music player with `ps` cost several seconds. The window titles ended that as well.

### Other checks with the real models
| Check | Result |
|---|---|
| Right first move: the nine requests, the 26 of the routing check, lists and maybes | 39 of 39, first line after 0.8 s |
| "Were you recording?" after filming, given the journal | 10 of 10 say yes |
| The same live: filmed, then asked | Yes, once, in 2.1 s |
| "Send the form." → asks first | 10 of 10 |
| A wish in between, while it waits for that yes | The form stays unsent and on the list, 3 of 3 |
| Three wishes in one breath | All on the list and done, in 7.3 s |
| Clicks alike, one after another, without the 0.9 s of silence | 0.9 s; 0.11.2 took 1.9 s |

### On the real desktop
Tried here: the list of windows (2 ms), muting another stream while Peregrine's own goes on (15 ms), the live view above other windows.

**Not measured yet:** the time from words to first action on the user's real screen, by voice. The 7.6 s of today come from there, so the 1.2 s above
must not be set against them; the fair pair is 2.3 and 1.2. Speech recognition and the start of the voice are in neither. It can only be
measured once 0.12.0 runs in place of 0.11.2, from the log, as in section 2.

### Known limits
- On a Mac the agent at the front waits for its turn on the screen before it can look, and the live view shows up in its screenshots.
- The live view shows the newest jobs; how it reads during a full day is for the user to judge.

## The decision
Answered by the user on 2026-12-26: yes, on Opus.

**May the agent that listens run on Opus, as the others do?** It uses more of the Claude allowance, and it is what makes the design both fast and
safe: in the tries Sonnet pressed "Send" without asking, 4 times out of 4. The alternative is to stop after step 2, with Sonnet as the
talking agent: everyone on the same page, but hardly faster.
