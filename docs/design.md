# Design and evidence

This page describes the default hook protocol. [Isolated review](isolated-review.md)
changes reviewer access, request retention, execution and evidence handling.

[review-scheduler](https://github.com/libardo667/review-scheduler) separates the
reviewer from an author's explanation and re-derives a claim from raw evidence.
The shared reviewer brief in `assurance/policy.py` carries that method forward.
This product uses the working copy to see uncommitted changes. It cannot
provide the original dispatcher's separate clone or its filesystem isolation.
It does not register projects, watch folders, clone, fetch, publish or push.

## Runtime boundaries

The host launches a short-lived Python zipapp with isolated imports and no
site initialization. Native event adapters in `claude.py`, `codex.py` and `antigravity.py`
translate to `events.Event`. Their registration, config paths, role definition,
delegation wording and output encoding stay on the provider side. Additional
clients need those operations plus a merge strategy for their installation
format. There is no implicit assumption that an invocation is a turn.

`workspace.py` discovers and fingerprints. `policy.py` supplies the reviewer
method, chooses risk focuses, defines the verification strategy and renders
the short parent handoff. `lifecycle.py` owns the round budget, evidence
and stop decision. `storage.py` supplies private atomic files and locks.
`installation.py` plans configuration changes, writes recovery journals
and packages the CLI. `cli.py` handles user operations and the hook protocol.
Ordinary errors skip review. A recognized [deployment](deployment.md)
defaults to a pre-tool denial while `deployment.py` checks the current
turn and snapshot. Only a stable, completed native review produces a
receipt. The host can still proceed if the hook fails to run.

[Linked releases](rollouts.md) use a separate conversation record.
`artifact.py` compares the worktrees to the committed blobs and checks
the export. `release.py` associates it with the native review and arbitrates
claims. Only an explicit foreground CLI command launches project code.

Native hooks are the practical common denominator. The
[Agent Plugins specification](https://agent-plugins.org/specification)
supplies a portable transport, but lacks some native cancellation and
observation fields. See the [provider](codex.md) [investigations](antigravity.md).
No platform is assumed to expose a direct hook-to-subagent call. The parent
chooses whether and how to delegate under its actual permissions. A brief,
a matching role name and a clean-context request cannot guarantee insulation
from parent messages, project instructions, tools or malicious content.

## From task to finding

1. On the first user event, derive risk signals from the request and discard
   its text. Snapshot the containing Git worktree or the non-Git working
   directory. Supply the stopping rule once per baseline. A matching
   parent pause command and response stop this turn. Before the first edit or
   command in a checkout, save its baseline separately. The next turn that
   works there continues from it.
   Antigravity ignores subsequent model calls within a turn.
2. On eligible completion, check whether the turn did any work. An edit or
   a shell call not on a short list of read-only commands counts, including
   one from a subagent. Without work no reviewer is requested and pending
   reviews stay listed. With work, compare the contents of the files with the
   baseline. Identical contents stop here, also when they were staged or
   committed meanwhile. Any other visible change is potentially substantive,
   including docs, tests and settings. This conservative policy
   can review generated or concurrent changes. It cannot know authorship.
3. For changed paths sample up to 16 KiB each from the first 32 regular
   files. Match task, path and implementation signals for ownership,
   persistence, recovery, resource costs, API contracts, test design and
   architecture. The ordered risk list and selected policy constrain the
   requested specialists. These are heuristic hints. For example, an
   untouched import or comment can overstate risk. A reviewer must derive
   additional investigation from the actual domain.
4. Save the pending snapshot and one-use round ID before responding. Give
   the parent up to twenty JSON-escaped path hints, base HEAD when present
   and the native handoff. Paths are untrusted data. The parent supplies
   the request and relevant locations. The reviewer reconstructs expectations,
   checks primary sources and returns observations and gaps. The parent
   resolves contradictions and tests actual behavior under its host controls.
   The reviewer brief is installed once, separate from the parent handoff.
5. Associate native reviewer activity, a subsequent shell comparison
   validated by `evidence.py`, its output digest, a parent report and a final Stop
   with the round. The report marker must match both command and output.
   A later observed reviewer invalidates earlier command and report evidence.
   A failed replacement report clears the previous report. A failed
   snapshot during evidence collection closes the round as incomplete.
   Malformed tool data tied to a pending parent turn disarms that round.
   A changed snapshot invalidates claims about the old version. No status
   certifies the command, output, actual role, independence or model judgment.
6. If the repair changed the target and a comparison and passed report
   match the new snapshot,
   spend one remaining round. Rebase the next comparison on the prior target,
   including deletions and reversions. If prerequisites are absent, do not
   ask the model to retry indefinitely. No asynchronous workers, retries
   on a timer or reopening cancelled sessions.

## What counts as evidence in 0.1.5

A reviewer can agree with the author because both measure a convenient
proxy. To challenge that assumption the lead identifies a plausible
faulty rule that would look correct under an ordinary check. The lead
derives a different observation from the contract and identifies the
effect a consumer could witness. It should do this before reading the
implementation story. The same model and shared instructions can still
produce correlated mistakes. Fresh delegation and the order of the
reviewer's investigation depend on host and model cooperation.

The lead includes one plain line in its tagged final answer. Substitute
the round token in both examples. The fields are a case name, the
required outcome and the predicted result from the faulty alternative.
A control should agree. A challenge should diverge. Correct behavior
may stay invariant, as it does here.

```text
assured-pair-<token> [["control",1,1],["challenge",1,2]]
```

Only a tagged child result or final child message can supply that pair.
The core stores a digest, never the case names or raw predictions.
A launch and a parent command cannot supply or replace it. Optional
specialists should omit the pair. Identical predictions coalesce.
A malformed pair, divergent predictions or no pair at all prevents a
pass. The hook cannot authenticate which child was designated lead.

After the final reviewer returns, independently check the prediction
against the contract. Observe the actual candidate and an isolated
simulation of the faulty rule through the same observer. Both columns
must be computed. Avoid editing the workspace to simulate a fault.
Check other findings and representative costs separately. If the
prediction is wrong, unsafe to test or unrelated to the requested work,
report unresolved and explain the gap. Never change the application
merely to satisfy a prediction.

Include the round's check tag in the foreground command and emit one
line with the same two cases in order. Insert the actual observation
between the expected value and the measured faulty result.

```text
assured-check-<token> [["control",1,1,1],["challenge",1,1,2]]
```

The measured candidate must match expectations. The digest recomputed
from the names, expectations and measured faulty results must match
the child's digest. Use two distinct short names and non-sensitive
JSON strings, finite numbers or booleans. Keep strings within 256
characters and each compact payload within 4096 characters including
the separator. Equivalent integer and floating point representations
compare equal. Booleans are distinct from numbers. Bare print commands
and literal copies of the output payload in the command are rejected.
This binds reported values and names only. A fabricated simulation,
changing the actual inputs behind the same names or selecting an easy
claim can still yield a matching report. Hooks never execute either
implementation or any command from the reviewer.

The parent separately runs `echo assured-<token> checked passed` last.
The hook compares snapshots to classify the result as clean or repaired.
The older explicit outcomes still require the correct delta and the
new evidence. When an explicit pass lacks a matching comparison or
misclassifies the delta, a delivered review can receive one correction
request on that snapshot. The parent must check again. A new edit during
correction disarms the round. Missing results, failed commands, unresolved
reports, cancellation and silence do not authorize a retry. The CLI
displays the gap and doctor retains the correction reason.

## Reading status and doctor

Status lists all pending reviews, the ten most recent conversation/workspace
records and the last review request per provider. Times are Unix seconds. Compare the
installed build with the session build. Historical and unknown builds do
not establish current behavior. A build transition disarms a pending
review at the next matching event. Old session evidence stays historical. Doctor checks
component files and displays bounded round evidence. It does not grant
or infer native trust. A recorded hook error is historical, including after
an upgrade. Check its time against the latest run. A diagnostic `ValueError`
can indicate an incompatible event. Inspect host logs and compare the
adapter contract before relying on coverage.

| State | Interpretation |
|---|---|
| tracking, review_requested | Baseline or pending request only. An abrupt process exit can leave either behind |
| baseline_incomplete | A new generation did not finish its baseline. Its predecessor cannot supply a current result |
| unchanged | No visible difference at normal Stop |
| review_pending | This turn did no work in a checkout that still awaits review. The original baseline is kept |
| review_deferred | A review was already requested for these files and did not pass. It remains pending. No new request or pass |
| user_input_required | The parent paused for input. Look for a separate pending review covering earlier changes |
| review_reported | A tagged Codex child result or tagged Antigravity delivery, a linked prediction and comparison, and a parent pass report on the review target |
| dispatch_reported | Historical 0.1.0 launch-only evidence. Current builds require a tagged delivery and classify a missing delivery as incomplete |
| incomplete, review_unresolved | Missing or unsuitable evidence, failed reviewer, unavailable review or unresolved finding |
| stale_incomplete, stale_budget_exhausted, stale_after_report | Changes lack a fresh independent review, budget ran out or the snapshot moved after reporting |
| ownership_uncertain | Snapshot changed by the time reviewer activity was observed. No reliable attribution or automated revert |
| cancelled, expired, superseded, foreign_continuation | Stop without initiating work. An unsafe stop can include provider limits or errors |

A failed command or a tagged comparison with contradictory results must
succeed in the same working directory before another command can support
a pass on the same snapshot. The retry key hashes the command text and
resolved directory together. The hook uses the host's tool directory when
available and otherwise the event directory. It cannot infer unreported
directory changes or environment differences inside a shell. A changed snapshot needs a fresh check. A trivial command alone
cannot supply a comparison. Fabricated values, an irrelevant test, a
nonzero exit with unrecognized formatting or output rewritten by another
hook can still mislead the system. Neither independence of the reference
nor the quality of the experiment can be inferred from its format.
The hook never runs a test suite. Agent-authored shell commands and code
execution stay subject to native permissions. There is no approval hook.

## Scope, storage and failure modes

Git inventory uses an absolute installation-time Git executable, fixed
worktree, no pager, no optional locks and disabled filesystem monitor and
hooks. A read-only Git config query obtains the effective `core.excludesFile`
from the user's default Git config locations and repository. System config
and inherited Git environment overrides are excluded. The inventory commands
run without global config. They use ls-files for index entries and nonignored
untracked paths, and rev-parse for HEAD. No checkout, diff driver, filter or project build
is requested. Embedded repositories are bounded to three nested levels.
A Git executable and readable repository metadata are still necessary for
Git inventories. Ignored untracked content and changes undone between
observations are invisible. Non-Git scans omit VCS metadata, node_modules,
.venv, .tox and `__pycache__`. A working directory above the workspace, a
separate added workspace or a dependency outside the root is not covered.

The detector hashes regular bytes, executable bits, link targets and staged
object identities. A rename is a deletion and addition. Special files do
not supply content. No filesystem snapshot is atomic across multiple files.
Concurrent edits can be conservatively flagged or missed. Different sessions
and linked worktrees use separate keys. A captured change is never grounds
for overwriting another writer. Never inventory filesystem or home roots, indirect
parents and workspace-contained state. Scans are bounded to 60,000 entries,
512 MiB of regular files, 16 MiB per Git response and a nominal 12-second
snapshot window. Individual Git commands have a four-second guard. The host
timeout is an additional limit. An error skips assurance with a diagnostic.
A host killing the hook can leave no diagnostic.

For a turn begun at home, scope.py takes a baseline on the first eligible
PreToolUse event for each named Git checkout. It walks up the path to the
nearest marker. It stores home-relative paths and original HEADs until
closure and combines up to 12 checkouts within the file count limit.
A checkout that is only looked at needs no baseline. If a checkout
being worked in cannot be read, the hook reports the error and the turn goes
on. The review request names that gap. Every command in
the unreadable checkout repeats that scan and its error.
At the first Stop, each checkout where this turn worked, by native edits,
shell calls or accepted trace receipts, is compared with its own baseline.
One that was deleted or cannot be read keeps its record and the review covers
the rest. A checkout that a deployment depends on must be readable. Other
checkouts with a pending record keep it. Only the records of reviewed
checkouts can retire on a review pass. If a call names several checkouts,
each gets its own baseline even when another cannot be read. Work in a further
checkout during an open review gets a pending record and leaves the frozen
scope alone. Shell commands of the reviewer role do not count, and a nested
checkout is cleared with the review of the one around it only if that review
covered every change there, up to the files as they are now. That happens outside the session lock, so it cannot delay evidence.
See [home review scope](attribution.md#home-review-scope).
Each checkout has the ordinary byte limit. Comparisons, reviewer edits,
reports and rechecks use the same frozen set. A changed or missing
checkout cannot fall back to a plain directory scan. The working directory
of an ordinary project turn still defines its scope.

Local state uses a hash of provider, conversation and resolved root, OS
file locks, generations to invalidate superseded turns, checksums and
atomic replacement. A late Codex interrupt for another known turn is
ignored. A lock conflict while recording evidence disarms the affected
round. Concurrent hook contention can sacrifice coverage. A new task
replaces an abandoned record and remembers its previous status. Live turn
records expire on subsequent events after 24 hours. An absent provider
turn ID can make an identical repeated prompt indistinguishable from a
continuation. Unobserved cancellation cannot be inferred. There is no
background continuation mechanism.

An active baseline contains relative filenames and digests. Closure
discards that copy. The hook that runs before the first edit or command in a
checkout saves a separate record with the starting fingerprints, Git head,
checkout name and risk hints. Later work, reviews and
interruptions never rewrite its baseline, so there is nothing left to save
when a turn ends abruptly. Three things remove the record: a completed review
on the same snapshot, contents equal to the baseline, and an explicit waiver.
The dispatching turn keeps its
normal repair budget. A later turn resuming those edits is read-only.
All participating checkouts keep their record through reviewer delivery,
including those that were clean at dispatch or reverted temporarily.
A change after the parent
report also leaves work pending at Stop. The same provider, conversation and checkout can resume
without inheriting review evidence or deployment authority. Pending
records outlive the 24-hour turn limit.
A prompt waits up to 15 seconds for a running hook before taking its baseline.

An agent can keep working after its turn has closed, through another Stop
hook or a subagent that is still running. The next edit or command takes a
new baseline before it runs, so the work is reviewed or stays pending. After
a pause or a cancellation it only stays pending. Files that change after
the turn closed, without such a call, start no review and are not reported.
A background command that finished in between proves
neither who wrote the change nor that a paused review may continue.
See [pause recovery](../README.md#when-a-decision-is-needed).

When the agent answers a review request without a pass, whether failed, postponed or
incomplete, a fingerprint of the reviewed contents is recorded per checkout. The same
contents are never requested again on their own, so an agent is only sent
back when there is something new to review. A review that was interrupted or
paused before an answer is requested again after the next work there.
Normal Stop still scans for edits and exact reverts. On home turns
unchanged siblings already asked about stay pending outside the active review. An explicit
`[assurance retry]` prompt prefix requests a fresh review. Requests for
deployment review always check the complete scope. This rule does not
apply to isolated reviews. Deployment receipts and rollouts also compare the
index and HEAD, so a new commit needs a fresh review there.

The default path discards prompt, command and output text.
Hashes are not anonymization. No transcript is read by the product. Hosts
can retain prompts, path hints and tool results under their own policies.
Malformed session state blocks continuation. The next valid start can
quarantine a damaged record. Checksums are for damage detection, not a
security boundary against other processes running as the same user.

The installer compares preflight bytes and POSIX file modes before replacement,
journals originals and attempts reversal after partial failure. A fully
reversed failure retains its backup with a `.reverted` suffix so rollback
can reach the last successful transaction. Rollback refuses conflicting
changes to recorded permissions. It cannot atomically lock external editors or a host rewriting its
own configuration between comparison and replacement. Inspect conflicts
and use the private backup if interrupted. Uninstall removes only known
components. A modified agent or registration requires reconciliation first.
