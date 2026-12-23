#!/usr/bin/env python3
"""Stand-in for `claude -p` used by `loop.py --dry-run`, so the loop can be tested without spending anything.
The prompt arrives on stdin, as it does for Claude. FAILME gets one send-back, PARKME needs proof."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workqueue as q  # noqa: E402

prompt = sys.stdin.read()
role = re.search(r"You are the (\w+) agent", prompt).group(1)
item_id = re.search(r"Your one task this session is ([A-Z]+-\d+)", prompt).group(1)
item = q.find(item_id)
title = item.data["title"]
if role == "review":
    if "FAILME" in title and item.data["attempts"] == 0:
        q.reject(item, "review-agent", "fake reviewer: does not meet acceptance")
    elif "PARKME" in title:
        q.park(item, "review-agent", "fake reviewer: all code checks pass, still owed on the test copy")
    else:
        q.approve(item, "review-agent", "fake reviewer: looks fine")
else:
    q.submit(item, f"{role}-agent", "fake worker: done")
handoff = re.findall(r"to (ops/handoffs/latest-\w+\.md)", prompt)[-1]
(q.ROOT / handoff).parent.mkdir(parents=True, exist_ok=True)
(q.ROOT / handoff).write_text(f"fake {role} session on {item_id}\n", encoding="utf-8")
print(json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.0, "result": f"{role} handled {item_id}"}))
