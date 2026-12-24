#!/usr/bin/env python3
"""Put the work loop into a project. Never overwrites a file: it stops before writing if one is in the way.

    python3 setup.py --dir <project> --owner "Sam" --check "npm test" --agent code:C:src,tests --agent docs:D:docs:nocheck

--agent is name:PREFIX:paths[:nocheck]. With one worker, use `--agent work:W:.` (it owns the whole project).
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "template"
IGNORE = ["ops/log/", "ops/STOP", "__pycache__/"]


def parse_agent(text: str) -> tuple[str, dict]:
    parts = text.split(":")
    if len(parts) not in (3, 4) or (len(parts) == 4 and parts[3] != "nocheck"):
        raise SystemExit(f"--agent {text!r}: use name:PREFIX:path1,path2[:nocheck]")
    name, prefix, paths = parts[0], parts[1], [p.strip().removeprefix("./") for p in parts[2].split(",") if p.strip()]
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or name in ("review", "scout", "all"):
        raise SystemExit(f"worker name {name!r}: lowercase letters, digits and _ only, and not 'review', 'scout' or 'all'")
    if not re.fullmatch(r"[A-Z]+", prefix) or prefix in ("D", "HOLD"):
        raise SystemExit(f"prefix {prefix!r}: capital letters only, and not D (decisions) or HOLD")
    if not paths or any(p.startswith(("/", "..")) for p in paths):
        raise SystemExit(f"worker {name!r} needs paths inside the project")
    return name, {"prefix": prefix, "paths": paths, "check": len(parts) == 3}


def overlap(a: str, b: str) -> bool:
    a, b = a.rstrip("/"), b.rstrip("/")
    return "." in (a, b) or a == b or a.startswith(b + "/") or b.startswith(a + "/")


def main() -> None:
    p = argparse.ArgumentParser(description="Put the work loop into a project.")
    p.add_argument("--dir", required=True, type=Path)
    p.add_argument("--owner", default="the owner", help="what agents call the person they work for")
    p.add_argument("--check", default="", help="one command that passes or fails, such as 'npm test' (no pipes or &&)")
    p.add_argument("--agent", action="append", required=True, help="name:PREFIX:path1,path2[:nocheck]")
    p.add_argument("--model", default="sonnet")
    args = p.parse_args()
    root = args.dir.resolve()
    if not (root / ".git").exists():
        raise SystemExit(f"{root} is not the top of a git repository. Run `git init` there first: git is the undo button.")
    if re.search(r"[|;&<>$`]", args.check):
        raise SystemExit("--check runs without a shell: put pipes and && in a script and name that instead")

    agents: dict = {}
    for name, agent in map(parse_agent, args.agent):
        for other, o in agents.items():
            if name == other or agent["prefix"] == o["prefix"]:
                raise SystemExit(f"{name!r} and {other!r} need different names and prefixes")
            if any(overlap(a, b) for a in agent["paths"] for b in o["paths"]):
                raise SystemExit(f"{name!r} and {other!r} own the same files; two loops would overwrite each other")
        agents[name] = agent

    allow = ["Bash(python3 scripts/workqueue.py:*)", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
             "Bash(git show:*)"] + ([f"Bash({args.check}:*)"] if args.check else [])
    deny = ["Bash(git push:*)", "Bash(git reset:*)", "Bash(git checkout:*)", "Bash(git stash:*)", "Bash(rm -rf:*)",
            "Edit(scripts/loop.py)", "Edit(scripts/workqueue.py)", "Edit(ops/agents/**)", "Edit(ops/goals.md)",
            "Edit(ops/loop.json)", "Edit(ops/loop-settings.json)", "Edit(.claude/**)", "Read(**/.env*)", "Read(**/*.pem)"]
    config = {
        "owner_name": args.owner, "agents": agents, "check_command": args.check or None,
        "max_hours": 10, "max_episodes": 60, "max_consecutive_errors": 5, "no_progress_episodes": 6,
        "max_open_decisions": 5, "episode_timeout_minutes": 50, "idle_wait_minutes": 10, "max_idle_waits": 36,
        "scouts_per_day": 2, "last_try_model": None,
        "max_budget_usd": None, "claude_command": "claude",
        "claude_args": ["--output-format", "json", "--max-turns", "80", "--permission-mode", "acceptEdits",
                        "--model", args.model, "--strict-mcp-config", "--mcp-config", "ops/loop-mcp.json",
                        "--settings", "ops/loop-settings.json", "--disable-slash-commands"],
        "git_commit": True,
    }
    check = f"`{args.check}`" if args.check else "by hand, there is no automatic check yet"

    def fill(name: str, **values: str) -> str:
        text = (TEMPLATE / "ops" / "agents" / name).read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        return text

    files = {f"scripts/{f.name}": f.read_text(encoding="utf-8") for f in sorted((TEMPLATE / "scripts").glob("*.py"))}
    files["ops/goals.md"] = (TEMPLATE / "ops" / "goals.md").read_text(encoding="utf-8")
    files["ops/loop-mcp.json"] = (TEMPLATE / "ops" / "loop-mcp.json").read_text(encoding="utf-8")
    files["ops/loop.json"] = json.dumps(config, indent=2) + "\n"
    files["ops/loop-settings.json"] = json.dumps({"permissions": {"allow": allow, "deny": deny}}, indent=2) + "\n"
    files["ops/feedback/inbox.md"] = "# Feedback\n\nWrite anything here. It becomes tasks.\n\n<!-- write below this line -->\n"
    files["ops/agents/review.md"] = fill("review.md", CHECK=check)
    files["ops/agents/scout.md"] = fill("scout.md")
    for name, agent in agents.items():
        paths = "the whole project" if agent["paths"] == ["."] else ", ".join(f"`{x}`" for x in agent["paths"])
        files[f"ops/agents/{name}.md"] = fill("worker.md", NAME=name, PATHS=paths,
                                              CHECK=check if agent["check"] else "by hand, against the acceptance list")

    taken = [f for f in files if (root / f).exists()]
    if taken:
        raise SystemExit("nothing written, these already exist: " + ", ".join(taken))
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    ignore = root / ".gitignore"
    have = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    missing = [line for line in IGNORE if line not in have.splitlines()]
    if missing:
        ignore.write_text(have + ("" if not have or have.endswith("\n") else "\n") + "\n".join(missing) + "\n", encoding="utf-8")
    if args.check and not shutil.which(args.check.split()[0]):
        print(f"warning: {args.check.split()[0]!r} was not found; fix check_command in ops/loop.json before starting", file=sys.stderr)
    print("written: " + ", ".join(files))
    print("next: fill in ops/goals.md, then `python3 scripts/loop.py --dry-run`")


if __name__ == "__main__":
    main()
