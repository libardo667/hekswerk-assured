# Antigravity CLI adapter

Examined the installed Linux CLI at `agy 1.6.0` and again at `1.6.1` after its own updater ran during discovery. The adapter uses [native lifecycle hooks](https://antigravity.google/docs/hooks/?tab=cli). It expects the recent payload fields documented for CLI 1.5.22 and later, including `rootConversationId` and tool results. The oldest compatible version has not been measured.

## Activation and diagnosis

Restart the local CLI. Inspect `/hooks` for `hekswerk-assured`, check the personal reviewer file, and compare the paths with `assurance doctor`. Honor any prompts for workspace trust, hooks or tool permissions. No trust records, execution mode, credential files or global instructions are changed. Install only into a configuration directory under your control.

- [Personal customizations](https://antigravity.google/docs/customization-discovery/) live under `~/.gemini/config` or `%USERPROFILE%\.gemini\config`. Set `ASSURANCE_ANTIGRAVITY_HOME` to an absolute path **to that configuration directory** when a different location is in use. This controls the assurance installer and doctor. It does not configure Google's client to load a different folder.
- This directory is shared. The App and IDE may also load the registration and agent. Hooks ignore events with the documented App or IDE transcript path prefix. This is a best-effort distinction if the path is omitted or customized. No transcript is opened.
- The installer adds one named entry to `hooks.json` and `agents/hekswerk_reviewer.md`. A preflight checks ordinary frontmatter names in personal agent files, including the folder layout. It cannot resolve arbitrary YAML, workspace overrides, exclusions or all plugin manifests. A repository's personal customization directory and workspace definitions can take precedence over a global agent. Check the source of the role before relying on its tools or prompt. The continuation asks the parent to decline shadowed roles.
- Rule files, `AGENTS.md`, `GEMINI.md` and personal skills can influence behavior. CLI-specific skills in `~/.gemini/antigravity-cli/skills` and `~/.gemini/skills` also participate. The adapter leaves these intact. [Session overrides](https://antigravity.google/docs/cli/reference/) via `--settings` can change CLI preferences for a single run.

## Native contract

| Event | Decision |
|---|---|
| `PreInvocation` | Track one baseline across model calls and tool results. On a new baseline, use a nested system message in `injectSteps` for the pause rule. The local 1.6.1 hook guide specifies a different response schema from Codex. |
| `PreToolUse` | Record whether the turn works or only looks. A subagent call counts for its root conversation. Find eligible home-turn checkouts. For configured `run_command` deployments, return `decision` set to `deny` when the [deployment guard](deployment.md) blocks the call. |
| `PostToolUse` | Observe `invoke_subagent` for the reviewer, a tagged child `send_message` to its root, and `run_command` with the command and result. Never execute the reported text or modify the result. |
| `Stop` | Consider a continuation only on a fully idle `NO_TOOL_CALL` with no error. Emit JSON with `decision` set to `continue` and a system message in `reason` if review is due. Otherwise emit an empty object. There is no documented way to show a line here, so look for pending or unattributed changes in `assurance status`. |

The per-user file contains flat handler arrays for invocation and stop events. Tool events have an additional matcher layer. Google's host runs commands through `sh` on Linux and macOS and `cmd.exe` on Windows. The host can allow completion after a crash, invalid output or timeout. Missing records indicate missing evidence.

The adapter begins tracking only at invocation zero. The installed CLI's bundled `builtin/skills/agy-customizations/docs/hooks.md` describes `invocationNum` starting at zero **per turn** and incrementing for model calls. A session can contain many turns. `SessionStart` is too early for later turns and `PostInvocation` can precede further tool calls. The adapter uses the payload's `cwd`, which can differ from the hook process directory. Separate sessions and worktrees have separate state. For turns started in a project the repository containing `cwd` defines the scope. [Home turns](../README.md#starting-from-home) use PreToolUse for command and file paths. Empty workspace paths are skipped. A subagent can provide a tagged delivery signal and its tool calls count as work. It cannot start or continue a review. Missing root identity fails safely.

`executionNum` and `continuationActive` identify continued attempts. They do not identify which hook requested one. The native schema has no stable user turn ID. Repeated prompts after a terminal state start a new baseline. A zero-numbered invocation with the same prompt during active tracking or review retains the baseline for up to 24 hours within the same build and policy generation. Without a terminal event a genuinely repeated identical request can be indistinguishable from a continuation, especially after an abrupt process loss. Cancellation, budget exhaustion, a busy stop, errors and unknown stop reasons never trigger a continuation. A busy normal Stop preserves the baseline or pending review until a later idle event, cancellation, expiry or new turn. There is no background re-entry.

## What review establishes

Google [documents fresh context for new subagents](https://antigravity.google/docs/subagents/) and retained context for reawakened ones. The continuation asks for a new native reviewer sharing the current working tree so it can see uncommitted changes. The model still receives the delegated prompt and can see files, inherited permission scopes and other context provided by the host. Context isolation has not been independently measured.

The definition requests subagent-only selection and omits the default toolset. It requests read_file and send_message only. On 1.6.1 a live reviewer log reported list_dir, find_by_name and grep_search deprecated and ineffective, despite earlier release notes. The handoff asks for relative paths so the child can inspect primary evidence. No shell or edit tools are requested. The parent runs executable probes within its existing [permissions](https://antigravity.google/docs/permissions/) and [terminal sandbox](https://antigravity.google/docs/sandbox/). Enforcement of tool availability and permission inheritance belongs to the host. Read-only conduct, correct role selection and a fresh delegation remain dependent on host and model behavior.

`invoke_subagent` is asynchronous. Its tool result establishes at most a launch attempt. Each dispatched reviewer requires a distinct child sender and a nonempty result for a message starting with the round tag followed by `final`. This counts sender identities and cannot authenticate the relationship between the role and sender. As of 0.1.1 a launch without a tagged delivery is insufficient for either a reported review or a repair continuation. Older `dispatch_reported` records only attest to launch and a subsequent parent report. The parent must wait for actual findings. Shell output may describe a background task and tool results can be replaced by earlier hooks. The adapter recognizes the nonzero exit prefix, common pending-command prefixes and daemon flag as unsuitable evidence. It cannot prove the process exited successfully or the test measured the requested behavior. The [headless CLI](https://antigravity.google/docs/cli/headless/) supports `agy -p`, a timeout and structured output, but can exit zero after a denied action. Examine stderr, the host's actual changes and the evidence it reports. No nested headless session is started by assurance.

## Why native hooks

[Antigravity plugins](https://antigravity.google/docs/plugins/?tab=cli) can be installed from the CLI with `agy plugin install`, managed with `/plugin`, and discovered under personal and workspace plugin paths. Native manifests can bundle agents, hooks, skills and other components. Installing the individual user files avoids marketplace and plugin enablement dependencies.

[Agent Plugins 1.1.0 hooks](https://antigravity.google/docs/build-plugins/#portable-hooks-hooksjson-110) use a different JSON contract with snake_case fields and command arguments. Portable `UserPromptSubmit` would simplify turn detection. Portable `Stop` omits the native idle and cancellation reason fields. Google [announces CLI support in 1.6.1](https://antigravity.google/docs/changelog/?version=1.6.1), with restrictions for remote sessions. In 1.6.0 and 1.6.1 the local validator recognized a portable 1.1.0 package containing `UserPromptSubmit` and `Stop` but reported two required feature flags. Portable 1.0.0 lacks these hooks. This integration does not depend on either portable runtime.

## Reproducing the probes

Run from the product source with the CLI installed. The probes use temporary homes without credentials and request no model responses. The discovery command starts the host, whose own update behavior can affect a shared CLI binary. Use an isolated CLI installation if its version must stay pinned.

```sh
ASSURANCE_VALIDATE_AGY=1 python3 -m unittest -v tests.test_antigravity
ASSURANCE_DISCOVER_AGY=1 python3 -m unittest -v tests.test_antigravity.LocalCLI.test_global_discovery
python3 -m unittest -v tests.test_installed
```

The first probe wraps generated files in a temporary native manifest just for `agy plugin validate --strict --json`. On 1.6.0 and 1.6.1 it recognized one agent and one hook group and rejected a missing command. A separate invalid tool-name probe passed validation, so recognition does not guarantee tool availability. The second probe needs loopback access even to list agents. On 1.6.0 a disposable home log showed a native hook group loading. In a disposable home on 1.6.1, `agy agents` omitted the subagent-only role and listed a control with `mainAgent: true`. An empty listing alone does not establish a missing role. The probe additionally changes this flag in the temporary reviewer file only and checks that the name appears. The last suite exercises installed commands with synthetic events. The separate [live trials](results.md) exercised the reviewer, message delivery and subsequent parent probe.
