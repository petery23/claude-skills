---
name: self-reset
description: Makes this chat reset itself whenever it gets full, for good, after one call. It writes a hand-over note, clears itself, and a small helper chat wakes it with the note, so the user keeps the same chat, title, pin and settings. Use when the user types /self-reset or asks for "the clearing the same chat method", "make this chat reset itself", "hand off by itself in the same chat" or "never let this chat get full". Also follow its "Reset" part whenever a message says this chat is full, and its "After waking" part when a message says this chat was just cleared on purpose.
---

# Self-reset: the same chat, emptied and refilled by itself

The user calls this **once** in a chat. From then on a hook watches that chat and tells it when it is full (summarized twice). The chat then
resets itself with nobody there. The user never calls it again, not even after a reset: every wake-up switches it on anew.

A cleared chat can't wake itself, so it needs a **helper**: one small chat on the same computer that only sends one message. It stays the
same through all resets. Script: `<this skill's folder>/scripts/self_reset.py`, called `RESET` below.

The user's call of this skill is the yes to `clear_session` on "self", for these resets and nothing else.

## Set up (the one call)

If `RESET list` already has this chat with a helper that still exists, only do step 4 and say that it was already on.

0. A chat in a scratch folder has no lasting place for its notes: make a folder for the project (git) and move the chat there with `change_directory` first.
1. This chat's app id: `get_session` "self" (`local_...`). If its permission mode is one that asks before tools, say in one line that a
   reset may then wait for a click, and that only a mode that doesn't ask lets it run with nobody there. Don't change the mode yourself.
2. **Helper.** `start_session`, initiation "user_asked", context "fresh", `use_worktree: false`, title "HELPER <project>", a cheap model
   (Haiku or Sonnet), with the prompt under "The helper's prompt". Then `detach_session` with its id. Don't archive it, ever.
3. **Spare for a lost helper:** `create_scheduled_task` without any schedule (it costs nothing until it is run), id `<project>-reset-helper`, with the same prompt.
4. Switch on: `python3 RESET on --me <this chat's id> --helper <helper's id> --notes <folder> --task <task id>`. Folder: what the project's
   `.claude/handoff.md` or `CLAUDE.md` says, else `docs/handoffs`.
5. The alarm is two hooks that come with this plugin (`hooks/hooks.json`): Stop, and SessionStart after a summary. They do nothing in a chat that isn't switched on. A chat that was
   open before the plugin was installed or updated may need a restart of the app.
6. **Rehearse once, now,** while the user is there, so that every approval comes up in front of them: tell them in one line that this chat will
   empty itself and be back in about two minutes, then do "Reset". Not while an answer from another chat is due: a message that waits for this
   chat makes the app drop the clear. End the turn, let the answers come in, then rehearse. Skip it only if the user says so or work is running that a clear would stop.

### The helper's prompt
> You are the helper of the chat "<title>" (`<its id>`) in <project folder>. You do no work and change no files. First look once with `list_events` at that chat, limit 1,
> and answer it with `SendMessage`: "helper ready". Then wait. When that chat (or one with the same id) asks for a reset, answer "ready" with `SendMessage` at once.
> Then wait 60 seconds (Bash `sleep 60`) and look with `list_events` at that chat; repeat until it shows no messages, at most ten minutes. As soon as it is empty, send it exactly the wake
> message it gave you. Look again after a minute whether it is working; if not, send it once more. If it still has messages after ten minutes, send "not cleared". Then wait for the next
> reset; there will be many. Never clear, archive or start anything yourself.

## Reset (when told that this chat is full)

Don't ask the user anything. Open questions go into the note.

1. Finish the piece in hand and nothing else. End subagents and background commands that only this chat uses: a clear stops them. Work that
   must live on has to be started detached (`nohup ... &`), and the note says how to look at it.
2. Write the note `handoff-<YYYY-MM-DD>-<HHMM>.md` (UTC) in the notes folder. It must stand on its own: what is done, running and next; exact paths and ids; every decision
   and wish of the user from this chat in their words; open questions with their defaults; reminders and waits to set again; app permissions (screen control) this chat had; what is forbidden.
   Whatever the user has not read yet goes in too, word for word, to be told after waking: an emptied chat shows them nothing of it.
   No passwords or keys. Commit it if the project commits its notes.
3. Send the helper, with `SendMessage` to its id: "Reset. Answer ready now. Wake message: 'You are the chat <title> (<this chat's id>) and were just cleared on purpose. Use the
   self-reset skill, part After waking, with the note <full path>.'" Wait for "ready" (Bash `sleep 30`, up to five minutes). A message may reach this chat only when its
   turn ends, so look at the helper with `list_events` too: "ready" sent there counts.
4. No "ready": make a new helper with `start_session`; refused, then `run_scheduled_task` with the spare task's id. Find its id with `list_sessions`, store it
   with `RESET on --me <id> --helper <new id>`, and repeat step 3. Nothing works: stay as you are, go on working, tell the user once in one line. The app summarizes the chat meanwhile, nothing is lost.
5. One short line to the user, then `clear_session` with "self" as the **very last** call of the turn. Write nothing after it: a message drops the clear.
6. "Not cleared" comes back: try once more when the user is not writing, else go on as in step 4's last sentence.

## After waking

1. `python3 RESET on --me <this chat's id>` first of all. A clear gives the chat a new inner id; without this line the next reset would not come.
2. Read the project's `CLAUDE.md`, its `.claude/handoff.md` if there is one, and the note. Set the reminders and background waits again.
   Permissions for screen control are gone after a clear: ask for them again when the user is there, not when the work already needs them.
3. One line to the user: the chat was emptied on purpose and everything goes on. Then carry on with the note's next step. Right after the rehearsal: say that it worked and that they never
   have to call it again.

## Good to know
- Title, folder, permission mode and pin stay. "Undo clear" in the app brings the old conversation back.
- A clear ends reminders (`CronCreate`), background waits and subagents. What must happen at a fixed time belongs in a job outside the chat: detached, launchd or a saved task.
- The computer must be on and the app open. A helper on another computer can't wake this chat.
- Don't switch it on in a project that has a hook of its own for this; two alarms would both fire.
- Stop it for good: `RESET off --me <id>`, then the helper may be archived.
