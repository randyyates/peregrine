# How fast Peregrine works the desktop, and what would make it faster

An investigation of version 0.18.1, 28 December 2026. Number 1 was built afterwards, in 0.19.0: see "What the look-ahead brought".

## In short

- A step (from the end of one reply to the end of the next, its actions and waits included) typically takes **3.8 s**, a slow one **6.1 s**.
  Half of all that time is the model's time to its first text. A quarter is `wait`. Everything Peregrine computes itself is a few
  hundredths of a second.
- From the end of speech to the first action typically takes **4.4 s**, a slow one **6.3 s**. The model's first text is 3.3 s of that.
- Best improvement: **let the model start on the next screenshot while the window is still being watched**, and start over only if the
  window changes again. Estimated saving: **about 0.6 s per step**, 15%. This was a calculation from the logs; built and measured, it was about 0.4 s.

## Where the figures come from

- **Logs:** the seven runs of 0.17.0 to 0.18.1 (27 and 28 December), which have today's `wait` logic: 661 replies that acted on the desktop,
  447 of them later steps of a request, and 103 spoken requests that could be followed from the last word to the first action.
- **Benchmarks:** the real screenshot code on a made-up 5120x1440 desktop; the real KWin questions in an invisible KWin; the real `claude`
  command and instructions with made-up screenshots, 9 steps for each setting after a first one that is left out.
- "Typical" is the median and "slow" the 90th percentile. Medians of parts do not add up exactly to the median of the whole.
- The model was `claude:opus` at medium effort when this was written. The logs do not say which model answered each turn.

## From the end of speech to the first action

| Stage | Typical | Slow | Source, code |
|---|---|---|---|
| Last word until planning begins (0.25 s of silence, then speech to text) | 0.51 s | 0.96 s | logs; `stt_worker.py` `listen`, `Agent.maybe` |
| Speech to text, within that | 0.48 s | 1.10 s | logs, all speech, other people's included |
| Looking up earlier talks (beside the rest, nothing waits for it) | 0.04 s | 0.32 s | logs; `recollect.py` |
| Request put together, view chosen, screenshot made | about 0.05 s | about 0.1 s | benchmarks; `Agent._plan`, `_look`, `Desktop.jpeg` |
| Model, to its first text | 3.32 s | 5.05 s | logs; `ClaudeCLI._reply` |
| First text to first action (other lines, such as `task`, often come first) | 0.24 s | 0.71 s | logs, includes the screenshot |
| **Whole** | **4.4 s** | **6.3 s** | logs |

- **The silence setting does not hold the first action up.** In none of the 76 requests planned ahead was the reply ready before the
  silence was over. A shorter one would help only the 27 of 103 requests that were planned after it.
- The 900 ms setting really waits 1000 ms: nine steps of 0.1 add up to 0.8999999999999999, which is less than 0.9 (`stt_worker.py`, `quiet`).
- **Unexplained:** the first text of a real request takes 3.3 s, but 1.6 s for made-up requests with ten rules. Hypothesis: the model
  thinks before real requests. One made-up reply that began with thinking took 2.9 s. The log does not record thinking, so this is open.

## From one action to the next

| Stage | Typical | Slow | Source, code |
|---|---|---|---|
| The action itself: click | 0.05 s | 0.20 s | logs, includes writing the next line; `Desktop.run` |
| press / scroll / drag / open | 0.03 / 0.06 / 0.13 / 0.09 s | 0.15 / 0.11 / 0.28 / 0.45 s | same |
| type or brief (typically about 400 characters) | 0.38 s | 1.05 s | same; `Desktop._type` |
| `wait` as the last line of a reply | 0.84 s | 1.80 s | logs; `still.py` `Watcher.wait` |
| Window settling again before the screenshot, and choosing the view, after a `wait` that ended early | 0.14 s | 0.21 s | logs; `Watcher.settle`, `Agent._look` |
| the same after a `wait` that ran out | 0.35 s | 1.04 s | logs, only 23 cases |
| Screenshot: cut, scale, JPEG (2560x1440, quality 85) | 0.02 s | 0.04 s | benchmark; `Desktop._cut` |
| Encoding and handing over to the `claude` command | 0.004 s | 0.006 s | benchmark |
| Model, to its first text | 1.81 s | 3.37 s | logs |
| **Whole step** | **3.8 s** | **6.1 s** | logs |

Smaller parts, from benchmarks: a question to KWin 2 ms (slow: 4 ms), comparing a window 0.2 ms, copying a frame 3 ms (slow: 14 ms),
finding an app 18 ms (slow: 23 ms).

What stands out:

- **70% of the desktop replies (465 of 661) end with `wait`.** The reply is complete by then, so the model does nothing until the wait is
  over. A wait that ends early has watched the window rest for at least 0.4 s; then `settle` watches it for another 0.12 s or more.
- **After a wait that ran out, `settle` may wait up to a second more** in a window that keeps moving, such as one with a video or a game.
- **62% of the desktop replies hold one action.** A request that uses the desktop typically takes 2 such steps, a slow one 5.
- **Long conversations are slower.** First text: 1.6 to 1.7 s up to 80,000 tokens, 2.0 s from 80,000 to 120,000, and 2.9 s above that (59 of 451
  steps). Each step adds about 5,000 tokens, nearly all of it the screenshot. A long conversation is only renewed between requests.
  The benchmark points the same way: 2.0 s after about 98,000 tokens of notes, 1.6 s without them.
- **Prompt caching works:** each step read all of the earlier conversation from the cache and wrote only its own 4,900 tokens. A run with
  everything cached was no faster (1.51 s) than comparable ones, so the rest is not prompt reading that a cache could save.

## The model benchmark

Seconds to the first text; every setting hit all 9 of 9 targets. These are easy targets: this says nothing about judgement or small text.

| Setting | Picture | Typical | Slow |
|---|---|---|---|
| Opus, medium effort (today) | 2560x1440, 743 KB | 1.51 | 1.65 |
| Opus, low effort | same | 1.36 | 1.58 |
| Opus, medium, JPEG quality 50 | same size, 414 KB | 1.50 | 1.65 |
| Opus, medium | 1988x1118 | 1.34 | 1.39 |
| Opus, medium | 1456x818 | 1.27 | 1.38 |
| Opus, low | 1456x818 | 1.17 | 1.30 |
| Sonnet, low | 2560x1440 | 1.51 | 1.74 |
| Haiku, low | 2560x1440 | 1.09 | 1.44 |

With so few steps, differences of 0.1 s or less may be chance. Interrupting a reply takes effect at once (0.01 s), but the next reply's first text then
took 2.1 to 2.8 s, 0.5 to 1.3 s more than usual.

## Improvements, ranked by time saved per step

Savings are averages over all steps and overlap: they must not be added up.

| # | Improvement | Saves per step | Effort | Risk to reliability | Files |
|---|---|---|---|---|---|
| 1 | **Look ahead.** When a reply ends with `wait`, send the screenshot as soon as the action shows and the window has been still for 0.12 s, and keep watching. Before the first command runs, compare the window with the picture sent: if it changed, drop the reply and send a new one | about 0.6 s (0.5 to 0.85) | Medium | Medium: a click on an old picture if the check misses a change. Dropped replies use more of the plan and lengthen the conversation | `agent.py`, `still.py`, `planner.py`, `backends/contract`, tests |
| 2 | **More commands in each reply**, by better instructions and examples | 3.8 s for each step avoided; how many is unknown | Small to write, large to test | Medium to high: more is done without looking | `planner.py` |
| 3 | **Haiku for simple steps** | 0.4 s | Large: two conversations to keep in step | High: judgement | `planner.py`, `agent.py` |
| 4 | **Smaller screenshots:** 1456x818, and `view` for detail | 0.24 s, and a conversation that grows a third as fast | Small | Medium to high: small text and targets; extra `view` steps can cost more than is saved | `sight.py` |
| 5 | **No second settling after a `wait`** | about 0.2 s; up to 1 s after a wait that ran out | Small | Low after a wait that ended early; low to medium after one that ran out | `agent.py`, `still.py` |
| 6 | **Low effort** for the steps after the first | 0.15 s measured on easy steps; perhaps more on real ones | Medium: the command takes the effort when it starts | Medium: less thought in hard places | `planner.py`, `agent.py` |
| 7 | **Renew a conversation at about 100,000 tokens**, also within a request | about 0.13 s; 1 s for each step above 120,000 | Medium | Medium: the task's earlier steps must be carried over in a note | `planner.py`, `agent.py` |

For the first action:

| Improvement | Saves per request | Effort | Risk | Files |
|---|---|---|---|---|
| Log when the reply starts, whether it began with thinking, and the model and effort | nothing itself; shows whether up to 1.7 s can be saved | Small | None | `planner.py`, `agent.py` |
| Low effort for the first reply, if thinking proves to be the cause | unknown, 1.7 s at the very most | Small | Medium | `planner.py` |
| Correct the 0.1 s in the silence count | 0.1 s for a quarter of the requests | Very small | Very low | `stt_worker.py` |

Not worth doing for speed: faster JPEG or lower quality, a lasting KWin script in place of one for each question, faster lookups, or less silence.

## How the saving of number 1 was worked out

In the 427 steps that followed a closing `wait`, the wait and all else up to the next first line, without the model's time, took 1.44 s typically
and 1.64 s on average. Looking ahead needs about 0.45 s of that: the effect to show, 0.12 s of stillness, the screenshot, and the first line. Over all
steps that saves 0.86 s on average if no reply is ever dropped. If one in four is dropped, at 0.9 s each, about 0.5 s is left. **How often
a window changes again after 0.12 s of rest is not in the logs**, and is the main uncertainty.

## What the look-ahead brought

Built in 0.19.0 and measured against 0.18.1 on a hidden desktop, with the real model (Opus, medium effort), Chrome and a made-up site of ten
pages. They took 0.15 to 1.2 s to appear, two moved once more 0.8 s later, and one never came to rest. Six runs of each version, 54 steps each:

| | 0.18.1 | 0.19.0 |
|---|---|---|
| Typical step (median, click to click) | 3.25 s | 2.86 s |
| Slow step (90th percentile) | 4.55 s | 4.30 s |
| Average step | 3.40 s | 2.98 s |
| Clicks in the wrong place | 0 | 0 |
| Requests to the model per step | 1.22 | 1.65 |
| Conversation at the end of a run of ten steps | 66,400 tokens | 87,600 tokens (32% more) |

- 29 of 60 early screenshots came too soon and were sent again. These pages move more often than most, so real work may restart less.
- With so few steps the saving is uncertain, and 0.25 s at the slow end is within the noise.
- Each restart adds a screenshot, about 4,850 tokens, to the conversation.
- A command runs only if the screen still matches: around the place for a click or drag, in the window in use for keys. So a place that never
  stops changing, as in a game or a video, is not clicked; the model is told to use keys or tell the user.
- On a Mac nothing changes: it cannot watch a window yet.

## Suggested order

1. Number 5, and the extra log lines, including how often a window moves again after its first 0.12 s of rest.
2. Number 1, with that figure in hand: only for a reply that ends in `wait`, with the comparison before the first command, and a switch to turn it off.
3. Numbers 2, 4 and 6, each tried on the same set of real tasks, counting steps and mistakes as well as seconds.

## What was not checked

- Only number 1 was built; all other savings are estimates from logs and benchmarks.
- Settings other than the `claude` command (the API and other vendors), the Mac, and Peregrine's own desktop.
- Accuracy on real, crowded screens with small text at the smaller picture sizes.
