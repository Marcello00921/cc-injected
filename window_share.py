#!/usr/bin/env python3
"""What fills a long Claude Code session: the text that came into the window, by kind.

    python window_share.py                    # newest session of this folder, since its last compaction
    python window_share.py SESSION_ID         # another session (the start of the id, or a path)
    python window_share.py SESSION_ID --all   # every stretch between two compactions
    python window_share.py SESSION_ID --json  # numbers only

Reads the transcript, prints counts, sends nothing, writes nothing. Standard library only.

What is counted:
  user rows        message.content (never toolUseResult, which is a second copy for the UI).
                   A <system-reminder> at the start or end of a row's own text is a kind apart;
                   one inside a tool result stays with the tool output.
  attachment rows  the `rendered` field, which holds the text the model was sent.
                   A row with no `rendered` is listed but not counted. That does not prove it was
                   not sent: queued messages with images have none and are sent, so those are
                   counted from their `prompt`.
  the model        output_tokens of each response, as reported by the API

What is not: anything before the first reply after each compaction. The count goes back to zero
there, so the skills, instructions and tool lists that load first are left out.
"""
import argparse
import collections
import hashlib
import json
import os
import pathlib
import re
import sys

TAG = re.compile(r"</?system-reminder>\n?")
TASK = re.compile(r"<task-id>([^<]+)</task-id>")
NOTICE = "background task notices"
NO_TASK = "notices with no task id"
REMINDER = "reminders in user rows"
OPEN, CLOSE = "<system-reminder>", "</system-reminder>"
ESCAPED = "&lt;/system-reminder&gt;"    # how a queued row closes a reminder inside another one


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


def split_reminders(text):
    """(text without them, reminders) for the reminders at either end of a text.

    One in the middle stays: it is more likely a quote than something Claude Code added.
    """
    text, found = text.strip(), []
    while text.startswith(OPEN) and CLOSE in text:
        cut = text.index(CLOSE) + len(CLOSE)
        found.append(text[:cut])
        text = text[cut:].strip()
    while text.endswith((CLOSE, ESCAPED)) and OPEN in text:
        cut = text.rindex(OPEN)
        found.append(text[cut:].replace(ESCAPED, CLOSE))
        text = text[:cut].strip()
    return text, found


def unwrap(text):
    """A `rendered` text without the reminder tags around all of it."""
    text = text.strip()
    if text.startswith(OPEN) and text.endswith(CLOSE):
        text = text[len(OPEN):-len(CLOSE)]
    return text


def new_window(start):
    return {"start": start, "end": None, "version": None, "kinds": {}, "seen": set(), "tasks": {},
            "images": 0, "first": None, "last": None, "output": 0, "replies": set(), "no_rendered": collections.Counter()}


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


def add_spoken(w, kind, text):
    """Text that came as a user turn: reminders apart, then a notice or `kind`."""
    text, reminders = split_reminders(text)
    for reminder in reminders:
        add(w, REMINDER, reminder)
    if "<task-notification>" in text[:3000]:
        # Hook feedback comes in the same envelope, with no task in it.
        kind = NOTICE if TASK.search(text) else NO_TASK
    add(w, kind, text)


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
                        w["no_rendered"].clear()
                    w["last"] = total
                    if message.get("id") not in w["replies"]:
                        w["replies"].add(message.get("id"))
                        w["pending"] = usage.get("output_tokens") or 0
                        w["output"] += w["pending"]
            elif kind == "user":
                content = row["message"].get("content")
                origin = row.get("origin") if isinstance(row.get("origin"), dict) else {}
                for block in content if isinstance(content, list) else [content]:
                    parts, images = texts([block] if isinstance(block, dict) else block)
                    w["images"] += images
                    for part in parts:
                        if isinstance(block, dict) and block.get("type") == "tool_result":
                            add(w, "tool output", part)
                        else:
                            add_spoken(w, "the human" if origin.get("kind") == "human" else "other user rows", part)
            elif kind == "attachment":
                name = str((row.get("attachment") or {}).get("type"))
                bodies = [i.get("content") for i in row.get("rendered") or [] if isinstance(i, dict)]
                if not row.get("rendered"):
                    w["no_rendered"][name] += 1
                    if name == "queued_command":
                        bodies = [row["attachment"].get("prompt")]
                for body in bodies:
                    parts, images = texts(body)
                    w["images"] += images
                    for part in parts:
                        if name == "queued_command":
                            add_spoken(w, "the human", unwrap(part))
                        else:
                            add(w, name, part)
    yield w


def summary(w):
    grown = (w["last"] or 0) - (w["first"] or 0)
    output = w["output"] - w.get("pending", 0)      # the last reply is not in the last request
    chars = sum(k["chars"] for k in w["kinds"].values())
    late = [sum(sizes[:-1]) for sizes in w["tasks"].values() if len(sizes) > 1]
    return {"start": w["start"], "end": w["end"], "version": w["version"], "tokens_grown": grown, "tokens_model": output,
            "chars": chars, "images": w["images"], "requests": len(w["replies"]), "kinds": w["kinds"], "no_rendered": dict(w["no_rendered"]),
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
    if s["no_rendered"]:
        print("no `rendered` field, not counted unless noted: " + ", ".join(
            f"{k} {v}" + (" (counted from the prompt)" if k == "queued_command" else "") for k, v in sorted(s["no_rendered"].items())))
    print("left out: what loaded before the first reply of this stretch (skills, instructions, tool lists)")


def pick_session(wanted, cwd):
    """A transcript by path or id; by default the newest session of this folder."""
    if wanted and os.path.isfile(wanted):
        return wanted
    root = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude") / "projects"
    if wanted:
        found = (p for p in root.glob("*/*.jsonl") if p.name.startswith(wanted))
    else:
        found = (root / re.sub(r"[^A-Za-z0-9]", "-", cwd)).glob("*.jsonl")
    return max(found, key=os.path.getmtime, default=None)


def main(argv=None):
    parser = argparse.ArgumentParser(description="What fills a long Claude Code session, by kind.")
    parser.add_argument("session", nargs="?", help="session id (its start is enough) or transcript path; "
                                                   "default: the newest session of this folder")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    session = pick_session(args.session, os.getcwd())
    if not session:
        print(f"no such session: {args.session}" if args.session else
              "no session for this folder; pass a session id or the path of a transcript", file=sys.stderr)
        return 2
    found = [summary(w) for w in windows(session)]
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
