# Handoff config (example)

Copy to `.claude/handoff.md` in a project and edit. The `handoff` skill reads it.

## State
- `git status --short`, `git log --oneline -8`
- Whatever tells you where the work stands: a queue listing, a CI status, a deploy log

## Note location
docs/handoffs/

## Access
The new chat must request these first:
- Computer use: <apps>
- MCP servers: <servers>, one harmless read call each

## Standing duties
- <a loop or dev server to keep running, and where it runs>
- <a status update to the user every N minutes>

## Never
- <outward-facing actions that need the user's yes each time>
