# Decisions

Choices made while nobody was there to ask, newest first, each with its reason.

## 0.12.0: equal agents, one journal, a task list and a live view (2026-12-26)
Given: everything in `docs/shared-journal-design.md`, Opus for the agent that listens, a live view of every job, a task list that is worked off by itself.
What was measured is in section 7 there.

- **The former pattern stays as a setting** (`pattern=pair`), so there is a way back without a new package.
- **The front thinks little, long jobs more** (`front_effort`, low; `effort` for a job once it is handed over). The effort of a warm conversation can be
  changed, so no second agent is needed for that.
- **"Stop" ends what is running and leaves waiting tasks paused on the list.** Losing a list of wishes to one word would defeat its purpose.
- **A question left unanswered puts its job on the list as needing the user.** After a restart it is asked again: words from before approve nothing.
- **A plain answer or a click never enters the list.** Only what takes longer, or was handed to another agent, does.
- **Each sentence gets its own agent while the one before is still being thought about.** Joining them lost a question in the first comparison.
- **The live view sits at the bottom right** of the monitor in use, away from the pill at the top and most menus. 400 pixels wide.
- **Other sound is muted, not paused.** Pausing depends on the app, and could start something that was not playing.
- **Agents look things up through a fixed list of reading commands.** A free shell could change things without anybody seeing.
- **On a Mac** the front agent still waits for its turn to look; making that picture separately needs a Mac to test on.

## 0.11.2: a work agent for every job (2026-12-25)
Given: the talking agent opens as many work agents as it wants to coordinate; each job starts right away; they share the one screen safely.

- **Each job has its own agent: conversation, state, lookouts.** One warm agent is always in reserve, so a new job loses no time to a start.
- **Five jobs at once by default, 1 to 10 as a setting** (`workers`), counting those without the screen. Each costs about 170 MB of memory,
  and more than a few on one screen mostly wait for each other. A scheduled task gives way only when there is no room.
- **The screen goes round in turns** (`turns.py`), first come, first served. A turn is a look, or the commands of one reply. It ends when the
  model thinks, waits, watches, asks or is silent for 4 seconds.
- **Commands are only carried out on the picture they were written for.** When others had the screen in between, the job's window is raised
  first. If another job used that same window, or it is gone or looks different, nothing is done and the model gets a new screenshot. The
  price is a repeated step now and then; the other way, a click could land in the wrong place.
- **After two such misses in a row, a look and its commands become one turn**, so that two jobs in one window both get on.
- **A window that changes by itself (a video) also counts as different.** It costs a second look, for the same reason.
- **What you approved is not asked again** when the picture was out of date: exactly that line may be done once.
- **One question at a time, naming its job.** If your answer is about something else, the talking agent hears it too, and can open a job for it.
- **Jobs have a number and a subject** of a few words, which reports, questions and lookouts carry while others are in hand.
- **The agents of the last three finished jobs are kept**, so "merge them, then" goes to the one that found them.
- **Dropping a job ends the lookouts that were for it alone.**
- **Taking the mouse pauses only the jobs that use the screen** and those still waiting. One that only thinks goes on, and may
  use the screen when you may still have the mouse; take it again and that one pauses as well.
- **"Scroll down", "open Firefox" and the like are done at once while jobs run.** Shortcuts such as "close tab" become a job then, because the
  window in front may belong to another job.
- **A new model or effort counts for new jobs.** Running ones finish with the old.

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
