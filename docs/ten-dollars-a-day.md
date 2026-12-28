# Ten dollars a day

An investigation and a design, 28 December 2026. The vault design (section 1) is built, as version 0.21.0, and joined with the OpenAI option in 0.22.0. Everything in sections 3 and 4 is weighed only.

## In short

- **The vault design works and takes a third off.** At the use of 27 December 2026 a day costs about **$76 instead of $114** on Claude Opus 5.6 and **$140 instead of $210** on GPT-6.3 Astra (derived).
- **$10 a day is not reachable on Opus or Astra.** With every saving here, Opus still costs about $34 a day and Astra $65. Astra's answers alone cost $13.
- **It takes a cheaper model for most steps.** Mostly Sonnet 5.6, with smaller pictures and no picture on half the calls, comes to about $15. Mostly GPT-6.1 Terra comes to about $10, but nobody has tested Terra as Peregrine.
- **The cheapest models are not good enough yet.** Haiku 5.5 would cost $1 to $2 a day, but its reply was worse in 13 of 24 recorded requests.
- **Little context is enough.** The last eight exchanges plus what a local lookup finds did as well as the full conversation in 24 of 24 replayed requests. The last three exchanges alone did not: 19 of 24.
- **Build next: smaller screenshots** (1920x1080), about $22 a day less on Opus. First test how well it still clicks.

**Measured**: returned by the model, or taken by running the code. **Derived**: worked out from measured figures. **Estimated**: rests on an assumption.

## Assumptions

- "A day" is 27 December 2026: 1,233 requests, 1,965 model calls, 107 million tokens. Of the requests, 1,007 were rebuilt from the logs with their context.
- Prices are API prices. Peregrine runs on a Claude subscription, so nobody pays them now.
- Opus figures use the 5-minute cache of an API key. A subscription uses the one-hour cache, whose writes cost more: $108 a day in place of $76, and $159 in place of $114 for 0.19.0.
- A plan that is dropped before it answers costs nothing. Tests on the `claude` command showed no usage for it. If a vendor bills them all, add about $14 a day on Opus and $26 on Astra.
- Rules guard safety, so all of them are always carried and none is ever looked up.
- The user should notice no difference, except that Peregrine no longer has a conversation that fills up.

## 1. The vault design (built)

The vault holds everything. Each request starts on a clean page and carries four things:

| Part | Tokens | Sent | Kind |
|---|---:|---|---|
| Instructions | 7,300 with the command's own text | always, from the cache | measured |
| Opening: all rules, how the user talks, and a small index of the vault | 2,180, of which index about 340 | always, from the cache | measured |
| The last exchanges, at most eight, the newest three nearly in full | 850 on average | every request | measured |
| What the lookup found: up to five lines from talks, key facts and notes | 350 on average | every request | measured |
| Task list | about 210 | every request | estimated |
| Screenshot, 2560x1440 | 4,790 | every call | measured |

**The index** names what the vault has: notes on apps, the user's own notes, teaching guides, key facts, task list, earlier talks. It says how to get them with `recall`. It changes rarely, so it stays in the cache.

**The lookup** runs on the computer before the request goes out. No model is asked. It searches by words and counts a word more the rarer it is.

**When that is not enough**, the model uses `recall` with words, a date, "key facts", "task list" or the name of a note. That costs one more call.

### What the vault already had, and what was missing

| Already there | Added |
|---|---|
| Saved talks with a search index | Key facts and the user's own notes in the same index |
| Notes on apps, sent whole up to a limit | Long notes shortened to what bears on the request |
| A lookup beside the talk | A better score, and a limit of 0.15 s on waiting for it |
| Rules, sent again with every request | Rules sent once, in the cached part |
| `recall` for words and dates | `recall` for key facts, task list and notes by name |
| A note of the last 30 messages after a fresh start | The last exchanges, with what was done, in every request |

A clean page costs nothing: the running `claude` command clears itself with `/clear` in 0.01 to 0.12 s and no tokens (measured). A short warm-up then puts the fixed part back into the cache.

### Figures

| 27 December | 0.19.0 | 0.21.0 | Kind |
|---|---:|---:|---|
| New input | 16.6 M | 11.5 M | derived |
| Cached input | 89.8 M | 43.3 M | derived |
| Output | 0.33 M | 0.33 M | derived |
| **Opus 5.6, API key** | **$114** | **$76** | derived |
| **Opus 5.6, one-hour cache** | **$159** | **$108** | derived |
| **GPT-6.3 Astra** | **$210** | **$140** | derived |

| Lookup | Figure | Kind |
|---|---|---|
| Time | median 16 ms, 90% under 28 ms, longest 75 ms | measured on a quiet computer |
| Most it can hold up a request | 150 ms | set in the code |
| Needed piece missing | 5 of 75 random requests (7%; 95% range 2 to 15%) | measured, judged by Opus 5.6 |

In four of those five the missing piece was only two to four minutes old. In two it had been cut off a long reply; in the others it was not among what was carried. The exchanges were then made longer: three nearly in full instead of two, and more of the others. A search for the words shows that this brings back two of the five. **The rate was not measured again after that.** The model can still ask for what is missing with `recall`.

### The two versions side by side

Six made-up requests in a row went through the whole agent, with the real `claude` command, a made-up vault and a drawn screen (measured, eight calls each). A seventh step, a question for approval, came at the end in both.

| | 0.19.0 | 0.21.0 |
|---|---:|---:|
| New input | 41,300 | 40,300 |
| Cached input | 206,800 | 77,500, plus about 7,700 for each warm-up |
| Output | 219 | 216 |
| Middle time to first text | 1.11 s | 1.05 s |

Replies had the same content. Both followed "do that once more" and "which pots did we choose for it". Both asked before deleting. This short talk had no dropped plans and no fresh start, which is where the new input falls. One run each is too few to claim a difference in speed.

## 2. How little context is enough?

24 random recorded requests whose first reply did not need the screen were sent again to Opus 5.6, as text only. Another Opus call judged the replies without knowing which was which: right action or answer, reference understood, rule kept.

| Context | New text tokens | Opus a day | Astra a day | Good | Looked it up first | Worse |
|---|---:|---:|---:|---:|---:|---:|
| Full, as 0.19.0 | 6,470 | $114 | $210 | 23 | 0 | 1 |
| Full, run again (to see the noise) | | | | 24 | 0 | 0 |
| **Last eight exchanges and lookup** | **2,870** | **$76** | **$140** | **24** | **0** | **0** |
| Key facts and last exchange (short summary) | 2,370 | about $73 | about $135 | 19 | 3 | 2 |
| Last three exchanges only | 1,780 | $69 | $127 | 19 | 3 | 2 |

Tokens and replies are measured. Costs are derived, those of the summary estimated. With 24 requests, "0 worse" still allows a true rate of up to about 14%.

**Recommended: the last eight exchanges and the lookup.** Going smaller saves at most $7 a day on Opus and makes one reply in five worse or slower.

The replay ran just before the exchanges were made longer and the lookup's score was improved. The version as built carries slightly more than the one tested.

The task list stays whole. Choosing from it saved 24 tokens and lost 3% of the lines that were needed.

## 3. The other savings

Each alone, on top of 0.21.0. Opus $76, Astra $140 before.

| Change | Opus a day | Astra a day | Effect on quality and speed | Kind of figure |
|---|---:|---:|---|---|
| Screenshots of 1920x1080 | $54 | $101 | not tested: small text and small targets | derived |
| Screenshots of 1600x900 | $46 | $87 | not tested, riskier | derived |
| Screenshots of 1280x720 | $39 | $73 | not tested, riskiest | derived |
| No picture on half the calls | about $51 | about $96 | half the calls write only words; which ones cannot be known for certain beforehand | estimated |
| Accessibility tree (1,500 tokens) for 60% of pictures | about $55 | about $103 | many programs and games give no usable tree | estimated |
| Instructions cut to a third | $73 | $136 | risky for little: they are already cached | derived |
| Key facts and personality written by a small model | $73 | $134 | not tested | derived |
| One call in ten fewer | about $68 | about $126 | faster too | estimated |
| Simple commands handled on the computer | about $74 | about $137 | only 4% of requests, more were already handled | estimated |
| Overheard talk recognised on the computer | up to $5 less | up to $9 less | 14% of requests ended in "ignore"; a mistake loses a real request | estimated |

- **Look-ahead and restarts while the user speaks:** 0.19.0 kept the picture of a dropped plan and paid for it with the next call. After `/clear` it is gone, so 0.21.0 already has most of this saving.
- **Cropped screenshots** cost what their size says, as above. The model has to know which part it needs, so they fit second steps best.

### A cheaper model

| Model, for every call | 0.21.0 | With 1920x1080, half the pictures, short instructions, small model for key facts | Replies in the replay | Kind |
|---|---:|---:|---|---|
| Opus 5.6 | $76 | $34 | 24 of 24 good | cost derived, replies measured |
| Sonnet 5.6 | $38 | $17 | 22 good, 1 looked it up, 1 worse | same |
| Haiku 5.5 | $2.10 | $1.00 | 11 good, 13 worse | same |
| GPT-6.3 Astra | $140 | $65 | not tested | derived |
| GPT-6.2 Sol | $35 | $16 | not tested | derived |
| GPT-6.1 Terra | $17 | $8 | not tested | derived |
| GPT-6 Luna | $2.00 | $1.00 | not tested | derived |

The replay had no pictures, so it says nothing about how well the smaller models click.

## 4. The best combination

1920x1080, no picture on half the calls, short instructions, key facts by a small model, and the model chosen by how hard the step is:

| Mix of calls | A day | Kind |
|---|---:|---|
| Claude: 75% Sonnet, 20% Haiku, 5% Opus | about **$15** | estimated |
| The same with 1280x720 | about $11 | estimated |
| OpenAI: 75% Terra, 20% Luna, 5% Astra | about **$10** | estimated |

These figures leave out that each model keeps its own cache, and that a step sent to the wrong model is done twice. So the true cost is higher.

**So $10 a day is possible on paper only.** It needs a small model for most steps, and the one that was tested at that price failed half the time. About $15 to $20 a day, mostly on Sonnet, is the realistic aim. Halving the use would halve any of these figures.

## 5. What to build, in order

1. **Smaller screenshots**, with a `view` of a part when the text is too small. Test clicks on real windows first.
2. **Sonnet for ordinary steps, Opus when a step fails or the request is hard.** Largest saving, and Sonnet nearly kept up in the replay.
3. **No picture where the request is only talk.** It needs a command with which the model can ask for one.
4. **Key facts and personality by a small model.** Small and simple.

## 6. What was not checked

- Nothing was replayed with real screenshots: none are kept.
- No OpenAI model was called. All its figures come from prices and the same token counts.
- A whole day with 0.21.0. The costs come from the logs of 0.19.0 and earlier, recalculated.
- The share of missing pieces after the exchanges were made longer.
- Key facts used in the replay were a day newer than some requests. That helped the full context, the summary and the lookup alike.
- The lookup time under heavy load. In the logs of 0.19.0 one lookup in a hundred took over a second, hence the 150 ms limit.

## Sources

- Prices, read 28 December 2026: [Claude](https://platform.claude.com/docs/en/about-claude/pricing), [OpenAI](https://developers.openai.com/api/docs/pricing). Per million tokens:

| Model | Cache write | Cached | Output |
|---|---:|---:|---:|
| Opus 5.6 | $5 (one hour: $8) | $0.20 | $20 |
| Sonnet 5.6 | $2.50 | $0.10 | $10 |
| Haiku 5.5 | $0.125 | $0.01 | $0.50 |
| GPT-6.3 Astra | $10 | $0.40 | $40 |
| GPT-6.2 Sol | $2.50 | $0.10 | $10 |
| GPT-6.1 Terra | $1.25 | $0.05 | $5 |
| GPT-6 Luna | $0.125 | $0.01 | $0.50 |

- The day's calls: Peregrine's logs, as worked out in [less-conversation.md](less-conversation.md).
- The replays, about 250 small calls in all, went only to Claude through the `claude` command.
