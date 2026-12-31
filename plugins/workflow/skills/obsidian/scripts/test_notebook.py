"""python3 -m unittest test_notebook   (works in a throwaway folder)"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

NB = Path(__file__).with_name("notebook.py")
NOTE = "---\ntype: note\nsummary: {s}\nstatus: solid\nchecked: 2026-01-31\n{x}---\n# T\n\n{b}\n"


class Notebook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name).resolve()
        (self.t / "work/sub").mkdir(parents=True)
        self.env = {**os.environ, "NOTEBOOK_VAULT": str(self.t / "vault"), "NOTEBOOK_STATE": str(self.t / "state"), "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}
        self.nb("on", "--name", "My Project", "--folder", str(self.t / "work"))
        self.book = self.t / "vault/My Project"

    def tearDown(self):
        self.tmp.cleanup()

    def nb(self, *args, said=None, **env):
        return subprocess.run([sys.executable, str(NB), *args], input=json.dumps(said or {}), capture_output=True, text=True, env={**self.env, **env})

    def write(self, name, s="An answer", x="", b="Text", folder="notes"):
        (self.book / folder / f"{name}.md").write_text(NOTE.format(s=s, x=x, b=b))

    def looked_up(self, times, tool="WebSearch", ahead=5):
        f, when = self.t / "chat.jsonl", datetime.fromtimestamp(time.time() + ahead, timezone.utc).isoformat().replace("+00:00", "Z")
        use = {"type": "tool_use", "name": tool, "input": {}}
        f.write_text("not json \"WebSearch\"\n" + "".join(json.dumps({"timestamp": when, "message": {"content": [use]}}) + "\n" for _ in range(times)))
        return {"cwd": str(self.t / "work/sub"), "transcript_path": str(f), "session_id": "s1"}

    def test_good_notes_pass_and_are_listed_and_stored(self):
        self.write("One", x="recheck: 2026-02-01\nopen:\n  - How big?\n", b="See [[Two]] and `[[not a link]]`")
        self.write("Two", b="See [[One|the first]]")
        r = self.nb("save", "--name", "My Project", "-m", "two notes")
        self.assertEqual((r.returncode, "FIX" in r.stdout), (0, False), r.stdout + r.stderr)
        text = (self.book / "_Index.md").read_text()
        for part in ("- [[One]]: An answer (solid, 2026-01-31, RECHECK)", "- How big? ([[One]])"):
            self.assertIn(part, text)
        self.assertIn("two notes", subprocess.run(["git", "-C", str(self.t / "vault"), "log", "--oneline"], capture_output=True, text=True).stdout)

    def test_bad_notes_are_reported(self):
        self.write("Bad", s="", x="recheck: soon\n", b="[[Nowhere]]")
        self.write("Wrong place", folder="decisions")
        r = self.nb("save", "--name", "My Project")
        self.assertEqual(r.returncode, 1)
        for part in ("no summary", "recheck must", "[[Nowhere]] goes nowhere", "does not belong in decisions/"):
            self.assertIn(part, r.stdout)

    def test_new_chat_gets_the_list_only_in_this_project(self):
        self.write("One")
        self.nb("save", "--name", "My Project")
        self.assertIn("[[One]]: An answer", self.nb("start", said={"cwd": str(self.t / "work/sub")}).stdout)
        self.assertEqual(self.nb("start", said={"cwd": str(self.t)}).stdout, "")
        self.assertEqual(self.nb("start", said={"cwd": str(self.t / "work")}, CLAUDE_CODE_ENTRYPOINT="sdk-cli").stdout, "")

    def test_reminder_comes_once_and_only_when_nothing_was_written(self):
        self.write("One")
        self.assertEqual(self.nb("stop", said=self.looked_up(1)).stdout, "")
        said = self.looked_up(3)
        self.assertEqual(json.loads(self.nb("stop", said=said).stdout)["decision"], "block")
        self.assertEqual(self.nb("stop", said=said).stdout, "")
        self.assertEqual(self.nb("stop", said=self.looked_up(3, ahead=-60) | {"session_id": "s2"}).stdout, "")
        self.assertEqual(self.nb("stop", said=self.looked_up(3) | {"session_id": "s3", "stop_hook_active": True}).stdout, "")

    def test_off_stops_the_hooks_and_keeps_the_notes(self):
        self.write("One")
        self.nb("off", "--name", "My Project")
        self.assertEqual(self.nb("start", said={"cwd": str(self.t / "work")}).stdout, "")
        self.assertTrue((self.book / "notes/One.md").is_file())

    def test_other_files_and_other_notebooks_are_left_alone(self):
        (self.book / "private.txt").write_text("x")
        self.write("One", s='A 12" screen', b="![[picture.png]]")
        self.assertEqual(self.nb("save", "--name", "My Project").returncode, 0)
        kept = subprocess.run(["git", "-C", str(self.t / "vault"), "ls-files"], capture_output=True, text=True).stdout
        self.assertNotIn("private.txt", kept)
        self.assertIn("notes/One.md", kept)
        self.assertIn('A 12" screen', (self.book / "_Index.md").read_text())
        self.assertNotEqual(self.nb("on", "--name", "Other", "--folder", str(self.t / "work")).returncode, 0)
        self.assertNotEqual(self.nb("on", "--name", "My-Project", "--folder", str(self.t)).returncode, 0)
        (self.t / "state/broken.json").write_text("{")
        self.assertIn("One", self.nb("start", said={"cwd": str(self.t / "work")}).stdout)
        (self.book / "_Index.md").write_text("my own")
        self.assertNotEqual(self.nb("save", "--name", "My Project").returncode, 0)
        self.assertEqual((self.book / "_Index.md").read_text(), "my own")

    def test_failed_store_and_odd_fields_are_reported(self):
        (self.book / "notes/Odd.md").write_text("---\ntype:\n  - note\nsummary: >-\n---\nx\n")
        (self.t / "vault/.git/index.lock").write_text("")
        out = self.nb("save", "--name", "My Project")
        self.assertEqual(out.returncode, 1)
        for part in ("type must be one line", "summary must be one line", "git could not store"):
            self.assertIn(part, out.stdout, out.stderr)

    def test_a_deleted_note_is_stored_as_deleted(self):
        self.write("One")
        self.nb("save", "--name", "My Project")
        (self.book / "notes/One.md").unlink()
        self.assertEqual(self.nb("save", "--name", "My Project").returncode, 0)
        self.assertEqual(subprocess.run(["git", "-C", str(self.t / "vault"), "status", "--short"], capture_output=True, text=True).stdout, "")

    def test_a_broken_hook_never_blocks(self):
        r = self.nb("stop", said={"cwd": str(self.t / "work"), "transcript_path": "/nowhere"})
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
