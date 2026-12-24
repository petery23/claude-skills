#!/usr/bin/env python3
"""The work queue the agents share. Plain files, no server, standard library only.

Each request is one markdown file under ops/queue/<agent>/<folder>/ with a small header:

    ---
    id: W-004
    title: Export button
    from: orchestrator
    to: work
    kind: feature            # feature | asset | fix | polish
    priority: 2            # 1 urgent .. 4 someday
    status: queued         # queued | claimed | review | done | dropped | failed
    attempts: 0
    max_attempts: 3
    created: 2026-12-14T04:30:00+00:00
    claimed_at:
    blocked_by: []
    acceptance:
      - the button saves a CSV with one row per order
    acceptance_hash: 1a2b3c
    output: src/export.py
    ---
    Free text: what is wanted and why. Notes from each attempt are appended below.

Agents use the commands below (python3 scripts/workqueue.py --help); the loop script (scripts/loop.py) uses the same functions.
Only the requester writes the acceptance list. approve refuses if it was changed afterwards.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "ops" / "queue"
DECISIONS = ROOT / "ops" / "decisions"


def load_agents() -> dict:
    """The workers, from "agents" in ops/loop.json: {"name": {"prefix": "W", "paths": ["src"], "check": true}}."""
    config = ROOT / "ops" / "loop.json"
    agents = json.loads(config.read_text(encoding="utf-8")).get("agents") if config.exists() else None
    return agents or {"work": {"prefix": "W", "paths": ["."], "check": True}}


AGENT_CONFIG = load_agents()
AGENTS = tuple(AGENT_CONFIG)
PREFIX = {name: str(a["prefix"]) for name, a in AGENT_CONFIG.items()}
FOLDER = {"queued": "inbox", "claimed": "active", "review": "review", "done": "done", "dropped": "done",
          "failed": "failed"}
PROOF_HOLD = "HOLD-proof"
PERMISSION_HOLD = "HOLD-permission"  # a command or tool the worker needs was refused; the note says which
FIELD_ORDER = [
    "id", "title", "from", "to", "kind", "priority", "status", "attempts", "max_attempts", "created",
    "claimed_at", "blocked_by", "acceptance", "acceptance_hash", "output",
]
CLAIM_TTL_MINUTES = 90


# ---------- tiny front-matter reader/writer (a safe subset of YAML) ----------

def _scalar(text: str):
    text = text.strip()
    if text in ("", "null", "~"):
        return None
    if text in ("true", "false"):
        return text == "true"
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [_scalar(p) for p in inner.split(",")] if inner else []
    if len(text) >= 2 and text[0] == text[-1] == '"':
        try:
            return json.loads(text)
        except ValueError:
            return text[1:-1]
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1]
    return text


def parse(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        return {}, text
    _, head, body = text.split("---", 2)
    data: dict = {}
    key = None
    for line in head.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.startswith("  - ") or line.startswith("- "):
            if key is not None:
                if not isinstance(data.get(key), list):
                    data[key] = []
                data[key].append(_scalar(line.split("- ", 1)[1]))
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            key = key.strip()
            if not value.strip().startswith(("\"", "'")):
                value = re.sub(r"\s+#.*$", "", value)  # trailing comments
            data[key] = _scalar(value)
    return data, body.lstrip("\n")


def _dump_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if "---" in text:  # even older readers split the header on the first literal delimiter
        return json.dumps(text, ensure_ascii=False).replace("---", r"\u002d\u002d\u002d")
    is_time = re.match(r"^\d{4}-\d{2}-\d{2}T", text) is not None
    if text == "" or (":" in text and not is_time) or " #" in text or text.startswith(("[", "-", "#", "\"", "'")) \
            or text in ("true", "false", "null", "~") or re.fullmatch(r"-?\d+", text) and not isinstance(value, int):
        return json.dumps(text, ensure_ascii=False)
    return text


def dump(data: dict, body: str) -> str:
    keys = [k for k in FIELD_ORDER if k in data] + [k for k in data if k not in FIELD_ORDER]
    lines = ["---"]
    for k in keys:
        v = data[k]
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                lines.append(f"{k}:")
                lines.extend(f"  - {_dump_value(x)}" for x in v)
        else:
            lines.append(f"{k}: {_dump_value(v)}".rstrip())
    lines.append("---")
    return "\n".join(lines) + "\n" + body


# ---------- helpers ----------

def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def acceptance_hash(items) -> str:
    joined = "\n".join(str(x) for x in (items or []))
    return hashlib.sha256(joined.encode()).hexdigest()[:12]


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "task"


class Item:
    def __init__(self, path: Path):
        self.path = path
        self.data, self.body = parse(path.read_text(encoding="utf-8"))

    @property
    def id(self) -> str:
        return str(self.data.get("id"))

    @property
    def parked(self) -> bool:
        return (self.data.get("status") == "queued" and PROOF_HOLD in (self.data.get("blocked_by") or [])
                and bool(self.data.get("proof_owed")))

    def save(self) -> None:
        agent = self.data.get("to")
        folder = FOLDER.get(self.data.get("status"), "inbox")
        target = QUEUE / agent / folder / self.path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dump(self.data, self.body), encoding="utf-8")
        if target != self.path and self.path.exists():
            self.path.unlink()
        self.path = target

    def note(self, who: str, text: str) -> None:
        stamp = iso(now())
        if "## Attempt log" not in self.body:
            self.body = self.body.rstrip() + "\n\n## Attempt log\n"
        self.body = self.body.rstrip() + f"\n- {stamp} **{who}**: {text.strip()}\n"

    def summary(self) -> dict:
        d = {k: self.data.get(k) for k in ("id", "title", "to", "kind", "priority", "status", "attempts")}
        d["path"] = str(self.path.relative_to(ROOT))
        return d


def all_items() -> list[Item]:
    items = []
    for path in sorted(QUEUE.glob("*/*/*.md")):
        try:
            items.append(Item(path))
        except Exception as exc:  # a broken file should not stop the queue
            print(f"warning: could not read {path}: {exc}", file=sys.stderr)
    return items


def duplicate_ids(items: list[Item] | None = None) -> dict[str, list[Path]]:
    """Ids that have more than one file. Each task must live in exactly one file."""
    seen: dict[str, list[Path]] = {}
    for item in items if items is not None else all_items():
        seen.setdefault(item.id, []).append(item.path)
    return {k: v for k, v in seen.items() if len(v) > 1}


def find(item_id: str) -> Item:
    matches = [item for item in all_items() if item.id == item_id]
    if len(matches) > 1:
        paths = ", ".join(str(m.path.relative_to(ROOT)) for m in matches)
        raise SystemExit(f"{item_id} has {len(matches)} files ({paths}); delete the stale one first")
    if matches:
        return matches[0]
    raise SystemExit(f"no queue item with id {item_id}")


def next_id(agent: str) -> str:
    prefix = PREFIX[agent]
    numbers = [int(i.id.split("-")[1]) for i in all_items() if i.id.startswith(prefix + "-") and i.id.split("-")[1].isdigit()]
    return f"{prefix}-{(max(numbers) + 1) if numbers else 1:03d}"


# ---------- operations (used by the CLI and by loop.py) ----------

def create(to: str, frm: str, title: str, priority: int = 3, kind: str = "feature", acceptance=None,
           output: str | None = None, blocked_by=None, body: str = "", max_attempts: int = 3,
           model: str | None = None, turns: int | None = None) -> Item:
    if to not in AGENTS:
        raise SystemExit(f"--to must be one of {AGENTS}")
    # Hash exactly what the single-line list entries will contain. Leave legacy hashes alone.
    acceptance = [" ".join(str(a).split()) for a in (acceptance or [])]
    if not acceptance or not all(acceptance):
        raise SystemExit("every request needs at least one --acceptance check and none may be blank")
    item_id = next_id(to)
    path = QUEUE / to / "inbox" / f"{item_id}-{slug(title)}.md"
    data = {
        "id": item_id, "title": title, "from": frm, "to": to, "kind": kind, "priority": int(priority),
        "status": "queued", "attempts": 0, "max_attempts": max_attempts, "created": iso(now()),
        "claimed_at": None, "blocked_by": list(blocked_by or []), "acceptance": acceptance,
        "acceptance_hash": acceptance_hash(acceptance), "output": output,
    }
    if model:
        data["model"] = model
    if turns:
        data["turns"] = int(turns)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump(data, (body.strip() + "\n") if body else "\n"), encoding="utf-8")
    return Item(path)


def reclaim_stale(ttl_minutes: int = CLAIM_TTL_MINUTES) -> list[str]:
    """Claims older than the TTL go back to the inbox (the agent probably crashed)."""
    freed = []
    items = all_items()
    dupes = duplicate_ids(items)
    for item in items:
        if item.id in dupes:  # never move a file onto another copy of the same task
            continue
        claimed = parse_time(item.data.get("claimed_at"))
        if item.data.get("status") == "claimed" and claimed and now() - claimed > timedelta(minutes=ttl_minutes):
            item.data["status"] = "queued"
            item.data["claimed_at"] = None
            item.note("queue", f"claim older than {ttl_minutes} min, returned to inbox")
            item.save()
            freed.append(item.id)
    return freed


def pick(allow_features: bool = True, only: str | None = None, skip: set[str] | None = None) -> Item | None:
    """Next thing to work on: finished work waiting for review first, then the inbox by priority and age.

    only: an agent name ("art", "game"), so two loops can work side by side on different queues."""
    items = all_items()
    dupes = duplicate_ids(items)
    for dup_id, paths in dupes.items():
        print(f"warning: skipping {dup_id}: {len(paths)} files ({', '.join(p.name for p in paths)})", file=sys.stderr)
    items = [i for i in items if i.id not in dupes]
    done = {i.id for i in items if i.data.get("status") == "done"}
    done.update(d["id"] for _, d, _ in decisions() if d.get("id") and d.get("status") in ("answered", "defaulted"))
    if skip:
        items = [i for i in items if i.id not in skip]
    if only:
        items = [i for i in items if i.data.get("to") == only]
    review = [i for i in items if i.data.get("status") == "review"]
    if review:
        return sorted(review, key=lambda i: str(i.data.get("created")))[0]
    ready = []
    for i in items:
        if i.data.get("status") != "queued":
            continue
        if any(dep not in done for dep in (i.data.get("blocked_by") or [])):
            continue
        if not allow_features and i.data.get("kind") == "feature":
            continue
        ready.append(i)
    ready.sort(key=lambda i: (int(i.data.get("priority") or 3), str(i.data.get("created"))))
    return ready[0] if ready else None


def set_status(item: Item, status: str, who: str, note: str | None = None) -> Item:
    if item.data.get("status") in ("done", "dropped"):
        raise SystemExit(f"{item.id} is already {item.data['status']}")
    if item.parked:
        item.data["blocked_by"].remove(PROOF_HOLD)
        del item.data["proof_owed"]
    item.data["status"] = status
    item.data["claimed_at"] = iso(now()) if status == "claimed" else None
    if note:
        item.note(who, note)
    item.save()
    return item


def claim(item: Item, who: str) -> Item:
    if item.parked:
        raise SystemExit(f"{item.id} is waiting for proof from the orchestrator")
    if item.data.get("status") != "queued":
        raise SystemExit(f"{item.id} is {item.data.get('status')}, not queued")
    return set_status(item, "claimed", who, "claimed")


def submit(item: Item, who: str, note: str) -> Item:
    if item.data.get("status") != "claimed":
        raise SystemExit(f"{item.id} is {item.data.get('status')}; claim it before submitting")
    return set_status(item, "review", who, f"submitted for review: {note}")


def park(item: Item, who: str, note: str) -> Item:
    """Keep proof owed in the inbox behind a tag that older loops already respect."""
    if item.data.get("status") not in ("claimed", "review"):
        raise SystemExit(f"{item.id} must be claimed or in review to park it")
    if not note.strip():
        raise SystemExit("--note must describe the missing proof")
    if acceptance_hash(item.data.get("acceptance")) != item.data.get("acceptance_hash"):
        raise SystemExit("acceptance checks were edited after the request was made; restore them")
    deps = list(item.data.get("blocked_by") or [])
    if PROOF_HOLD not in deps:
        deps.append(PROOF_HOLD)
    item.data["blocked_by"] = deps
    item.data["proof_owed"] = " ".join(note.split())
    return set_status(item, "queued", who, f"parked (proof owed, no attempt counted): {note}")


def drop(item: Item, who: str, reason: str) -> Item:
    """Archive superseded work without marking its acceptance checks as passed."""
    if not reason.strip():
        raise SystemExit("--reason must explain why this task is superseded")
    waiting = [i.id for i in all_items() if i.data.get("status") not in ("done", "dropped")
               and item.id in (i.data.get("blocked_by") or [])]
    if waiting:  # they would wait for ever
        raise SystemExit(f"{', '.join(waiting)} still waits on {item.id}: block it on the replacement if there is one, "
                         f"then `unblock <ID> --on {item.id}`")
    return set_status(item, "dropped", who, f"dropped: {reason}")


def reject(item: Item, who: str, note: str) -> Item:
    """Failed review or failed attempt: try again, or give up after max_attempts."""
    item.data["attempts"] = int(item.data.get("attempts") or 0) + 1
    if item.data["attempts"] >= int(item.data.get("max_attempts") or 3):
        set_status(item, "failed", who, f"gave up after {item.data['attempts']} attempts: {note}")
        requester = item.data.get("from")
        if requester in AGENTS:
            create(requester, "queue", f"Work around failed {item.id}: {item.data.get('title')}", priority=2,
                   kind="fix", acceptance=[f"nothing depends on {item.id} any more, or a simpler request replaces it"],
                   body=f"{item.id} failed after {item.data['attempts']} attempts. Last note: {note}\n"
                        f"Use a placeholder, simplify the request, or ask a decision in ops/decisions/.")
        return item
    return set_status(item, "queued", who, f"sent back (attempt {item.data['attempts']}): {note}")


def approve(item: Item, who: str, note: str) -> Item:
    if item.data.get("status") != "review" and not item.parked:
        raise SystemExit(f"{item.id} is {item.data.get('status')}, not waiting for review")
    if acceptance_hash(item.data.get("acceptance")) != item.data.get("acceptance_hash"):
        return reject(item, "queue", "acceptance checks were edited after the request was made; restore them")
    return set_status(item, "done", who, f"approved: {note}")


def release(item: Item, who: str, note: str) -> Item:
    """Put back without counting an attempt (for example when Claude hit a usage limit)."""
    return set_status(item, "queued", who, note)


def block(item: Item, who: str, on: list[str], note: str) -> Item:
    """Hold a task behind other task ids or HOLD-... tags until they are done or removed."""
    if PERMISSION_HOLD in on:
        if not note.strip():
            raise SystemExit("--note must give the exact command or tool that was refused, and what it is for")
        item.data["permission_needed"] = " ".join(note.split())
    deps = list(item.data.get("blocked_by") or [])
    deps += [d for d in on if d not in deps]
    item.data["blocked_by"] = deps
    if item.data.get("status") == "claimed":  # back to the inbox without charging an attempt
        item.data["status"] = "queued"
        item.data["claimed_at"] = None
    item.note(who, f"blocked by {', '.join(on)}" + (f": {note}" if note else ""))
    item.save()
    return item


def unblock(item: Item, who: str, on: list[str], note: str) -> Item:
    """Remove ids or tags from blocked_by (all of them when none are named)."""
    deps = list(item.data.get("blocked_by") or [])
    gone = on or deps
    item.data["blocked_by"] = [d for d in deps if d not in gone]
    if PROOF_HOLD in gone:
        item.data.pop("proof_owed", None)
    if PERMISSION_HOLD in gone:
        item.data.pop("permission_needed", None)
    item.note(who, f"unblocked from {', '.join(gone) or 'nothing'}" + (f": {note}" if note else ""))
    item.save()
    return item


# ---------- decisions for the owner ----------

def ask(title: str, options: list[str], default: str, hours: float, asked_by: str, owner_only: bool, body: str) -> Path:
    DECISIONS.mkdir(parents=True, exist_ok=True)
    numbers = [int(m.group(1)) for p in DECISIONS.glob("D-*.md") if (m := re.match(r"D-(\d+)", p.name))]
    did = f"D-{(max(numbers) + 1) if numbers else 1:03d}"
    data = {
        "id": did, "title": title, "status": "open", "asked_by": asked_by, "options": options,
        "default": default, "default_after": iso(now() + timedelta(hours=hours)), "owner_only": owner_only,
        "answer": None,
    }
    path = DECISIONS / f"{did}-{slug(title)}.md"
    text = body.strip() + "\n\nTo answer: write your choice after `answer:` above (or edit the options), and save.\n"
    path.write_text(dump(data, text), encoding="utf-8")
    return path


def decisions() -> list[tuple[Path, dict, str]]:
    out = []
    for path in sorted(DECISIONS.glob("D-*.md")):
        data, body = parse(path.read_text(encoding="utf-8"))
        out.append((path, data, body))
    return out


def settle_decisions() -> list[str]:
    """An answer marks a decision answered; past its deadline a default applies unless it is the owner's only."""
    changed = []
    for path, data, body in decisions():
        if data.get("status") != "open":
            continue
        if data.get("answer"):
            data["status"] = "answered"
        elif not data.get("owner_only") and (deadline := parse_time(data.get("default_after"))) and now() > deadline:
            data["status"] = "defaulted"
            data["answer"] = data.get("default")
        else:
            continue
        path.write_text(dump(data, body), encoding="utf-8")
        changed.append(f"{data.get('id')} {data['status']}: {data.get('answer')}")
    return changed


def open_decisions() -> list[dict]:
    return [d for _, d, _ in decisions() if d.get("status") == "open"]


# ---------- command line ----------

def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="send a request to an agent")
    n.add_argument("--to", required=True, choices=AGENTS)
    n.add_argument("--from", dest="frm", required=True)
    n.add_argument("--title", required=True)
    n.add_argument("--priority", type=int, default=3, choices=[1, 2, 3, 4])
    n.add_argument("--kind", default="feature", choices=["feature", "asset", "fix", "polish", "scout"])
    n.add_argument("--model", help="a model for this task only, such as opus")
    n.add_argument("--turns", type=int, help="turns for this task only, when one session needs more than usual")
    n.add_argument("--acceptance", action="append", default=[])
    n.add_argument("--output")
    n.add_argument("--blocked-by", action="append", default=[])
    n.add_argument("--body", default="")

    ls = sub.add_parser("list")
    ls.add_argument("--to", choices=AGENTS)
    ls.add_argument("--status")

    for name in ("show", "claim", "submit", "approve", "reject", "release"):
        s = sub.add_parser(name)
        s.add_argument("id")
        s.add_argument("--by", default="agent")
        s.add_argument("--note", default="")

    hold = sub.add_parser("park", help="hold for proof only the orchestrator can get, after all other checks pass")
    hold.add_argument("id")
    hold.add_argument("--by", default="review")
    hold.add_argument("--note", required=True, help="what passed and exactly which proof the orchestrator owes")

    dr = sub.add_parser("drop", help="archive a superseded task")
    dr.add_argument("id")
    dr.add_argument("--by", default="orchestrator")
    dr.add_argument("--reason", required=True)

    for name in ("block", "unblock"):
        b = sub.add_parser(name, help="hold a task behind ids or HOLD-... tags" if name == "block" else "lift a hold")
        b.add_argument("id")
        b.add_argument("--on", action="append", default=[], required=(name == "block"))
        b.add_argument("--by", default="agent")
        b.add_argument("--note", default="")

    pk = sub.add_parser("pick")
    pk.add_argument("--no-features", action="store_true")

    a = sub.add_parser("ask", help="ask the owner a decision without stopping work")
    a.add_argument("--title", required=True)
    a.add_argument("--option", action="append", required=True)
    a.add_argument("--default", required=True)
    a.add_argument("--hours", type=float, default=12)
    a.add_argument("--by", default="agent")
    a.add_argument("--owner-only", action="store_true", help="never apply the default (money, publishing, accounts)")
    a.add_argument("--body", default="")

    sub.add_parser("decisions")
    args = p.parse_args(argv)

    if args.cmd == "new":
        item = create(args.to, args.frm, args.title, args.priority, args.kind, args.acceptance, args.output,
                      args.blocked_by, args.body, model=args.model, turns=args.turns)
        print(json.dumps(item.summary()))
    elif args.cmd == "list":
        for item in all_items():
            if (args.to and item.data.get("to") != args.to) or (args.status and item.data.get("status") != args.status):
                continue
            print(json.dumps(item.summary()))
    elif args.cmd == "show":
        print(find(args.id).path.read_text(encoding="utf-8"))
    elif args.cmd == "pick":
        reclaim_stale()
        item = pick(allow_features=not args.no_features)
        print(json.dumps(item.summary() if item else None))
    elif args.cmd == "ask":
        if args.default not in args.option:
            raise SystemExit("--default must be one of the --option values")
        print(ask(args.title, args.option, args.default, args.hours, args.by, args.owner_only, args.body).relative_to(ROOT))
    elif args.cmd in ("block", "unblock"):
        fn = block if args.cmd == "block" else unblock
        print(json.dumps(fn(find(args.id), args.by, args.on, args.note).summary()))
    elif args.cmd == "decisions":
        for _, d, _ in decisions():
            print(json.dumps({k: d.get(k) for k in ("id", "title", "status", "default", "answer", "default_after")}))
    else:
        item = find(args.id)
        fn = {"claim": lambda: claim(item, args.by), "submit": lambda: submit(item, args.by, args.note),
              "park": lambda: park(item, args.by, args.note), "drop": lambda: drop(item, args.by, args.reason),
              "approve": lambda: approve(item, args.by, args.note), "reject": lambda: reject(item, args.by, args.note),
              "release": lambda: release(item, args.by, args.note)}[args.cmd]
        print(json.dumps(fn().summary()))


if __name__ == "__main__":
    main()
