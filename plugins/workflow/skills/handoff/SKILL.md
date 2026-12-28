---
name: handoff
description: Hand the current chat over to a fresh one. Gathers the live state of the work, writes a hand-over note, winds this chat down, and starts a new session whose first job is to request app and connector access and make its first-time connections, then carry on. Use when the user types /handoff or asks to "hand off", "start a new chat", "move to a new chat" or "make a new orchestrator chat". Also use it on your own, without being asked and also when the user is away: in a chat titled <CURRENT>, keep its 30-minute length watch running, and hand off once the watch says the chat is too long.
---

# Handoff to a new chat

The user calls this when a chat is getting long, slow or confused. Do every step without asking, except where a step
says to ask. Keep what you write to the user short: what was handed over, plus a link to the new session.

## When to do it without being asked

The user wants long chats to hand themselves over, also when they are away (standing rule, 2026-12-22). This holds for
the chat titled `<CURRENT>`, and for any chat the user asks it of.

**Keep the length watch running.** When you take over a chat, and again whenever you notice it isn't running (it stops
when the app restarts), run this with Bash `run_in_background: true`:

```bash
python3 "<this skill's folder>/scripts/watch_length.py"
```

It looks at the chat's length every 30 minutes and costs nothing while it waits. It ends, and so wakes you, once the
chat has been summarized or holds 200,000 tokens. Don't use a cron or a Monitor for this: those wake the chat each time.

**When it wakes you:**
- At a natural break (nothing half done, nothing running that only this chat can finish), hand off right away. A
  question the user hasn't answered doesn't hold it up: put it in the note with its default.
- Otherwise finish that piece first and hand off at the end of the same turn. If you have to wait for something, start
  the watch again; it looks again in 30 minutes.
- Say it in one line first ("This chat is getting long, so I'm moving us to a fresh one"), then do the steps. Don't
  wait for an answer.
- The app may refuse `start_session` on a turn no person began (a wake-up, a finished watch). That is what the saved task
  in step 4 is for. Never ask the user to start a chat, press a card or paste a line: approving access is all they do.

Never hand off twice in a row without real work in between.

## 0. Read the project's handoff config

Look for project-specific instructions, in this order, and use the first one you find:
1. `.claude/handoff.md` in the project root
2. a `## Handoff` section in the project's `CLAUDE.md`
3. `HANDOFF.md` in the project root

The config can say:
- **State:** what to gather, as commands or checks
- **Note location:** where to write the note (default `docs/handoffs/`, or `.claude/handoffs/` if `docs/` doesn't exist)
- **Access:** which apps and connectors the new chat must request first
- **Standing duties:** loops to keep running, status updates, monitors
- **New chat:** how to start it, usually the id of a saved task (step 4), and on which model
- **Never:** the project's never-list

Where there's no config, use the defaults below and say in the note that the project has no handoff config yet.

## 1. Gather the live state

Run the checks from the config, in one or two Bash calls where you can. With no config, gather:
- `git status --short | head -20`, `git log --oneline -8` and the current branch
- background work this chat started (Monitors, background shells, subagents, terminal tabs) and whether each is
  still needed
- open PRs or CI runs this chat was watching, if any
- **From the conversation, which no file holds yet:** the user's decisions and preferences, requests still open,
  promises you made, workarounds that worked, things that failed, and anything the user forbade
- **What dies with this chat.** Background commands, timed waits and subagents belong to the chat that started them.
  Sort each one: a *timed job* (something that must happen at a set time) goes in the note with its time and exact
  command, for the new chat to start; a *running job* only this chat can finish stays here, and its result is passed on;
  a job with its own process (`ps -Ao pid,ppid`: parent 1) or a scheduler lives on by itself
- **Files only this chat can count on:** helper scripts, lists and backups in the scratch folder that the new chat needs. Copy them to a
  lasting place, fix the paths inside them, and run one there once
- Look up every time and state you put in the note (due times, "posted", "ready") in its file or log now; don't write it from memory

## 2. Write the hand-over note

Name it `handoff-<YYYY-MM-DD>-<HHMM>.md` (UTC) and put it where the config says. Keep it tight, with these sections:
- **State:** what's done, what's shipped or published, and what's done but not shipped yet
- **In flight:** what's running, in which chat or process, what's next, what's stuck and why
- **Timed jobs to start:** time, exact command, and whether a second run is harmless (leave out if there are none)
- **Waiting on the user:** decisions, approvals, their own tasks, each with its default
- **The user said this chat:** instructions and preferences to carry over, in their words where short
- **Machine:** local servers, terminal tab ids, open apps and why, tricks that worked here
- **Don't:** the project's never-list, plus anything forbidden in this chat

Point to older notes rather than copying them. Never put secrets, tokens or passwords in the note.

## 3. Wind this chat down

- Stop this chat's Monitors and background waits (TaskStop), its length watch included, so nothing arrives twice. Timed
  jobs that send, post or delete are stopped here **before** the new chat is told to start its own; then the new chat starts them
  first of all, so none is missed. If the new chat never answers, start them here again.
- **Only one chat acts in public.** From the moment the new chat is told to take over, this one posts, answers, sends and
  deletes nothing, also when the user writes here: it passes their words on with `SendMessage` and says so in one line.
- If you used computer use, release it: `app_release`, then `release_full_control`.
- Leave long-running work the new chat will take over (loops, dev servers) running. Stop only what this chat started
  and the new chat won't need.

## 4. Start the new session

**With a saved task (use this whenever the config names one).** A saved task is the app's own way to open a chat with nobody
there, so it also works when the user is away. Write and commit the note first, because the new chat knows only the task's
prompt and that note. Then:
1. Call `mcp__scheduled-tasks__run_scheduled_task` with the task's id. If it refuses, call `update_scheduled_task` with
   `fireAt` two minutes from now.
2. Leave this chat's watches on. When the new chat messages that it has taken over, stop them, finish what is
   still yours, and go to step 5. The new
   chat sets the titles and the pin itself, so skip the rest of this step. The app refuses to pin a chat that a saved task
   opened until the user has written in it (a message from another chat doesn't count). So the new chat tries at once, again as
   the first thing it does when the user first writes there, and at each recurring wake-up until it works. It never waits to
   be told.
3. If `list_task_runs` shows no new chat within 10 minutes, stay the `<CURRENT>` chat, carry on with the work, and try again
   at the next wake-up. Tell the user once, in one line.

**No saved task yet?** If the user wants handoffs to happen by themselves, make one the next time they write:
`create_scheduled_task` with no schedule, and a prompt that holds for every handoff: read the project's rules, this config and
the newest note; take the `<CURRENT>` title and the pin (with the retry above); start the length watch and the standing duties; message the old chat;
send the user a notification before asking for access; then carry on with the note. Put its id in the config under "New chat".

**Otherwise, on a turn the user began,** start it directly:


Load `mcp__ccd_session__start_session` with ToolSearch if it's deferred. Call it with initiation "user_asked",
context "fresh", `use_worktree: false`, a `cwd` of the project root, a short title such as "<project> (<date> <time>)", a
`background` of two or three sentences on what the project is and what this chat was doing, and this prompt (fill
in the parts in angle brackets):

> You are taking over from a previous chat on <project>. Read `CLAUDE.md`, <the config file, if any> and
> <the hand-over note> first.
>
> **First, start the length watch** the `handoff` skill describes (<full path to `watch_length.py`>), in the background.
>
> **First-time setup, before any other work.** <User here:> Do each step now, so the user can approve every prompt in
> one sitting. <User away:> The user is away. Skip any step that would show an approval prompt, list it, and do it when
> they next write; until then carry on with everything that doesn't need it:
> <for each app or connector in the config's Access list, one line on how to touch it. Defaults:>
> 1. Computer use, if the work needs the user's apps: load the computer-use tools (ToolSearch "computer-use",
>    max_results 50), call `request_access` for the apps the note lists, and take one screenshot to confirm it works.
> 2. Each MCP server or connector the work uses: make one harmless read call (list or status) so its access prompt
>    comes up now.
> 3. Load the deferred tools you'll use again and again in one ToolSearch call.
>
> Then tell the user in 3 lines which accesses are granted and which are missing. If a step needs them at the
> computer, say exactly what to click.
>
> **Then start the note's timed jobs**, after checking that none has already run, and check that each is running.
>
> **Then take over** the standing duties in the note (<loops, status updates, monitors>) and carry on with its open
> items. Follow the Don't list. Ask before anything outward-facing (publishing, pushing, sending, spending).

Right after it starts, move it to the top level of the sidebar so handoffs don't nest inside each other: load
`mcp__ccd_session_mgmt__detach_session` and call it with the new session's id. If this chat was itself started by
another session, also call it with "self".

Then mark which chat is live: the one titled `<CURRENT>` is always the pinned one. Load `mcp__ccd_session_mgmt__set_session_title` and:
- give the new session the title `<CURRENT> <title>`
- take `<CURRENT> ` off the start of this chat's title (session_id "self"), if it's there
- with `mcp__ccd_session_mgmt__list_sessions`, find any other chat in this project whose title starts with
  `<CURRENT>` and take the prefix off it too, so only one chat per project carries it
- pin the live chat and only that one: load `mcp__ccd_sidebar__set_pinned`, call it with the new session's id and
  `pinned: true`, then with `pinned: false` for "self" and for any chat you took the prefix off

If start_session isn't available or is refused, use a saved task (above). Don't give the user a prompt to paste.

**The all-clear.** The new chat answers the old one with one line: which timed jobs and watches run, that it holds the title and the
pin, and what failed. Check that against the note, item by item. Only then is the handoff complete, and only then may the user be told
that things go on without them. Name anything that still needs them, or say that nothing does.

## 5. Archive the old chat once it is done

The user wants handed-over chats out of the way (standing rule, 2026-12-24), but some still have work to finish, so an
old chat goes only when nothing is left in it. Archiving can be undone: the chat stays in the Archived list.

**The old chat archives itself**, as the very last thing it does, when all of these are true:
- the new chat has answered that it took over
- nothing of its own is running or due: no subagent, background command, Monitor or timed wait, and no session it started
  that still reports to it
- everything it promised is passed on: reports forwarded, files committed or named to the new chat
- the user isn't using it: their last message there is answered, and that answer isn't from this same turn

Until then it finishes its work and looks again at the end of every turn. To archive:
1. Move every session it started that should live on (the new chat, standby chats) to the top level with
   `mcp__ccd_session_mgmt__detach_session`: finished side sessions are archived along with their parent.
2. Unpin itself with `mcp__ccd_sidebar__set_pinned`: a pinned chat can't be archived.
3. Send the new chat one line: "Everything is passed on. I'm archiving myself."
4. Call `mcp__ccd_session_mgmt__archive_session` with `session_id: "self"`. The chat ends there, so nothing may come after it.

**The new chat sweeps up what stayed behind.** At a natural break after it took over, and again before it hands off itself,
it lists this project's sessions. A chat that was handed over earlier, is idle, isn't pinned, and has no unanswered message
from the user in its last events gets archived by its id. Leave alone: standby chats, a chat that says `needs_input`, one
that is working, and any chat that never was the project's `<CURRENT>` chat. Tell the user in one line which ones went.

If the app refuses, leave the chat, and say so once. Never delete a session.

## 6. Tell the user

If the user is waiting for the handoff, say in one line that it is under way, and give the all-clear (end of step 4) as soon as it holds.
With a saved task the new chat does the telling; say one line here. Otherwise, in 3 or 4 lines: the note's path, a link to the
new session (`[title](#local_<id>)` from the tool result), that this chat's background work and screen control are off, and
that the new chat will ask for access once at the start.
