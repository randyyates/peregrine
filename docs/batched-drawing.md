# Batched drawing and early planning

## Drawing in an application

Start on a visible canvas with the desired brush, layer and colour selected. Opening an application,
choosing tools or exposing a hidden canvas can require separate setup turns.

For example, ask “Draw a house with a roof, a door and two windows on this canvas.”
The planner sends one line with the visible drawing bounds and named parts. Each stroke contains
alternating x and y coordinates for one continuous drag.

```json
{"canvas":[40,40,260,260],"parts":{"roof":[[100,100,150,50,200,100]],"walls":[[100,100,100,200,200,200,200,100]]}}
```

The line starts with `paint ` before the JSON. Peregrine validates the entire plan before moving.
The limits are 32 parts, 256 strokes and 2 to 24 points per stroke. Each stroke uses the local input
backend. Moving the mouse to take over or saying “stop” interrupts the job. On Linux, Peregrine checks
the active window and samples the next path for unexpected changes, allowing previously drawn ink
and cursor movement. The Mac backend checks window identity and bounds.

After the canvas settles, the same model gets the result once. It can accept it with `done`, return
additional strokes for all parts in one `fix` line, or explain why it is blocked. Correction strokes
must stay within the original bounds. Erasing, undoing, switching tools and checking the corrections
again are outside this protocol. A stopped job can leave a partial drawing.

## Local shortcuts and routing

- “Page up and then zoom in three times” runs locally.
- “Save sequence reading as page down then zoom in twice” creates a named sequence.
  Use “Run sequence reading” or “Forget sequence reading”. Saved sequences require history,
  live in the private history folder and are removed by clearing history.
- Each sequence allows up to five navigation phrases and ten actions. Peregrine validates the
  saved text again on each use. It can navigate pages or tabs, scroll and zoom.
- With a fast model configured, short independent questions and requests such as “Move the pointer
  to the search field” use small prompts. The locator can only return one move. Uncertainty,
  invalid output or a stale target sends the task back to the full planner.

## What happens while you speak

CUDA recognition takes a provisional snapshot every 1.8 seconds of sustained speech for up to
12 seconds. A decode taking over 320 ms suspends this extra work for 30 seconds. CPU fallback
skips it. The normal endpoint and final transcription still decide what was said.

During active listening, eligible self-contained questions or pointer requests can send provisional
words and, for a visual request, a screenshot to the configured fast model. The speaker, echo,
silence, enrollment and pause checks apply first. Only one such early request is allowed per
utterance. A revision can cost an extra model call. No response or input is released before
the final words match. A changed target requires a fresh plan.

On Linux the local screenshot cache holds one view in memory. Peregrine starts preparing it
while speech, streamed commands or screen settling are in progress. Each foreground capture checks
the current stream and view. Identical pixels can reuse the JPEG while the current frame is used
for input checks. Within one model conversation an unchanged screenshot can be referenced again.

## Measurements on 28 December 2026

Three Sonnet runs per version using a synthetic 640 × 480 canvas and the same 24 requested
strokes. The timer runs from submitting the text through the review. The model was live.
The canvas rendered strokes in memory and simulated a 120 ms settle. All nine runs produced
the requested coordinates exactly. The review required no corrections in these runs.

| Version | Seconds per run | Median | Model requests |
| --- | --- | ---: | ---: |
| 0.24.2 at 176ee87 | 7.641, 8.781, 8.507 | 8.507 s | 4 |
| Phase 1 | 4.765, 5.335, 4.995 | 4.995 s | 2 |
| Phase 2 | 5.193, 4.987, 5.036 | 5.036 s | 2 |

Batching saved 3.512 seconds at the phase 1 median. The 41 ms difference between phases
is smaller than run-to-run variation. An independent GIMP smoke test in a private virtual
display used scripted strokes, XTest input and window captures. Two groups of five took
0.547 s and one additional correction took 0.065 s locally. Those times exclude inference.

Six paired synthetic voice clips were paced through the real voice detector and CUDA Whisper
large-v3-turbo on an RTX 3090. Each pair used the same audio, alternating the order of the two
workers. An isolated agent received the transcript events with a fixed 1.5 s planner delay and
a 900 ms silence setting. Times run from the detector's end of speech to the first reply or
pointer dispatch, excluding synthesis and playback.

| Request | Phase 1 | Phase 2 |
| --- | ---: | ---: |
| Move to the search field | 1.810 s | 1.807 s |
| Portugal and its currency | 1.804 s | 1.807 s |
| Capital of the United Kingdom | 1.807 s | 1.809 s |
| Meaning of photosynthesis | 1.807 s | 1.403 s |
| Capital of France | 1.807 s | 1.607 s |
| Capital of Portugal | 1.807 s | 1.303 s |
| Mean | 1.807 s | 1.623 s |
| Median | 1.807 s | 1.707 s |

Three prefixes matched. One initially said “United States” and was discarded before it could
answer. The other two had no eligible early plan. Under GPU contention an earlier 1.7 s
trial averaged 1.939 s before and 1.989 s after. The final interval is 1.8 s. These small
samples do not predict a fixed improvement for every voice command.

The controlled overlap benchmark starts planning 200 ms before speech ends and supplies the
normal pause transcript 300 ms after it ends. A match reduced median wait from 1.802 to 1.301 s.
With revised wording it went from 1.802 to 1.803 s. On a synthetic 3840 × 2160 frame scaled
to 1456 × 818, foreground capture after background preparation fell from 7.287 to 0.010 ms.
A newly delivered frame with identical pixels took 3.067 ms versus 11.205 ms. Preparation moves
encoding work earlier and still costs CPU time.

Run the following from the repository root, setting PYTHONPATH to the checkout under test.
The live drawing benchmark uses the signed-in Claude CLI. Omitting --live uses fixed replay
delays. The overlap benchmark is offline.

```sh
PYTHONPATH="$PWD" /usr/bin/python3 tests/bench_drawing.py --live
PYTHONPATH="$PWD" /usr/bin/python3 tests/bench_overlap.py
```
