# Changelog

## 0.3.0 · 27 December 2026

The changes since 0.2.2 in short. The development builds below give details,
and some of what they introduced was replaced before this release.

- Request a review only after work. Conversation and read-only lookups list
  pending reviews without calling a reviewer.
- Save where work in each project began, before the first edit or command
  there. A pause, an interruption or a new message cannot lose it. It clears
  when a review passes, when the files are back to how they started, or when
  you dismiss it.
- Save, check and clear projects separately. A deleted worktree or a project
  that cannot be read no longer affects the review of another, also when one
  command names both.
- Save work in another project as pending when it happens during an open
  review. What the reviewer runs in a shell does not count as such work.
- Request a review once for the same files. After a failed or postponed review
  the work stays pending, and the agent is sent back only when files change or
  you ask with `[assurance retry]`. Staging or committing reviewed files is
  not a change.
- List pending reviews in `assurance status`. Dismiss one with `assurance waive ID`.
- Optional: [observe a checkout](docs/attribution.md) from turns started at home.
- Optional: [ask for a review before deployment](docs/deployment.md), or
  [review a complete rollout](docs/rollouts.md) between two linked worktrees.
- Fix hooks on Windows that failed when another hook held a lock or was
  reading the same record.
- Claude Code on Windows: count work done with its PowerShell tool, and start
  the hooks when the installation path has no spaces. Git Bash dropped the
  backslashes from that path before, so they never ran.
- Keep a review open when a background reviewer in Claude Code hands back its
  report as an agent message. 0.2.2 took that for a new request and lost the
  review's result. Development builds then asked for the same review again.
- Identify a project by its path alone. Development builds stopped reviewing
  after `git init` during a turn or when a worktree was recreated.
- Remove the notices about changes with an unknown writer that development
  builds showed. They needed no action and nothing could be done with them.

Upgrading from 0.2

- Finish a review in progress first. 0.2 did not save what 0.3 needs to carry
  it over. A turn that is still open continues under the new version.
- Approve the changed hooks in Codex and start new sessions in every client.

Known limits

- Many harmless lookups still count as work, such as `git branch` or a search
  pattern with parentheses. They can request a review of pending or changed files.
- Changes are only reviewed in a project where this conversation edited or ran
  a command. Edits through MCP tools do not count, and neither do files that a
  background command writes after its turn ended. Nothing reports them.
- If someone else changes a project while your agent works in it, their
  changes appear in your agent's review.
- Only the files on disk at the end of a turn are reviewed. Work committed on
  a branch is missed if the agent switches back to the first branch before then.
- A turn started at home covers 12 projects. Work in a thirteenth is reported
  as an error and not reviewed.
- The record of a deleted worktree stays in `assurance status` until you
  dismiss it. It continues if the worktree comes back.
- If a Codex or Antigravity subagent reports another project as its own
  directory during an open review, its work there is not saved.
- If you have no Git Bash on Windows, Claude Code runs hooks in PowerShell. They
  do not start there if the path to Python contains a space.
- The deployment guard does not check commands from the PowerShell tool.
- In a checkout that is too large to read, every command repeats the scan and its error.
- The rollout check cannot see files Git ignores. It refuses checkouts whose
  line endings Git converts.
- A guard can refuse a harmless script that mentions `systemctl` and contains
  a quote it cannot parse.

## 0.3.0.dev13 · Development build

- Recognize a taken lock on Windows. Hooks now wait for each other there, and
  `assurance deployment status` works during a rollout.
- Wait briefly on Windows when another hook is reading a record that must be
  replaced or deleted. A new prompt could lose its baseline before.
- Accept a quoted path with backslashes in `cd PATH && COMMAND`, so a
  configured deployment from another folder can request its review on Windows.
- Run the hosted tests in three parts on each system.

## 0.3.0.dev12 · Development build

- Request a review only after work. Conversation and read-only lookups keep
  pending reviews listed without calling a reviewer. An edit, or a command
  not known to be read-only, reviews the checkouts involved.
- Count edits and commands from subagents in all three clients.
- Keep the original baseline of work interrupted before its first Stop,
  including when a finished background agent opens a new Claude Code prompt
  or the interruption arrives during another tool's hook.
- Track edits and commands that continue after a turn has closed. Note
  changes that land before the next prompt with an unknown writer.
- Ignore edits outside the project when deciding whether a turn worked on it.
- Withdraw an unused launch request on any new user message, also mid-turn.
- Keep reviewing a home-started turn after a lookup in a checkout that is too
  large to read, or in more than 12 checkouts.
- Note changes with an unknown writer instead of holding them as pending
  reviews. They block nothing. `[assurance retry]` reviews them on request.
- Stop a denied deployment command from starting a release. The denial names
  the preflight to run instead.
- Spend the launch request at the start of every `deployment run`, before
  any lock, so a busy attempt cannot leave it for later.
- Replace the live-checkout Git recognizer with a short warning for plain
  `git` and `git -C PATH` updates. Unclear locations pass. Wrappers, `env -C`,
  directory stacks, `apply`, `stash` and index updates are no longer
  recognized. The rollout still refuses any visible change to either checkout.
- Stop unrelated pending work in the same conversation from blocking a rollout.

## 0.3.0.dev11 · Development build

- Hold a linked rollout while another conversation has an open release
  review for either checkout, including preflights started at home. Keep
  failed reviews visible across retries so older approvals stay blocked. Refused
  launches consume the tool request so a later attempt needs a fresh check.
- Guard more live Git updates, including revert, apply and stash pop. Keep
  ordinary inspections and candidate-only changes available.
- Skip full file scans for pending status reports. Expire idle preflights
  after 24 hours and limit staged payloads to 2 GiB across conversations.
  Keep active and recovery exports until the rollout is settled.

## 0.3.0.dev10 · Development build

- Save native edits before requesting review. A cancelled review or missing
  child result leaves the original edits pending. A linked rollout waits
  for another conversation's outstanding review of those edits.
- Preserve a failed snapshot across unrelated pauses. Keep ordinary Git
  inspections with options such as `--no-pager` separate from active edits.
- Recognize live Git updates through literal shell directory changes,
  including conditional `cd`, Bash directory stacks and `env --chdir`.

## 0.3.0.dev9 · Development build

- Keep failed native reviews pending without dispatching a reviewer for
  every unrelated reply. A changed snapshot or a prompt starting with
  `[assurance retry]` requests another review. Deployment checks still apply.
- Preserve outstanding edits when a new prompt in the same workspace
  interrupts a review before the reviewer replies.

## 0.3.0.dev8 · Development build

- Recognize live checkout updates through Git global options and nested
  shell commands that inherit a changed directory.
- Keep reviews independent when an observed checkout outside the review
  moves. Its original identity still governs any pending work.
- Preserve the original baseline when concurrent edits invalidate a
  review, including a new prompt before the final Stop.

## 0.3.0.dev7 · Development build

- Separate home reviews from unrelated reference checkouts, preserving
  their original pending work. Use accepted trace receipts to include
  checkouts written through computed paths in the current review.
- Keep live Git updates guarded across subshells and pipelines and route
  exact legacy installers with fixed arguments to their own checkout.

## 0.3.0.dev6 · Development build

- Add [release profiles](docs/rollouts.md) for committed fast-forwards
  between linked worktrees. Preflight stages verified files before any
  service interruption and requests review across prompt and directory changes.
- Add a session-bound foreground rollout, exclusive claim, final check,
  health reporting and recovery. Keep existing single-checkout guards.
- Check launcher liveness before disruption. Allow recovery of previously
  running local user services on the verified original revision. Carry
  paused changes into the linked review and recognize home-relative Git paths.

## 0.3.0.dev5 · Development build

- Allow simple `sed -n` print ranges when inspecting guarded scripts.
  Tell agents when a blocked call requested review. Ambiguous calls stay
  blocked without scheduling a review of an arbitrary checkout.

## 0.3.0.dev4 · Development build

- Add optional deployment review for configured scripts, systemd services
  and literal commands in Claude Code, Codex CLI and Antigravity CLI.
- Check the reviewed checkout again before a retry. The agent still
  needs deployment authorization. See the [limits](docs/deployment.md).

## 0.3.0.dev3 · Development build

- Carry the 0.2.3 pause changes into observed checkouts. Each new turn
  still requires fresh trace handles and receipts.

## 0.3.0.dev2 · Development build

- Add optional Linux process tracing to observed checkouts. The agent can
  launch an authorized script with a turn handle. A matching tool result
  links observed writes by that process tree to a session in the review.
- Keep concurrent contributions visible. Ordinary observation still works
  without tracing. See the [usage and privacy notes](docs/attribution.md).

## 0.3.0.dev1 · Development build

- Opt individual Git checkouts into home-turn snapshots with `assurance observe`.
  Remove them with `assurance unobserve`.
- Show matching native edit requests from participating turns in the Stop
  sample. Keep reviews involving observed changes read-only. See the
  [attribution guide](docs/attribution.md) for disclosure and coverage limits.
- Add a separate Linux experiment for tracing writes by disposable workers.

## 0.2.3 · Not published separately, included in 0.3.0

- A pause for user input keeps the earlier changes available for review
  when the conversation resumes, including moves between home and an
  eligible checkout. A resumed review is read-only.
- List pending reviews in `assurance status`. An explicit `assurance waive ID`
  dismisses one without marking it reviewed.
- Keep an isolated review tied to its original request. A reply such as
  “yes” cannot stand in for the task.

## 0.2.2 · 25 December 2026

A passing command in another checkout could clear a failed command with
the same text. All three clients now require a retry in the same resolved
working directory. Equivalent paths to that directory still count.
The comparison uses the location reported by the host.

## 0.2.1 · 25 December 2026

- Give Claude Code users a copyable permission line during activation.
  `assurance doctor` names each missing executable and explains how to
  skip an unused client or remove just its hooks.
- Expand `$HOME`, `${HOME}` and `~` before applying Codex's tool working
  directory. A checkout named that way can now trigger review from home.
- Keep command evidence attached to a resumed home review when Codex
  reports a repository as the command's working directory. A failed
  command can no longer disappear at that boundary.
- Standalone isolated review compares tracked files in bounded chunks
  even above the export limit. An omitted changed Python file makes the
  review incomplete whether or not its edit was staged. The 32 KiB
  per-file disclosure limit stays in place.

## 0.2.0 · 25 December 2026

- [Claude Code](docs/claude.md) can request a reviewer, wait for background
  agents and keep the original workspace across shell directory changes.
  `install --all` now includes Claude Code. To upgrade the original pair
  only, use `install --codex --antigravity`. Inspect hooks after upgrading.
  Keep backups private because they can include the entire settings file.
- [Turns started at home](README.md#starting-from-home) can cover multiple
  named Git checkouts without scanning the home directory. Identify each
  checkout before editing. Computed paths and unobserved tools can be missed.
- [Isolated review](docs/isolated-review.md) is an opt-in Linux path for
  Codex CLI and Antigravity CLI. It sends the request and selected source
  to Codex, separates predictions from probe design and measures Python
  behavior in disposable sandboxes. Claude Code keeps its native reviewer.
- The separate `live` command requires operator confirmation for a single
  public HTTPS observation. It cannot change a review result.

The original trial results describe 0.1.5. See the individual guides for
the evidence and limits of each new path.

## 0.1.6

Fixed Windows launcher removal and exit status propagation. Closed sample
SQLite connections explicitly. Normalized ZIP metadata and source file order.
Kept Git maintenance out of disposable fixture imports during snapshot tests.
This maintenance release adds no model trials.

## 0.1.5

The reviewer predicts how a plausible faulty alternative will behave.
The parent reports measurements for both implementations. Four of six
submissions passed application checks and all four also met the review criteria.

## 0.1.4

Required explicit expected and observed values for contrasting cases.
Four of six submissions passed application checks. Three also met the review criteria.

## 0.1.3

Recorded a check after reviewer delivery. An unrelated successful command
could qualify. Three of six submissions passed application checks. One
also met the review criteria.

[Trial comparison and limitations](showcase/README.md#what-changed-as-the-system-was-tested)
covers the repeated exercises. The review criteria changed between builds.
These counts do not estimate general detection rates.
