#!/usr/bin/env python3
"""The loop that keeps the agents working for hours or days unattended.

Each episode: settle decisions -> pick the next queue item -> run one fresh Claude Code session
(`claude -p`) as the right agent -> run the checks -> update ops/STATUS.md -> commit.

Polls when idle, within the configured limits. Stops on ops/STOP, time, episode, budget or idle limits,
too many errors in a row, or several episodes with nothing finished.
Settings live in ops/loop.json. Standard library only.

    python3 scripts/loop.py              # run with ops/loop.json
    python3 scripts/loop.py --once       # one episode, then stop (good for a first try)
    python3 scripts/loop.py --dry-run    # practice: pretend agents on a throwaway queue
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workqueue as q  # noqa: E402  (scripts/workqueue.py)

ROOT = q.ROOT
OPS = ROOT / "ops"
CONFIG = OPS / "loop.json"
STATUS = OPS / "STATUS.md"
LOG = OPS / "log" / "loop.jsonl"
STOP = OPS / "STOP"
FEEDBACK = OPS / "feedback" / "inbox.md"
FEEDBACK_MARK = "<!-- write below this line -->"
USAGE_LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "overloaded", "limit reached", "try again later",
                     "hit your limit")

DEFAULTS = {
    "max_hours": 10,
    "max_episodes": 60,
    "max_consecutive_errors": 5,
    "no_progress_episodes": 6,
    "max_open_decisions": 5,
    "episode_timeout_minutes": 50,
    "usage_limit_wait_minutes": 30,
    "retry_rest_minutes": 30,
    "idle_wait_minutes": 10,
    "max_idle_waits": 432,
    "scouts_per_day": 2,          # with nothing to do, a session that looks for faults; 0 turns it off
    "scout_after_idle_waits": 3,
    "scout_worker": None,         # whose loop sends the scout; the first worker when empty
    "last_try_model": None,       # a stronger model for a task's last attempt, such as "opus"
    "exit_when_idle": False,
    "max_budget_usd": None,
    "claude_command": "claude",
    "claude_args": ["--output-format", "json", "--max-turns", "80", "--permission-mode", "acceptEdits"],
    "check_command": None,
    "owner_name": "the owner",
    "git_commit": True,
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    return cfg


def log(event: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    event = {"at": q.iso(q.now()), **event}
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")
    print(json.dumps(event), flush=True)


def recent_log(n: int) -> list[dict]:
    if not LOG.exists():
        return []
    lines = LOG.read_text(encoding="utf-8").splitlines()[-n:]
    return [json.loads(line) for line in lines if line.strip()]


def run(cmd: str | list[str], timeout: int | None = None, stdin: str | None = None) -> subprocess.CompletedProcess:
    args = shlex.split(cmd) if isinstance(cmd, str) else cmd
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, input=stdin)


# ---------- prompt ----------

def build_prompt(role: str, item: q.Item, only: str | None = None) -> str:
    owner = load_config()["owner_name"]
    scouting = item.data.get("kind") == "scout" and role != "review"
    role_file = OPS / "agents" / ("scout.md" if scouting else f"{role}.md")
    handoff_file = OPS / "handoffs" / f"latest-{only or 'all'}.md"
    handoff = handoff_file.read_text(encoding="utf-8") if handoff_file.exists() else "(none yet)"
    answered = [d for _, d, _ in q.decisions() if d.get("status") in ("answered", "defaulted")][-10:]
    decided = "\n".join(f"- {d.get('id')} {d.get('title')}: {d.get('answer')}" for d in answered) or "(none)"
    rel = item.path.relative_to(ROOT)
    return f"""You are the {role} agent in an unattended build. Nobody is watching; do not ask questions in chat.
Read these first: {role_file.relative_to(ROOT)}, then ops/goals.md (what this project is for, and what you must never do).

Your one task this session is {item.id}. Its file is {rel}:

{item.path.read_text(encoding="utf-8")}

Last handoff from the previous session:
{handoff}

Decisions {owner} has settled recently:
{decided}

When you finish, write a handoff of at most 8 lines to {handoff_file.relative_to(ROOT).as_posix()} (what you did, what's next,
anything odd), then end the session. Use scripts/workqueue.py for every queue change; never move queue files by hand.
"""


# ---------- status page ----------

def write_status(state: str, cfg: dict, started: datetime, episodes: int) -> None:
    items = q.all_items()
    counts: dict[str, int] = {}
    for i in items:
        key = f"{i.data.get('to')}/{i.data.get('status')}"
        counts[key] = counts.get(key, 0) + 1
    open_d = q.open_decisions()
    failed = [i for i in items if i.data.get("status") == "failed"]
    last = recent_log(8)
    lines = [
        "<!-- AUTO START: the loop rewrites this part. Write your notes below AUTO END. -->",
        f"**Loop:** {state}  ",
        f"**Updated:** {q.iso(q.now())}  ",
        f"**Running since:** {q.iso(started)} ({episodes} episodes)",
        "",
        "**Waiting on you:** " + (f"{len(open_d)} decision(s) in ops/decisions/" if open_d else "nothing"),
    ]
    for d in open_d:
        lines.append(f"- {d.get('id')} {d.get('title')} (default {d.get('default')!r} after {d.get('default_after')})")
    lines += ["", "**Queue:** " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "empty")]
    if failed:
        lines.append("**Gave up on:** " + ", ".join(f"{i.id} {i.data.get('title')}" for i in failed))
    lines += ["", "**Waiting on the orchestrator**"]
    held = []
    for i in items:
        if i.data.get("status") != "queued":
            continue
        holds = ", ".join(str(dep) for dep in i.data.get("blocked_by") or [] if str(dep).startswith("HOLD-"))
        if not holds:
            continue
        proof = f" — proof owed: {i.data['proof_owed']}" if i.parked else ""
        if i.data.get("permission_needed"):
            proof += f" — permission needed: {i.data['permission_needed']}"
        held.append(f"- {i.id} {i.data.get('title')} ({holds}){proof}")
    lines.extend(held or ["Nothing held."])
    lines += ["", "**Last episodes:**"]
    for e in last:
        if e.get("event") == "episode":
            lines.append(f"- {e['at']} {e.get('role')} {e.get('item')} -> {e.get('outcome')}")
    lines.append("<!-- AUTO END -->")
    auto = "\n".join(lines)
    text = STATUS.read_text(encoding="utf-8") if STATUS.exists() else "# Status\n\n<!-- AUTO START --><!-- AUTO END -->\n"
    if "<!-- AUTO START" in text and "<!-- AUTO END -->" in text:
        head = text.split("<!-- AUTO START", 1)[0]
        tail = text.split("<!-- AUTO END -->", 1)[1]
        text = head + auto + tail
    else:
        text = text.rstrip() + "\n\n" + auto + "\n"
    STATUS.write_text(text, encoding="utf-8")


def owns_path(path: str, owner: str | None) -> bool:
    if path.startswith("ops/queue/"):
        return path.startswith(f"ops/queue/{owner}/")
    if path.startswith("ops/handoffs/latest-"):
        return path in (f"ops/handoffs/latest-{owner}.md", "ops/handoffs/latest-all.md")
    if path.startswith("ops/"):
        return True
    for own in q.AGENT_CONFIG.get(owner or "", {}).get("paths") or []:
        own = own.rstrip("/")
        if own == "." or path == own or path.startswith(own + "/"):
            return True
    return False


def git_commit(message: str, owner: str | None = None) -> bool:
    """Scope both staging and commit, even when another loop has already staged its files."""
    if not (ROOT / ".git").exists():
        return True
    reported = set()
    for attempt in range(5):
        try:
            # Treat a rename across ownership boundaries as a deletion and an addition.
            status = run(["git", "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"])
            status.check_returncode()
            changes = {row[3:]: row[:2] for row in status.stdout.split("\0") if row}
            paths = [path for path in changes if owns_path(path, owner)]
            other = changes.keys() - set(paths) - reported
            if other:
                log({"event": "git_left_dirty", "to": owner, "paths": sorted(other)})
                reported.update(other)
            if not paths:
                return True

            # Already-staged deletions have no index entry for git add to match.
            unstaged = [path for path in paths if changes[path][1] != " "]
            if unstaged:
                run(["git", "--literal-pathspecs", "add", "--", *unstaged]).check_returncode()
            run(["git", "--literal-pathspecs", "commit", "--only", "--no-verify", "-m", message,
                 "--", *paths]).check_returncode()
            return True
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            # Refresh the list after contention. The other loop may have committed shared ops files.
            if attempt < 4 and any(s in detail for s in ("index.lock", "cannot lock ref", "nothing to commit",
                                                         "no changes added to commit", "did not match any files")):
                time.sleep(0.1 * (attempt + 1))
                continue
            log({"event": "git_error", "to": owner, "exit_code": exc.returncode, "message": detail})
            return False
        except OSError as exc:
            log({"event": "git_error", "to": owner, "message": str(exc)})
            return False


# ---------- one episode ----------

def with_option(args: list[str], name: str, value) -> list[str]:
    """The same arguments with one option's value replaced, or added when it was not there."""
    args = list(args)
    if name in args[:-1]:
        args[args.index(name) + 1] = str(value)
        return args
    return args + [name, str(value)]


def session_args(cfg: dict, item: q.Item, role: str) -> list[str]:
    """A task may ask for a model and for turns, and its last attempt gets the stronger model. Reviews never do."""
    args = list(cfg["claude_args"])
    if role == "review":
        return args
    model, turns = item.data.get("model"), item.data.get("turns")
    attempts, most = int(item.data.get("attempts") or 0), int(item.data.get("max_attempts") or 3)
    if attempts and attempts >= most - 1 and cfg.get("last_try_model"):
        model = cfg["last_try_model"]
    if model:
        args = with_option(args, "--model", model)
    if turns:
        args = with_option(args, "--max-turns", turns)
    return args


def run_agent(cfg: dict, prompt: str, dry_run: bool) -> tuple[str, float, str]:
    """Returns (kind, cost, text). kind is ok | error | usage_limit | timeout."""
    if dry_run:
        cmd = [sys.executable, str(ROOT / "scripts" / "fake_claude.py")]
    else:
        cmd = shlex.split(cfg["claude_command"]) + list(cfg["claude_args"])
    try:
        # The prompt goes on stdin: Windows caps a command line at ~32k chars and prompts run past 80k.
        proc = run(cmd + ["-p"], timeout=int(cfg["episode_timeout_minutes"]) * 60, stdin=prompt)
    except subprocess.TimeoutExpired:
        return "timeout", 0.0, "session ran past the episode time limit"
    except FileNotFoundError:
        return "error", 0.0, f"could not start {cmd[0]!r}; is Claude Code installed and on PATH?"
    text = (proc.stdout or "") + (proc.stderr or "")
    cost, is_error, result_text = 0.0, proc.returncode != 0, text
    try:
        data = json.loads(proc.stdout)
        cost = float(data.get("total_cost_usd") or 0)
        is_error = bool(data.get("is_error")) or proc.returncode != 0
        result_text = str(data.get("result") or text)
        if data.get("subtype") == "error_max_turns":  # not a usage limit, whatever words are in the text
            return "error", cost, "ran out of turns: split the task, or give it more with --turns"
    except (ValueError, TypeError):
        pass
    if any(w in text.lower() for w in USAGE_LIMIT_WORDS) and is_error:
        found = re.search(r"resets?\s[^\n]{0,40}", text, re.IGNORECASE)  # keep the reset time, wherever it was
        return "usage_limit", cost, (found.group(0) + " | " if found else "") + result_text[-300:]
    return ("error" if is_error else "ok"), cost, result_text[-500:]


def usage_wait_seconds(text: str, fallback_minutes: int, now: datetime | None = None) -> int:
    """Seconds to sleep after a usage limit: until the reset time in the message plus 1 minute.

    Understands "resets 7:50am", "resets 7am", "resets at 19:50" (local time). Falls back to the fixed wait."""
    now = now or datetime.now()
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?", text, re.IGNORECASE)
    if not m:
        return fallback_minutes * 60
    if not m.group(2) and not m.group(3):  # a bare number ("resets 2026-12-22") is not a time
        return fallback_minutes * 60
    hour, minute = int(m.group(1)), int(m.group(2) or 0)
    ampm = (m.group(3) or "").lower().replace(".", "")
    if ampm == "pm" and hour != 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return fallback_minutes * 60
    reset = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if reset <= now:
        if now - reset < timedelta(minutes=10):  # just passed (clocks differ a little): try again soon
            return 60
        reset += timedelta(days=1)
    return int((reset - now).total_seconds()) + 60


def queue_feedback() -> str | None:
    """When the owner has written feedback, make sure a top-priority task exists to turn it into queue tasks."""
    if not FEEDBACK.exists():
        return None
    text = FEEDBACK.read_text(encoding="utf-8")
    pending = text.split(FEEDBACK_MARK, 1)[1].strip() if FEEDBACK_MARK in text else ""
    if not pending:
        return None
    digest = q.acceptance_hash([pending])  # same note, same digest: never make two tasks for it
    for i in q.all_items():
        if i.data.get("feedback_hash") == digest:
            return None
    item = q.create(q.AGENTS[0], "owner", "Turn the feedback into queue tasks", priority=1, kind="fix",
                    acceptance=["every note below the line in ops/feedback/inbox.md is moved to ops/feedback/done.md",
                                "each moved note lists the queue task ids it became, or why no task was needed"],
                    body="There is new feedback in ops/feedback/inbox.md. Turn each note into one or more tasks for "
                         f"{' or '.join(q.AGENTS)}, with clear acceptance checks, at the priority its words suggest.")
    item.data["feedback_hash"] = digest
    item.save()
    return item.id


def queue_scout(cfg: dict, only: str | None = None) -> str | None:
    """With nothing to do for a while, one session looks for faults and queues at most three tasks. Capped per day, and
    never while anything an earlier scout found is still open, so the pile cannot grow by itself."""
    worker = cfg.get("scout_worker") or q.AGENTS[0]
    most = int(cfg.get("scouts_per_day") or 0)
    if not most or (only and only != worker) or not (OPS / "agents" / "scout.md").exists():
        return None
    today = 0
    for i in q.all_items():
        ours = i.data.get("kind") == "scout" or i.data.get("from") == "scout"
        if ours and i.data.get("status") in ("queued", "claimed", "review"):
            return None
        made = q.parse_time(i.data.get("created"))
        today += i.data.get("kind") == "scout" and made is not None and q.now() - made < timedelta(days=1)
    if today >= most:
        return None
    return q.create(worker, "loop", "Scout: find the next faults worth fixing", priority=4, kind="scout",
                    acceptance=["at most three tasks were queued with --from scout, each naming the goal it serves or the "
                                "fault and how to see it; none is fine when the note says what was checked",
                                "nothing was changed outside ops/queue and ops/handoffs"]).id


def look_for_work(cfg: dict, only: str | None, resting: dict[str, datetime]) -> None:
    """Wait out one idle spell, but look at the queue every 20 seconds: a look costs nothing."""
    for _ in range(max(1, int(cfg["idle_wait_minutes"]) * 3)):
        time.sleep(20)
        allow = len(q.open_decisions()) <= int(cfg["max_open_decisions"])
        skip = {task for task, until in resting.items() if until > q.now()}
        if STOP.exists() or q.pick(allow_features=allow, only=only, skip=skip):
            return


def episode(cfg: dict, dry_run: bool, only: str | None = None, skip: set[str] | None = None) -> dict:
    """Runs one unit of work. Returns a log record with outcome and whether it made progress."""
    queue_feedback()
    freed = q.reclaim_stale()
    settled = q.settle_decisions()
    allow_features = len(q.open_decisions()) <= int(cfg["max_open_decisions"])
    item = q.pick(allow_features=allow_features, only=only, skip=skip)
    if item is None:
        return {"event": "idle", "freed": freed, "settled": settled, "outcome": "nothing to do"}

    owner = item.data["to"]
    role = "review" if item.data.get("status") == "review" else owner
    if role != "review":
        q.claim(item, f"{role}-agent")
    prompt = build_prompt(role, item, only)
    kind, cost, text = run_agent({**cfg, "claude_args": session_args(cfg, item, role)}, prompt, dry_run)
    record = {"event": "episode", "role": role, "to": owner, "item": item.id, "cost_usd": cost,
              "freed": freed, "settled": settled}
    try:
        item = q.find(item.id)  # re-read: the agent changed it
    except SystemExit as exc:  # e.g. the agent left two files for one id: log it, don't stop the loop
        return {**record, "outcome": f"could not re-read: {exc}", "progress": False, "error": True}
    status = item.data.get("status")

    if kind == "usage_limit":
        if status == "claimed":
            q.release(item, "loop", "paused: Claude usage limit")
        return {**record, "outcome": "usage_limit", "progress": False, "error": False, "limit_text": text[-300:]}

    if item.parked:
        return {**record, "outcome": "parked (proof owed)", "progress": True, "error": False}
    if status == "dropped":
        return {**record, "outcome": "dropped", "progress": True, "error": False}

    if role != "review" and status == "queued" and item.data.get("blocked_by"):  # the worker held it and said why
        held = ", ".join(str(dep) for dep in item.data["blocked_by"])
        return {**record, "outcome": f"held ({held})", "progress": True, "error": False}

    if role == "review":
        if status == "done":
            return {**record, "outcome": "approved", "progress": True, "error": False}
        if status in ("queued", "failed"):
            return {**record, "outcome": f"sent back ({status})", "progress": True, "error": False}
        return {**record, "outcome": f"reviewer left it {status}: {kind} {text[-200:]}",
                "progress": False, "error": kind != "ok"}

    if status == "review":
        if q.AGENT_CONFIG[role].get("check", True) and cfg.get("check_command"):
            checks = run(cfg["check_command"])
            if checks.returncode != 0:
                q.reject(item, "loop", "checks failed:\n" + (checks.stdout + checks.stderr)[-1500:])
                return {**record, "outcome": "checks failed", "progress": False, "error": True}
        return {**record, "outcome": "submitted for review", "progress": True, "error": False}

    if status == "claimed":  # agent stopped without submitting
        q.reject(item, "loop", f"session ended without submitting ({kind}): {text[-300:]}")
    return {**record, "outcome": f"not submitted ({kind})", "progress": False, "error": kind != "ok"}


# ---------- practice ----------

PRACTICE = "LOOP_PRACTICE_COPY"  # set for the loop that runs inside the throwaway copy


def practice(argv: list[str]) -> int:
    """Run pretend agents on an isolated, predictable queue, independent of live work."""
    with tempfile.TemporaryDirectory(prefix="loop-practice-") as tmp:
        copy = Path(tmp).resolve()
        ignore = shutil.ignore_patterns("__pycache__", "log", "STOP", "reviews", "assets",
                                        "queue", "feedback", "decisions")
        for name in ("scripts", "ops"):
            shutil.copytree(ROOT / name, copy / name, ignore=ignore)
        code = subprocess.run([sys.executable, str(copy / "scripts" / "loop.py"), *argv], cwd=copy,
                              env={**os.environ, PRACTICE: str(copy)}).returncode
        log_file = copy / "ops" / "log" / "loop.jsonl"
        for line in log_file.read_text(encoding="utf-8").splitlines() if log_file.exists() else []:
            r = json.loads(line)
            if r.get("event") != "start":
                print("practice:", r.get("role", ""), r.get("item", ""), r.get("outcome") or r.get("reason"))
    return code


# ---------- main loop ----------

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Run the agents unattended.")
    p.add_argument("--once", action="store_true", help="run a single episode")
    p.add_argument("--dry-run", action="store_true", help="use scripts/fake_claude.py instead of Claude")
    p.add_argument("--only", choices=q.AGENTS, help="work one agent's queue only, so a second loop can run the other")
    args = p.parse_args(argv)
    if args.dry_run and os.environ.get(PRACTICE) != str(ROOT):
        return practice(sys.argv[1:] if argv is None else list(argv))
    cfg = load_config()
    if args.dry_run:  # the copy has no project code to check, and nobody to wait for
        cfg.update(check_command=None, exit_when_idle=True, git_commit=False)
        agent = args.only or q.AGENTS[0]
        q.create(agent, "practice", "FAILME once", priority=1, acceptance=["the fix passes on retry"])
        q.create(agent, "practice", "PARKME for proof", acceptance=["checks pass", "provide a still"])
    started = q.now()
    episodes = errors = idle_waits = 0
    no_progress = 0
    resting: dict[str, datetime] = {}
    spent = 0.0
    commit_ok = True
    reason = "finished"
    log({"event": "start", "config": {k: cfg[k] for k in ("max_hours", "max_episodes")}, "dry_run": args.dry_run})
    write_status("running", cfg, started, episodes)

    while True:
        hours = (q.now() - started).total_seconds() / 3600
        if STOP.exists():
            reason = "stopped: ops/STOP file found (delete it to allow the next run)"
        elif episodes >= int(cfg["max_episodes"]):
            reason = f"stopped: reached {cfg['max_episodes']} episodes"
        elif hours >= float(cfg["max_hours"]):
            reason = f"stopped: reached {cfg['max_hours']} hours"
        elif errors >= int(cfg["max_consecutive_errors"]):
            reason = f"stopped: {errors} errors in a row, see ops/log/loop.jsonl"
        elif no_progress >= int(cfg["no_progress_episodes"]):
            reason = f"stopped: {no_progress} episodes in a row finished nothing"
        elif cfg.get("max_budget_usd") is not None and spent >= float(cfg["max_budget_usd"]):
            reason = f"stopped: spent ${spent:.2f}, budget is ${cfg['max_budget_usd']}"
        else:
            reason = ""
        if reason:
            break

        now = q.now()
        resting = {task: until for task, until in resting.items() if until > now}
        record = episode(cfg, args.dry_run, args.only, skip=set(resting))
        if record["event"] == "idle":
            if not args.once and not cfg["exit_when_idle"] and idle_waits < int(cfg["max_idle_waits"]):
                idle_waits += 1
                if idle_waits == 1 or record["freed"] or record["settled"]:  # once for each dry spell
                    log({**record, "to": args.only, "waiting_minutes": cfg["idle_wait_minutes"]})
                if idle_waits >= int(cfg["scout_after_idle_waits"]) and queue_scout(cfg, args.only):
                    continue
                write_status("waiting for runnable work", cfg, started, episodes)
                look_for_work(cfg, args.only, resting)
                continue
            reason = "finished: the queue is empty"
            log(record)
            break

        idle_waits = 0
        episodes += 1
        spent += float(record.get("cost_usd") or 0)
        errors = errors + 1 if record.get("error") else 0
        if record.get("outcome") != "usage_limit":  # a pause for the usage limit is not a failed episode
            no_progress = 0 if record.get("progress") else no_progress + 1
            if not record.get("progress") and record["outcome"] != "checks failed":
                until = q.now() + timedelta(minutes=int(cfg["retry_rest_minutes"]))
                resting[record["item"]] = until
                record["retry_after"] = q.iso(until)
        log(record)
        write_status("running", cfg, started, episodes)
        if not args.dry_run and cfg.get("git_commit", True):
            message = f"loop: {record['role']} {record['item']} -> {record['outcome']}"
            commit_ok = git_commit(message, record["to"])
            if not commit_ok:
                reason = "stopped: git failed, see ops/log/loop.jsonl"
                break

        if record.get("outcome") == "usage_limit" and not args.once:
            wait = usage_wait_seconds(str(record.get("limit_text") or ""), int(cfg["usage_limit_wait_minutes"]))
            until = (datetime.now() + timedelta(seconds=wait)).strftime("%H:%M")
            write_status(f"paused for Claude usage limit until {until}", cfg, started, episodes)
            time.sleep(wait)
        if args.once:
            reason = "finished: --once"
            break

    log({"event": "stop", "reason": reason, "episodes": episodes, "spent_usd": round(spent, 2)})
    write_status(reason, cfg, started, episodes)
    if commit_ok and not args.dry_run and cfg.get("git_commit", True):
        commit_ok = git_commit(f"loop: {reason}")  # shutdown owns only shared ops files
    return 0 if commit_ok else 1


if __name__ == "__main__":
    sys.exit(main())
