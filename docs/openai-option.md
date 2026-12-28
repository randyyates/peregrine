# Peregrine on OpenAI: GPT-6.3 Astra as a choice beside Claude

An investigation, 28 December 2026, made before anything was built: what is said of Astra comes from OpenAI's pages, what is said of Peregrine from its code and logs.

## What was built (0.20.0)

- **Both ways in:** "Continue with ChatGPT" and "OpenAI API key" on the settings page, or `peregrine --sign-in` and `peregrine --set-key openai`. The
  models then stand in the model list beside Claude's. Claude stays the default.
- **Code:** `peregrine/chatgpt.py` signs in and keeps the tokens, `planner.OpenAI` talks to the Responses endpoint, for both ways in.
- **Screenshots** go at 1600 x 900 with `detail: "original"`, about 1,740 tokens: a size OpenAI names as working well for clicks, and quick to send. `view` still shows
  small text enlarged.
- **Talking over Peregrine** ends the request at once, also while Astra is still thinking. The screenshot of a request that came to nothing is left out afterwards, so it is
  not paid for again.
- **Checked:** tested against a stand-in for OpenAI, then used with a real ChatGPT plan.
- **Left out:** audio input, Fast mode and the WebSocket. The WebSocket's address is not on the pages read.

### Measured with a real plan (0.22.0, 28 December 2026)

The made-up site of [desktop-speed.md](desktop-speed.md), three runs of ten steps with each model, medium effort, hidden desktops side by side:

| | Claude Opus 5.6 | GPT-6.3 Astra, ChatGPT plan |
|---|---|---|
| Typical step | 3.25 s | 5.01 s |
| Slow step (90th percentile) | 4.73 s | 11.28 s |
| First text of an answer, typical | 1.67 s | 3.09 s |
| Clicks in the wrong place | 0 | 0 |
| Pages done | 30 of 30 | 29 of 30: one run ran out of time |

- With 26 and 27 steps the typical figures are rough and the slow ones rougher.
- **No caching was reported on the plan.** Every request showed 0 cached tokens, also with an unchanged beginning, a cache key, or the instructions in their own field.
  `prompt_cache_options` and `prompt_cache_breakpoint` are refused there. What that means for the plan's limits is not known. It makes short conversations worth more.
- Not measured: an API key, Fast mode, and real, crowded screens.

## In short

- **It can be done.** Astra takes text and pictures and streams text, which is all that Peregrine's command lines need. It would be one more entry in the model list in Settings, with Claude staying as it is.
- **Recommended route: Sign in with ChatGPT**, which uses the user's own ChatGPT plan and which OpenAI recommends for local and open-source apps. An API key stays possible for those who prefer to pay by use.
- **Speed: probably slower than now**, by about a second for each look at the screen. This is a guess from one outside measurement, to be tested first.
- **Cost:** about 1.8 times Opus 5.6 at API rates. On a plan there is no bill by use, but the plan's limits apply.
- **The voice stays the same.** Peregrine speaks with its own local voice, whichever model writes the words.

## The model

| | GPT-6.3 Astra |
|---|---|
| API name | `gpt-6.3-astra` |
| Takes | text, pictures, audio |
| Gives | text only |
| Endpoints | Responses, Chat Completions, Batch; not Realtime, not speech |
| Streaming, function calls, computer use tool | yes |
| Context | 1,050,000 tokens, dearer above 272,000 of input |
| Effort | low to max; it cannot be switched off |
| Price per million tokens | $8 input, $0.40 cached input, $40 output; Fast mode costs twice that |

The model was released this month, so there is little experience with it outside OpenAI.

## What a backend takes

Peregrine calls its model in `peregrine/planner.py`. Every model gets the instructions, the conversation and a screenshot, and answers in lines of plain text such as `click 420 310`. `Planner.ask` runs each line as soon as it is complete. An `openai` entry exists already, on Chat Completions with an API key. It has not been tried with Astra.

| Part | Now | For Astra |
|---|---|---|
| Endpoint | Chat Completions (before 0.20.0) | Responses, which has the audio, the sign-in route and the better cache controls |
| Screenshots | At most 1536 pixels wide for models other than Claude | Full size with `detail: "original"`; 2560 x 1440 is about 4,320 tokens. 1600 x 900 is about 1,740 and is a size OpenAI names as working well |
| Click places | Pixels of the picture that was sent | The same. How well Astra aims when it writes plain lines instead of using OpenAI's computer tool is not documented and must be measured |
| Command lines | Read from the text stream | The same, from `response.output_text.delta` |
| Conversation cache | None asked for, and its use is not counted | Automatic from 1,024 tokens for an unchanged beginning. The instructions must go in a first `developer` message: OpenAI bills the separate `instructions` field uncached. Cached tokens must be read from the usage figures |
| Early plans | A plan is dropped when the user goes on talking | Closing the stream does the same. What a dropped answer is billed is not known |
| Two agents | Peregrine is back to one agent; the two-agent version is on a branch of its own | Nothing to do. A second agent would be a second conversation on the same model or on a smaller one |
| Key | System keyring (`peregrine --set-key openai`) | The same; the sign-in tokens would go there too |
| Choice in Settings | The list shows every vendor that has a key | Add a "Sign in with ChatGPT" button. Models and effort appear in the lists that are there |

The size of the work is moderate: one new class for the Responses endpoint, the sign-in, and tests with a made-up server. The rest of Peregrine does not know which model it talks to.

## Subscription or API key

An API key is billed separately; a ChatGPT plan does not include it. There are two ways to use the plan instead.

| | Sign in with ChatGPT | Codex app-server or SDK | API key |
|---|---|---|---|
| Allowed in an app of one's own | Yes, recommended for local and open-source apps | Existing local or open-source apps may go on; OpenAI recommends moving to Sign in with ChatGPT | Yes |
| Astra | Yes, as far as the plan has it | Yes: the installed Codex lists it | Yes |
| Pictures | Yes | Yes | Yes |
| Audio | **No** | Listed, not tried | Yes |
| Streaming | Yes, and required | Yes | Yes |
| Caching | The whole conversation is sent each time, or continued over one WebSocket; cache settings not confirmed | Done by Codex | Automatic, with settings |
| Fast mode | Not confirmed | Offered | Yes, at twice the price |
| Paid by | The plan and its limits | The plan and its limits | Use |

- **Terms.** Requests must come from the user's own machine, each user signs in with their own plan, the app may take no payment for that access, and the tokens stay on the machine.
- **Limits.** Plus gives 18 to 150 local Astra messages in five hours. Peregrine made some 2,600 calls on its typical day, dropped ones included, so **Plus would not be enough** if each call counts as a message. Pro has no five-hour limit, but weekly limits may apply. At OpenAI's credit rates the typical day comes to roughly 4,200 credits (estimated). Which plan the user has was not checked.
- **Speed.** Nothing suggests that one route is faster in itself. A WebSocket that stays open saves time on both. Only the API key is sure to offer Fast mode.
- **Privacy.** API data is not used for training by default. Personal ChatGPT plans allow it unless "Improve the model for everyone" is off. Which rule holds for Sign in with ChatGPT is not confirmed; screenshots show everything on the screen, so settle this first.

**Recommendation:** Sign in with ChatGPT, on a Pro plan. It avoids a bill of some $200 a day at the present use, and it lacks only audio, which brings little (see below). Keep the API key as the second choice.

## Speed

| | Claude Opus, now | Astra |
|---|---|---|
| First text of an answer | about 1.1 to 1.3 s in test runs on a hidden desktop (measured) | 2.3 s at low effort, 3.1 s at medium (Artificial Analysis, seen in search results only) |

The two were not measured in the same way. If they hold, a desktop step would take one to two seconds longer. Fast mode, smaller pictures and an open WebSocket could win some of it back. OpenAI publishes no waiting times.

## Sending the microphone audio to the model

Astra takes whole recordings, through the Responses endpoint with an API key. It takes no live sound, does not notice when someone begins to speak, and gives no transcript of its own accord. One request with both a recording and a picture is not shown in OpenAI's pages, though nothing speaks against it.

- **Time.** Speech to text takes 0.48 s typically and 1.10 s at the slow end. That is the most that could be saved. The real saving is smaller, since Peregrine often begins to plan while the user is still finishing, and Astra must take in the sound as well.
- **Cost.** About $1.30 a day at the present use: small beside the screenshots.
- **Transcripts and saved conversations.** They need text, so the local speech recognition has to keep running anyway, or the model has to write down what it heard, which costs time and output.
- **Talking over Peregrine.** This works by comparing what the microphone hears with Peregrine's own words, on this machine, several times a second. So do the wake word, "stop", and telling the user's voice from others. Astra cannot do any of it.
- **Misheard names.** Hearing the sound might help with "Claude" and "Peregrine", as the model knows from the conversation what is likely. This is untested. A cheaper thing to try first, for every model: give the local speech recognition a list of these names, which it accepts and does not get today.

Verdict: not worth it at first. Keep the local speech recognition.

## The voice

Astra writes text only, and that suits Peregrine. A line `say "..."` is spoken as soon as it is complete, by the local voice, which begins with the first phrase of a long sentence. The voice makes its first sound 0.17 to 0.42 s after it gets the line. None of that depends on the model, so the first words come later only by as much as Astra's first text comes later. Talking over Peregrine works as before: it falls silent on this machine, the answer in progress is dropped, and the model is told what the user had not heard.

## What Peregrine uses, and what it would cost

On the one whole day the logs cover, 27 December 2026, Peregrine sent about 107 million tokens to the model in the main conversation, 84% of them cached. At API rates that day would cost about **$114 on Claude Opus 5.6** and about **$210 on GPT-6.3 Astra**, or about $3,400 and $6,300 for 30 such days. Astra comes out about 1.8 times as dear. Today Peregrine runs on a Claude subscription through the `claude` command, so these are not sums anyone now pays.

These figures were corrected after a second check: see [less-conversation.md](less-conversation.md), which also says how the use can be cut.

"Measured" means read from the logs. "Derived" means worked out from logged sizes with the rules below. "Estimated" rests on an assumption.

### How much the data covers

- Token sizes are logged for the present single-agent version from 26 December 18:25 to 28 December 03:33: 33 hours, with **one whole calendar day**. The two-agent version before that logged no sizes and is left out.
- Requests can be counted over a longer time, from the saved sessions. For the nine whole days 19 to 27 December (measured): 1,277, 104, 666, 1,204, 833, 828, 1,192, 1,525 and 1,233. The median is 1,192 and the mean 985.
- 27 December (1,233 requests) is close to the median, so it stands for a typical day. The heavy day is 26 December (1,525 requests); its tokens are **estimated** by scaling the typical day by 1.24.
- These were days of heavy use, while Peregrine itself was being built. Ordinary use may be far lower.

### Tokens per day, main conversation

| | Typical day (27 Dec) | Heavy day (estimated) | Per request, typical | Kind of figure |
|---|---:|---:|---:|---|
| Requests | 1,233 | 1,525 | 1 | measured |
| Model calls that returned usage | 1,965 | 2,440 | 1.6 | measured |
| Warm-ups | 263 | 330 | 0.2 | derived |
| Early plans dropped before any usage came back | 673 | 830 | 0.5 | measured |
| Screenshots | 2,404 | 2,980 | 1.9 | derived; 447 of them from dropped plans |
| New input, written to the cache (Claude) | 16.6 M | 20.6 M | 13,500 | derived |
| Cached input (Claude) | 89.8 M | 111 M | 73,000 | derived |
| New input, written to the cache (Astra) | 14.9 M | 18.5 M | 12,100 | estimated |
| Cached input (Astra) | 85.3 M | 106 M | 69,000 | estimated |
| Output, hidden reasoning included | 0.32 M | 0.40 M | 260 | partly estimated |

Screenshots make up about 70% of the new input. The largest conversation reached 271,942 tokens (measured), just under the 272,000 where Astra's higher rates begin. No logged call crossed it.

Separate calls that do not show as turns, on 27 December: 278 key facts updates (count measured) of about 1,630 tokens in and 890 out each (estimated from the prompt and the size of the note), and 4 personality updates of about 5,100 in and 500 out (estimated). A few spoken reports and one or two scripts written by Sonnet are not counted. The watcher looks at the screen without the model.

### Prices used, per million tokens

| | Input | Cache write | Cached input | Output |
|---|---:|---:|---:|---:|
| GPT-6.3 Astra, up to 272,000 input tokens | $8 | $10 (30 min), $20 (12 h) | $0.40 | $40 |
| GPT-6.3 Astra, above that, whole request | $16 | $20 (30 min), $40 (12 h) | $0.80 | $60 |
| Claude Opus 5.6 | $4 | $5 (5 min), $8 (1 h) | $0.20 | $20 |

- On OpenAI a cache write is charged **instead of** the input price, not on top of it.
- Astra's picture tokens: 2560 x 1440 makes 80 x 45 = 3,600 patches, times 1.2 = 4,320, against 4,784 on Claude (measured). OpenAI's page gives this rule for `gpt-6-astra` and does not name `gpt-6.3-astra`, so it is an estimate.

### Cost

| | Opus 5.6, 5-minute cache | Opus 5.6, 1-hour cache | Astra, 30-minute cache |
|---|---:|---:|---:|
| Cache writes | $83 | $128 | $149 |
| Cached input | $18 | $18 | $34 |
| Output, hidden reasoning included | $6 | $6 | $13 |
| Key facts and personality (estimated) | $7 | $7 | $14 |
| **Typical day** | **$114** | **$159** | **$210** |
| **30 typical days** | **$3,430** | **$4,780** | **$6,290** |
| 30 days at the mean of 985 requests | $2,740 | $3,820 | $5,030 |
| Heavy day | $141 | $197 | $260 |
| 30 heavy days | $4,240 | $5,910 | $7,780 |

The `claude` command uses the 1-hour cache on a subscription, and the 5-minute one with an API key. The Astra column assumes full-size screenshots; at
the 1536 pixels that today's code sends to other vendors it would be nearer $136 a day.

A request costs about 9 cents on Opus 5.6 and 17 cents on Astra. Pauses longer than each cache's lifetime are included, from the logged times: 25 calls on the typical day came after more than 5 minutes, and 4 after more than 30.

### Sending the audio itself

OpenAI **bills 1,200 tokens a minute** of speech. The figure of 600 a minute is the room it takes in the context. All of this is estimated and comes on top of the Astra figures:

| | Minutes on the typical day | Per day | Per 30 days |
|---|---:|---:|---:|
| Requests only (13,061 words at 150 a minute) | 87 | about $1.30 | about $38 |
| Everything transcribed, other voices included (23,281 words) | 155 | about $2.30 | about $70 |

This counts the first sending as a cache write and about 5.5 later cached readings. Audio is a small part of the cost. The words "everything transcribed" may count some speech twice, because growing sentences are transcribed again.

### How sure this is

- The sizes of the calls are measured, and tests confirmed what the logged number means. No usage figures from the model survive for that day, so the split into new and cached input is derived; it assumes that the cache always hits within its lifetime.
- It is not known whether dropped early plans are billed. If all were billed in full, that would add about $21 a day on Opus and $39 on Astra.
- Output includes about 160 tokens a call, partly estimated.
- Text is assumed to take as many tokens on Astra as on Claude; OpenAI's count was not tested.
- The Astra figures assume conversations as long as now. Peregrine's present direct-API classes start afresh sooner (a limit of 8 instead of 25), which would change the split between new and cached input.
- The largest uncertainty is how typical these few days are.

Sources, read on 28 December 2026: [OpenAI pricing](https://developers.openai.com/api/docs/pricing), [GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra), [prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching), [images](https://developers.openai.com/api/docs/guides/images-vision), [audio](https://developers.openai.com/api/docs/guides/audio-understanding), [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing).

## What to settle before building

1. Measure Astra's first text and its aim with clicks, on the same made-up pages used for the look-ahead. This needs the user's sign-in or a key.
2. Find out how Sign in with ChatGPT counts Peregrine's calls, and whether caching works there.
3. Find out which privacy rule applies to that route.

Further sources, read on 28 December 2026: [Sign in with ChatGPT, quickstart](https://developers.openai.com/siwc/quickstart), [for open-source apps](https://developers.openai.com/siwc/token-sharing-open-source), [its limits](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations), [its terms](https://openai.com/policies/sign-in-with-chatgpt-terms/), [Codex app-server](https://learn.chatgpt.com/docs/app-server), [plan limits](https://learn.chatgpt.com/docs/pricing).
