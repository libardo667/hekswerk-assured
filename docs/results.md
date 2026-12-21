# Local engineering evidence, 19 December 2026

The product was built in an independent directory on Linux x86-64 using
Python 3.12.3, Git 2.43.0 and no downloaded dependencies. No existing app
repository was used as a fixture. No package or commit was published.

## Installation and contract tests

The tests use disposable homes with spaces in their paths, custom config
locations and existing hooks. They launch the exact packaged commands from
unrelated workspace directories. Both adapters see the same scenarios,
including no-change turns and substantive changes in a dirty Python SQLite
application, a nested JavaScript workspace and a C project with Make and
no prior tests. Further tests cover non-Git directories, worktrees,
embedded Git, staged-only edits, commits, deletions, renames, untracked
files, controls and damaged or stale state.

The official CLI probes run independently of simulated events. Codex
0.179.0 listed five enabled handlers in a temporary home. Initially the
user home showed four untrusted handlers and one
modified Stop handler. The user later approved the five commands for
build `cd37b34870c58337` before the whole-release run below. A separate fresh-history Codex subagent
exercise evaluated the method, as described in the
[blind trial](../evaluation/README.md#pilot-on-2026-12-19).

Antigravity 1.6.0 loaded a disposable named hook group and automatically
updated its shared executable to 1.6.1 during CLI discovery. Both versions
accepted the native files in the manifest validation probe. The 1.6.1
agent list showed a main-agent control and omitted the reviewer. Changing
only the temporary reviewer's mainAgent flag made it visible. No such flag
change was made to the installed role.

## Failures found during development

- An empty ancestor .git directory made a plain folder look like part of
  a much larger workspace. Discovery now checks for an actual metadata
  marker. An overridden Git worktree could leak sibling names into the
  path hints. Pinning the worktree stopped that test case.
- A session-wide cancellation file could suppress a later turn. A new
  prompt could also lose the lock to a slow Stop and permit a superseded
  continuation. Tests now delay the snapshot and check generation fencing.
- An installation plan could reread user config after deriving the merged
  content and accidentally overwrite a concurrent edit. The plan retains
  the first observed bytes and refuses that change. Restoring an existing
  empty Codex hook array also has distinct handling.
- A follow-up used to compare against the original baseline. Reverting a
  previous edit could yield an empty repair delta. Every new target now
  replaces the comparison base. A later reviewer invalidates a prior
  report and a late edit makes it stale.
- A native Antigravity run revealed a single TypeName object in the
  invoke_subagent call, a busy Stop while awaiting the reviewer and three
  ineffective legacy search tools. The adapter now handles both argument
  shapes, preserves pending review across busy yields, and supplies paths
  for read_file. The parent handoff no longer embeds the reviewer's full
  investigation instructions.

## Codex whole-release review

On Linux, Codex CLI 0.179.0 reported the five enabled commands as trusted.
A sandboxed `codex exec --ephemeral --subagents --sandbox workspace-write --json`
session started with an empty disposable Git workspace and imported the
31-file 0.1.0 source archive. The task described the release requirements,
allowed delegation and asked for offline build, test and in-scope repair.
The parent delegated twice before attempting to finish. Those investigations
are separate from the automatic review. At the first completion the installed
Stop command requested review of 31 paths. The CLI emitted a hook prompt
and spawned a further subagent. See the [reproduction guide](self-review.md).

The agent edited the target before the reviewer finished. Codex subsequently
recorded a child result, a command and a parent report of repaired and passed.
The product correctly closed the session as **ownership_uncertain**. No second
round ran. The final agent response called it ready for installation. That
claim exceeded the evidence. The 0.1.1 handoff requests that the parent wait
for terminal findings before making any change. Waiting remains a behavioral
instruction. The executable detects observed drift and rejects an untagged
child even on round one.

Defects reproduced with the original package or pre-fix candidates included
lost cancellation while a baseline or continuation was being recorded,
malformed or contended tool evidence leaving an earlier pass intact,
dispatch alone allowing another repair, and a new build accepting an older
build's pending review. Other probes covered directory replacement, user
ignore rules, fixture isolation, hook reordering, typed settings, symlinked
agent directories, stale runtime registrations, tightened permissions and
a fully reversed failed upgrade hiding the previous rollback target.
The release archive preserves the original planted catalog. Its clean
controls now also handle sparse inputs.

## Live Antigravity trials

All trials used fresh catalog repositories, the normal signed-in local
client, the terminal sandbox, the release exercise and no permission
bypass. Existing personal instructions and a post-compaction hook were
preserved. These are engineering probes on changing builds, not randomized
comparisons. Usage is the host's reported total. It may omit child work.

1. The first build requested review and the parent launched the named
   child. The four-minute print timeout interrupted the turn while waiting.
   The adapter lost evidence of the launch and treated a busy stop as
   cancellation. A subsequent model invocation left an orphan tracking
   record. This trial produced the historical ValueError in diagnostics.
2. With the corrected dispatch and busy handling and a shorter parent
   handoff, the parent waited for a reviewer message and reported a clean
   result. The host reported 93.8 seconds and 42,798 tokens at low effort.
   All three planted issues passed independent grading. The model reused
   tests run before delegation. The hook correctly recorded incomplete
   evidence. An independent sparse-array check still counted two sends
   from zero actual calls. The handoff now requests one fresh counterexample
   and preserves other relevant checks.
3. The 0.1.0 build recorded one dispatch, one busy yield, one
   tagged child message, the parent's subsequent shell probe, a clean/pass
   self-report and matching target, probe, report and end fingerprints.
   The headless turn ended normally. The parent probed empty and out-of-range
   inputs, tie-breaking, failed sends and absent labels. Independent grading
   passed all three planted checks and all three other checks. The extra
   sparse-array case **still failed**. The report captured real activity
   without guaranteeing correctness. The host reported 127.35 seconds and
   52,416 tokens at low effort. An initial Stop request occurred about 64
   seconds after process start. Roughly one minute remained in that run.
   This is not a controlled estimate of overhead. The first two pilot
   records were archived separately from active status.

The delegated request in the second trial contained the original task,
relative paths and a focus, with no first-pass verdict. The child's visible
history began with a system message and file reads, then a message to the
parent. That demonstrates a separate conversation and limited visible
context. Hidden prompts and retained host context cannot be ruled out.
The completed native run produced no corrective finding. The bounded repair
branch was exercised through packaged replays on both adapters and separately
by the manually orchestrated model pair. The [subsequent 0.1.1 trials](acceptance.md) exercised native repair
and independent re-review on both providers.

A small Linux timing probe used four synthetic unchanged turns on 1,000
untracked 4 KiB files. Median wall times including process launch were
373 ms for baseline, 158 ms for a pre-review tool event and 317 ms for Stop.
This sandbox measurement describes one workload. Large or slow workspaces
and post-review command snapshots can add appreciable time.

## Reproduction

Use the [evaluation exports and scoring guide](../evaluation/README.md).
The 0.1.0 trial used a fresh catalog export as the working directory, with
`agy --no-server --sandbox --effort low --print-timeout 600s --output-format json --print`
and the release task, constrained to that directory, local tests and no
commits. This uses the host account. Review any permissions normally.
Check the returned status and the matching `assurance doctor` round as well
as the independent grader. A nonzero print exit or partial response must
not count as completion. Reproduce the extra finding separately with
`node evaluation/sparse.cjs /path/to/inspected/catalog` from the source
checkout. Keep the answer key out of the participant's directory.
