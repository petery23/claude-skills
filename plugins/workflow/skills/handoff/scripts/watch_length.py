#!/usr/bin/env python3
"""Wait until this chat has grown too long, then print one line and exit.

Run it in the background from the chat it watches: the exit wakes the chat, and waiting costs no tokens.
It reads the chat's own transcript every --every minutes. Too long means the conversation was summarized
to make room, or its context holds --tokens or more. The first look comes after one full wait, so starting
it again simply means "look again later".
"""
import argparse
import fcntl
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def measure(transcript):
    """(tokens in context now, times summarized)"""
    tokens = summarized = 0
    with open(transcript, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:   # the last line may be half written
                continue
            if not isinstance(row, dict) or row.get("isSidechain"):
                continue
            if row.get("subtype") == "compact_boundary":
                summarized += 1
            usage = (row.get("message") or {}).get("usage") if row.get("type") == "assistant" else None
            if usage:
                now = sum(usage.get(k) or 0 for k in
                          ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                tokens = now or tokens
    return tokens, summarized


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--every", type=float, default=30, help="minutes between looks")
    ap.add_argument("--tokens", type=int, default=200_000)
    ap.add_argument("--now", action="store_true", help="print the length once and exit")
    ap.add_argument("--projects", type=Path, default=Path.home() / ".claude/projects")
    args = ap.parse_args()
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    found = list(args.projects.glob(f"*/{session}.jsonl")) if session else []
    if not found:
        print("Can't watch this chat's length: its transcript was not found.")
        return 1
    if args.now:
        print("{} tokens in context, summarized {} times".format(*measure(found[0])))
        return 0
    lock = open(Path(tempfile.gettempdir()) / f"handoff-watch-{session}.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("This chat's length is already being watched; nothing to do.")
        return 0
    while True:
        time.sleep(args.every * 60)
        if os.getppid() == 1:   # the chat is gone
            return 0
        tokens, summarized = measure(found[0])
        if summarized or tokens >= args.tokens:
            print(f"This chat is too long ({tokens} tokens in context, summarized {summarized} times): "
                  "hand it off now, following the handoff skill.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
