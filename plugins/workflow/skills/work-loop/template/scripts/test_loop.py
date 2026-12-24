"""Regression tests for the unattended loops. All queue and Git operations run in temporary directories."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import loop
import workqueue as q


AGENTS = {"game": {"prefix": "G", "paths": ["src", "tests", "project.json"], "check": True},
          "art": {"prefix": "A", "paths": ["assets"], "check": False}}


class Sandbox(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        ops = self.root / "ops"
        ops.mkdir()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.multiple(
            q, ROOT=self.root, QUEUE=ops / "queue", DECISIONS=ops / "decisions", AGENT_CONFIG=AGENTS,
            AGENTS=tuple(AGENTS), PREFIX={k: v["prefix"] for k, v in AGENTS.items()}))
        self.stack.enter_context(patch.multiple(loop, ROOT=self.root, OPS=ops, CONFIG=ops / "loop.json",
                                               STATUS=ops / "STATUS.md", LOG=ops / "log" / "loop.jsonl",
                                               STOP=ops / "STOP", FEEDBACK=ops / "feedback/inbox.md"))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.config()

    def config(self, **settings):
        cfg = dict(agents=AGENTS, git_commit=False, check_command=None, max_idle_waits=5, scouts_per_day=0)
        cfg.update(settings)
        loop.CONFIG.write_text(json.dumps(cfg), encoding="utf-8")

    def write(self, path, text="content"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def task(self, to="game", **kwargs):
        kwargs.setdefault("acceptance", ["the check passes"])
        return q.create(to, "orchestrator", "Example", **kwargs)

    def review(self, **kwargs):
        item = self.task(**kwargs)
        q.claim(item, "worker")
        return q.submit(item, "worker", "tested")


class QueueTests(Sandbox):
    def test_park_status_and_direct_approval(self):
        item = self.review()
        q.main(["park", item.id, "--by", "review", "--note", "Tests pass\nNeed a still: phone #2"])
        held = q.find(item.id)
        self.assertTrue(held.parked)
        self.assertEqual(held.path.parent.name, "inbox")
        self.assertIn("HOLD-proof", held.data["blocked_by"])
        self.assertIsNone(held.data["claimed_at"])
        self.assertEqual(held.data["attempts"], 0)
        self.assertIsNone(q.pick())
        self.assertIn("Need a still", held.body)
        self.write("ops/STATUS.md", "Head\n<!-- AUTO START --><!-- AUTO END -->\nMy notes")
        loop.write_status("idle", {}, q.now(), 0)
        page = loop.STATUS.read_text()
        for expected in (item.id, "proof owed", "Tests pass", "Need a still: phone #2", "My notes"):
            self.assertIn(expected, page)
        q.main(["approve", item.id, "--by", "orchestrator", "--note", "captured and checked"])
        done = q.find(item.id)
        self.assertEqual(done.data["status"], "done")
        self.assertEqual(done.data["attempts"], 0)
        self.assertNotIn(q.PROOF_HOLD, done.data["blocked_by"])
        loop.write_status("idle", {}, q.now(), 0)
        self.assertNotIn("Need a still", loop.STATUS.read_text())

    def test_park_and_direct_rejection_keep_other_dependencies(self):
        item = self.review()
        q.reject(item, "review", "real fault")
        q.claim(item, "worker")
        q.park(item, "worker", "tests pass, need hand play")
        q.block(item, "orchestrator", ["HOLD-other"], "another hold")
        self.assertEqual(item.data["attempts"], 1)
        q.main(["reject", item.id, "--by", "orchestrator", "--note", "controls broken"])
        rejected = q.find(item.id)
        self.assertEqual(rejected.data["attempts"], 2)
        self.assertEqual(rejected.data["blocked_by"], ["HOLD-other"])
        self.assertNotIn("proof_owed", rejected.data)
        q.unblock(rejected, "orchestrator", [], "ready")
        self.assertEqual(q.pick().id, item.id)

    def test_only_parked_tasks_get_direct_approval_and_hash_still_applies(self):
        item = self.task()
        with self.assertRaises(SystemExit):
            q.park(item, "review", "not submitted")
        q.block(item, "worker", ["HOLD-proof"], "ordinary block")
        with self.assertRaises(SystemExit):
            q.approve(item, "orchestrator", "not reviewed")
        item = self.review()
        with self.assertRaises(SystemExit):
            q.park(item, "review", " \n ")
        q.park(item, "review", "tests pass, still owed")
        item.data["acceptance"] = ["easier check"]
        item.save()
        result = q.approve(q.find(item.id), "orchestrator", "attempted")
        self.assertEqual(result.data["status"], "queued")
        self.assertEqual(result.data["attempts"], 1)
        self.assertFalse(result.parked)

    def test_acceptance_round_trip_and_legacy_hash(self):
        item = self.review(acceptance=["  first\n\t   line\r\n ", " second: #3 --- ok "])
        saved = q.find(item.id)
        self.assertEqual(saved.data["acceptance"], ["first line", "second: #3 --- ok"])
        self.assertEqual(q.approve(saved, "review", "ok").data["status"], "done")
        for empty in ([], ["  \n\t"], ["valid", "  "]):
            with self.assertRaises(SystemExit):
                self.task(acceptance=empty)
        legacy = self.review()
        legacy.data["acceptance"] = ["two  spaces", "another check"]
        legacy.data["acceptance_hash"] = hashlib.sha256(b"two  spaces\nanother check").hexdigest()[:12]
        legacy.save()
        self.assertEqual(q.approve(q.find(legacy.id), "review", "ok").data["status"], "done")

    def test_decisions_clear_only_settled_dependencies(self):
        answer = q.ask("choose", ["A"], "A", 12, "game", False, "")
        q.ask("default", ["B"], "B", -1, "game", False, "")
        q.ask("owner only", ["C"], "C", -1, "game", True, "")
        task = self.task(blocked_by=["D-001", "D-002"])
        self.task(priority=1, blocked_by=["D-003"])
        self.task(priority=1, blocked_by=["D-002", "HOLD-other"])
        q.settle_decisions()
        self.assertIsNone(q.pick())
        data, body = q.parse(answer.read_text())
        data["answer"] = "A"
        answer.write_text(q.dump(data, body))
        q.settle_decisions()
        self.assertEqual(q.pick().id, task.id)

    def test_drop_archives_without_approving_or_satisfying_dependencies(self):
        item = self.task(blocked_by=["SUPERSEDED"])
        waiting = self.task(blocked_by=[item.id])
        with self.assertRaises(SystemExit):
            q.main(["drop", item.id, "--reason", " "])
        with self.assertRaisesRegex(SystemExit, waiting.id):  # nothing may be left waiting for ever
            q.main(["drop", item.id, "--reason", "replaced by G-003"])
        q.main(["block", waiting.id, "--on", "G-003"])
        q.main(["unblock", waiting.id, "--on", item.id])
        q.main(["drop", item.id, "--reason", "replaced by G-003"])
        dropped = q.find(item.id)
        self.assertEqual(dropped.path.parent.name, "done")
        self.assertEqual(dropped.data["status"], "dropped")
        self.assertEqual(dropped.data["attempts"], 0)
        self.assertIn("replaced by G-003", dropped.body)
        self.assertIsNone(q.pick())

    def test_skip_applies_to_both_reviews_and_builds(self):
        review = self.review()
        build = self.task()
        self.assertEqual(q.pick().id, review.id)
        self.assertEqual(q.pick(skip={review.id}).id, build.id)
        self.assertIsNone(q.pick(skip={review.id, build.id}))
        self.assertEqual(q.pick().id, review.id)


class LoopTests(Sandbox):
    def test_checks_run_only_for_workers_that_have_them(self):
        for to, outcome in (("game", "checks failed"), ("art", "submitted for review")):
            item = self.task(to=to)

            def worker(*args):
                q.submit(q.find(item.id), "worker", "done")
                return "ok", 0, ""

            with patch.object(loop, "run_agent", worker):
                record = loop.episode({**loop.DEFAULTS, "check_command": "false"}, False, only=to)
            self.assertEqual(record["outcome"], outcome)

    def test_dot_owns_the_project_but_not_another_queue(self):
        with patch.object(q, "AGENT_CONFIG", {"work": {"prefix": "W", "paths": ["."]}}):
            self.assertTrue(loop.owns_path("README.md", "work"))
            self.assertFalse(loop.owns_path("ops/queue/other/inbox/O-001.md", "work"))
            self.assertFalse(loop.owns_path("README.md", None))

    def test_no_submit_runs_other_work_then_retries_after_thirty_minutes(self):
        stuck = self.task(priority=1)
        other = self.task()
        self.config(max_episodes=3, max_consecutive_errors=1)
        start = current = q.now()
        calls = []

        def sleep(seconds):
            nonlocal current
            current += timedelta(seconds=seconds)

        def worker(*args):
            active, = [i for i in q.all_items() if i.data["status"] == "claimed"]
            calls.append((active.id, current - start))
            if active.id == other.id:
                q.block(active, "worker", ["HOLD-other"], "different blocker")
            return "ok", 0, "no submission"

        with patch.object(q, "now", side_effect=lambda: current), patch.object(loop.time, "sleep", sleep), \
                patch.object(loop, "run_agent", worker):
            self.assertEqual(loop.main([]), 0)
        self.assertEqual(calls, [(stuck.id, timedelta()), (other.id, timedelta()), (stuck.id, timedelta(minutes=30))])
        self.assertEqual(q.find(stuck.id).data["attempts"], 2)

    def test_unfinished_review_rests_but_usage_limit_does_not(self):
        item = self.review()
        self.config(max_episodes=2, usage_limit_wait_minutes=1)
        self.stack.enter_context(patch.object(q, "now", return_value=q.now()))
        with patch.object(loop, "run_agent", side_effect=[("usage_limit", 0, ""), ("timeout", 0, "")]), \
                patch.object(loop.time, "sleep") as sleep:
            loop.main([])
        sleep.assert_called_once_with(60)
        first, second = [e for e in loop.recent_log(10) if e["event"] == "episode"]
        self.assertNotIn("retry_after", first)
        self.assertEqual(second["item"], item.id)
        self.assertTrue(second["error"])
        self.assertEqual(q.parse_time(second["retry_after"]) - q.parse_time(second["at"]), timedelta(minutes=30))

    def test_empty_loop_wakes_for_work_and_observes_stop(self):
        def wake(seconds):
            self.assertEqual(seconds, 20)
            agent.assert_not_called()
            self.task()

        def finish(*args):
            loop.STOP.touch()
            return "ok", 0, ""

        with patch.object(loop.time, "sleep", side_effect=wake) as sleep, \
                patch.object(loop, "run_agent", side_effect=finish) as agent:
            loop.main([])
        sleep.assert_called_once()
        agent.assert_called_once()
        self.assertIn("ops/STOP", loop.recent_log(1)[0]["reason"])

    def test_a_dry_spell_is_logged_once_and_new_work_is_seen_within_seconds(self):
        self.config(max_idle_waits=3)
        slept = []
        with patch.object(loop.time, "sleep", side_effect=slept.append), patch.object(loop, "run_agent") as agent:
            loop.main([])
        agent.assert_not_called()
        self.assertEqual(sum(slept), 3 * 600)
        idle = [e for e in loop.recent_log(50) if e["event"] == "idle"]
        self.assertEqual(len(idle), 2)  # the first notice, and the one it stops on

    def scout_config(self, **settings):
        self.write("ops/agents/scout.md", "Look for faults.")
        self.config(scouts_per_day=2, scout_after_idle_waits=2, **settings)

    def test_an_empty_queue_sends_one_scout_and_no_more_while_its_finds_are_open(self):
        self.scout_config(max_episodes=2, max_idle_waits=8)
        prompts = []

        def session(cfg, prompt, dry_run):
            prompts.append(prompt)
            scout, = [i for i in q.all_items() if i.data["kind"] == "scout"]
            if scout.data["status"] == "claimed":
                q.create("game", "scout", "A fault", acceptance=["it is gone"], blocked_by=["HOLD-later"])
                q.submit(scout, "scout", "one found")
            else:
                q.approve(scout, "review", "fine")
            return "ok", 0, ""

        with patch.object(loop.time, "sleep"), patch.object(loop, "run_agent", session):
            loop.main([])
        self.assertIn("ops/agents/scout.md", prompts[0])
        self.assertIn("ops/agents/review.md", prompts[1])
        self.assertIsNone(loop.queue_scout(loop.load_config()))  # its find is still open

    def test_scouts_are_capped_and_only_the_named_workers_loop_sends_them(self):
        self.scout_config()
        cfg = loop.load_config()
        self.assertIsNone(loop.queue_scout(cfg, "art"))
        for _ in range(2):
            scout = q.find(loop.queue_scout(cfg, "game"))
            self.assertIsNone(loop.queue_scout(cfg, "game"))  # one at a time
            q.claim(scout, "s")
            q.approve(q.submit(scout, "s", "nothing found"), "r", "ok")
        self.assertIsNone(loop.queue_scout(cfg, "game"))  # the day's two are used
        self.assertIsNone(loop.queue_scout({**cfg, "scouts_per_day": 0}, "game"))

    def test_a_refused_tool_holds_the_task_and_the_page_names_the_command(self):
        item = self.task()

        def refused(*args):
            q.main(["block", item.id, "--on", "HOLD-permission", "--note", "python3 draw.py, to draw the cards"])
            return "ok", 0, ""

        with patch.object(loop, "run_agent", refused):
            loop.main(["--once"])
        held = q.find(item.id)
        self.assertEqual(held.data["attempts"], 0)
        record = [e for e in loop.recent_log(5) if e["event"] == "episode"][0]
        self.assertEqual(record["outcome"], "held (HOLD-permission)")
        self.assertTrue(record["progress"])
        self.assertIn("permission needed: python3 draw.py", loop.STATUS.read_text())
        self.assertIsNone(q.pick())
        q.main(["unblock", item.id, "--on", "HOLD-permission"])
        self.assertNotIn("permission_needed", q.find(item.id).data)
        self.assertEqual(q.pick().id, item.id)
        with self.assertRaises(SystemExit):
            q.block(item, "w", ["HOLD-permission"], " ")

    def test_a_task_chooses_model_and_turns_and_the_last_try_is_stronger(self):
        cfg = {**loop.DEFAULTS, "claude_args": ["--max-turns", "80", "--model", "sonnet"], "last_try_model": "opus"}
        plain, special = self.task(), self.task(model="fable", turns=200)
        self.assertEqual(loop.session_args(cfg, plain, "game"), cfg["claude_args"])
        self.assertEqual(loop.session_args(cfg, special, "game"), ["--max-turns", "200", "--model", "fable"])
        self.assertEqual(loop.session_args(cfg, special, "review"), cfg["claude_args"])
        plain.data["attempts"] = 2
        self.assertEqual(loop.session_args(cfg, plain, "game")[-1], "opus")
        plain.data.update(attempts=0, max_attempts=1)
        self.assertEqual(loop.session_args(cfg, plain, "game")[-1], "sonnet")
        self.assertEqual(loop.with_option(["-x"], "--model", "opus"), ["-x", "--model", "opus"])
        self.assertEqual((q.find(special.id).data["model"], q.find(special.id).data["turns"]), ("fable", 200))

    def test_out_of_turns_is_not_a_usage_limit(self):
        reply = json.dumps({"subtype": "error_max_turns", "is_error": True, "total_cost_usd": 2.5,
                            "result": "stopped; the rate limit note in the task"})
        with patch.object(loop, "run", return_value=subprocess.CompletedProcess([], 1, reply, "")):
            kind, cost, text = loop.run_agent(loop.DEFAULTS, "prompt", False)
        self.assertEqual((kind, cost), ("error", 2.5))
        self.assertIn("ran out of turns", text)

    def test_once_and_exit_when_idle_never_sleep_or_start_claude(self):
        with patch.object(loop, "run_agent") as agent, patch.object(loop.time, "sleep") as sleep:
            loop.main(["--once"])
            self.config(exit_when_idle=True)
            loop.main([])
        agent.assert_not_called()
        sleep.assert_not_called()

    def test_review_park_is_progress_and_uses_task_owner_for_commit(self):
        item = self.review(to="art")
        self.config(git_commit=True)

        def reviewer(*args):
            q.park(item, "review", "stills owed")
            return "ok", 0, ""

        with patch.object(loop, "run_agent", reviewer), patch.object(loop, "git_commit", return_value=True) as commit:
            loop.main(["--once"])
        self.assertEqual(commit.call_args_list[0].args[1], "art")
        record = loop.recent_log(2)[0]
        self.assertTrue(record["progress"])
        self.assertIn("proof owed", record["outcome"])
        self.assertNotIn("retry_after", record)

    def test_prompt_and_fake_worker_use_only_their_loop_handoff(self):
        self.copy_scripts()
        self.write("ops/handoffs/latest.md", "old shared handoff")
        for kind in ("game", "art", "all"):
            self.write(f"ops/handoffs/latest-{kind}.md", f"{kind} only")
        for only in ("game", "art", None):
            kind = only or "all"
            item = self.task(to=only or "game")
            q.claim(item, "worker")
            prompt = loop.build_prompt(item.data["to"], item, only)
            self.assertIn(f"{kind} only", prompt)
            self.assertNotIn("old shared handoff", prompt)
            self.assertEqual(loop.run_agent(loop.load_config(), prompt, True)[0], "ok")
            review = loop.build_prompt("review", q.find(item.id), only)
            self.assertIn(f"session on {item.id}", review)
            self.assertIn(f"ops/handoffs/latest-{kind}.md", review)
        self.assertEqual((loop.OPS / "handoffs/latest.md").read_text(), "old shared handoff")

    def copy_scripts(self):
        (self.root / "scripts").mkdir()
        for script in ("loop.py", "workqueue.py", "fake_claude.py"):
            shutil.copyfile(SCRIPTS / script, self.root / "scripts" / script)

    def test_practice_omits_heavy_files_and_runs_both_verdicts_in_isolation(self):
        self.copy_scripts()
        self.task(to="art")
        loop.STOP.touch()
        for path in ("assets", "ops/reviews", "ops/assets"):
            self.write(path + "/large.bin")
        original = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        launch = subprocess.run

        def inspect_copy(cmd, cwd, env):
            for path in ("assets", "ops/reviews", "ops/assets", "ops/queue", "ops/STOP"):
                self.assertFalse((cwd / path).exists(), path)
            result = launch(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            records = [json.loads(line) for line in result.stdout.splitlines()]
            outcomes = [r["outcome"] for r in records if r.get("role") == "review"]
            self.assertEqual(outcomes, ["sent back (queued)", "approved", "parked (proof owed)"])
            self.assertIn("still owed", (cwd / "ops/STATUS.md").read_text())
            self.assertTrue((cwd / "ops/handoffs/latest-art.md").exists())
            return result

        with patch.object(subprocess, "run", side_effect=inspect_copy):
            self.assertEqual(loop.main(["--dry-run", "--only", "art"]), 0)
        self.assertEqual(original, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})


@unittest.skipUnless(shutil.which("git"), "requires Git")
class GitTests(Sandbox):
    def setUp(self):
        super().setUp()
        # Do not inherit an index, repository, signing setup or hooks from the caller.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        self.stack.enter_context(patch.dict(os.environ, env, clear=True))
        self.git("init", "--quiet")
        self.git("config", "user.name", "Loop Test")
        self.git("config", "user.email", "loop@example.invalid")
        self.write(".gitignore", "ops/log/\n")
        self.write("src/existing")
        self.write("assets/old")
        self.git("add", "--", ".gitignore", "ops/loop.json", "src/existing", "assets/old")
        self.git("commit", "-qm", "fixture")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, text=True, check=True,
                              capture_output=True).stdout.strip()

    def changed(self, revision="HEAD"):
        return set(self.git("show", "--format=", "--name-only", "--no-renames", revision).splitlines())

    def test_art_commit_preserves_unrelated_index_and_names_every_leftover(self):
        self.write("src/existing", "staged code")
        self.git("add", "--", "src/existing")
        self.write("src/existing", "unstaged code")
        self.write("notes with spaces")
        self.write("ops/queue/game/review/G-001.md")
        self.write("ops/queue/art/inbox/A-001.md")
        self.write("assets/new [1].glb")
        self.git("rm", "-q", "--", "assets/old")
        self.assertTrue(loop.git_commit("art review", "art"))
        self.assertEqual(self.changed(), {"assets/new [1].glb", "assets/old", "ops/queue/art/inbox/A-001.md"})
        self.assertEqual(self.git("show", ":src/existing"), "staged code")
        self.assertEqual((self.root / "src/existing").read_text(), "unstaged code")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "src/existing")
        self.assertEqual(set(loop.recent_log(1)[0]["paths"]),
                         {"src/existing", "notes with spaces", "ops/queue/game/review/G-001.md"})
        self.assertTrue(loop.git_commit("nothing owned", "art"))
        self.assertEqual(self.git("log", "-1", "--format=%s"), "art review")

    def test_game_paths_deletions_and_shared_ops_only_on_shutdown(self):
        game = {"tests/test", "project.json",
                "ops/STATUS.md", "ops/handoffs/latest-game.md"}
        for path in game | {"assets/source/model", "scripts/edit", "ops/handoffs/latest-art.md", "src-extra/file"}:
            self.write(path)
        (self.root / "src/existing").unlink()
        self.assertTrue(loop.git_commit("game", "game"))
        self.assertEqual(self.changed(), game | {"src/existing"})
        self.write("ops/STATUS.md", "finished")
        self.write("src/more")
        self.assertTrue(loop.git_commit("stop"))
        self.assertEqual(self.changed(), {"ops/STATUS.md"})

    def test_retry_a_real_index_lock_then_commit(self):
        self.write("assets/new")
        lock = self.root / ".git/index.lock"
        lock.touch()
        with patch.object(loop.time, "sleep", side_effect=lambda _: lock.unlink()) as sleep:
            self.assertTrue(loop.git_commit("art", "art"))
        sleep.assert_called_once()
        self.assertEqual(self.changed(), {"assets/new"})

    def test_lock_retries_are_bounded_and_the_loop_reports_failure(self):
        self.config(git_commit=True)
        self.task()
        lock = self.root / ".git/index.lock"
        lock.touch()
        with patch.object(loop.time, "sleep") as sleep, patch.object(loop, "run_agent", return_value=("ok", 0, "")):
            self.assertEqual(loop.main(["--once"]), 1)
        self.assertEqual(sleep.call_count, 4)
        error, stop = loop.recent_log(2)
        self.assertNotEqual(error["exit_code"], 0)
        self.assertIn("index.lock", error["message"])
        self.assertIn("git failed", stop["reason"])
        self.assertTrue(lock.exists())
        self.assertEqual(self.git("log", "-1", "--format=%s"), "fixture")

    def test_non_lock_commit_failure_is_logged(self):
        self.git("config", "user.name", "")
        self.write("assets/new")
        with patch.object(loop.time, "sleep") as sleep:
            self.assertFalse(loop.git_commit("art", "art"))
        sleep.assert_not_called()
        error = loop.recent_log(1)[0]
        self.assertEqual(error["event"], "git_error")
        self.assertNotEqual(error["exit_code"], 0)
        self.assertEqual(self.git("log", "-1", "--format=%s"), "fixture")

    def test_two_loops_commit_concurrently_without_crossing_paths(self):
        self.write("src/game")
        self.write("assets/model")
        self.write("ops/STATUS.md")
        self.write("other")
        self.git("add", "--", "other")
        # Both loops see the same dirty tree before either one can stage.
        started = Event()
        ready = Barrier(2, action=started.set)
        run = loop.run

        def together(cmd):
            result = run(cmd)
            if "status" in cmd and not started.is_set():
                ready.wait(timeout=30)
            return result

        with patch.object(loop, "run", side_effect=together), ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(loop.git_commit, kind, kind) for kind in q.AGENTS]
            for future in futures:
                self.assertTrue(future.result(timeout=60))
        changes = {self.git("log", "-1", "--format=%s", rev): self.changed(rev) for rev in ("HEAD", "HEAD~1")}
        self.assertEqual(changes["game"] - {"ops/STATUS.md"}, {"src/game"})
        self.assertEqual(changes["art"] - {"ops/STATUS.md"}, {"assets/model"})
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "other")


if __name__ == "__main__":
    unittest.main()
