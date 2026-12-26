# Codex CLI adapter

Targeted the locally installed Linux `codex-cli 0.179.0`. The adapter uses user-level command hooks. A changed hook definition, including a change to the packaged build identifier in the command, requires native review.

## Activation and diagnosis

After installing, open a **new local CLI session** and enter `/hooks`. Review the six user commands against the installation location and grant trust only if they match what you intended. Check each event separately. Leave unrelated handlers alone. Restart after a change to the registration. Use `assurance doctor` to check files and recorded evidence. Registration by itself does not establish native approval, invocation, a completed review or passing tests.

Check `codex features list` for `hooks`, and inspect the effective configuration for `agents.enabled`, thread limits and managed restrictions. The local binary reported `hooks` stable and on, `multi_agent` deprecated and on, `multi_agent_v2` stable and off. These values can vary by session. The [hooks guide](https://developers.openai.com/codex/hooks/) explains hash-based trust, per-handler disablement and managed-only policy. A prior approval at the same index can be stale. Installation leaves native trust records alone.

| Native event | What the adapter does |
|---|---|
| `UserPromptSubmit` | Capture the starting snapshot and return the pause rule through [additionalContext](https://developers.openai.com/codex/hooks/#userpromptsubmit) once per baseline. Model retries and tool interactions do not define new tasks. |
| `Stop` | Inspect `stop_hook_active` and correlate the snapshot. If the lifecycle requests continuation, return JSON with `decision` set to `block` and a `reason`. Codex treats this reason as a new user prompt. Pending or unattributed changes appear in one `systemMessage` line without continuing. |
| `Interrupt` | Record cancellation of the main turn. No restart. Codex caps this hook's timeout at three seconds. |
| `SubagentStop` | Require the exact pending round tag in the final result even from a named reviewer. A child started before the first Stop can finish during review. Wait for every terminal result before editing files. A nonempty final message indicates delivery. Its contents cannot establish correctness. The hook never requests child continuation. |
| `PreToolUse` | Record whether the turn works or only looks. A subagent call counts for the parent turn of the same session, even with its own turn ID and directory. For turns started at home, discover named Git checkouts before Bash and patch calls. See [home turns](../README.md#starting-from-home). For configured Bash deployments, return `permissionDecision` set to `deny` when the [deployment guard](deployment.md) blocks the call. |
| `PostToolUse` | Match `Bash` only. Read the command and model-facing response for verification evidence and the parent report. No shell command from the event is executed by the adapter. |

The [wire contract](https://developers.openai.com/codex/hooks/#common-input-fields) supplies a JSON object on stdin with `hook_event_name`, `cwd`, `session_id` and, for these events, `turn_id`. The adapter ignores `transcript_path`. Subagent events use the parent's session ID. A different turn ID without a matching review tag, unrecognized agent type, absent tool output or asynchronous command may leave review evidence incomplete. Output formatting varies. The adapter recognizes several nonzero exit markers and incomplete commands, but arbitrary output cannot establish process success. The parent still has to examine the results. If a transport drops an event, a process exits abruptly or a host stops firing hooks, there is no background recovery agent.

The upstream [hook runtime](https://github.com/openai/codex/blob/main/codex-rs/core/src/hook_runtime.rs#L420-L483) takes the turn identifier from the active context, which may be the child’s. The [unified execution result](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/context.rs#L517-L525) may supply only truncated text to the hook. Neither observation is a promise about future releases.

The hook interface supports command and MCP tool handlers. There is no direct subagent spawn from a command hook. The [Stop continuation](https://developers.openai.com/codex/hooks/#stop) asks the parent to delegate, reconcile evidence and act within scope. The model or host can decline. A separate matching handler can return `continue: false`, which takes precedence. Matching hooks from different sources can run concurrently. Avoid registering assurance a second time in project settings or a plugin.

## Agent authority and isolation

[Personal agents](https://developers.openai.com/codex/subagents/#custom-agents) are standalone TOML files in the Codex home `agents/` directory. The installed definition supplies `name`, `description` and `developer_instructions`, and requests disabling memories, apps and the permission-request tool for this role. Role identity comes from the TOML name. Check for project agents using that name. If the host offers a history choice, the continuation asks for a fresh context. Some tool surfaces expose no role selector or no fresh-history control. If needed, use the personal TOML brief with a fresh generic subagent and disclose the fallback. The parent should disclose any inherited narrative.

A fresh conversation can still share project instructions, tools, working files and permissions. Custom roles inherit the parent sandbox, approval settings, provider and MCP servers. The role's read-only instruction does **not** prevent file edits. A separate workspace is not created. Comparing snapshots can detect some edits during review but cannot identify which writer made them or see a change undone between observations.

In the Codex development session, an ordinary delegated agent could see previous turns and tool results from the parent. Its spawn interface offered a fresh-history option but no explicit custom-role selector. This observation concerns that session's tools. It does not establish a default for every local CLI model or prove that fresh history excludes all parent context.

## Configuration and other surfaces

- [Configuration precedence](https://developers.openai.com/codex/config-basic/#configuration-precedence) runs from explicit invocation overrides through trusted project layers (nearest wins), a selected profile, personal configuration, managed defaults, system configuration and built-ins. Enforced requirements can constrain the result. Hook sources combine. Inline TOML and `hooks.json` in the same layer may both execute.
- User hooks live at `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`). They may run in untrusted projects even when project hooks are suppressed. Neither a hook invocation nor `permission_mode` proves project trust. The adapter grants no trust and runs no project tests. A linked worktree may also receive project hooks from the main checkout. Assurance keys sessions by workspace and conversation.
- [Global instructions](https://developers.openai.com/codex/guides/agents-md/) start with the first nonempty `AGENTS.override.md` or `AGENTS.md` in the Codex home. Project instructions accumulate down to the working directory. [Personal skills](https://developers.openai.com/codex/skills/) are discovered under `$HOME/.agents/skills`. Neither mechanism provides reliable completion interception. Installation changes neither.
- [Plugins](https://developers.openai.com/codex/plugins/) can supply hooks through a manifest or `hooks/hooks.json` and use the same event contract. The local `codex plugin` supports marketplace configuration, listing, installation and removal. This product uses the native user file directly to avoid requiring a marketplace and a second discovery path.
- [Headless execution](https://developers.openai.com/codex/noninteractive/) defaults to a read-only sandbox. The installed `codex exec --help` advertises `--subagents`, `--no-subagents`, `--worktree`, `--json` and `--ephemeral`. Existing native trust and restrictions still matter. The adapter does not start nested CLI processes. Cloud orchestration can have a different managed MCP-only hook surface and is outside this adapter's scope.
- The upstream [command runner](https://github.com/openai/codex/blob/main/codex-rs/hooks/src/engine/command_runner.rs#L437-L535) can use the configured shell. Its Windows fallback uses `COMSPEC` or `cmd.exe` with `/C`. PowerShell has different quoting rules for executables with spaces. Inspect the actual command in `/hooks` after switching shells. Native Windows execution was not exercised in this Linux environment.

## Evidence and limits

The optional discovery test uses the installed `codex app-server --stdio` and its experimental `hooks/list` interface in a disposable home and empty workspace. It never writes trust or requests a model response.

```sh
ASSURANCE_TEST_CODEX=1 python3 -m unittest -v tests.test_codex
python3 -m unittest -v tests.test_installed
```

On Linux the native server listed all five installed handlers as enabled and untrusted in a nondefault Codex home. A separate disposable probe with `[features]` setting `hooks = false` returned an empty hook list despite a user hooks file. The installed-command tests drive actual packaged handlers with synthetic provider events. These checks cover source discovery, event parsing, state transitions and emitted decisions. The [whole-release run](results.md#codex-whole-release-review) separately exercised a trusted Stop continuation and delegation. Host events alone cannot prove that a reviewer started without inherited context or that its findings are correct. New registrations require their own native trust check.
