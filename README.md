# hekswerk-assured

Independent review and behavioral checks for Claude Code, Codex CLI and Antigravity CLI.<br>
For developers who delegate code changes and want evidence that the result works.<br>
[Download the ZIP](https://github.com/libardo667/hekswerk-assured/archive/refs/heads/main.zip), extract it and open `START-HERE.html` to try the delivery experiment.

**Two successful deliveries. Zero calls to send.** In a coding exercise,
an AI agent changed the application, its tests passed and a second agent
agreed. They both counted entries in a results list. An independent check
counted how often the application actually contacted the delivery service.

hekswerk-assured brings independent review into everyday work with
**Claude Code, Codex CLI and Antigravity CLI**. By default, when code changes, it asks a fresh
reviewer to predict where a plausible mistake would show up. The original
agent then measures the actual behavior, investigates discrepancies and
can repair confirmed defects. The tool checks whether the reported
measurements match the prediction on the version being reviewed.

**Who runs the check?** With [isolated review](docs/isolated-review.md)
enabled, a reviewer commits to answers before seeing code. A separate
reviewer writes a check without the answer key. Assurance runs it against
two versions in disposable sandboxes and compares the observations itself.
This path requires Linux and Codex and currently runs Python probes only.
It sends the request and selected source to Codex, including when invoked
from Antigravity. It requires explicit opt-in. Claude Code uses its own reviewer.

**In the [0.1.5 trials](showcase/trials/verification.md), 4 of 6 submissions
passed both an independent behavior check and a review of the final work.**
Five had a matching review record. One of those still miscounted deliveries.
This small exercise shows where reviewers can share a blind spot. It
cannot establish a general detection rate.

[Try the demo in the ZIP](https://github.com/libardo667/hekswerk-assured/archive/refs/heads/main.zip)
· [Tour the hooks](showcase/README.md)
· [Compare review strategies](showcase/trials/crossover.md)
· [See CI runs](https://github.com/libardo667/hekswerk-assured/actions/workflows/verify.yml)
· [MIT license](LICENSE)

Extract the ZIP and open `START-HERE.html` to try the delivery example
offline. No accounts or installation required.

**How far does the automation go?** The hooks can request continuation, limit
review rounds and reject incomplete evidence in the local record.
The host and agents control delegation and execution. A passing record
cannot establish that the experiment measured the right thing. See the
[combined evaluation](evaluation/README.md#require-installation-and-demonstrated-behavior-together).

## Project status

This is early software by one developer, and that includes this version.
It has had little use outside the author's own machine. Most tests simulate the
clients' events. On macOS and Windows no real client session has been tried.
Expect rough edges and keep your usual checks. Deployment guards and rollouts
are off until you configure them.

Reports from other setups are the most useful contribution right now.

- Did it block something it should have allowed?
- Did it miss work it should have reviewed, or ask for reviews you didn't need?
- Did a review catch a real mistake? That is worth knowing too.

[Open a report](https://github.com/libardo667/hekswerk-assured/issues/new/choose).
Issues are public. `assurance status` and `assurance doctor` print full paths
and project names, so copy only the lines that matter.

To stop using it, `assurance disable` pauses every review, `assurance rollback`
returns to the previous installation and `assurance uninstall` removes the hooks.

## Install

Install once per user. No repository setup, daemon, separate API
credentials or polling.

Use Python 3.11+ from a persistent installation, and Git on PATH for Git
repositories. No third-party Python packages. From this checkout run

```sh
python3 build.py
python3 -I -S dist/assurance.pyz install --all --dry-run
python3 -I -S dist/assurance.pyz install --all
assurance doctor
```

On Windows use `py -3.12` in place of `python3` if appropriate. You can
take just `dist/assurance.pyz` to another machine and run the last three
commands there with its local Python. Choose `--claude`, `--codex` or
`--antigravity` to install for one client. **As of 0.2.0, `--all` includes
Claude Code.** Use `--codex --antigravity` to keep the previous pair.
If you chose `--all`, `assurance doctor` checks all three executables and
returns a nonzero status if any is missing. You can ignore a missing client
you don't use or remove just its hooks with the command shown.

Each installation copies the archive and registers
absolute commands using the current interpreter in isolated mode. The
checkout and downloaded archive need not remain on disk. Keep the
interpreter installed. Avoid a disposable virtual environment.

- The Unix launcher defaults to `~/.local/bin/assurance`. Windows uses
  `%LOCALAPPDATA%\hekswerk-assured\bin\assurance.cmd`. Add the launcher
  directory to your user PATH if needed. No shell profiles are edited.
- The data directory defaults to `$XDG_DATA_HOME/hekswerk-assured` or
  `~/.local/share/hekswerk-assured` on Unix, and
  `%LOCALAPPDATA%\hekswerk-assured` on Windows. Set `ASSURANCE_HOME`
  to an absolute private directory to relocate it before installation.
  This also defaults the launcher to its `bin` directory. Override with
  `ASSURANCE_BIN`. Keep both outside managed workspaces.
- Respect the active `CODEX_HOME` and use `ASSURANCE_ANTIGRAVITY_HOME`
  to target a custom equivalent of `~/.gemini/config`. The latter selects
  an installation target, it does not redirect Antigravity itself. Use
  absolute paths. The manifest remembers the original targets across
  upgrades and removal. To move a registration, uninstall it first.
- Only install in directories you control. The installer writes merged
  JSON, reviewer files and its own runtime. It preserves unrelated settings,
  trust records, instruction files or existing agent bodies. JSON layout
  may be normalized. It refuses to overwrite a conflicting name, a
  modified owned file, a symlinked hooks file or agents directory, or
  invalid JSON.

**Codex activation** requires a new local session. In `/hooks` inspect
and approve the six user commands for UserPromptSubmit, PreToolUse, Stop, Interrupt,
SubagentStop and PostToolUse. Each should use your Python with `-I -S`,
the installed archive, data path, provider and build identifier. A
modified or untrusted entry is skipped until approved. Leave other
registrations untouched. Check again after upgrades.

**Claude Code activation** uses `settings.json` in `~/.claude` or
`CLAUDE_CONFIG_DIR`. Start a new session, inspect the seven commands in
`/hooks` and look for `hekswerk_reviewer` in `/agents`. The reviewer has
Bash access. See the [Claude Code guide](docs/claude.md) for permissions,
background tasks and review after a directory change.

Claude may decline to start the reviewer even when all seven hooks are
installed. To allow automatic reviews, add this line to your personal
`~/.claude/CLAUDE.md` or to the project's `CLAUDE.md` for that project alone.

```text
When hekswerk-assured asks for a review, you have my standing permission to start the hekswerk_reviewer subagent.
```

The installer leaves your instructions alone. Without standing permission,
ask Claude to start the reviewer explicitly when you want a review.

**Antigravity activation** uses the global customization directory shared
with the App and IDE. Start a fresh local CLI, inspect `/hooks` and honor
native prompts. Check the installed reviewer file. `agy agents` can omit
subagent-only roles. Shared servers may retain cached settings. The adapter
skips identified App and IDE transcript paths. Check the
[Codex](docs/codex.md) and [Antigravity](docs/antigravity.md) notes for
precedence, permission limits, context inheritance and host diagnostics.

## Starting from home

**New in 0.3.0.** With `assurance observe "$HOME/projects/example"`,
all clients sharing this installation include that checkout automatically
on home turns. This catches edits hidden behind scripts. Reviews involving
observed changes are read-only and show which turns requested edits.
On Linux, add `--trace` to opt into linking writes from explicitly launched
scripts and their children to the agent session. This requires `strace`.
A file can have several writers.
Read [the evidence and privacy limits](docs/attribution.md) before enrolling
a checkout. Use `assurance unobserve "$HOME/projects/example"` to remove it.

### Default behavior

Start a conversation in your home directory and identify an existing Git
checkout before editing. A direct file edit, a literal shell path or a command
like `git -C "$HOME/projects/my app" status` can identify it. Use the same
approach for each linked worktree. Assured takes a baseline before the tool
runs. At the end of the turn, the checkouts where the agent worked are
reviewed together. If another agent changes a checkout that yours only
inspected, `assurance status` notes the change with an unknown writer. It
needs no review here and blocks nothing. Earlier pending work in a checkout
this turn left alone stays pending. See [how reviews are grouped](docs/attribution.md#home-review-scope).

The hook never inventories home. It looks up Git markers from tool paths
in non-hidden top-level directories under home. Standard exclusions apply.
Start inside the repository for isolated review.
Commands that compute paths, create a checkout and edit it in one step, or
use tools without a matching hook can escape detection. For those cases
and non-Git work, start inside the project. Check `assurance status` for
the checkout count. `no_checkout` means no eligible checkout was captured.

## Ordinary use with the default reviewers

Open a repository as usual. On a user turn the hook fingerprints the
workspace. Normal completion with a different snapshot after an edit or a
command triggers a request to delegate a cold review. The primary should wait, reproduce findings,
correct confirmed defects within scope, run meaningful checks, record its
outcome and summarize the remaining risk. It must preserve concurrent work
and defer consequential choices. A bounded follow-up can examine repairs.
Conversation and read-only lookups never request a review, even with pending
work or another agent editing nearby. Commands count as work unless Assured
knows they only read, so an unfamiliar one can lead to a review of files that
changed during the turn. Editing only files outside the project, such as an
agent's own notes, is not work on it. No background work is started on
cancellation. A failed hook or an agent ignoring the continuation can
still allow completion.

### Review before deployment

If you develop in one Git worktree and serve from another, use a
[release profile](docs/rollouts.md). Run the preflight from the opening
message before stopping services. Assured reviews the full committed
change between both revisions and checks the staged files again before
activation. Open release reviews in other conversations block the rollout
even when they started at home. Pending preflights expire after 24 hours.
A prior conditional instruction can still apply to that scope.
The agent must check your authorization and respect later changes.

Since 0.3.0 you can opt in the Git checkout that actually goes live.

```sh
assurance guard "$HOME/projects/live" --script deploy/install_worker.py --service example-city
```

The three clients can deny a recognized deployment before it runs. The
denial tells the agent whether the call requested review at Stop. For this single-checkout guard, ambiguous
calls stay blocked without starting a review. After review, the agent can
retry with your permission.
A changed commit, index or visible working file requires fresh review.
See [deployment setup and limits](docs/deployment.md) for custom commands,
worktrees and what shell hooks can miss.

### When a decision is needed

If only deployment needs approval, finish the authorized review first.
If the work itself needs your decision, the agent should explain why,
ask and wait. No background review starts while you are deciding.
A reply gives no automatic permission to deploy. The optional deployment guard
checks review evidence separately from your approval.

Assured saves outstanding edits before requesting native review and when a
turn pauses. If you interrupt the work or its review, or the reviewer never
replies, those edits stay pending. Cancellation itself starts no work.
Run `assurance status` to see **Pending review** entries,
including ones older than the ten latest sessions. Return to the same
conversation and checkout. Conversation leaves the entry alone. Unless
that review was already answered, the next edit
or command there leads to a fresh read-only review at Stop. A prompt starting
with `[assurance retry]` asks for it directly. It covers the net changes since the original baseline, including commits and changes
by other writers. Check the original request before drawing conclusions.

**After a failed or postponed review**, the same files at the same revision stay
pending without another request, even after commands that leave them
unchanged. Editing them, requesting a guarded
deployment review, or starting a prompt with `[assurance retry]` asks for
another review. A deferred review cannot authorize deployment.

- A conversation can move between home and an eligible Git checkout
  under home. Other projects keep their own records. A record belongs to the
  path. If another folder takes its place, the review compares the files found
  there. Exclusions and the home inventory limits still apply. A home turn can
  defer overlapping checkouts to preserve separate starting points.
  Return directly to each original checkout if needed. A new conversation or provider
  does not inherit outstanding work.
- A completed review on a stable snapshot or an exact return to the
  original snapshot clears the entry. Cancellation, missing evidence and
  the passage of time do not clear it. A new turn uses fresh evidence.
  Earlier releases cannot recover a discarded baseline retroactively.
- To explicitly waive an entry yourself, inspect `assurance waive ID --dry-run`
  and run `assurance waive ID` with that full pending ID. A waiver removes
  one reminder without recording a pass. Anyone with access to the same
  account can modify this local state.
- The private data directory keeps path fingerprints, Git heads, directory
  identities and eligible checkout names while pending. Ordinary review
  saves no prompt text. [Isolated review](docs/isolated-review.md) has
  separate request retention rules.

### How the comparison works

The lead reviewer proposes a plausible faulty alternative and predicts
two outcomes for both implementations. One case should be easy to pass.
The second should expose an error that ordinary checks might miss.
After all reviewers finish, the parent should check the predictions
independently and measure both implementations with the same observer,
using a safe simulation for the faulty alternative.

The hook matches case names, expectations and reported measurements to
the lead's prediction for this round. A separate parent report signals
that the scope was met. Missing or conflicting reviewer predictions
leave the review incomplete. A malformed parent measurement can prompt
one evidence correction. The hook cannot establish how the values were
obtained, whether the right behavior was tested or whether the models
share a blind spot. See [design and evidence](docs/design.md).

To submit **already completed work** through this same process, use the
[whole-release review procedure](docs/self-review.md). For this project
`python3 build.py --source` builds both the runtime and a local source
archive for import into a fresh disposable workspace.

```sh
assurance status
assurance doctor
assurance disable
assurance enable
assurance exclude /absolute/path/to/workspace
assurance include /absolute/path/to/workspace
assurance policy lightweight
assurance policy standard
```

These settings apply across all three clients. Changes disarm outstanding rounds.
Enable restores the selected policy. If it is off, choose another level.
An exclusion skips the whole discovered root if it overlaps that path.
Use the exact same resolved path to undo it. Administrative changes support
`--dry-run`.

| Policy | Maximum review rounds per task | Requested investigation |
|---|---:|---|
| off | 0 | No assurance work |
| lightweight | 1 | One independent reviewer, one highest-impact behavior probe |
| standard (default) | 2 | One reviewer, user path and negative case. Up to one additional specialist if data, recovery or scale risk warrants it |
| thorough | 3 | Also interactions, realistic recovery or scale and adjacent regressions. Up to two relevant specialists |
| autonomous | 4 | Also operational measurement and broader regression checks. Up to two relevant specialists |

The executable allows at most one extra evidence correction per review
round, even on the last round. Standard therefore has at most four
continuations including the initial request. A correction provides no
additional repair round.
The reviewer counts, probes, remediation instructions and one repair pass
per round depend on agent cooperation. No policy raises permissions. A new
snapshot alone never authorizes another repair loop. Additional model calls
use the host's account, usage limits and normal charges.

## How it was built

I’m Levi Banks. I set the question, designed the review loop and chose what
counts as evidence. Codex wrote most of the implementation. I used Codex
and Antigravity as both implementers and reviewers in the trials.
The [trial records](showcase/trials/verification.md) include misses, and
the [crossover experiment](showcase/trials/crossover.md) changes who reviews
the work. The original conversations are private. CI replays recorded evidence
and tests how the hooks handle it. A replay cannot predict the next review.

## Update, undo or remove

Build or obtain the newer archive. Run its `install --all --dry-run` and
`install --all` as above, or select the desired provider. Installed
providers share a runtime, so an upgrade refreshes all existing registrations.
Repeating a matching installation is a no-op. Use the same data home.
Close active work before managing installation to avoid racing host edits.

```sh
assurance rollback --dry-run
assurance rollback
assurance uninstall --codex
assurance uninstall
```

Rollback reverses the latest installation transaction, including removal.
Once the launcher is gone, use the separate archive with
`python3 -I -S dist/assurance.pyz rollback`. A rollback itself has a
backup. Uninstall preserves other hooks and removes the runtime and
launcher with the last provider. Unmodified original hook files are
restored byte for byte. Conflicting edits stop the operation. Empty parent
directories, preferences, session records, backups and any native trust
records can remain. Keep the private data directory for recovery or remove
its product-owned files after reviewing them if no longer needed. Backups
can contain the full Claude settings file and existing hook commands. Keep them private.

## Compatibility and evaluation

Developed privately since 19 December 2026. Private history was squashed on
publication. The trial records predate the public repository.
See the [changelog](CHANGELOG.md) and [release artifacts](https://github.com/libardo667/hekswerk-assured/releases).

The current source builds **0.3.0**. See the [isolated review guide](docs/isolated-review.md)
for its prerequisites, data handling and separate trials. The table below
describes the default path. The [archived trials](showcase/trials/verification.md)
used 0.1.5.

| Surface | Evidence and limits |
|---|---|
| Linux x86-64, Python 3.12, Git 2.43 | Tested install, removal, rollback, event replay, snapshots, user launcher and native Codex and Antigravity discovery |
| [GitHub Actions](https://github.com/libardo667/hekswerk-assured/actions/workflows/verify.yml) | Python 3.13 on Linux, macOS and Windows, plus 3.11 on Linux. Checks the runtime digest, all three provider adapters, installation, rollback, removal and offline tests. See each job for its result and skips |
| Codex CLI 0.179.0 | Native discovery, packaged replays and a trusted Stop continuation that triggered delegation during [whole-release review](docs/results.md#codex-whole-release-review). New commands require approval |
| Claude Code 2.1.357 and 2.1.358 | Linux event captures and packaged hook replays. The original model trials predate this adapter. See [Claude Code](docs/claude.md) |
| Antigravity CLI 1.6.0 and 1.6.1 | Native configuration validation, role-filter probe and live 1.6.1 completion with a reviewer message and post-review check. See [live results](docs/results.md) |
| macOS, Windows | Hosted OS tests use simulated agent events. Live client discovery, native trust and model behavior remain unverified on these systems. Recovery after a killed rollout launcher is not tested on Windows. Use default command shells. Custom PowerShell hooks may require different quoting |
| Other clients, cloud and remote workers | Outside the tested surface. Agent Plugins 1.1 uses different event shapes and capabilities |

To reproduce the CI digest check, run `python3 build.py --source` followed
by `python3 -I -S -B showcase/trials/command_evidence.py`. The expected
0.3.0 SHA-256 is `95a1f5b63e71c2f35e451bda436c6a685f948efc38dc623d98f05f21820bb84c`.
This detects unexpected build changes. It does not authenticate a download.

Run `python3 -m unittest discover -v` from source. For the complete fixture
set have Node 18+, Make and a C99 compiler available. Native probes are
opt-in in the two provider notes. The [evaluation guide](evaluation/README.md)
covers blind exports, independent scoring, control cases, measured limitations
and the actual paired exercise. Grading explicitly executes submitted
code. Use inspected disposable submissions in isolation. Hooks never call
the grader.
