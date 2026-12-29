import contextlib, io, json, tempfile, os, unittest, unittest.mock
import window_share as ws
def u(i, content, **k): return dict(type="user", uuid=i, version="2.1.358", message={"role": "user", "content": content}, **k)
def a(i, mid, total, out): return dict(type="assistant", uuid=i, message={"id": mid, "content": [], "usage": {"input_tokens": 1, "cache_read_input_tokens": total - 1, "output_tokens": out}})
def at(i, kind, text=None, **k):
    r = dict(type="attachment", uuid=i, attachment={"type": kind, "content": "x" * 999}, **k)
    if text is not None: r["rendered"] = [{"content": f"<system-reminder>\n{text}\n</system-reminder>"}]
    return r
R = "<system-reminder>\n%s\n</system-reminder>"
N = "<task-notification>\n<task-id>t1</task-id>\n%s"
ROWS = [u("0", "before the first request"), a("1", "m1", 1000, 10), a("2", "m1", 1000, 10),
        u("3", [{"type": "tool_result", "content": [{"type": "text", "text": "abcde"}, {"type": "image"}]}], toolUseResult={"stdout": "y" * 500}),
        at("4", "prompt_snapshot"), at("5", "date", "same"), at("6", "date", "same"),
        at("7", "queued_command", N % "waiting"), u("8", N % "done", origin={"kind": "task-notification"}),
        u("9", "hello", origin={"kind": "human"}), u("9", "hello", origin={"kind": "human"}),
        u("s", "sub", isSidechain=True), a("10", "m2", 1500, 40)]
class T(unittest.TestCase):
    def run_rows(self, rows):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.jsonl")
            with open(p, "w", encoding="utf-8") as f: f.write("\n".join(json.dumps(r, separators=(",", ":")) for r in rows))
            return [ws.summary(w) for w in ws.windows(p)]
    def test_kinds(self):
        s, = self.run_rows(ROWS); k = s["kinds"]
        self.assertEqual(set(k), {"tool output", "date", ws.NOTICE, "the human"})
        self.assertEqual((k["tool output"]["chars"], s["images"]), (5, 1))
        self.assertEqual((k["date"]["count"], k["date"]["repeats"], k["date"]["chars"]), (2, 1, 8))
        self.assertEqual(k["the human"]["count"], 1)
        self.assertEqual(s["no_rendered"], {"prompt_snapshot": 1})
        self.assertEqual((s["tokens_grown"], s["tokens_model"]), (500, 10))
        self.assertEqual((s["tasks"], s["tasks_repeated"], s["early_notice_chars"]), (1, 1, len(N % "waiting")))
    def test_compaction_starts_a_new_window(self):
        cut = dict(type="system", subtype="compact_boundary", uuid="c", timestamp="T")
        one, two = self.run_rows(ROWS + [cut, u("20", "summary", isCompactSummary=True), a("21", "m3", 300, 5), u("22", "hi", origin={"kind": "human"}), a("23", "m4", 320, 5)])
        self.assertEqual((one["end"], two["start"], two["tokens_grown"], two["chars"]), ("T", "T", 20, 2))
    def after_first(self, *rows):
        return self.run_rows([a("1", "m1", 1000, 10), *rows, a("z", "m2", 1500, 40)])[0]
    def counts(self, s): return {n: (k["count"], k["chars"]) for n, k in s["kinds"].items()}
    def test_queued_message_with_image_has_no_rendered_but_counts(self):
        q = dict(type="attachment", uuid="q", attachment={"type": "queued_command", "prompt": [{"type": "image"}, {"type": "text", "text": "look"}]})
        s = self.after_first(q, at("h", "hook_success"))
        self.assertEqual((self.counts(s), s["images"]), ({"the human": (1, 4)}, 1))
        self.assertEqual(s["no_rendered"], {"queued_command": 1, "hook_success": 1})
    def test_output_states_the_limits(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out): ws.show(self.after_first(at("h", "hook_success")))
        self.assertNotIn("not sent", out.getvalue())
        self.assertIn("no `rendered` field, not counted unless noted: hook_success 1", out.getvalue())
        self.assertIn("left out: what loaded before the first reply", out.getvalue())
    def test_reminders_in_user_rows_are_apart(self):
        s = self.after_first(u("1a", R % "one"), u("1b", R % "two" + "\nhello", origin={"kind": "human"}),
                             u("1c", N % "done" + "\n" + R % "hook"),
                             u("1d", [{"type": "tool_result", "content": "abc"}, {"type": "text", "text": R % "four"}]))
        self.assertEqual(self.counts(s), {ws.REMINDER: (4, 14), "the human": (1, 5), ws.NOTICE: (1, len(N % "done")), "tool output": (1, 3)})
    def test_a_quoted_or_tool_result_reminder_stays(self):
        quote = "a " + R % "q" + " b"
        s = self.after_first(u("1a", quote, origin={"kind": "human"}), u("1b", [{"type": "tool_result", "content": R % "tool"}]))
        self.assertEqual(self.counts(s), {"the human": (1, 6), "tool output": (1, 4)})
    def test_hook_feedback_is_not_a_task_notice(self):
        envelope = "<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>"
        s = self.after_first(u("1a", envelope + "\n" + R % "why"), at("1b", "queued_command", envelope + "\n<system-reminder>\nwhy\n&lt;/system-reminder&gt;"))
        self.assertEqual(self.counts(s), {ws.NO_TASK: (2, 2 * len(envelope)), ws.REMINDER: (2, 6)})
        self.assertEqual(s["tasks"], 0)
    def test_session_by_id_by_folder_or_by_path(self):
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=home):
            folder = os.path.join(home, "projects", "-work-my-app"); os.makedirs(folder)
            paths = [os.path.join(folder, n + ".jsonl") for n in ("aaaa1111", "bbbb2222")]
            for i, p in enumerate(paths):
                with open(p, "w", encoding="utf-8") as f: f.write(json.dumps(a("1", "m1", 1000, 10), separators=(",", ":")))
                os.utime(p, (1000 + i, 1000 + i))
            pick = lambda *k: str(ws.pick_session(*k))
            self.assertEqual(pick("aaaa", "/"), paths[0])
            self.assertEqual(pick(None, "/work/my.app"), paths[1])
            self.assertEqual(pick(paths[0], "/"), paths[0])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(ws.main(["SESSION.jsonl"]), 2)
            self.assertEqual(err.getvalue(), "no such session: SESSION.jsonl\n")
if __name__ == "__main__": unittest.main()
