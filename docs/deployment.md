# Review before deployment

For deployments from another worktree, use a [linked release profile](rollouts.md)
to review the complete transition before any disruption. The single-checkout
guard below checks one checkout at its current revision.

## Configure the entry points

Install the 0.3 preview and complete [native activation](../README.md#install).
Choose an existing, non-excluded Git checkout under your home directory.
Use the normal native reviewer. Isolated measurements cover selected
effects and cannot clear this gate.

```sh
assurance guard "$HOME/projects/live" \
  --script deploy/install_worker.py --script deploy/install_city.py \
  --service example-city --command 'npm run deploy' --dry-run
```

Check the proposed settings. Repeat without `--dry-run` to apply them.
Use only the options you need. Repeating `guard` replaces that checkout's
rules. `assurance status` lists the configured guards and recent review
scopes. Remove a rule set with `assurance unguard "$HOME/projects/live"`.
Configuration belongs to the user. Agents must never disable a guard,
change review policy or route around a denial to get a command through.

| Option | What to name | Example retry in the checkout |
| --- | --- | --- |
| `--script` | A regular, Git-visible installer relative to the checkout | `python3 deploy/install_worker.py` |
| `--service` | A local systemd unit, with or without the .service suffix | `systemctl --user restart example-city` |
| `--command` | Literal words of one deployment command, including fixed arguments | `npm run deploy` |

The service rule recognizes start, restart, reload, try-restart,
reload-or-restart and enable. The script rule supports a direct path or
a common interpreter followed by the path. For fixed arguments, register
the whole invocation with `--command`. Use forward slashes and simple
shell syntax. Names can also match calls in other directories. Only a
call from the configured directory qualifies for retry. A single literal
`cd /absolute/path && command` can select that directory. Keep merges,
changes, shell wrappers, redirects and additional commands separate.
A compound command containing a recognized deployment can be denied
even after review. Recognition includes common line continuations,
command substitutions, redirects and literal shell command strings.
These forms cannot qualify for a retry. Split the call and retry only the authorized steps.

## Inspect an installer

Use `cat deploy/install_worker.py` or `sed -n '1,5p;12,18p' deploy/install_worker.py`.
The guard recognizes a top-level `sed -n` with numeric print ranges and one
literal file. It still checks other commands in the same list. Extra options,
shell expansions, pipes or other programs in place of the print ranges can
cause a denial. Explicitly configured deployment commands still take precedence.

An ambiguous call, including a compound deployment or a call from the
wrong directory, stays blocked. It does not choose a checkout for review.
The denial tells you whether this call requested review. Existing requests
and review of actual changes still apply.

## What happens on a turn

1. Start in the guarded checkout or at home. If the checkout changes,
   the ordinary Stop review includes the complete deployment candidate.
   A recognized attempt without matching evidence is denied before execution.
   A single configured call in the guarded directory also requests review
   at the next ordinary Stop in an eligible turn, even when this turn has
   no new changes. An interrupted or missing turn
   cannot authorize a deployment.
2. Finish the independent review. The reviewer needs the intended release
   scope and the relevant deployment inputs. If the scope is unclear,
   report it as unresolved. A pause, a waiver, a reviewer launch or a
   parent pass marker alone cannot provide deployment evidence.
3. After a successful final Stop, retry in a fresh turn of the same
   conversation, with the user's authorization. The pre-tool hook recomputes
   the snapshot including HEAD, index and visible working files. The proof
   is specific to the provider, conversation, checkout, build and settings.
   It expires after 24 hours. An exact match returns an empty response to
   the host. On a home turn the checkout stays in scope so that installer
   edits can themselves trigger review. Normal permission rules still apply. The hook never runs or
   replays a command and never grants deployment permission.

## Limits and privacy

This is a local check for recognized shell calls. It uses
[Claude Code](https://code.claude.com/docs/en/hooks) and
[Codex](https://developers.openai.com/codex/hooks/) PreToolUse denials for
Bash, and [Antigravity CLI](https://antigravity.google/docs/hooks/?tab=cli)
PreToolUse denials for run_command. Recognized Antigravity App and IDE transcript
paths remain outside CLI coverage. The gate does not intercept every way to
publish. Commands computed at runtime, unregistered tools, opaque scripts,
other shells and remote operations can escape recognition. Complex shell
input can also trigger a conservative denial. Missing, disabled, untrusted
or timed-out hooks may let a call through. Disabling Assured or setting
its policy to off turns this check off too.

A check covers a point in time. It cannot cover changes after the check,
ignored files, external build inputs or the behavior of a remote service.
For mandatory enforcement, have the deployment service verify the exact
immutable artifact before it goes live.

The private settings store checkout paths, directory identities and configured
entry points. These also appear in status or review prompts. Never put
credentials or sensitive arguments in rules. A local receipt stores
fingerprints and a timestamp under a hashed name. Expired receipts can
remain on disk. A process using your account can modify this state.
