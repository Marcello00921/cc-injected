#!/usr/bin/env python3
"""What fills a long Claude Code session: the text that came into the window, by kind.

    python window_share.py SESSION.jsonl          # since the last compaction
    python window_share.py SESSION.jsonl --all    # every stretch between two compactions
    python window_share.py SESSION.jsonl --json   # numbers only

Reads the transcript, prints counts, sends nothing, writes nothing. Standard library only.

What counts as "in the window":
  user rows        message.content (never toolUseResult, which is a second copy for the UI)
  attachment rows  the `rendered` field, the text the model was sent. No `rendered`, no message:
                   that leaves out prompt_snapshot and deferred_tools_record.
  the model        output_tokens of each response, as reported by the API
"""
import argparse
import collections
import hashlib
import json
import re
import sys

TAG = re.compile(r"</?system-reminder>\n?")
TASK = re.compile(r"<task-id>([^<]+)</task-id>")
NOTICE = "background task notices"


def texts(content):
    """Text of a message or tool result, and how many images it holds."""
    if isinstance(content, str):
        return [content], 0
    out, images = [], 0
    for block in content or []:
        if not isinstance(block, dict):
            continue
        if isinstance(block.get("text"), str):
            out.append(block["text"])
        elif block.get("type") == "tool_result":
            inner, n = texts(block.get("content"))
            out += inner
            images += n
        elif block.get("type") == "image":
            images += 1
    return out, images


def new_window(start):
    return {"start": start, "end": None, "version": None, "kinds": {}, "seen": set(), "tasks": {},
            "images": 0, "first": None, "last": None, "output": 0, "replies": set(), "skipped": collections.Counter()}


def add(w, kind, text):
    text = TAG.sub("", text).strip()
    if not text:
        return
    k = w["kinds"].setdefault(kind, {"count": 0, "chars": 0, "repeats": 0, "repeat_chars": 0})
    k["count"] += 1
    k["chars"] += len(text)
    mark = (kind, hashlib.sha1(text.encode("utf-8", "replace")).digest())
    if mark in w["seen"]:
        k["repeats"] += 1
        k["repeat_chars"] += len(text)
    w["seen"].add(mark)
    if kind == NOTICE:
        for task in TASK.findall(text)[:1]:
            w["tasks"].setdefault(task, []).append(len(text))


def windows(path):
    w, uuids = new_window(None), set()
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if '"uuid"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("isSidechain") or row.get("uuid") in uuids:
                continue
            uuids.add(row.get("uuid"))
            kind = row.get("type")
            if kind == "system" and row.get("subtype") == "compact_boundary":
                w["end"] = row.get("timestamp")
                yield w
                w = new_window(row.get("timestamp"))
                continue
            w["version"] = row.get("version") or w["version"]
            if kind == "assistant":
                message = row["message"]
                usage = message.get("usage") or {}
                total = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                if total:
                    if w["first"] is None:
                        # What is in this first request came before the growth we measure.
                        w["first"] = total
                        w["kinds"], w["images"], w["tasks"] = {}, 0, {}
                        w["skipped"].clear()
                    w["last"] = total
                    if message.get("id") not in w["replies"]:
                        w["replies"].add(message.get("id"))
                        w["pending"] = usage.get("output_tokens") or 0
                        w["output"] += w["pending"]
            elif kind == "user":
                content = row["message"].get("content")
                parts, images = texts(content)
                w["images"] += images
                origin = row.get("origin") if isinstance(row.get("origin"), dict) else {}
                tool = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
                for part in parts:
                    if tool:
                        name = "tool output"
                    elif "<task-notification>" in part[:3000]:
                        name = NOTICE
                    elif origin.get("kind") == "human":
                        name = "the human"
                    else:
                        name = "other user rows"
                    add(w, name, part)
            elif kind == "attachment":
                name = str((row.get("attachment") or {}).get("type"))
                if not row.get("rendered"):
                    w["skipped"][name] += 1
                    continue
                for item in row["rendered"]:
                    parts, images = texts(item.get("content") if isinstance(item, dict) else None)
                    w["images"] += images
                    for part in parts:
                        label = name
                        if name == "queued_command":
                            label = NOTICE if "<task-notification>" in part[:3000] else "the human"
                        add(w, label, part)
    yield w


def summary(w):
    grown = (w["last"] or 0) - (w["first"] or 0)
    output = w["output"] - w.get("pending", 0)      # the last reply is not in the last request
    chars = sum(k["chars"] for k in w["kinds"].values())
    late = [sum(sizes[:-1]) for sizes in w["tasks"].values() if len(sizes) > 1]
    return {"start": w["start"], "end": w["end"], "version": w["version"], "tokens_grown": grown, "tokens_model": output,
            "chars": chars, "images": w["images"], "requests": len(w["replies"]), "kinds": w["kinds"], "skipped": dict(w["skipped"]),
            "tasks": len(w["tasks"]), "tasks_repeated": len(late), "early_notice_chars": sum(late)}


def show(s):
    print(f"{s['start'] or 'session start'} to {s['end'] or 'now'}, Claude Code {s['version']}, {s['requests']} replies")
    print(f"window grew {s['tokens_grown']:,} tokens; the model wrote {s['tokens_model']:,}; {s['images']} images not sized\n")
    print(f"{'what came in':32}{'share':>7}{'chars':>12}{'count':>7}{'exact repeats':>15}")
    for name, k in sorted(s["kinds"].items(), key=lambda kv: -kv[1]["chars"]):
        print(f"{name:32}{100 * k['chars'] / max(s['chars'], 1):6.1f}%{k['chars']:12,}{k['count']:7}{k['repeats']:15}")
    if s["tasks"]:
        print(f"\n{s['tasks']} background tasks sent notices; {s['tasks_repeated']} sent more than one, "
              f"and the notices before the last add {s['early_notice_chars']:,} characters")
    if s["skipped"]:
        print("in the transcript, not sent as messages: " + ", ".join(f"{k} {v}" for k, v in sorted(s["skipped"].items())))


def main():
    parser = argparse.ArgumentParser(description="What fills a long Claude Code session, by kind.")
    parser.add_argument("session")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    found = [summary(w) for w in windows(args.session)]
    found = found if args.all else found[-1:]
    if args.json:
        print(json.dumps(found, indent=1))
    else:
        for s in found:
            show(s)
            print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
