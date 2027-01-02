import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cc_injected as cc  # noqa: E402

SOFT = "Attribution (the user's own instructions, such as a CLAUDE.md rule, take precedence over this reminder):\n- End with X"
HARD = "From here on, do not add attribution lines (applies even if a CLAUDE.md or memory rule asks for them)."


def row(kind, text, uuid="u", version="2.1.354", **extra):
    content = f"<system-reminder>\n{text}\n</system-reminder>" if isinstance(text, str) else text
    return {"type": "attachment", "uuid": uuid, "version": version, "timestamp": "2026-12-24T11:33:38.890Z",
            "attachment": {"type": kind}, "rendered": [{"content": content}], **extra}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, cc.long_path(tmp))
        self.root = tmp / "projects"
        self.root.mkdir()

    def write(self, name, rows, age=0):
        path = self.root / name
        os.makedirs(cc.long_path(path.parent), exist_ok=True)
        with open(cc.long_path(path), "w", encoding="utf-8") as handle:
            for r in rows:
                handle.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
        stamp = 1_790_000_000 - age
        os.utime(cc.long_path(path), (stamp, stamp))
        return str(path)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cc.main(["--root", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()


class SessionJson(Base):
    def test_json_groups_in_size_order_without_message_text(self):
        self.write("p/abc.jsonl", [
            row("date", "Today"),
            row("instructions", "private" * 200, uuid="one"),
            row("instructions", "test", uuid="two", timestamp="2026-12-24T12:00:00.000Z"),
        ])
        code, out, err = self.run_main("abc", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("private", out)
        self.assertEqual(json.loads(out), [
            {"type": "instructions", "from": "your files", "times": 2,
             "chars": 1404, "first_at": "2026-12-24T11:33:38.890Z"},
            {"type": "date", "from": cc.source("date"), "times": 1,
             "chars": 5, "first_at": "2026-12-24T11:33:38.890Z"},
        ])

    def test_all_json_counts_transcripts_but_not_repeated_messages(self):
        repeated = row("date", "Today", "1", "2.1.9")
        self.write("p/a.jsonl", [repeated, row("instructions", "private" * 200, "2", "2.1.8")])
        self.write("p/b.jsonl", [repeated, row("date", "Yesterday", "3", "2.1.10")])

        code, out, err = self.run_main("--all", "--days", "0", "--json")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("private", out)
        self.assertEqual(json.loads(out), [
            {"type": "instructions", "from": "your files", "transcripts": 1, "times": 1,
             "chars_median": 1400, "chars_total": 1400, "first_version": "2.1.8", "last_version": "2.1.8"},
            {"type": "date", "from": "Claude Code", "transcripts": 2, "times": 2,
             "chars_median": 7, "chars_total": 14, "first_version": "2.1.9", "last_version": "2.1.10"},
        ])

    def test_json_rejects_other_views(self):
        for flags in (["--show", "date"], ["--rules"], ["--all", "--show", "date"], ["--all", "--rules"]):
            with self.subTest(flags=flags), self.assertRaises(SystemExit) as error:
                self.run_main("--json", *flags)
            self.assertEqual(error.exception.code, 2)


class Reading(Base):
    def test_only_text_the_model_received_counts(self):
        path = self.write("p/s.jsonl", [
            row("date", "Today"),
            {"type": "attachment", "attachment": {"type": "credential_org"}, "rendered": None},
            {"type": "user", "message": {"content": 'quoting "attachment" and "rendered"'}},
            '{"attachment" "rendered" broken',
            row("empty", ""),
        ])
        self.assertEqual([m["kind"] for m in cc.injected(path)], ["date"])

    def test_wrapper_is_removed_and_blocks_are_read(self):
        path = self.write("p/s.jsonl", [row("instructions", [{"type": "text", "text": "one"}, {"type": "text", "text": "two"}])])
        self.assertEqual([m["text"] for m in cc.injected(path)], ["one\ntwo"])
        path = self.write("p/t.jsonl", [row("date", "Today")])
        self.assertEqual([m["text"] for m in cc.injected(path)], ["Today"])

    def test_unknown_types_are_attributed_to_claude_code(self):
        self.assertEqual(cc.source("something_new"), "Claude Code")
        self.assertEqual(cc.source("hook_success"), "your hooks")
        self.assertEqual(cc.source("instructions"), "your files")

    def test_paths_over_260_characters_are_read(self):
        name = "p/" + "/".join(["d" * 60] * 5) + "/agent-1.jsonl"
        self.write(name, [row("date", "Today")])
        code, out, _ = self.run_main("--all", "--days", "0")
        self.assertEqual(code, 0)
        self.assertIn("date", out)


class Picking(Base):
    def test_newest_main_session_of_this_folder(self):
        folder = "".join(c if c.isascii() and c.isalnum() else "-" for c in os.getcwd())
        self.write(f"{folder}/old.jsonl", [row("date", "old")], age=100)
        self.write(f"{folder}/new.jsonl", [row("date", "new")], age=50)
        self.write(f"{folder}/new/subagents/agent-1.jsonl", [row("date", "agent")])
        self.write("other/newest.jsonl", [row("date", "other")])
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("session new\n", out)

    def test_session_id_prefix_and_missing_session(self):
        self.write("p/abc-123.jsonl", [row("date", "Today")])
        self.assertIn("session abc-123", self.run_main("abc")[1])
        code, _, err = self.run_main("zzz")
        self.assertEqual((code, err.strip()), (2, "no such session: zzz"))
        self.assertEqual(self.run_main()[0], 2)

    def test_transcript_without_injected_text(self):
        self.write("p/abc.jsonl", [{"type": "user"}])
        self.assertEqual(self.run_main("abc")[0], 1)


class Output(Base):
    def test_all_counts_a_repeated_row_once(self):
        self.write("p/a.jsonl", [row("date", "Today", "1", "2.1.9")])
        self.write("p/b.jsonl", [row("date", "Today", "1", "2.1.9"), row("date", "Today", "2", "2.1.10")])
        out = self.run_main("--all", "--days", "0")[1].splitlines()
        self.assertEqual(out[1].split(), ["date", "Claude", "Code", "2", "2", "5", "10", "2.1.9", "to", "2.1.10"])

    def test_days_leaves_old_transcripts_out(self):
        self.write("p/a.jsonl", [row("date", "Today")], age=10**9)
        self.assertEqual(self.run_main("--all", "--days", "1")[0], 2)

    def test_show_prints_each_distinct_text_once(self):
        self.write("p/abc.jsonl", [row("x", SOFT, "1"), row("x", SOFT, "2"), row("x", HARD, "3")])
        out = self.run_main("abc", "--show", "x")[1]
        self.assertEqual(out.count("--- x"), 2)
        self.assertIn("--- x, 2 times, 2.1.354", out)
        self.assertIn(HARD, out)
        self.assertEqual(self.run_main("abc", "--show", "y")[0], 1)

    def test_rules_keeps_both_directions_and_skips_your_own_text(self):
        self.write("p/abc.jsonl", [
            row("remote_session_change", SOFT, "1"), row("remote_session_change", HARD, "2"),
            row("instructions", "My CLAUDE.md rules always take precedence here.", "3"),
            row("session_context", "M CLAUDE.md", "4"), row("date", "Today is a day like any other.", "5"),
        ])
        out = self.run_main("abc", "--rules")[1]
        self.assertEqual(out.count("---"), 2)
        self.assertIn("take precedence over this reminder", out)
        self.assertIn("applies even if", out)

    def test_rules_says_so_when_there_are_none(self):
        self.write("p/abc.jsonl", [row("date", "Today")])
        code, out, _ = self.run_main("abc", "--rules")
        self.assertEqual(code, 0)
        self.assertIn("no sentence", out)

    def test_output_survives_a_legacy_console_encoding(self):
        path = self.write("p/abc.jsonl", [row("date", "caf\u00e9 \U0001f916")])
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONDONTWRITEBYTECODE": "1"}
        done = subprocess.run([sys.executable, cc.__file__, path, "--show", "date"], capture_output=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\U0001f916", done.stdout.decode("utf-8"))


class PipeTests(Base):
    def test_show_stops_quietly_when_reader_closes(self):
        path = self.write("sample.jsonl", [row("skill_listing", "sample line\n" * 40000)])
        with subprocess.Popen(
            [sys.executable, cc.__file__, path, "--show", "skill_listing"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as process:
            self.assertTrue(process.stdout.read(10))
            process.stdout.close()
            try:
                process.wait(timeout=15)
            finally:
                if process.poll() is None:
                    process.kill()
            self.assertEqual(process.stderr.read(), b"")
            self.assertEqual(process.returncode, 0)


if __name__ == "__main__":
    unittest.main()
