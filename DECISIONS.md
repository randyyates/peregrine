# Decisions

Choices made while nobody was there to ask, newest first, each with its reason.

## 0.11.1: work in another agent's hands frees the screen (2026-12-25)
- **A job ends once its work is handed to Claude Code or another agent**, with a lookout to report the finish. Before, the work agent kept
  watching with `live`, and the user's next request waited for it. The queue is unchanged: jobs still take turns on the screen.

## 0.11.0: two agents (2026-12-25)
Given: one agent talks, one works, each with its own model and effort; all work is handed over; the user's exact words decide approvals.

- **The existing `model` and `effort` settings became the work agent's**, and `talk_model` and `talk_effort` are new. A setting from
  before therefore keeps doing the work it did. New defaults for talking: Haiku, low effort.
- **The talking agent gets no screenshots.** It has no use for them, and replies sooner without.
- **Jobs without the screen may only read and search the web.** What needs more comes back as a job for the work agent, which asks for
  approval aloud. A program with nobody watching it is not given the right to change things.
- **Such a job starts again when it is corrected**, because the `claude` command takes no additions on the way.
- **A quick step ends without a spoken report**: you see it happen. Hearing "it is ticked" after each click was slower and tiresome.
- **An error in a job is told once by voice**, instead of shown as an error as well.
- **During a lesson the work agent's words are spoken as they are**, not reworded: they belong to what it draws.
- **Taking the mouse pauses the jobs on the screen; "stop" ends all jobs.** Meta+Space ends them too while one uses the screen.
- **Silent mode and the end of listening end the jobs on the screen, as before.** The others go on; what they find during silent mode
  is told when it ends.
- **A scheduled task on the screen gives way when a job needs the screen**, and is tried again later. Talking alone no longer ends it.
- **The work agent may take 60 steps for a job** (one agent had 25): it now gets whole goals.
- **Reports that nobody asked for are worded by the talking model**, since that is talking.

### Checks by voice, with the real microphone
From the log of 2026-12-25.

| Check | Status |
|---|---|
| Spoken approval | PASS. 19:18:44 the work agent asked with `confirm`, "Yeah." was heard at 19:19:02 and it went on; 19:50:30 "Approved." was handed over as a job and acted on; 19:51:46 "Yes." was taken as a yes. A first "Yes." at 19:51:42 was taken for a murmur, and had to be said again |
| Correcting a running job | NOT RUN. The one spoken addition so far (19:48:07) reached a job that was still waiting its turn |
