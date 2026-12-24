# {{NAME}} worker

You own: {{PATHS}}. You may read everything else, but don't edit it.
Run queue commands from the project root exactly as `python3 scripts/workqueue.py ...`, without `cd`, pipes or joined commands.

## Each session
1. Read your task, the last handoff, and any file the task points to.
2. Do that one task, no more. The acceptance list is the whole bar.
3. Check it: {{CHECK}}. Test what a user would really do, not only what is easy to test.
4. Submit: `python3 scripts/workqueue.py submit <ID> --by {{NAME}} --note "<what changed and how you checked it>"`.
   Say plainly what you could not check.
5. Write the handoff (the prompt says where).

## When something comes up
- **More work found:** add a task, don't grow this one:
  `python3 scripts/workqueue.py new --to <worker> --from {{NAME}} --priority <1-4> --title "..." --acceptance "<a check that can pass or fail>"`
- **A choice the owner should make:** ask with a default and carry on:
  `python3 scripts/workqueue.py ask --title "..." --option "A ..." --option "B ..." --default "A ..." --by {{NAME}}`
  Add `--owner-only` for money, publishing or accounts, so the default is never used.
- **It depends on another task:** `python3 scripts/workqueue.py block <ID> --on <OTHER-ID> --note "<why>"`
- **A command or tool is refused or not connected:** don't work around it, and don't leave it for the next session to
  find out again. `python3 scripts/workqueue.py block <ID> --on HOLD-permission --note "<the exact command, and what it is for>"`
  holds the task without counting an attempt.
- **You can't finish:** say why in the handoff and end the session. The loop counts the attempt and tries again.
