# Voice response time

Compared with commit `4b2e36b` on 28 December 2026. These measurements cover individual operations. The app can plan while it waits for silence and synthesize while the audio device wakes up. Adding the columns would overstate the end-to-end improvement.

## Changes and evidence

| Change | Result per affected operation | Basis |
|---|---|---|
| Local commands | About 3.56 s of first-model time bypassed | Seven phrases that previously needed planning now dispatch locally in a median 28 µs on the fake desktop. The avoided time is the earlier log median for nonzero first-turn responses, not a paired measurement. |
| Model routing | 1–3 s estimated when the smaller model answers directly | Tests verify selection, deferral, cancellation and isolation. No cloud latency or answer-quality benchmark. A cold start or deferral can cost extra time. |
| Recognition recovery | 5.32 s faster on GPU than CPU for one synthetic command under load | Warm medians of seven transcriptions of the same audio. FP16 took 259 ms, INT8/FP16 took 346 ms and CPU INT8 took 5,581 ms. All returned the same words. There is no recovery gain when already on FP16. |
| Fewer model round trips | About 2.36 s to first text per later call avoided | Historical nonzero median. Repeated navigation runs locally. The planner groups predictable commands, requires verification where outcomes matter, and stops after three identical failures without progress. |
| Stale screenshots | 2, 206 and 402 ms saved on three repeated window-change sequences | Synthetic Linux window with a 700 ms planner. Reusing the previous late paint time reduced abandoned calls from 1, 1 and 2 to zero. A different next page can still cost time. |
| Compact instructions and memory | 0.2–1 s estimated, overlapping model routing | The standalone answer template has 379 characters versus 20,491 in the old Linux desktop template, before dynamic notes. The full planner retains its command instructions. Retrieved excerpts are deduplicated and budgeted at 1,400 characters initially and 800 later. |
| Adaptive screenshots | 31 ms less local processing for an overview, plus unmeasured model savings | After the encoding change, 61.21 ms at 2576×1448 versus 29.87 ms at 1456×818. Estimated Claude image tokens fell from 4,784 to 1,560. Standalone text questions omit capture. HTTP conversations omit an identical consecutive image while still checking the fresh frame. |
| Early transcription | 158–159 ms earlier planning in paced replay | With a simulated 259 ms decoder, guesses arrived 401 ms after speech instead of 559–560 ms. The worker starts at a falling voice signal or the first quiet hop on CUDA. Resumed speech discards the speculative result. |
| End of speech | 100 ms earlier for a complete question and 199 ms for “Next tab” in that replay | A 900 ms setting previously took 1,000 ms in 100 ms floating-point increments. Sample counts remove the extra hop. Six reversible commands use at most 500 ms. Confirmations retain the existing policy. |
| First spoken phrase | 30 and 113 ms earlier synthesis | Seven warm Kokoro runs per sample on CUDA. A long relative clause took 218 → 188 ms for the opening audio and a medium sentence with a comma took 242 → 129 ms. No speaker output was measured. |
| Desktop execution | 167 ms saved when hiding the board | Seven offscreen Qt trials per version. Median 201 → 34 ms. The GUI acknowledges hiding with a 32 ms grace period and keeps the 200 ms fallback. |
| Screenshot encoding | 37–62 ms saved per full 4K source frame in this benchmark | 23 alternating trials using synthetic pixels. High resolution took 122.90 → 61.21 ms and standard took 67.07 → 29.87 ms. JPEG bytes matched. One cropped view saved 5 ms and a crop requiring the copy fallback took 2 ms longer. |

The HTTP cancellation test used a loopback server delayed by 600 ms. Five trials per version gave a median of 601 → 20 ms to release the obsolete request. This benefit depends on when the request is cancelled. Claude CLI and OpenAI Responses already had cancellation mechanisms.

## Runtime behavior

- With low or medium effort, a narrow set of standalone definitions, spellings, unit questions and active-window questions can use a separate answer-only prompt. Claude CLI routes Opus to Sonnet and Sonnet to Haiku. Other vendors keep the selected model by default. Set `PEREGRINE_FAST_MODEL` to a model name within the current vendor, or to an empty string to disable the route. Higher efforts keep the full planner. The short route can only return speech. Errors, uncertain answers marked `defer`, and changed windows fall back to full planning.
- Linux tries CUDA FP16, CUDA INT8/FP16, then CPU. A runtime CUDA memory failure retries the same audio on the next configuration. On CPU, after at least a minute and three quiet seconds, it checks for 4,096 MiB free on the selected GPU. A replacement warms in the background and takes over when idle. Missing NVIDIA telemetry leaves CPU recognition running. The threshold leaves space for other applications but cannot reserve it.
- The log reports the recognition model, device and precision, available voice session providers, local completion, screenshot timing and short-answer timing. The existing first-reply timer measures a signal before desktop completion. Voice start precedes physical speaker latency.
- No real user screen or speech was sent to a remote model for benchmarking. The benchmark does not establish a new overall median, tail latency or transcription accuracy across speakers. Timings vary with machine load.

## Regression checks

Run `QT_QPA_PLATFORM=offscreen PEREGRINE_BACKEND=fake /usr/bin/python3 -m unittest discover tests` with loopback sockets available. The speech workers have their own dependencies. Run `.venv/bin/python -m unittest tests.test_stt tests.test_latency tests.test_tts tests.test_voice tests.test_whose` as well. The fake desktop records actions without operating real windows.

## Interrupting a spoken reply

With **Only me** enabled, the worker checks the most recent 600 ms of microphone audio every 100 ms while speech continues. It starts with the available audio and pre-roll. The speaker model needs at least 20 usable frames (about 215 ms). The check runs independently of transcription so it can detect a speaker change even during ongoing video dialogue. A match can hold playback but cannot authorize a command. The transcript still goes through the normal command and echo checks. Name-only mode still requires a name, and turning off **Only me** retains the traditional transcript-based interruption behavior.

During playback, both paths require a fresh speaker score of at least 0.34 (0.42 on strict). Calling Peregrine by name or saying “stop” cannot lower that threshold. Linux also attempts PipeWire echo cancellation. Speaker verification alone cannot distinguish a recording of the enrolled speaker from live speech.

### Paced replay on Linux

Five runs per version against commit `11d2beb`. Times in milliseconds from the first non-silent input sample, rounded to the nearest millisecond.

| Measurement | Before | After |
|---|---:|---:|
| Median time to stop the player | 804 | 514 |
| Median time to last detected tone on the virtual speaker monitor | 836 | 548 |
| Range of last detected tone | 834–843 | 536–563 |

The replay used Kokoro af_heart for a temporary in-memory reference and a separate utterance, “Open the calendar and show me the appointments for tomorrow.” Input was paced at 16 kHz through the real VAD and WeSpeaker model. The harness supplied immediate, stable transcript partials, applied the interruption checks in process, and sent Voice.stop through the TTS command reader to a running pacat process playing a buffered tone. A PipeWire null sink monitor read 5 ms blocks with 10 ms requested capture latency. These figures include monitor buffering and exclude physical microphone, speaker and interprocess transport delays. They describe one synthetic voice and phrase.

In a separate negative check, six Kokoro voices reading a stop request scored at most 0.327 against the installed profile across sliding windows. This small sample does not establish a false acceptance rate.
