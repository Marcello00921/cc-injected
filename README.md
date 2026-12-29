# cc-injected

[![tests](https://github.com/Marcello00921/cc-injected/actions/workflows/tests.yml/badge.svg)](https://github.com/Marcello00921/cc-injected/actions/workflows/tests.yml)

See the messages Claude Code added to your session without printing them in the terminal.

Claude Code adds its own messages to a conversation: reminders, mode notes, tool lists, hook
output, your `CLAUDE.md`. Most never appear on screen, but each one is saved in the session
transcript on your machine, with the text the model received. This script reads it.

One Python file, standard library only. It sends nothing and writes nothing.

## Use

```bash
curl -O https://raw.githubusercontent.com/Marcello00921/cc-injected/main/cc_injected.py
python cc_injected.py                  # newest session of this folder
python cc_injected.py SESSION_ID       # another session (the start of the id is enough)
python cc_injected.py SESSION_ID --json  # single-session statistics without message text
python cc_injected.py --show TYPE      # full text of one type
python cc_injected.py --rules          # sentences about whose rules win
python cc_injected.py --all --days 7   # every session, subagents included
python cc_injected.py --all --days 7 --json  # the same rows as a JSON array
```

On Windows PowerShell type `curl.exe` instead of `curl`. If your system only has `python3`, use that name.
A folder where you have not used Claude Code yet has no session to show: run it where you work, or use `--all`.

With `--all --json`, each row gives `type`, `from`, `transcripts`, `times`, `chars_median`,
`chars_total`, `first_version` and `last_version`. Counts and character sizes are numbers.
The median is rounded to whole characters, just as in the table. If two transcripts share a
message ID, both count toward `transcripts` but the message counts only once toward `times`.
Neither JSON view includes message text.

A new, empty project with one short prompt, resumed once (Claude Code 2.1.354).
Your rows and sizes will differ: they depend on your skills, agents, MCP servers and settings.

```text
type                   from         times  chars  first at  starts with
skill_listing          skills           1  8,010  11:33:38  The following skills are available for use with the Skill to...
agent_listing_delta    agents           1  3,707  11:33:38  Available agent types for the Agent tool: - claude: Catch-al...
environment            Claude Code      1    974  11:33:38  # Environment You have been invoked in the following environ...
remote_session_change  Claude Code      2    818  11:33:38  Attribution for git commits and pull requests you create fro...
session_context        Claude Code      1    615  11:33:38  As you answer the user's questions, you can use the followin...
deferred_tools_delta   Claude Code      1    608  11:33:38  The following deferred tools are now available via ToolSearc...
model                  Claude Code      1    126  11:33:38  You are powered by the model named Haiku 5.5. The exact mode...
total_tokens_reminder  Claude Code      2     98  11:33:38  <total_tokens>15000000 tokens left</total_tokens>
date                   Claude Code      1     27  11:33:38  Today's date is 2026-12-24.
```

## Does a reminder override my CLAUDE.md?

`--rules` prints every sentence in Claude Code's own messages that mentions `CLAUDE.md`,
precedence or overrides. In the session above it finds two, and they say opposite things:

```text
--- remote_session_change, once, 2.1.354
Attribution for git commits and pull requests you create from here on (this replaces Claude Code's
own earlier attribution guidance, such as a previous copy of this reminder; the user's own
instructions about these lines, such as a CLAUDE.md or memory rule, take precedence over this
reminder, but do not add attribution lines this reminder leaves out):

--- remote_session_change, once, 2.1.354
From here on, do not add attribution lines to git commit messages or pull request descriptions
(this replaces Claude Code's own earlier attribution guidance, such as a previous copy of this
reminder, and applies even if a CLAUDE.md or memory rule asks for attribution lines).
```

The second one is the subject of
[anthropics/claude-code#120176](https://github.com/anthropics/claude-code/issues/120176).
It appeared when the `attribution` setting went from filled to empty during the session:

| `attribution` setting (2.1.354, `claude -p`) | reminder in the transcript |
|---|---|
| default from the start | your rules take precedence |
| `commit` and `pr` empty from the start | none |
| default, then both empty on resume | **applies even if a CLAUDE.md rule asks for attribution lines** |
| `commit` set to `Assisted-by: LLM`, `pr` empty | your rules take precedence, and it asks for that trailer |

So if your project needs its own trailer, put it in the setting as well as in `CLAUDE.md`:

```json
{ "attribution": { "commit": "Assisted-by: LLM", "pr": "" } }
```

This was one to three short sessions per row. I checked the text sent, not whether the model obeyed it.

## What fills a long session?

`window_share.py` counts the text that came into the window since the last compaction, by kind:
tool output, background task notices, your messages, each type of reminder. Reminders that come
inside a user row are a kind apart, and so are notices with no task id: hook feedback arrives as
one of each. It also counts exact repeats, and the tasks that sent more than one notice.

```bash
curl -O https://raw.githubusercontent.com/Marcello00921/cc-injected/main/window_share.py
python window_share.py                    # newest session of this folder, since its last compaction
python window_share.py SESSION_ID         # another session (the start of the id, or a path)
python window_share.py SESSION_ID --all   # every stretch between compactions
```

It prints counts, never the text. Shares are by character, images are not sized, and what the
model wrote is given apart, in tokens. What to know before you compare numbers:

- **It starts at the first reply after each compaction.** The count goes back to zero there, so what
  loads before that reply (skills, instructions, tool lists) is not in the shares.
- **Attachment rows count by their `rendered` field.** Rows with no `rendered` field are listed at the
  end and not counted. That does not prove they were not sent. Queued messages with images have no
  `rendered` and were sent, so the script counts those from their `prompt`. In the one long session I
  compared with the request records it keeps, I found no other type in that situation.
- **A reminder inside a tool result stays with the tool output.** In a user row it is split off only at
  the start or end of the text, so a message that ends with a quoted reminder is counted as one.

It was written for [anthropics/claude-code#120740](https://github.com/anthropics/claude-code/issues/120740).

## Limits

- It shows what the transcript stores as injected text. The base system prompt and the tool
  definitions are not included, and neither are reminders placed inside a tool result.
- "from" is my reading of each type. A type the script does not know is shown as Claude Code's.
- Characters are not tokens, and an entry here does not say how often it was resent.
- `--rules` matches English phrases, so it can miss a sentence worded differently.
- The output can contain your own files, paths and hook output. Read it before you paste it in an issue.
- The transcript format is not documented and can change. Checked on 2.1.354.

## Tests

`python -m unittest` (Linux and Windows on Python 3.10 and 3.13; macOS on 3.13).

## Related

- [cc-output-cap](https://github.com/Marcello00921/cc-output-cap): trims large tool output, and measures how fast your context grows.
- [cc-otel-sink](https://github.com/Marcello00921/cc-otel-sink): token usage and cost per session, on your machine.

## License

MIT
