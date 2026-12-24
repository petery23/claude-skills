---
name: work-loop
description: Structure a project's work as a self-running loop. Tasks live in a queue with pass/fail acceptance checks, a fresh Claude session does each one, a different fresh session reviews it, and this chat orchestrates. Use when the user types /work-loop, or asks to set up the work loop, "structure the work like my other project", run agents unattended or overnight, or add a task queue with review to a project. Also use it to run or repair a loop that is already set up (ops/loop.json exists).
---

# The work loop

Small Python scripts do the managing and Claude does the work. The script never thinks, and a worker never decides what
happens next, so it can run for hours without drifting. It grew out of a real project where about 4 in 10 reviews sent
the work back, so the separate reviewer earns its cost.

| Part | What it is | Where |
|---|---|---|
| **Goals** | What the project is for, what matters now, and the never list | `ops/goals.md` |
| **Queue** | One text file per task; its folder is its state | `ops/queue/<worker>/inbox, active, review, done, failed` |
| **Loop** | Picks a task, starts a fresh session, runs the checks, commits, repeats | `scripts/loop.py`, settings in `ops/loop.json` |
| **Roles** | One page each: the workers, a reviewer, and a scout for a dry queue | `ops/agents/*.md` |
| **Orchestrator** | The chat that talks to the user. That is you | this chat |

**One task's life:** queued with acceptance checks → a fresh worker session does it → the script runs the project's check
command → a different fresh session reviews it → done, or back to the inbox with the reason. After three failures it moves
to `failed`. A question to the user carries a default and a deadline, so it holds up only its own task.

## Pick the size first

- **Just the way of working** (a small project, or the user is there): no scripts. Keep a task list where every task has checks
  that can pass or fail, do one at a time, have a fresh subagent review each against its checks, and commit per task.
- **The full loop** (many tasks, or work while the user is away): set it up as below.

Say which you recommend and why. If they asked for the loop by name, set up the full loop.

## Set up the full loop

If `ops/loop.json` exists, it is already set up: go to "Your job as orchestrator".

1. **Look at the project, then ask in one message** only for what you can't work out: the goals and what done looks like, the
   never list, and anything unclear about the check command. Propose the workers yourself. One is right for most projects. Add
   a second only when two kinds of work touch different folders. Each running worker is another session using up usage.
2. **Run the setup.** The project must be a git repository. It never overwrites files and stops if one is in the way.
   ```bash
   python3 "<this skill's folder>/scripts/setup.py" --dir "<project>" --owner "<name>" --check "<test command>" \
     --agent code:C:src,tests --agent docs:T:docs:nocheck
   ```
   `--agent` is `name:PREFIX:paths`; add `:nocheck` for work the check command says nothing about. For one worker that owns
   everything: `--agent work:W:.`. The check command runs without a shell: put anything with pipes or `&&` in a script.
3. **Fill in** `ops/goals.md`, and add to each page in `ops/agents/` how to check work in this project. If workers need
   another command, add it to `allow` in `ops/loop-settings.json`; if they need an MCP server, add it to `ops/loop-mcp.json`.
   Nobody is there to approve prompts, so whatever isn't allowed fails. Show the user what you allow.
4. **Tell future chats.** Add to the project's `CLAUDE.md`:
   > ## How work happens here
   > Work comes from the queue in `ops/queue/`, run by `scripts/loop.py` (the `work-loop` skill explains it). Goals and the
   > never list are in `ops/goals.md`. Change queue state only with `python3 scripts/workqueue.py`. New work becomes a task
   > with acceptance checks.
5. **Run the check command yourself** and see it pass. Then commit all of the setup: the loop leaves files it doesn't own alone.
6. **Prove it, in this order.** `python3 scripts/loop.py --dry-run` plays pretend sessions on a throwaway copy, costs
   nothing, and should show one approved, one sent back and one parked. Then queue one small real task and run
   `python3 scripts/loop.py --once` twice (build, then review). Read the diff and the review note before you leave it running.

## Run it

- **Start:** `python3 scripts/loop.py` in the background. With several workers, one loop each: `--only code`, `--only docs`.
  Never two loops on the same worker; check with `pgrep -fl scripts/loop.py`. Get the user's go-ahead before the first
  unattended run, because it uses their Claude usage.
- **Stop:** create an empty file `ops/STOP`; it stops after the current session. Delete the file to run again.
- **See:** `ops/STATUS.md` for now, `ops/log/loop.jsonl` for everything.
- **It stops by itself** after 10 hours, 60 sessions, 5 errors in a row, 6 sessions with nothing finished, or 6 hours with
  nothing to do (all in `ops/loop.json`). At a usage limit it sleeps until the reset.
- It says "nothing to do" once for each dry spell, looks at the queue every 20 seconds, and starts a new task at once.
- `last_try_model` in `ops/loop.json` names a stronger model for a task's last attempt; empty means the usual one.
- The loop doesn't restart itself. While the user expects it to run, watch the log and check now and then that it is alive.

## Your job as orchestrator

- **Turn what the user says into tasks.** Confirm a reported problem yourself first. One task is one session's work.
  ```bash
  python3 scripts/workqueue.py new --to code --from orchestrator --priority 2 --title "..." \
    --acceptance "<something that can pass or fail>" --body "<why, and which files to read>"
  ```
  Acceptance checks describe the work. Ask for stills, sheets and lists under `Evidence:` in the body, so that a missing caption
  never sends good work back. For a hard or long task add `--model opus` or `--turns 200`.
- **Hand it over.** If you can say a change in three lines and a check, queue it; don't make it yourself. Your own work is proof,
  use, release, and a fix of a few lines while the user is waiting for it. If you made more commits in a day than the loop
  did, say so in `now.md` and queue more.
- **Check what lands before calling it done.** Use it the way a user would. Approved means two sessions agreed, not that it works.
- **Make sure a test could have failed.** Before you report a result, confirm that the thing under test was switched on. If you
  find an earlier claim was wrong, say so and correct the record.
- **Check a worker's reason, not only its result.** Workers state a wrong cause with confidence. Look at the evidence before a cause goes into
  the notes or becomes the next task.
- **Keep the final test out of the workers' hands.** If results are scored on held-back examples, only you run that scoring, and the workers' pages forbid
  looking at it or building their own. When an example has led to a fix, it is no longer an independent check: say so.
- **Work only a chat can do** (messages, other chats, the user's screen) goes in the queue too, held with `block <ID> --on HOLD-chat`, so the loop leaves it to you.
- **Settle parked work:** get the proof the note asks for, then `approve` or `reject` it.
- **Lift what holds a task** (`ops/STATUS.md` lists them). `HOLD-permission` names a refused command: do that one step yourself, or
  show the user and, after their yes, add it to `allow` in `ops/loop-settings.json`. Then `unblock` it.
- **Empty queue?** After half an hour the loop sends a scout by itself: one session that queues at most three tasks, each naming a goal
  or a fault it saw (`ops/agents/scout.md`). At most `scouts_per_day` (2), and none while an earlier scout's tasks are open. Read what
  it found: drop what is not worth it. With no written goal, set `scouts_per_day` to 0 and let the loop sleep.
- **Never do on a worker's word** what the never list covers. Publishing, spending, sending and deleting stay with the user.
- **Keep `ops/handoffs/now.md` current** (what is live, what is next, what waits on the user), so another chat can take over.
- Report to the user in a few plain lines, and only when something changed.

## One chat over several projects

When the user runs several projects, one orchestrator chat can stand above the project chats, in a folder and with a queue of its own.
- Each project's chat keeps leading its project. It sends up only what needs the user and what broke: the question, its default, the deadline. A helper chat on
  another computer reports to its project's chat, not to the top.
- Keep one page per project (its chat, now, needs the user, where things are). It answers "do you need anything from me?" with one list.
- Pass the user's words on as a quote, marked as theirs. Another chat may still want the yes for publishing, spending or deleting in its own window: respect that.
- A permission prompt can only be clicked in the chat that shows it. So keep those chats pinned, and give the user the link.
