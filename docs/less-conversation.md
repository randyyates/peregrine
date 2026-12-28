# Sending less of the conversation with each step

An investigation, 28 December 2026. Nothing is built. It checks the token count in [openai-option.md](openai-option.md) and works out what each way of sending less would save.

## In short

- **The count was too high, the cost about right.** On 27 December 2026 the model reported about **107 million tokens, 84% cached**, not 129 million and 87%. The cost stays at about **$114 a day on Claude Opus 5.6** and becomes **$210 on GPT-6.3 Astra** (was $207).
- **Old conversation is cheap, new pictures are dear.** Cached reading is 84% of the tokens but only 16% of the Opus cost. New input, mostly screenshots, is 73%.
- **Condensing old text saves little by itself.** Peregrine does a form of it already: it starts afresh after about five full-size screenshots, with key facts and the last 30 messages or so.
- **The largest single saving is a smaller screenshot:** 1920x1080 in place of 2560x1440 takes 27% off, to $84 on Opus and $156 on Astra. Build this first.
- **Best design:** 1920x1080 pictures, only the newest one kept, rules sent once, dropped plans left out, and the last 5,000 tokens word for word with older text condensed in batches. About **$70 a day on Opus and $123 on Astra**, some 40% less.
- **Astra within $100 a month is out of reach at this use.** That is $3.33 a day. The new screenshots and the answers alone cost $34 a day even at 1280x720.

**Measured** means returned by the model or read from the logs. **Derived** means worked out from those. **Estimated** rests on an assumption. All dollar figures are API prices; Peregrine runs on a Claude subscription, so nobody pays them now.

## 1. Was the count right?

Peregrine runs `claude -p` with `--no-session-persistence` in the temporary folder, so Claude Code keeps no session file. None from Peregrine's use was found, nor any other record of its usage. What survives is the line "conversation T tokens" in Peregrine's log.

**What T is (measured).** `planner._usage` adds up new, cache-written and cached input and the output of one call. Eight test turns with made-up pictures confirmed the fields: T counts one call, not a sum over several.

| 27 December | Earlier estimate | Corrected | Kind |
|---|---:|---:|---|
| Requests | 1,233 | 1,233 | measured |
| Calls with usage returned | not separated | 1,965, plus 263 warm-ups | measured; warm-ups derived |
| Plans dropped before any usage came back | charged for a full cached read | 673 | measured |
| New input, written to the cache | 16.6 M | 16.6 M | derived from T |
| Cached input | 112.0 M | **89.8 M** | derived from T |
| Output, hidden reasoning included | 0.08 M (visible only) | **0.32 M** | derived, estimated for first steps |
| All | 128.7 M | **106.7 M** | derived |

The error: each dropped plan was charged a full reading of the conversation. In the test, two turns interrupted after 0.15 and 0.8 seconds returned zero usage and left nothing in the cache. Their pictures stayed in the conversation, and the next call paid to write them.

**Cache lifetime (measured): one hour.** All cache writes in the test were one-hour writes, at $8 per million. [Claude Code's documentation](https://code.claude.com/docs/en/prompt-caching) says the same for subscriptions. On an API key it uses five minutes, at $5, which is cheaper here: only 26 calls came after a pause of more than five minutes.

| Cost of the day | Opus 5.6, 5 min | Opus 5.6, 1 h | Astra, 30 min |
|---|---:|---:|---:|
| New input | $83 | $128 | $149 |
| Cached input | $18 | $18 | $34 |
| Output | $6 | $6 | $13 |
| Key facts and personality (estimated, not rechecked) | $7 | $7 | $14 |
| **Day** | **$114** | **$159** | **$210** |
| **30 days** | **$3,430** | **$4,780** | **$6,290** |

**Still open:** whether a vendor bills a cancelled call. If each of the 673 were billed in full, that would add about $21 a day on Opus and $39 on Astra (estimated).

## 2. What is in an average call

The average call sends about 53,000 tokens (derived). There were 1.6 such calls for each request.

| Part | Tokens | Share | Sent | Kind |
|---|---:|---:|---|---|
| Earlier screenshots | 26,700 | 51% | again in every call | derived |
| Instructions (system prompt) | 7,300 | 14% | once, then cached | measured |
| New screenshot | 4,800 | 9% | every call | measured |
| Notes at the start: key facts, last messages, personality, app names | 3,100 | 6% | once per conversation | derived |
| Standing rules, earlier copies | 2,700 | 5% | a new copy with every request | estimated |
| Other earlier text | 2,400 | 5% | again in every call | derived |
| Text of dropped plans | 1,500 | 3% | stays until the conversation ends | estimated |
| Screenshots of plans dropped just before | 1,100 | 2% | same | derived |
| Earlier finds from old talks | 800 | 1% | again in every call | estimated |
| Earlier answers | 700 | 1% | again in every call | derived |
| Standing rules, new copy | 600 | 1% | every request | estimated |
| Task list, new and earlier copies | 550 | 1% | every request | estimated |
| Other new text, new finds | 700 | 1% | every call | estimated |

What costs money is the **new** part, about 7,900 tokens a call: the new screenshot 60%, screenshots of dropped plans 14%, rules 7%, other text 7%, opening notes 5%, text of dropped plans 4%, finds 2%, task list 1%. The answer is about 160 tokens.

The instructions take 2.8 characters a token (measured). For the rest, 3.1 fits the logs.

## 3. What each change would save

Every call of the day was replayed in order, with its time, size and pauses. If the start of a request differs from the one before, everything after the difference is written again. The first row is the corrected count above.

Prices per million tokens, new / cached / output: Opus 5.6 $5 / $0.20 / $20 with the five-minute cache, or $8 new with the one-hour cache; Astra $10 / $0.40 / $40.

### Single changes

Tokens are millions a day on Opus. Output is 0.32 M throughout.

| Change | New | Cached | Opus, day | Opus, 30 days | Opus 1 h, day | Astra, day | Astra, 30 days |
|---|---:|---:|---:|---:|---:|---:|---:|
| **As it is** | 16.6 | 89.8 | **$114** | $3,430 | $159 | **$210** | $6,290 |
| Newest screenshot only, older ones removed at every step | 16.5 | 35.3 | $103 | $3,080 | $150 | $194 | $5,810 |
| Newest only, removed in batches of about 6 | 17.9 | 54.3 | $114 | $3,410 | $164 | $212 | $6,360 |
| Newest two, removed at every step | 26.0 | 34.2 | $150 | $4,510 | $226 | $282 | $8,450 |
| Newest two, in batches | 19.0 | 59.4 | $120 | $3,610 | $174 | $223 | $6,700 |
| Rules and task list once per conversation | 15.1 | 84.0 | $106 | $3,180 | $147 | $193 | $5,790 |
| Dropped plans not kept | 13.9 | 78.7 | $98 | $2,950 | $135 | $181 | $5,420 |
| Older turns as a summary only, no text kept (rules sent once) | 16.2 | 43.8 | $108 | $3,250 | $153 | $188 | $5,630 |
| Start afresh after 3 screenshots | 17.2 | 50.0 | $109 | $3,280 | $159 | $204 | $6,120 |
| Start afresh after 5 | 16.8 | 60.9 | $109 | $3,280 | $156 | $203 | $6,080 |
| Start afresh after 8 | 16.6 | 77.0 | $112 | $3,360 | $157 | $205 | $6,160 |
| Start afresh at 30,000 tokens | 17.1 | 52.4 | $109 | $3,280 | $158 | $203 | $6,080 |
| Start afresh at 80,000 tokens | 16.6 | 95.8 | $116 | $3,470 | $159 | $212 | $6,360 |
| Screenshots of 1920x1080 | 11.4 | 67.0 | $84 | $2,520 | $114 | $156 | $4,690 |
| Screenshots of 1600x900 | 9.5 | 58.5 | $73 | $2,180 | $98 | $136 | $4,080 |
| Screenshots of 1280x720 | 7.7 | 50.7 | $62 | $1,870 | $82 | $118 | $3,540 |

- **Keeping two pictures is worse than keeping one.** With one, the picture was at the end of the last request, so little after it changes. With two, a full picture has to be written again at every step.
- **Starting afresh sooner hardly helps.** Each start writes about 3,400 tokens of notes, which uses up what the shorter conversation saves.

### Picture sizes

| Size | Claude tokens | Astra tokens |
|---|---:|---:|
| 2560x1440 (now) | 4,784, measured | 4,320 |
| 1920x1080 | 2,691, agrees with the test | 2,448 |
| 1600x900 | 1,914, agrees with the test | 1,740 |
| 1280x720 | 1,196, agrees with the test | 1,104 |

The Astra figures use [OpenAI's rule](https://developers.openai.com/api/docs/guides/images-vision), which names `gpt-6-astra`, not 6.3.

## 4. Your proposal: the last 1,000, 5,000 or 10,000 tokens word for word

The replay sends the rules once per conversation and keeps dropped plans, as now. Screenshots do not count towards the window. Claude Sonnet 5.6 or gpt-6.2-sol ($2 in, $10 out) writes a summary of about 1,000 tokens in the background, which also replaces today's key facts. "In batches" means: condense when the text passes a threshold or a number of pictures is reached, whichever is first.

| Window | Condensed | Pictures kept | Summaries a day | New | Cached | Opus, day | Opus, 30 days | Astra, day | Astra, 30 days |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | every step | newest | 1,372 | 14.6 | 18.0 | $105 | $3,140 | $177 | $5,300 |
| 1,000 | every step | newest two | 1,372 | 24.1 | 17.9 | $152 | $4,560 | $262 | $7,870 |
| 1,000 | **in batches** (11,000 tokens or 6 pictures) | newest | 374 | 14.7 | 45.5 | **$97** | $2,920 | **$170** | $5,100 |
| 1,000 | in batches (11,000 or 10) | newest two | 262 | 16.0 | 67.9 | $107 | $3,210 | $186 | $5,570 |
| 5,000 | every step | newest | 962 | 17.7 | 23.0 | $116 | $3,470 | $204 | $6,110 |
| 5,000 | every step | newest two | 962 | 27.8 | 22.3 | $166 | $4,970 | $295 | $8,850 |
| 5,000 | **in batches** (15,000 or 6) | newest | 338 | 16.1 | 52.3 | **$106** | $3,170 | **$186** | $5,590 |
| 5,000 | in batches (15,000 or 10) | newest two | 250 | 17.1 | 75.0 | $114 | $3,410 | $199 | $5,980 |
| 10,000 | every step | newest | 990 | 22.9 | 27.0 | $143 | $4,280 | $257 | $7,710 |
| 10,000 | every step | newest two | 990 | 32.9 | 26.4 | $193 | $5,780 | $348 | $10,430 |
| 10,000 | **in batches** (25,000 or 10) | newest | 220 | 16.9 | 81.7 | **$114** | $3,410 | **$199** | $5,980 |
| 10,000 | in batches (25,000 or 14) | newest two | 175 | 17.5 | 104.7 | $121 | $3,620 | $211 | $6,320 |

In batches, "newest" is what remains after a condensation; pictures then gather again until the next one.

- **Batches win at every size.** Condensing at every step reads far fewer tokens but keeps rewriting the window, and needs three to four times as many summaries.
- **Set against sending the rules once ($106 on Opus), the 5,000 window saves nothing more.** Its gain is memory: 5,000 tokens word for word instead of about 1,300.
- Writing the summaries costs $5 to $9 a day in batches and $16 to $21 at every step (estimated, included). Part of that is won back because Opus no longer writes the key facts ($7 a day, $14 on Astra).

## 5. Combinations

Rules once, dropped plans left out, newest picture only, condensed in batches as above.

| Design | New | Cached | Opus, day | Opus, 30 days | Opus 1 h, day | Astra, day | Astra, 30 days |
|---|---:|---:|---:|---:|---:|---:|---:|
| Today's fresh starts, 1920x1080 | 8.7 | 56.0 | $68 | $2,030 | $90 | $126 | $3,780 |
| Today's fresh starts, 1600x900 | 7.1 | 48.9 | $59 | $1,760 | $77 | $109 | $3,290 |
| 1,000 window, 1920x1080 | 8.2 | 36.8 | $63 | $1,880 | $84 | $109 | $3,260 |
| **5,000 window, 1920x1080 (best design)** | 9.5 | 43.7 | **$70** | $2,100 | $94 | **$123** | $3,680 |
| 10,000 window, 1920x1080 | 10.0 | 65.7 | $75 | $2,260 | $99 | $132 | $3,970 |
| 5,000 window, 1600x900 | 8.0 | 40.1 | $61 | $1,840 | $81 | $107 | $3,220 |
| 1,000 window, 1600x900 | 6.7 | 33.2 | $54 | $1,620 | $71 | $93 | $2,800 |
| 1,000 window, 1280x720 | 5.2 | 29.8 | $46 | $1,380 | $59 | $79 | $2,380 |

The first two rows keep all pictures until the next fresh start, as now.

**Why this design:** 1,000 tokens saves $7 a day more on Opus, but holds only the last one or two steps after each condensation. 10,000 costs $5 more for turns that rarely matter.

**One more idea.** About half of the calls (999 of 1,957 with a picture, measured) did nothing on the screen. Leaving out the picture when the screen has not changed since the last one could take as much as $29 a day off today's Opus cost. That is an upper bound: the logs do not show how often the screen was unchanged.

## 6. What each change does to speed and understanding

| Change | Speed | What may be lost |
|---|---|---|
| 1920x1080 pictures | About 0.17 s faster at 1988x1118, the nearest size measured | Small text. All 9 easy targets were hit at that size; crowded screens are untested. `view` enlarges an area |
| 1600x900 or 1280x720 | 0.24 s faster at 1456x818 (measured) | More small text and small targets |
| Newest picture only | Little change expected (guess) | Comparing before and after, and "that one" when it points to an earlier screen. A line on what was seen would help |
| Rules once | None expected (guess) | Rules far back may be followed less strictly. Send changes at once, and repeat all after each condensation |
| Dropped plans left out | Shorter requests | Nothing: nobody needs them |
| Window and summary | None if written in the background | Names and exact words older than the window, unless the summary has them. Saved talks can still be searched |
| Condensing at every step | The next call may wait for the summary | The same, and small errors build up as the summary is rewritten |

- Length matters for speed only in long conversations: first text took 1.6 to 1.7 s up to 80,000 tokens and 2.9 s above 120,000 (measured, [desktop-speed.md](desktop-speed.md)).
- **Extra looks could eat the saving.** At 1920x1080 it is gone if Peregrine needs about 40% more calls; at 1600x900, about 64% (derived).
- [Anthropic's advice](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) for its own computer tool is 1024x768 or 1280x720 for desktop work, and nothing above 1920x1080.

## 7. What is possible by which route

| | `claude` command (now) | Direct API |
|---|---|---|
| Smaller pictures, rules once | Yes | Yes |
| Remove one old picture or turn | No documented way. Claude Code removes old pictures by itself only near the API's limits | Yes: Peregrine holds the messages itself |
| Leave out a dropped plan | Not once it is sent. Waiting 0.5 s before sending would have avoided 433 of 741 (measured), at up to 0.5 s for the others | Yes, take it out of the list |
| Condense | A new conversation with a summary, as now, or `/compact`, which [the documentation](https://code.claude.com/docs/en/agent-sdk/slash-commands) allows in this mode (not tried) | Yes, with [recent turns kept word for word and in the background](https://platform.claude.com/docs/en/build-with-claude/compaction) (beta), or a summary of one's own |
| Keep the last 5,000 tokens as they were | Only as text in the opening note | Yes |

- [Context editing](https://platform.claude.com/docs/en/build-with-claude/context-editing) in the Claude API clears tool results and thinking. Peregrine sends screenshots as user messages, which its page does not mention.
- On Opus 5.6, removing an old picture makes the [thinking after it](https://platform.claude.com/docs/en/build-with-claude/preserved-thinking) invalid. It has to be dropped too, or the request can fail.
- **Astra through today's code** would not cost $210: Peregrine sends other vendors pictures at most 1536 pixels wide, so its cost would be nearer the 1600x900 rows.

## 8. Astra for $100 a month

$100 a month is **$3.33 a day**. At 1,233 requests that allows 0.27 cents a request, or 0.17 cents a call. Today's use would cost 17 cents a request and 10.7 cents a call.

**The floor**, one new screenshot a call plus the answer and nothing else:

| Picture | Opus, day | Astra, day | Astra, 30 days |
|---|---:|---:|---:|
| 2560x1440 | $53 | $97 | $2,920 |
| 1920x1080 | $33 | $61 | $1,820 |
| 1600x900 | $25 | $47 | $1,410 |
| 1280x720 | $18 | $34 | $1,040 |

The answers alone cost $13 a day on Astra, so no combination reaches $3.33. What it would pay for instead:

| Design on Astra | Cost a request | Requests a day for $100 a month |
|---|---:|---:|
| As it is | 17.0 cents | 20 |
| Best design, 1920x1080 | 10.0 cents | 33 |
| 5,000 window, 1600x900 | 8.7 cents | 38 |
| 1,000 window, 1280x720 | 6.4 cents | 52 |

**Cheaper models** at today's 1,233 requests, with the 5,000 window at 1600x900. The summaries add up to $7 a day at Sonnet or Sol prices and about $0.35 at Haiku or Luna prices. Quality was not tested, and OpenAI's picture rule is assumed to hold for its smaller models.

| Model | Main conversation, day | Within $100 a month? |
|---|---:|---|
| Claude Sonnet 5.6 | $27 | No |
| gpt-6.2-sol | $25 | No |
| gpt-6.1-terra | $13 | No |
| Claude Haiku 5.5 | $1.60 | Yes, about $60 with summaries |
| gpt-6-luna | $1.50 | Yes, about $55 with summaries |

To use Astra itself at this volume, a ChatGPT plan is the only route found; see [openai-option.md](openai-option.md) for its limits.

## 9. What to build, in order

1. **Screenshots at 1920x1080**, with `view` for detail. A small change in `sight.py`, possible on the `claude` command, saving about $30 a day on Opus and $53 on Astra. First compare aim, small text and the number of steps on real, crowded screens.
2. **Rules and task list once per conversation**, then only changes: about $9 on Opus.
3. **Fewer dropped plans in the conversation**: up to $16 on Opus. Fully possible only on the direct API.
4. **The 5,000-token window in batches**, if Peregrine moves to the direct API.

Savings overlap and must not be added up. It would also help to log the four usage figures of every call, so that the next count needs no working out.

## How sure this is, and what was not checked

- **Sure:** what T means, the one-hour cache, Claude's picture sizes, the number of calls and of dropped plans.
- **Fairly sure:** the day's totals. New and cached input summed straight from the logged sizes come to 15.8 M and 88.1 M, before warm-ups and expired caches. A second program, written separately but fed with the same split of each call into parts, came within 1% for the present state, the smaller pictures and the three windows.
- **Less sure:** the split of text into rules, list and finds; hidden reasoning, above all in first steps, which may be too low; the size and cost of summaries.
- The replay assumes the model would have taken the same steps with less to go on. It also assumes a cache breakpoint wherever one is needed.
- Some small yes-or-no calls, about 75 at most, are not counted separately.
- One day only, of heavy use. Nothing was sent to OpenAI, and no design was tried.

Sources, read on 28 December 2026: [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing), [Claude prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching), [Claude vision](https://platform.claude.com/docs/en/build-with-claude/vision), [compaction on demand](https://platform.claude.com/docs/en/build-with-claude/compaction-on-demand), [Claude Code without a terminal](https://code.claude.com/docs/en/headless), [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching), and those linked above.
