#!/usr/bin/env python3
"""Show what Claude Code added to your session without printing it in the terminal.

Claude Code adds messages of its own to a conversation: reminders, mode notes,
tool lists, hook output, your CLAUDE.md. Most of them never appear on screen,
but each one is written to the session transcript on your machine, with the
text the model received. This script reads that transcript.

    python cc_injected.py                  # newest session of this folder
    python cc_injected.py --show TYPE      # the full text of one type
    python cc_injected.py --rules          # sentences about whose rules win
    python cc_injected.py --all --days 7   # every session, one row per type

Only the standard library. Nothing is sent anywhere and nothing is written.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

# Types whose text comes from your own setup. Everything else is counted as
# Claude Code's, including types this script has never seen.
YOURS = {
    "instructions": "your files",
    "nested_memory": "your files",
    "file": "your files",
    "edited_text_file": "your files",
    "plan_file_reference": "your files",
    "output_style": "your settings",
    "output_style_instructions": "your settings",
    "language": "your settings",
    "skill_listing": "skills",
    "invoked_skills": "skills",
    "agent_listing_delta": "agents",
    "mcp_instructions_delta": "MCP servers",
    "queued_command": "messages",
    "diagnostics": "editor",
}
CLIENT = "Claude Code"

RULES = re.compile(
    r"CLAUDE\.md|AGENTS\.md|memory rule|user's (?:own )?instructions"
    r"|\btakes? precedence\b|\boverrid|\bregardless\b|\bdisregard",
    re.IGNORECASE,
)


def default_root() -> Path:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    return Path(base) / "projects"


def long_path(path) -> str:
    """Subagent transcripts pass the 260-character limit of Windows paths."""
    full = os.path.abspath(path)
    if os.name == "nt" and not full.startswith("\\\\"):
        return "\\\\?\\" + full
    return full


def version_key(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else -1 for p in v.split("."))


def source(kind: str) -> str:
    return "your hooks" if kind.startswith(("hook_", "async_hook")) else YOURS.get(kind, CLIENT)


def rendered_text(rendered) -> str:
    """The text the model received, without the <system-reminder> wrapper."""
    parts = []
    for item in rendered if isinstance(rendered, list) else []:
        content = item.get("content") if isinstance(item, dict) else None
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts += [b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)]
    return re.sub(r"</?system-reminder>\n?", "", "\n".join(parts)).strip()


def injected(path):
    """Yield one dict per injected message of a transcript, in file order."""
    try:
        handle = open(long_path(path), encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        for line in handle:
            if '"attachment"' not in line or '"rendered"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("type") != "attachment":
                continue
            attachment = row.get("attachment")
            text = rendered_text(row.get("rendered"))
            if not isinstance(attachment, dict) or not text:
                continue
            kind = str(attachment.get("type"))
            yield {
                "kind": kind,
                "source": source(kind),
                "text": text,
                "time": str(row.get("timestamp") or ""),
                "version": str(row.get("version") or "?"),
                "id": row.get("uuid"),
            }


def transcripts(root, days: float = 0) -> list:
    """[(mtime, path)] of the transcripts below a folder, newest first."""
    cutoff = time.time() - days * 86400 if days else 0
    found = []
    for folder, _, names in os.walk(long_path(root)):
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(folder, name)
            try:
                changed = os.path.getmtime(path)
            except OSError:
                continue
            if changed >= cutoff:
                found.append((changed, path))
    return sorted(found, reverse=True)


def pick_session(root: Path, wanted: str | None, cwd: str) -> str | None:
    """A transcript by path or id; by default the newest main session of this folder."""
    if wanted and os.path.isfile(long_path(wanted)):
        return wanted
    if wanted:
        return next((p for _, p in transcripts(root) if os.path.basename(p).startswith(wanted)), None)
    # Main sessions sit at the top of the project folder; subagents are in subfolders.
    project = root / re.sub(r"[^A-Za-z0-9]", "-", cwd)
    return max((str(p) for p in project.glob("*.jsonl")), key=os.path.getmtime, default=None)


def table(lines: list, left: set) -> str:
    widths = [max(len(line[i]) for line in lines) for i in range(len(lines[0]))]
    return "\n".join(
        "  ".join(c.ljust(w) if i in left else c.rjust(w) for i, (c, w) in enumerate(zip(line, widths))).rstrip()
        for line in lines
    )


def group(messages) -> dict:
    out: dict = {}
    for m in messages:
        out.setdefault(m["kind"], []).append(m)
    return out


def by_size(groups: dict) -> list:
    return sorted(groups.items(), key=lambda kv: -sum(len(m["text"]) for m in kv[1]))


def session_table(messages: list) -> str:
    lines = [("type", "from", "times", "chars", "first at", "starts with")]
    for kind, items in by_size(group(messages)):
        start = " ".join(items[0]["text"].split())
        lines.append((
            kind, items[0]["source"], str(len(items)), f"{sum(len(m['text']) for m in items):,}",
            items[0]["time"][11:19], start[:60] + ("..." if len(start) > 60 else ""),
        ))
    return table(lines, {0, 1, 5})


def all_rows(per_file: list) -> list:
    """One row per type over many transcripts. Resumed and forked sessions repeat rows: count each id once."""
    seen, groups, files = set(), {}, {}
    for number, messages in enumerate(per_file):
        for m in messages:
            files.setdefault(m["kind"], set()).add(number)
            if m["id"] and m["id"] in seen:
                continue
            seen.add(m["id"])
            groups.setdefault(m["kind"], []).append(m)
    rows = []
    for kind, items in by_size(groups):
        sizes = [len(m["text"]) for m in items]
        versions = sorted({m["version"] for m in items}, key=version_key)
        rows.append({
            "type": kind, "from": items[0]["source"], "transcripts": len(files[kind]), "times": len(items),
            "chars_median": round(statistics.median(sizes)), "chars_total": sum(sizes),
            "first_version": versions[0], "last_version": versions[-1],
        })
    return rows


def all_table(per_file: list) -> str:
    lines = [("type", "from", "transcripts", "times", "chars med", "chars total", "versions")]
    for row in all_rows(per_file):
        first, last = row["first_version"], row["last_version"]
        lines.append((
            row["type"], row["from"], str(row["transcripts"]), str(row["times"]),
            f"{row['chars_median']:,}", f"{row['chars_total']:,}", first if first == last else f"{first} to {last}",
        ))
    return table(lines, {0, 1, 6})


def distinct(messages) -> list:
    """[(text, messages)] in order of first appearance."""
    out: dict = {}
    for m in messages:
        out.setdefault(m["text"], []).append(m)
    return list(out.items())


def rule_sentences(messages) -> list:
    """Sentences in Claude Code's own messages that say which instruction wins."""
    out: dict = {}
    for m in messages:
        if m["source"] != CLIENT:
            continue
        # "CLAUDE.md or" is not the end of a sentence: split only before a capital, a list mark or a new line.
        for sentence in re.split(r"(?<=[.!?:])\s+(?=[A-Z\"'(*-])|\n+", m["text"]):
            # A bare "M CLAUDE.md" is a line of git status, not a rule.
            if RULES.search(sentence) and len(sentence.split()) > 4:
                out.setdefault((m["kind"], sentence.strip()), []).append(m)
    return list(out.items())


def span(items: list) -> str:
    versions = sorted({m["version"] for m in items}, key=version_key)
    times = "once" if len(items) == 1 else f"{len(items)} times"
    return f"{times}, {versions[0]}" + ("" if len(versions) == 1 else f" to {versions[-1]}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Show what Claude Code injected into your session.")
    parser.add_argument("session", nargs="?", help="transcript path or session id (default: newest session of this folder)")
    parser.add_argument("--json", action="store_true", help="print statistics without message text for one session or --all")
    parser.add_argument("--show", metavar="TYPE", help="print the full text of one type")
    parser.add_argument("--rules", action="store_true", help="print the sentences about CLAUDE.md, precedence and overrides")
    parser.add_argument("--all", action="store_true", help="read every session, subagents included")
    parser.add_argument("--days", type=float, default=7, help="with --all: transcripts changed in the last N days, 0 = no limit (default 7)")
    parser.add_argument("--root", type=Path, help="projects folder (default: ~/.claude/projects)")
    args = parser.parse_args(argv)
    if args.json and (args.rules or args.show is not None):
        parser.error("--json cannot be combined with --show or --rules")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = args.root or default_root()

    if args.all:
        paths = [p for _, p in transcripts(root, args.days)]
        missing = f"no transcripts changed in the last {args.days:g} days below {root}" if args.days else f"no transcripts below {root}"
    else:
        path = pick_session(root, args.session, os.getcwd())
        paths = [path] if path else []
        missing = f"no such session: {args.session}" if args.session else "no session for this folder; pass a session id or use --all"
    if not paths:
        print(missing, file=sys.stderr)
        return 2
    per_file = [list(injected(p)) for p in paths]
    messages = [m for one in per_file for m in one]
    if not messages:
        print("no injected text stored in " + (paths[0] if len(paths) == 1 else f"{len(paths)} transcripts"), file=sys.stderr)
        return 1

    try:
        status = write_output(args, paths, per_file, messages)
        # Buffered output can first hit the closed pipe during interpreter shutdown.
        sys.stdout.flush()
        return status
    except OSError as error:
        if not (isinstance(error, BrokenPipeError) or
                (os.name == "nt" and error.errno == errno.EINVAL)):
            raise
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 0


def write_output(args, paths, per_file, messages):
    if args.json and args.all:
        print(json.dumps(all_rows(per_file)))
    elif args.json:
        print(json.dumps([
            {"type": kind, "from": items[0]["source"], "times": len(items),
             "chars": sum(len(m["text"]) for m in items), "first_at": items[0]["time"]}
            for kind, items in by_size(group(messages))
        ]))
    elif args.show:
        chosen = [m for m in messages if m["kind"] == args.show]
        if not chosen:
            print(f"no {args.show} here; types: {', '.join(sorted(group(messages)))}", file=sys.stderr)
            return 1
        for text, items in distinct(chosen):
            print(f"--- {args.show}, {span(items)}, first at {items[0]['time']}\n{text}\n")
    elif args.rules:
        found = rule_sentences(messages)
        for (kind, sentence), items in found:
            print(f"--- {kind}, {span(items)}\n{sentence}\n")
        if not found:
            print("no sentence about CLAUDE.md, precedence or overrides in Claude Code's own messages")
    elif args.all:
        print(all_table(per_file))
    else:
        print(f"session {os.path.basename(paths[0])[:-6]}\n")
        print(session_table(messages))
    return 0


if __name__ == "__main__":
    sys.exit(main())
