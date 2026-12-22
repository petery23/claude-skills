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
- If the app refuses to start the session, don't work around it, and don't start the watch again until the user has
  written: each wake would only be refused again. Known case (2026-12-22): on Remote Control, a chat that was itself
  started by another chat may not start one. Write the note, stay the `<CURRENT>` chat, and give the user one line to
  paste into a new chat they open themselves: "Take over from <path of the note>". Try again on their next message
  only if what the refusal named has changed.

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

## 2. Write the hand-over note

Name it `handoff-<YYYY-MM-DD>-<HHMM>.md` (UTC) and put it where the config says. Keep it tight, with these sections:
- **State:** what's done, what's shipped or published, and what's done but not shipped yet
- **In flight:** what's running, what's next, what's stuck and why
- **Waiting on the user:** decisions, approvals, their own tasks, each with its default
- **The user said this chat:** instructions and preferences to carry over, in their words where short
- **Machine:** local servers, terminal tab ids, open apps and why, tricks that worked here
- **Don't:** the project's never-list, plus anything forbidden in this chat

Point to older notes rather than copying them. Never put secrets, tokens or passwords in the note.

## 3. Wind this chat down

- Stop this chat's Monitors and background waits (TaskStop), its length watch included, so nothing arrives twice.
- If you used computer use, release it: `app_release`, then `release_full_control`.
- Leave long-running work the new chat will take over (loops, dev servers) running. Stop only what this chat started
  and the new chat won't need.

## 4. Start the new session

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

If start_session isn't available or is refused, give the user that prompt to paste into a new chat themselves.

## 5. Tell the user

In 3 or 4 lines: the note's path, a link to the new session (`[title](#local_<id>)` from the tool result), that this
chat's background work and screen control are off, and that the new chat will ask for access once at the start.
