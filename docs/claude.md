# Claude Code adapter

Targeted the locally installed Linux Claude Code 2.1.357. Event shapes below were captured from that version with a logging hook in a disposable repository. They are observations, not a promise about later releases.

## Activation and diagnosis

`install --claude` merges seven command hooks into `$CLAUDE_CONFIG_DIR/settings.json` (default `~/.claude/settings.json`) and adds `agents/hekswerk_reviewer.md`. Other settings and hooks in the file are kept. The private install record holds a copy of the original settings file, so treat it like the settings themselves. Start a new session, inspect `/hooks` and check that `/agents` lists the reviewer.

| Native event | What the adapter does |
|---|---|
| `UserPromptSubmit` | Capture the starting snapshot. A message sent while Claude works and a background completion repeat the same `prompt_id`, so neither resets the baseline. |
| `Stop` | Request continuation with `decision: block`. While a background subagent is running, wait. Its completion resumes the same turn and produces another Stop. Background shell commands do not delay review. |
| `StopFailure` | An API error ended the turn. Record cancellation. |
| `SubagentStop` | Accept the exact pending round tag from the named role or a substitute agent. |
| `PreToolUse` | Before a Bash or file edit, register eligible Git checkouts on home turns. |
| `PostToolUse`, `PostToolUseFailure` | Match `Bash`. Nonzero exits arrive only through the failure event. An interrupted command cancels the review. |

## Workspace

`cwd` follows the shell. After `cd` in a Bash call, later events report the new directory. The adapter keeps the directory reported when the turn started. A turn started in a project covers that project. A [turn started at home](../README.md#starting-from-home) follows named Git checkouts across changes of directory. The next turn uses the directory the shell has reached by then.

## Data handling

Claude Code uses the native reviewer even when isolated Codex review is
enabled for other clients in this project. The ordinary review path does
not save the task text. An anchor in the private sessions directory records
the starting directory and a digest of the prompt ID.

## Limits

- There is no event for pressing Escape outside a running tool. The pending record stays until the next prompt replaces it.
- The reviewer role omits editing tools but has Bash. Only its instructions stop a shell command from writing. Snapshots can detect some of these edits.
- Claude is normally told to start subagents only when the user asks. Without standing permission in the user's `CLAUDE.md` it may decline the delegation, which leaves the review incomplete.
- Hooks in this file also run in print mode. `--all` includes Claude.
