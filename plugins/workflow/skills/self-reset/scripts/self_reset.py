#!/usr/bin/env python3
"""The switch and the alarm of the self-reset skill.

  self_reset.py on --me local_... [--helper local_...] [--notes DIR] [--task ID] [--after 2]
        this chat resets itself from now on. After a clear, `on --me local_...` alone is enough: the rest is remembered.
  self_reset.py off --me local_...      stop it
  self_reset.py list                    every chat that has it on
  self_reset.py stop | compact          the plugin's two hooks, hooks/hooks.json (they read the hook's JSON on stdin)

A chat keeps its app id (local_...) through a clear, but Claude Code gives it a new session id, so the app id names the file and the
session id in it is written anew each time. A chat that is not switched on is never touched."""
import argparse
import json
import os
import sys
import time
from pathlib import Path

STATE = Path(os.environ.get("SELF_RESET_STATE") or Path.home() / ".claude/self-reset")
SKILL = Path(__file__).resolve().parents[1] / "SKILL.md"
AGAIN = 20 * 60   # seconds before a chat that is finishing a piece is told again


def summaries(transcript):
    """How often this conversation was summarized. A cleared chat has a new transcript, so it starts at 0."""
    count = 0
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if "compact_boundary" in line:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                count += isinstance(row, dict) and row.get("subtype") == "compact_boundary" and not row.get("isSidechain")
    return count


def mine(session):
    for f in STATE.glob("local_*.json"):
        d = json.loads(f.read_text())
        if d.get("session") == session:
            return f, d
    return None, None


def hook(kind):
    said = json.load(sys.stdin)
    f, d = mine(said.get("session_id"))
    if not d:
        return
    if kind == "compact":
        if said.get("source") == "compact":
            print(f"You were just summarized. Read the project's CLAUDE.md and the newest note in {d['notes']} again; where the summary and a file disagree, the file counts.")
        return
    if said.get("stop_hook_active") or time.time() - d.get("told", 0) < AGAIN or (n := summaries(said["transcript_path"])) < d["after"]:
        return
    d["told"] = time.time()
    f.write_text(json.dumps(d, indent=1))
    print(json.dumps({"decision": "block", "reason": f"This chat is full (summarized {n} times). Reset it now, without asking the user: follow \"Reset\" in {SKILL}. "
                      f"Helper: {d.get('helper') or 'none yet'}. Notes: {d['notes']}. If one piece is half done, finish that piece first and nothing else."}))


def main():
    if sys.argv[1:2] in (["stop"], ["compact"]):
        try:
            hook(sys.argv[1])
        except Exception as exc:  # noqa: BLE001 - a fault here must never keep a chat from ending its turn
            print(f"self-reset: {type(exc).__name__}: {exc}", file=sys.stderr)
        return
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("do", choices=["on", "off", "list"])
    ap.add_argument("--me")
    ap.add_argument("--helper")
    ap.add_argument("--notes")
    ap.add_argument("--task")
    ap.add_argument("--after", type=int)
    a = ap.parse_args()
    if a.do == "list":
        for f in sorted(STATE.glob("local_*.json")):
            print(f.stem, f.read_text())
        return
    if not (a.me or "").startswith("local_"):
        ap.error("--me needs this chat's app id, local_... (get_session \"self\")")
    f = STATE / f"{a.me}.json"
    if a.do == "off":
        f.unlink(missing_ok=True)
        print("Off: this chat no longer resets itself.")
        return
    d = json.loads(f.read_text()) if f.is_file() else {"notes": str(Path.cwd() / "docs/handoffs"), "after": 2}
    d.update({k: v for k, v in (("helper", a.helper), ("notes", a.notes and str(Path(a.notes).resolve())), ("task", a.task), ("after", a.after)) if v})
    d.update(session=os.environ["CLAUDE_CODE_SESSION_ID"], project=d.get("project") or str(Path.cwd()), told=0)
    STATE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, indent=1))
    print("On:", json.dumps(d))


if __name__ == "__main__":
    main()
