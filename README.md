<img src="assets/peregrine.svg" width="128" alt="">

# Peregrine

A voice assistant that uses your Linux desktop. Say what you want, and it looks at the screen, clicks, types, opens apps and
tells you what it found. It answers aloud, with subtitles, and you can talk over it at any time.

It is young, made for KDE Plasma on Wayland, and used so far on one kind of computer (see [Requirements](#requirements)).
It is inspired by the publicly documented behaviour of OpenAI Skydive and by Freefall, and contains no code from either.

## What it can do
- **Use the computer:** open and switch between apps, click, type, scroll, drag and press shortcuts, one step after another.
- **Answer questions** about what is on the screen, or anything else the model knows.
- **Point things out:** ask "where is…?" or "show me how…", and it draws on the screen to show you: rings, arrows, highlighted
  or spotlit areas, freehand strokes, ticks and crosses, numbered steps, rippling pings and short labels, in six colours and
  five brushes (solid, dashed, dotted, marker, glow). It draws on every monitor you share with it, and a small sign (drag it
  anywhere) says which. Clicks and keys go straight through the marks to the windows below. They fade away after 20
  seconds; say "clear the marks" to take them away sooner.
- **Teach:** "teach me derivatives on the right monitor". It puts up a board where you choose, as with sharing a screen in a
  video call: both monitors, one of them, or a window ("use the Firefox window as the board"). On it, it writes, draws
  diagrams of boxes and arrows, and plots formulas, while it talks you through the subject; it can also show things in the
  apps on your computer, putting the board aside meanwhile. Say "put the board aside", "bring the board back" or "close
  the board". For each subject it writes a teaching guide (how to teach it, in what order, the usual mistakes, how to check
  you have it) into your Obsidian vault, under `Peregrine/Teaching`, and follows it from then on. Edit the guide, and it
  teaches your way.
- **Do simple things at once:** "scroll down", "new tab" or "open Firefox" never go to a model.
- **Hold a conversation:** it waits through short pauses, talks on through murmurs such as "mm-hm", falls silent when you cut
  in, and then picks up at the word where it stopped.
- **Go on at once:** between steps it watches the window it works in, and continues as soon as that has come to rest. The model
  gets the next screenshot at the first moment of rest, and a new one if the window changes again before its answer is used. It clicks only where the
  screen still looks as it did in the screenshot. What moves on the other monitor does not hold it up. (On a Mac it still goes by the whole screen, and waits for fixed times.)
- **See clearly:** each screenshot shows the monitor you are using, at its real size with the newer Claude models. To read small
  text such as a terminal's tab names, it looks at that part alone, enlarged, and can click on what it sees there.
- **Watch movement:** asked to ("watch how he walks"), it records up to 10 seconds of the screen, ten pictures a second, and
  describes what changed.
- **Know how much it remembers:** ask "how full is your memory?", and it says how much it carries with a request. Everything else is
  in its vault, which does not fill up. Ask it to start afresh, and it puts the exchanges it still carries aside, all but the last.
- **Wait for something on the screen:** "tell me when this page has loaded", "click Continue when the download finishes". It
  watches the screen itself, at no cost, and shows the model only what changed. You can go on talking to it meanwhile, and it tells you
  or acts at the next pause. "Stop watching" ends it, and so does "stop" when nothing else is going on, or the button in the window. So
  does switching Peregrine off, to a pause or to silent mode. Until the watch is over, Peregrine goes on listening and sees the screen.
- **Keep an eye on things:** ask it to tell you when a Claude Code session, a build or Nova Control needs you. It then rests with the
  microphone off, and speaks up by itself.
- **Keep a task list:** name several things in one breath, and each goes onto a list in its window with its state: waiting, in progress,
  with Claude or another agent, needs you, or done. Peregrine works through them one by one, also after a restart. See
  [The task list](#the-task-list).
- **Do things later, on its own:** "in an hour, …", "tomorrow at 9, …", "every weekday at 8, …". It carries the task out
  without you there, then tells you how it went. A task that needs no screen (files, commands, the web) becomes a script that runs
  in the background, even while the screen is locked, and the computer stays awake while anything is scheduled. See
  [Scheduled tasks](#scheduled-tasks).
- **Remember:** everything goes into [its vault](#the-vault). With each request it carries only your rules, a small index and the last few
  exchanges, and looks up on your computer what else in the vault bears on what you say. If that leaves something open, it searches the
  vault itself. It also keeps the key facts and decisions, keeps notes on how your apps work, and gets used to how you talk.
- **Ask first** before it sends, buys, deletes or posts something.

## Requirements
- KDE Plasma 6 on Wayland, with PipeWire. It relies on KDE's own window manager and shortcuts, so other desktops will not work.
- An NVIDIA GPU with about 4 GB of free memory. There is a slower fallback to the processor, little tested.
- A microphone, English speech and a US keyboard layout.
- [uv](https://docs.astral.sh/uv/), about 4 GB of disk space for the libraries and 2 GB for the speech models.
- Ubuntu or Debian, for the package; elsewhere, run it from this folder (see [Installation](#installation)).
- The [`claude` command](https://code.claude.com/docs), signed in. The installer checks for it, even if you then choose another model.

Developed on Ubuntu 26.04 with Plasma 6.6. Other distributions need the same packages under their own names.

## Installation
Peregrine comes as a Debian package. Build it from this folder, then install it:

    git clone https://github.com/randyyates/peregrine.git
    cd peregrine
    packaging/build-deb.sh                     # prints the path: dist/peregrine_VERSION_all.deb
    sudo apt install ./dist/peregrine_*_all.deb

apt installs the system packages it needs (PyGObject, PySide6, GStreamer with PipeWire, the KDE desktop portal). You need
two commands of your own as well: [`claude`](https://code.claude.com/docs), signed in, and [uv](https://docs.astral.sh/uv/).

Then open **Peregrine** from the app menu. The first time, it sets up speech for you: the speech libraries (about 4 GB,
in `~/.local/share/peregrine/venv`) and the voice (about 350 MB). The window shows each step; typed requests work meanwhile.
To do it in a terminal instead, run `peregrine --setup`. Then, the first time you talk to it, it downloads the speech
recognition model (about 1.6 GB), and KDE asks you to share a screen and allow control of the mouse and keyboard. Choose the
monitor it should work on.

To update, build and install the new package the same way; the speech setup is kept. `sudo apt remove peregrine` removes the
program; what is yours stays in `~/.local/share/peregrine`.

**For development,** run it from this folder instead: set up `.venv` here (the checkout uses its own), and put it in the menu
as "Peregrine (development)", with the command `peregrine-dev` (`./install.sh --remove` undoes it):

    uv venv --python 3.13 --system-site-packages .venv
    uv pip install --python .venv/bin/python faster-whisper kokoro-onnx nvidia-cublas-cu12 nvidia-cudnn-cu12 \
        nvidia-cuda-runtime-cu12 nvidia-cufft-cu12
    uv pip uninstall --python .venv/bin/python onnxruntime
    uv pip install --reinstall --python .venv/bin/python onnxruntime-gpu
    ./install.sh

For the iPhone app it also needs the system's packages python3-websockets (13 or later), python3-cryptography and python3-segno, and
`ffmpeg` for its voice there.

The packaged and the development Peregrine share your settings, vault and tasks. Only one can run at a time: quit one
(`peregrine --quit` or `peregrine-dev --quit`) before you start the other.

### On a Mac (early)
You need a Mac with macOS 14 or later, Apple's command line tools (`xcode-select --install`), [`uv`](https://docs.astral.sh/uv/) and the `claude` command, signed in. From this folder:

    ./install-mac.sh
    peregrine "open Safari"

It also puts Peregrine.app into ~/Applications, so you can open it from Launchpad or Spotlight. The app starts the code in this
folder, so after a `git pull` it runs the new version; run `./install-mac.sh` again only if the pull changed it.

The first time you ask for something, macOS asks for Screen Recording, Accessibility and the Microphone. Switch on **Peregrine** in
each, then quit it (`peregrine --quit`) and open it again. The permissions belong to Peregrine.app, also when you start it with the
`peregrine` command, and stay until `./install-mac.sh` says that the app is new. (`peregrine --serve` is the exception: it runs in
your terminal, with the terminal's permissions.) If an earlier version made you allow `python3.13`, you can take that out of the lists.

Option+Space takes the place of Meta+Space. It works on the main display.

The first start sets up speech, as on Linux: about 1.5 GB for the libraries and the voice, and 1.5 GB for the recognition model
when you first talk to it. Both run on the Mac itself and take about 3 GB of memory. An Intel Mac gets a smaller recognition model
(about 500 MB), which runs on its main processor: it is slower and mishears more. If it hears itself through the Mac's own
speakers, use headphones. `./install-mac.sh --remove` undoes the installation, but keeps the speech setup.

## How to use it
Open Peregrine from the app menu, press **Meta+Space** and talk. You can also type in its window, or use a terminal:

    peregrine                   open the window
    peregrine "request"         do one thing and wait for it
    peregrine --listen          start or stop listening, like Meta+Space (not while it is switched Off)
    peregrine --stop            stop the current task
    peregrine --quit            shut it down
    peregrine --setup           set up speech now, in the terminal
    peregrine --version
    peregrine --help            everything else

- **Stop it** by saying "stop", "cancel" or "hold on", correcting the current action, pressing Meta+Space or moving your mouse.
- **Have it shut up** in any words, such as "be quiet", "stop talking", "stop listening" or "silent mode": it says "Shutting up, sir",
  nothing else, and is quiet. A click or a key silences it without a word.
- **Have it speak faster or slower:** "speak faster", "talk a bit slower", "you're speaking too fast", "speak at your normal speed". While it
  talks, "faster" or "slow down" is enough: it goes on from where you cut in, at the new speed. This lasts until you change it again.
- **When it asks for approval,** answer in your own words: "just do it" and "leave it" count as much as yes and no. If it
  cannot tell, it asks once more. It says in plain words what will happen; the window also shows the command itself. A yes to something
  risky counts only once the question has begun. You have 30 seconds from when it has finished speaking. A yes to what it has just
  offered or told you ("say the word and I'll merge it") counts as well, and it does not ask again.
- **To stop it listening,** use the three buttons at the top of the window, or the menu of its icon. The coloured one shows the state:
  - **Listen** (green): it listens.
  - **Pause** (yellow): it stops, and your voice starts it again: say "Hey Peregrine" or "start listening". "Stop listening", in any words,
    does the same as this button. The microphone stays open, and what it hears stays on this computer. With [Ollama](https://ollama.com) and its
    model `qwen3:14b` (about 9 GB of GPU memory), you can also ask it back in other words.
  - **Off** (red): the microphone is closed. Nothing you say starts it again, and neither do Meta+Space, a report or a restart: only a click on
    Listen or Pause does. Use it when two computers hear you and only one should answer. What you type, and scheduled tasks, still work.

  No button is coloured while it is silent, or when it does not listen and only Meta+Space or a click starts it, such as after two quiet
  minutes with `wake` off.
- **For a call,** say "silent mode", or tick **Silent mode** on the settings page (⚙ in the window) or the menu of its icon. Peregrine goes on listening, but says and
  does nothing until you call it: "Hey Peregrine, which date did they say?" It answers in writing, then is silent again. To approve
  something, say its name too: "Peregrine, yes". Scheduled tasks wait, and reports are only shown. "Silent mode off" or Meta+Space ends it.
- **During video playback or microphone recording**, Peregrine queues speech. When it works on one screen or its own desktop,
  **Click to hear me** blinks on the left edge of that screen. Click it to hear everything waiting, once.
  Across the whole desktop there is no button. You hear the queue when you pause or speak to Peregrine.
  Changing the view moves or hides the button immediately. "Stop", "be quiet", silent mode, Pause and Off discard queued speech.
  Approval questions wait until you hear them.
  Video detection uses KDE media controls on Linux. Something with an album, or a player for
  sound only, counts as music. A song or a podcast in a browser that names no album looks like a video.
- **To have it keep watch,** say for example "tell me when Claude is done in my project", "let me know when the cmake build ends" or
  "keep an eye on Nova". It waits for a pause to report. If you must answer something, the microphone opens for 15 seconds. During a
  call, or with Do Not Disturb on, it sends a notification instead. The window lists what it watches, with a button to stop. A watch ends
  with its report, unless you ask to hear of it every time, and after a day at the latest.
- **To have it do something later,** say when: "in twenty minutes, check whether the download has finished", "every weekday at
  8, sum up the weather". Say that it may go ahead without asking if the task must send, buy or delete something; it asks you once
  to confirm that. "What have you got planned?" lists the tasks, and you can cancel one by voice or in the window. See
  [Scheduled tasks](#scheduled-tasks).
- **To give it a rule,** say how it should behave from now on: "make a rule: one thing at a time", "never open a second tab for the
  same site". It saves the rule for good and says what it saved. "What are my rules?", "change the first rule to ..." and "drop the
  rule about tabs" work too. See [Rules](#rules).
- **The pill at the top** slides out of the way when your pointer comes near it, and back when that has gone.
- **While it records the screen,** the pill is red.

## The task list
What you give Peregrine to do goes onto its list as it hears it. Questions, remarks and what takes a single step, such as opening an
app, are served at once, without the list. What you say always comes first; when all is quiet again, it goes on with the next task by itself.
- **See it** in the window: the ☰ button, "show me the task list" and "hide the task list" show or hide it, and that lasts. The number
  on the button is how many are open. The arrows move a task, ✕ takes it off, and "Clear done" removes the finished ones, which
  otherwise go after a day.
- **Change it** in your own words: "drop the third one", "do the dentist first", "the train is done".
- **Handed to Claude,** a task follows its session: it is ticked off when the session finishes, and turns to "needs you" when that asks
  something. For Codex and others, tell Peregrine how it went.
- **When a task cannot go on without you,** or fails, it says "needs you" and why, and the next one begins. It is not tried again by itself.
- **After "stop",** or when you take over the mouse, the list is paused: say "go on with the list" or press "Go on". After a restart, or
  when Peregrine had stopped listening, it goes on once you have said something.
- Being on the list approves nothing: Peregrine asks before it sends, buys or deletes, as always.

## Settings
Change them on the settings page (⚙ in the window) or with `peregrine --set NAME=VALUE`:

| Name | Values | Normally |
|---|---|---|
| `voice` | `on`, `off`: speak aloud | `on` |
| `subtitles` | `on`, `off` | `on` |
| `listen_at_start` | `on`, `off` ("Start listening when Peregrine opens" in the window): listen as soon as Peregrine opens. A splash screen shows from the start until it can hear you and speak | `on` |
| `wake` | `on`, `off`: wake on "Hey Peregrine"; keeps the microphone open | `off` |
| `history` | `on`, `off`: save conversations and learn from them | `on` |
| `lock` | `on`, `off` ("Screen lock" in the window): let the screen lock when idle while Peregrine runs. While a task is scheduled it never locks | `on` |
| `sleep` | `on`, `off` ("Stop listening after 2 quiet minutes" in the window): stop listening after two minutes without speech, with a warning 10 seconds before. `off` keeps it listening until you turn this on again. Say "keep listening" or "you can stop listening by yourself" to switch it | `on` |
| `wait` | 300 to 3000 ("Wait after you stop talking" in the window): milliseconds of silence that end what you say. After half a sentence it waits 600 ms longer; after "yes", "no" or "stop", no more than 650 | 1100 |
| `effort` | `low`, `medium`, `high`, `xhigh`, `max` ("Effort" next to the model in the window): how much the model thinks before it acts. Higher is slower and uses more of your plan. It is for what you ask; side work such as wording reports stays at `low`. A model without a level uses the nearest it has | `low` |
| `name` | any name, up to 30 characters ("Name" on the settings page), or nothing: what this Peregrine is called, and what wakes it. See [A name of its own](#a-name-of-its-own) | |
| `name_only` | `on`, `off` ("Answer only when called by name" in the window): ignore all speech that does not call it by its name. See [below](#answering-only-when-called-by-name) | `off` |
| `voice_name` | ("Voice" on the settings page, where you can hear each one first) a [Kokoro voice](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) whose name starts with `a` (American) or `b` (British) | `bm_george` |
| `voice_speed` | 0.5 to 2 ("Speaking speed" in the window), or `faster`, `slower`, `a bit faster`, `much slower`, `fastest`, `slowest`, `normal`: how fast Peregrine speaks. The voice keeps its pitch. See below for changing it by voice | 1.25 |
| `theme` | `system`, `light`, `dark` ("Theme" in the window): how Peregrine's window looks. `system` is as the rest of your computer, and changes with it. Or say "switch your theme to dark", "make your window light" or "make your window follow the system" | `system` |
| `task_list` | `on`, `off` (the ☰ button in the window): show the task list above the conversation | `on` |
| `only_me` | `on`, `off` ("Act only on my voice" in the window): ignore other voices. It works once Peregrine knows yours: see below | `off` |
| `voice_match` | `relaxed`, `normal`, `strict` ("Match" in the window): how sure Peregrine must be that it is your voice | `normal` |
| `desktop` | `shared`, or the name of a monitor such as `DP-3` ("Where Peregrine works" in the window): see below | `shared` |

Change the shortcut in KDE's System Settings. Peregrine follows the default microphone.

### A name of its own
If you run Peregrine on several computers, give each a name on its settings page, or with `peregrine --set name=Ada`. It is saved on that
computer only, takes effect at once, and has nothing to do with the voice. The window shows it, and Peregrine gives it when you ask who it is.

- **The name takes the place of "Peregrine"** in all that wakes it: after a pause, asleep with `wake` on, and in silent mode. "Hey Ada" and
  "Ada" alone work; "Hey Peregrine" and the names of the others no longer do. While it listens, it leaves alone what you ask another by name.
- **"Hey Ada" is the surer way.** The name alone counts only by itself, or at the start of what you say, before a pause or a request: "Ada,
  what's next?", "Ada open Slack". "I talked to Ada" and "Ada said no" do not wake it. "Ada, Dana is here", said to a person, does.
- **After "Hey", names that sound the same or nearly so also count,** as speech recognition may write them. So pick names for your computers
  that do not sound alike. Short names and everyday words work too, but the settings page warns that they are easily misheard or said by chance.

### Answering only when called by name
With several Peregrines in one room, give each a name of its own and tick **Answer only when called by name** on its settings page (or
`peregrine --set name_only=on`). It is off until you do. That Peregrine then acts on speech only if it calls it:

- **At the start** of what you say or of a sentence ("Ada, open Slack", "Hey Ada, what's next?"), **or at the end** after a pause ("What time is
  it, Ada?"). After "Ada" alone it says "Yes?", and your next remark is for it.
- **Everything else is ignored**, also what you add after its reply, a yes or no to its question, and "stop": say "Ada, yes" and "Ada, stop".
  Meta+Space and your mouse stop it as before. What it ignores is not shown or saved, and not sent anywhere, with the exception below.
- **"All of you", "you guys", "everybody, ..."** call every Peregrine that hears it, without a name, and each answers for itself. "All of you, stop" and other
  plain commands work at once. As you may be talking to people, for anything else your model judges who is meant, by what was said in the room in the last
  two minutes (12 remarks at most). Only then are those sent to it. If it cannot tell, it stays quiet.
- **A mention is not a call.** "George, what do you think of Ada?" is for George, also when the name comes last. While you talk with George, until
  45 seconds pass without a remark, Ada answers only if you begin a sentence with its name, say "Stop, Ada", or answer its question.
- What you type, or say in the iPhone app, needs no name. `sleep` still counts: turn it off, or `wake` on, so that it hears its name after two
  quiet minutes.

**Models** are named `vendor:model`. Pick one on the settings page or with `peregrine --use claude:opus`. It must accept images.
The settings page lists every model your accounts can use, fetched each time the list opens: your subscription's, as Claude
Code's `/model` picker shows them, then each vendor with a key, and Ollama or LM Studio when they run.

- `claude:opus` (the default: the newest Opus), `claude:sonnet`, `claude:fable`, `claude:haiku`, or a version such as `claude:claude-opus-5-5`: your Claude subscription, through the `claude` command
- `chatgpt:gpt-6.3-astra` and the other models of your ChatGPT plan: press **Continue with ChatGPT** on the settings page, or run
  `peregrine --sign-in`, and allow it in the browser. Requests count towards your plan's limits, which
  [ChatGPT's settings](https://chatgpt.com/settings/usage) show. Peregrine never sees your password; the tokens stay in the desktop keyring (on a
  Mac in a file that only you can read). "Sign out of ChatGPT", or `peregrine --sign-out`, ends it. What you say and pictures of your screen then go
  to OpenAI, whose rules on training apply to your plan
- `openai:gpt-6.3-astra`: the same through an API key, billed by use. Enter it on the settings page or with `peregrine --set-key openai`
- `anthropic:`, `openai:`, `gemini:`, `openrouter:`, `xai:`, `groq:`, `mistral:`, `deepseek:`: an API key, saved in the desktop
  keyring with `peregrine --set-key VENDOR` or read from the vendor's usual environment variable
- `ollama:`: models on this computer or through Ollama Cloud, filtered to those that report both image input and text completion. The settings page uses Ollama's own model metadata; vision support alone does not guarantee reliable desktop control
- `lmstudio:`: models on this computer
- `custom:`: an OpenAI-compatible server at the address in `PEREGRINE_CUSTOM_URL`

`peregrine --models VENDOR` lists what a vendor offers. Daily use so far has been with the `claude` command; the API vendors are
tested mainly against a stand-in server. Speech recognition, Peregrine's voice and talking over it stay on this computer, whichever model you pick.
Work handed to Claude Code still needs the `claude` command.

## Rules
Your rules are kept in `Rules.md` in [the vault](#the-vault), one a line, until you change or drop them; you may edit the note as well.
It always carries all of them, and so do scheduled tasks and the model that words a report nobody asked for.
You can have any number of rules within **3,000 estimated tokens combined**, up to 300 characters per rule.
Peregrine counts the numbered list, including line breaks, at three UTF-8 bytes per token, rounding the total up.
Actual counts vary by model. Dates and report limits stored separately in the note do not count.
Peregrine shows usage after each change. If a change would push you over budget, it tells you by how much and leaves the note
untouched. If your existing note is already over budget, all rules still apply. You can drop or shorten rules to make room.

- **Rules win.** Where the words of a scheduled task differ from a rule, the rule counts. When a rule or a task changes, and at the
  start, Peregrine compares all tasks with the rules, changes what conflicts and tells you in a sentence. The words from before are
  kept in the log, and a task never gains an approval that way.
- **A rule can approve** what it names, if it says so itself ("clean up finished worktrees without asking"): that and nothing wider,
  as your model judges it. Buying, paying, sending and posting always need your own yes.
- **They are for Peregrine.** A prompt that it types for Claude Code or Codex holds only the work itself, without your rules. The
  scripts it has written for tasks are written by them.

A rule on how many things to tell you at a time also sets a number (`1 at a time` at the end of its line), and Peregrine's own reports
keep to it whatever the model does:

- Each report covers that many things, starting with what needs your answer. You also hear a brief preview of each remaining
  notification, including the project, outcome, problem and any decision needed when those details are available. Each is previewed once.
- The next one waits until you have replied and 30 seconds have passed without talk, or until you ask for it ("next"). After "stop" or
  "shh" it waits until you ask, or talk about something else. If you say nothing, nothing more is said; the window shows how many wait.
- What is no longer true when its turn comes, such as a pull request merged meanwhile, is left out. Newer news of the same session or
  task takes the place of older. What waits is kept when Peregrine restarts.
- Nothing is told twice. News that you heard already, also when Peregrine told you in answer to something else, is dropped when its turn
  comes: your model compares the two. Ask if you want to hear something again.
- "Clear the reports" empties the line without reading it out; "drop the one about the garden" takes out that one. When you stop a watch or
  cancel a scheduled task, its waiting reports go too.

Without such a rule, everything that has happened is joined into one report.

## Scheduled tasks
Ask for something to be done later and Peregrine schedules it, says when, and lists it on the settings page with a **Cancel** button. Ask
"what have you got planned?" to hear the list, or tell it to cancel one.

- **When.** In a while ("in 20 minutes", "in 1 hour 30"), at a time ("at 18:30", "tomorrow at 9", "on Friday at 9", a date), or
  again and again ("every 2 hours", "every day at 8", "every weekday at 8", "every Monday and Thursday at 18:30"), at most every
  5 minutes. Times are this computer's local time. Up to 30 tasks.
- **On the screen or in the background.** A task that needs no screen runs in the background, in your home folder: by its script,
  or else through Claude Code. Others use the screen like any request: they wait until nobody is talking to Peregrine, and if you
  move the mouse or speak, the task gives way and tries again 10 minutes later. A task cannot schedule further tasks, and can cancel only itself.
- **Scripts.** A background task becomes a script as soon as it is set: Claude Code writes one, or reuses one that fits, and tests
  it. Each run then just runs that command, and a model only puts what it printed into a sentence. The scripts are kept in
  `~/.local/share/peregrine/scripts/`, listed in its `INDEX.md`, and read keys from the desktop keyring, never from the script.
  While writing one, Claude Code may only create and edit files in that folder and run scripts from it. A script for a task
  without full approval leaves out anything that needs approval, except what one of your rules says to do without asking; one for a fully approved task has a `--dry-run` option, and is
  tested only with it. A task that needs judgement or the screen keeps its words instead. The window marks tasks that run by a
  script. If a script fails, a task that changes nothing is done by
  Claude Code that time, and the script is written anew; a fully approved task is not run a second time.
- **Approval.** Unless you say so, a task does nothing that would need your approval (sending, buying, deleting, a risky
  command), except what one of your rules approves: it stops there and tells you what is waiting. If you say it may go ahead without asking, Peregrine asks you once to
  confirm that; then the task never waits, and a background task runs Claude Code with all permission checks off.
- **Late runs.** A task that could not run on time (Peregrine was closed, the screen was locked, you were busy with it) runs as
  soon as it can, up to 6 hours late. After that it is skipped, and Peregrine tells you. A run that has begun is never begun
  again, even if Peregrine closes during it.
- **Staying awake.** While any task is scheduled or running, the computer does not go to sleep or hibernate by itself, and the
  screen does not lock. Peregrine must be running for tasks to happen.
- **Reports** are spoken when nobody is talking, like those of what it keeps an eye on; during a call or with Do Not Disturb on,
  they come as a notification. If something is waiting for your approval, the microphone opens for your answer. What a task says
  on the way is shown in the window but not spoken. A background run may take up to 30 minutes, a script 10.
- Tasks are kept in `~/.local/state/peregrine/schedule.json`. "Clear history…" leaves them in place.

## Speech recognition on CPU or GPU

Once speech recognition starts, the bottom of the window shows **CPU** or **GPU**. Hover over it for the model and precision.
If recognition falls back to the CPU, choose **Switch to GPU** to try again immediately. You can keep speaking while the model
loads. The window confirms the switch or explains why it failed. On NVIDIA systems Peregrine also retries automatically
during quiet periods. The button stays hidden on systems configured only for CPU recognition.

## Acting only on your voice
Peregrine can ignore everyone but you: other people, videos and its own voice from the loudspeakers. On the settings page press
"Teach it my voice…" and read the six sentences it shows, where it is quiet and on the microphone you normally use. This turns
"Act only on my voice" on. The same button teaches it again, for example after changing the microphone. Turn the switch off to have
it listen to everyone.

Every piece of speech is compared with your voice while it is being transcribed. Other voices then pass in silence: they start
nothing and interrupt nothing. In silent mode what others say is still kept as background for ten minutes, but only you can call Peregrine.
A borderline match counts if you say "Peregrine" or "stop". If it misses you, set "Match" to "Relaxed" or teach it again; if others
get through, set it to "Strict". This is a convenience, not a lock: a similar voice or a recording of you can pass, and very short words
from others sometimes do.

## A desktop of its own
Normally Peregrine works on your desktop, with your mouse and keyboard. With two monitors you can give it a desktop of its own
instead (Linux only): on the settings page, under **Where Peregrine works**, pick the left or the right monitor. A second KDE
Plasma session then fills that monitor. Peregrine has its own mouse, keyboard and clipboard there, and you keep yours on the
other. It still hears you, speaks and shows its window on your desktop.

- **The first time,** KDE asks there whether Peregrine may see and control that desktop. Move your mouse onto the monitor and
  approve it. KDE remembers it.
- **Passwords:** Peregrine calls you. Move your mouse onto its monitor, click the field and type it in yourself. While it acts,
  moving your mouse there stops it, as on a shared desktop, except while [the button for held-back speech](#how-to-use-it) blinks there. Requests for the administrator's password are meant to open on your own desktop.
- **Browsers** have profiles of their own there: sign in once. Its password wallet is its own too, so yours stays closed to it.
- **An app that allows one copy,** such as Slack or VS Code, opens its window on your desktop if it is already open there.
- **What you copy** on one desktop cannot be pasted on the other. Peregrine's drawings and board show on its monitor, but are not in
  the pictures it sees.
- **Going back,** or quitting Peregrine, asks the windows there to close. If one has something unsaved, that desktop stays open.
- If your only mouse is unplugged, KWin can end that desktop, with what was not saved in it. Peregrine starts a new one when it needs it.

Its files are in `~/.local/share/peregrine/desktop`. Other settings and files of your apps are the same on both desktops.

## The iPhone app
A companion app lets you talk to your Peregrines from your iPhone, from anywhere: to one of them, or to all of them together in one
conversation, where each reply is marked with who said it. It is a project of its own (peregrine-phone), with a small relay on your
own AWS account. Nothing on your computer accepts connections: Peregrine connects out to the relay.

**You need a relay of your own.** There is no shared or public one: the author's relay is personal, and its address and key are not
given out. Using the app takes a relay in your own AWS account, with a key you make yourself, and the app built with your own Apple
developer account. peregrine-phone is not public yet, so for now only the author can use this. All your computers can use the same
relay and key. Keep the key secret: whoever has it can use your relay at your cost.

To pair your iPhone, press **Pair iPhone…** on the settings page (⚙ in the window). The first time it asks for the relay's address and
key, and tries them with the relay before it saves them; then it shows a code to scan with the app, which works once, for 10 minutes. The phone sees this Peregrine under the name it has
there. **Relay…**, beside it, sets, checks or changes the address and the key by themselves. The key is hidden as you type it, kept in
the system's keyring and never shown again. The settings page also shows which iPhone is paired, and **Remove…** cuts it off. The same from a terminal:

    peregrine --phone relay URL          # once: the relay's address; it asks for its key
    peregrine --phone pair               # shows a code for the app to scan; it works once, for 10 minutes
    peregrine --phone push KEY_ID TEAM_ID AuthKey.p8     # optional: notifications for questions and reports
    peregrine --phone status | unpair    # what it is paired with; cut the phone off

Each Peregrine has one phone: pairing again replaces it. A paired phone can do what you can do by talking to Peregrine, so run
`pair` yourself, in your own terminal, and `unpair` on each computer if the phone is lost. While a phone is paired the computer does
not go to sleep, so that it can be reached. While you talk to it from the phone, Peregrine does not speak aloud at the computer,
and a question waits up to 10 minutes for your answer. The app reads its messages to you in the voice that this Peregrine has here
(on Linux this takes `ffmpeg`; without it, in a voice of the iPhone). It also shows the task list of each computer, and marks what needs you. While it works through the task list for you from the phone, the screen does
not lock.

## Privacy
- **Sound stays on your computer.** Speech is recognised and spoken there. The one exception is the iPhone app: see below.
- **Your voice profile**, if you make one, is a list of 256 numbers in `~/.local/share/peregrine/voice-profile.json` that only you can
  read. It is compared on your computer and never sent; the sentences you read are not saved. Delete the file to remove it.
- **Your words and your screen go to the model you chose** (Anthropic, unless you change it): each request sends its text and a
  screenshot of the monitor in use, then one more per step, or up to 30 small pictures if you asked it to watch something or to
  wait for something on the screen. With a
  model on your own computer they stay there.
- **What it keeps an eye on** is checked on your computer: the status files of Claude Code, Nova Control's local pages (set
  `PEREGRINE_NOVA` if they are not at port 8790) and the list of your programs. Only when something has happened does the end of that
  session's last message, Nova's text or the last lines of the build's log go to the model, to be put into a sentence.
- **The vault** goes to that model only in part. With each request: your rules, its notes on how you talk, the names of your notes and apps
  with a line on each app, the last eight exchanges, and the few lines from earlier talks, key facts and notes that bear on what you say.
  Beside that, what it looks up, and the new conversation when it updates its key facts and its notes on how you talk. The search for those lines
  runs on your computer, and passes over whatever mentions a password or code.
- **Recordings of the screen** are never written to disk.
- **The microphone** closes after two minutes without speech, unless `sleep` is off, `wake` is on or it is paused, and at once when you click **Off**. What it hears then, before you
  call it, is neither saved nor sent. In silent mode the last ten minutes are kept in memory, and go to your model with your request when you
  call Peregrine. With loudspeakers that includes what others in the call said.
- **API keys** are kept in the desktop keyring, never in this folder.
- **The iPhone app**: what you say there is turned into text on the phone, and the text goes through your relay on AWS to the
  Peregrine you talk to, encrypted from end to end: the relay sees only when the phone and a computer are connected and how much
  they send, never what. When the app reads aloud, this computer makes the sound of Peregrine's voice and sends it the same way,
  encrypted like the text; what its microphone hears is never sent. The task list goes the same way, and the phone keeps the last one,
  to show it when this computer cannot be reached (not if `history` is off here). In a conversation with several Peregrines, each one is also told, through the phone, what the others
  were told and said. Notifications go from your computer to Apple, and say only which computer has a question or news, never its
  words. The pairing keys are in the keyring here and in the phone's keychain, on that phone only.
- **Scheduled tasks** send their text and screenshots to your model like any request. Background tasks, and the writing of their
  scripts, go to Claude through the `claude` command, with whatever they read. A script runs on your computer, and only what it
  prints goes to your model, to be put into a sentence.

## The vault
Conversations and notes are kept in `~/.local/share/peregrine/vault`, a folder of plain text notes that you can open as a
vault in [Obsidian](https://obsidian.md) ("Open folder as vault"; show hidden files to find it). Only you can read it. Set
`PEREGRINE_VAULT` to keep it elsewhere. Before version 0.1.0 it was `memory/` in this folder: move that folder there.

| In the vault | What it holds |
|---|---|
| `Sessions/` | one note per conversation |
| `Apps/` | what Peregrine has learned about using your apps and sites |
| `Rules.md` | the rules you gave it |
| `Key facts.md` | what was found out and decided lately; a request takes along the lines that bear on it |
| `Personality.md` | how you talk and how it should talk with you |
| `Ways of saying yes and no.md` | what your answers meant before, as a hint |

You may edit or delete any of it, and add notes of your own: those directly in the vault's folder are searched too, and Peregrine knows
their names. Keep the date and time at the start of the names in `Sessions`.
"Clear history…" or `peregrine --clear-history` deletes the conversations, `Key facts.md`, `Personality.md`, `Ways of saying yes and no.md` and
the search index, empties the task list, and stops everything it keeps an eye on. It keeps `Rules.md`, `Apps/`, your own notes and the scheduled tasks.

The log of the current run, `~/.local/state/peregrine/peregrine.log`, also has your words, even with `history` off.
Every start begins a new one, but first keeps the one before, in the background: in `~/peregrine-logs/peregrine-restart-<time>/`
go that log and what the system recorded in the same time about Peregrine, KWin, the screen sharing and PipeWire, with
`MANIFEST.txt` and `NOTE.txt`. Keys and tokens are taken out. The newest 20 stay. Clearing the history empties the log and
deletes those folders.

## Known limits
- Asking before risky actions depends mostly on the model. Only typed text that looks like a dangerous shell command, and
  Shift+Delete, are always held back.
- It can tell that you are in a call only if another app uses the microphone. Keeping watch needs Peregrine running; how a build ended is
  known from Linux 6.15 on, if Peregrine was running at the time.
- If the screen stops sending pictures, it opens the capture again by itself; if that fails too, it says it cannot see rather than act on an old picture.
- It sees one monitor or part of one at a time, in still pictures: at most ten a second when it watches, so very fast flicker can
  escape it. On a Mac it sees the whole main display, at the old size, for now.
- Until you teach it your voice it hears everyone: speech from a video or another person can be taken for yours. After that it can still
  miss you now and then, mostly in noise, with a single short word, or while it is talking loudly itself.
- Coughs, breaths and other noises are left out before and after speech recognition, which makes "Thank you" or "Bye" of them. A single
  word said very quietly can be left out with them.
- On Linux, speech follows the system default output, even during a sentence. Peregrine leaves the system default and other apps alone.
- Its own voice and other sound from the speakers are taken out of the microphone (Linux with PipeWire; `PEREGRINE_ECHO=off` turns this
  off). What gets through can still make it take its own voice for yours and stop. Some murmurs are misheard and stop it too.
- A pause of more than about a second can be taken for the end of a request.
- Scheduled tasks run only while Peregrine is running, and it does not start by itself when you log in. Tasks on the screen
  cannot run while you have locked it; it never unlocks it.
- A fully approved task does what it needs without asking, guided only by the model. Scripts for services that need an account,
  such as a mail service, need its key or password in the desktop keyring first; until then Claude Code does the task each time.

## Development
    /usr/bin/python3 -m unittest discover tests

What differs from one system to the next (the screen, mouse and keyboard, windows, sound, the keyring) is in
`peregrine/backends/`, one folder per system: `linux` and `mac`. `backends/contract/` says what every backend
must offer, and `tests/test_contract.py` holds each one to it. The other tests use `backends/fake`, so they run anywhere.

A test must not depend on one environment unless it is marked as specific to it. If it needs a certain system, a library that
only one system has, or a certain version of either, mark it with the reason, so that it is skipped everywhere else:

    @unittest.skipUnless(backends.detect() == "linux", "needs the Linux backend")

To try this system's backend on the real desktop (it types into a window of its own and shows a notification), quit
Peregrine and run `PEREGRINE_LIVE=1 /usr/bin/python3 -m unittest tests.test_live tests.test_contract`.

Background tasks and scripts are tested against a stand-in for the `claude` command. The app uses the system's Python; speech recognition and the voice run as separate programs in `.venv` (the package's in `~/.local/share/peregrine/venv`).
`peregrine/paths.py` says where everything is. Bump `VERSION` for every change that is packaged. How long it waits before
replying is the `wait` setting; `peregrine/actions.py` decides when it waits less or more (`QUICK`, `LONGER`). The log shows, for
each request, the silence that ended it and how long after you stopped talking the reply came and the voice began.

## Licence
[MIT](LICENSE). The speech models and libraries that the installation downloads have licences of their own. The model that tells voices apart is
[WeSpeaker's ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM), under CC BY 4.0.
