import json, tempfile, os, unittest
import window_share as ws
def u(i, content, **k): return dict(type="user", uuid=i, version="2.1.358", message={"role": "user", "content": content}, **k)
def a(i, mid, total, out): return dict(type="assistant", uuid=i, message={"id": mid, "content": [], "usage": {"input_tokens": 1, "cache_read_input_tokens": total - 1, "output_tokens": out}})
def at(i, kind, text=None, **k):
    r = dict(type="attachment", uuid=i, attachment={"type": kind, "content": "x" * 999}, **k)
    if text is not None: r["rendered"] = [{"content": f"<system-reminder>\n{text}\n</system-reminder>"}]
    return r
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
        self.assertEqual(s["skipped"], {"prompt_snapshot": 1})
        self.assertEqual((s["tokens_grown"], s["tokens_model"]), (500, 10))
        self.assertEqual((s["tasks"], s["tasks_repeated"], s["early_notice_chars"]), (1, 1, len(N % "waiting")))
    def test_compaction_starts_a_new_window(self):
        cut = dict(type="system", subtype="compact_boundary", uuid="c", timestamp="T")
        one, two = self.run_rows(ROWS + [cut, u("20", "summary", isCompactSummary=True), a("21", "m3", 300, 5), u("22", "hi", origin={"kind": "human"}), a("23", "m4", 320, 5)])
        self.assertEqual((one["end"], two["start"], two["tokens_grown"], two["chars"]), ("T", "T", 20, 2))
if __name__ == "__main__": unittest.main()
