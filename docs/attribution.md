# Which agent changed this file?

In 0.3.0.dev12 you can opt individual Git checkouts into observation. The default remains the existing path-based behavior. This is a local development preview.

Suppose Codex runs `git status`, Claude requests a write to `app.py`, and an editor changes the file again. The review can say that Claude requested a write and that its requested contents differ from the final bytes. It has no evidence that Codex requested an edit. It cannot tell whether Claude's write succeeded or identify the editor.

## Try it in a disposable checkout

Use an installation of this development build. Pick an existing non-hidden checkout under home that all participating clients may review.

```sh
assurance observe "$HOME/projects/example" --dry-run
assurance observe "$HOME/projects/example"
assurance status
```

Start a new turn from home and run a script that edits a file in that checkout using a computed path. The file should appear in the Stop request even if the script never names the checkout on the command line. Try a direct editor tool in a second session during the first turn. Inspect the numbered evidence next to the Stop path sample. Remove enrollment with

```sh
assurance unobserve "$HOME/projects/example"
```

You can also use an equivalent relative path, such as `assurance unobserve ..` from the checkout's docs directory. Use the original enrolled name if the directory has been moved or replaced. On Windows, removing an enrollment clears all equivalent case spellings. An unknown enrollment returns an error.

All clients using the same Assured data directory share this choice. Each home-started turn fingerprints the selected checkout at prompt time, including pre-existing changes. A turn started inside that checkout uses its ordinary project baseline. A turn started in an unrelated repository stays there. A parent repository can include an embedded checkout in its snapshot. If the changed paths fall inside the enrolled checkout, the review stays read-only even when started from its parent or an embedded project. An unrelated change in a sibling directory keeps its usual review behavior. Each linked worktree needs its own enrollment. An enrolled checkout contributes to the existing home limits of 12 checkouts and 60,000 entries. Large trees add latency even when idle. A missing or replaced directory can prevent a new baseline. Check the hook diagnostics and remove obsolete enrollments.

Observation skips excluded roots, private Assured state and exact isolated-review roots. Excluded children disqualify the whole checkout. Keep private or separately isolated nested projects outside the selected checkout. Existing project and explicit-path rules still apply. The snapshot follows the existing Git inventory rules, so ignored untracked files and changes restored between snapshots can escape detection. This preview does not install a background monitor.

## Reading the evidence

| Stop label | Evidence |
|---|---|
| `claude (another turn)` | Another tracked turn submitted a native edit request naming this path during the current turn. |
| `bytes match` | The final regular file has the same digest as the complete UTF-8 content requested by a supported write tool. Identical output from another writer is possible. |
| `bytes differ or unavailable` | The bytes differ, or the final regular file was unavailable. The request might have failed, been denied, been transformed or been overwritten. |
| `multiple turns` | More than one tracked turn has evidence here, possibly from the same provider. |
| `process write, session …` | An explicitly traced command or a descendant wrote to this path. Match the session label with `assurance status` or the agent's turn guidance. |
| `unattributed` | No matching edit request or traced write was available. This includes most shell commands. |

When resuming a paused review, the delta can reach back to a previous turn. Evidence labels cover only the current observation window. Earlier actions can therefore appear unattributed.

Positions follow the displayed path sample, which is limited to 20 entries and can be shorter. Native requests show pre-tool intent. Tool denials, missing hooks, background workers, subagents, other installations and filesystem aliases limit what can be inferred. Codex patch headers and supported file editors supply targets. Whole-content matching currently covers `Write.content` and `write_to_file.CodeContent`. Shell text, Git author fields and timing alone never count as edit requests.

## Home review scope

On a home turn, the hook chooses the review scope at the first Stop. It
covers the checkouts this turn worked in: native edit targets, checkouts
named by shell commands that are not known to be read-only, and confirmed
process writes. Subagent calls count as this turn's work. Earlier pending
work in those checkouts is included. Nested checkouts and deployment
reviews stay together. If none of them changed, the review covers changed
checkouts under observation, because a script may not name what it edits.
A scope decision never asserts who wrote the final bytes.

Looking at a checkout creates no review. If its files change during the
turn, the hook notes that the writer is unknown. An `[assurance retry]`
prompt reviews such changes from their starting point.

For example, Codex edits project A and checks the Git status of B. Claude
commits in B while the reviewer reads A. Codex's review can finish for A.
The hook notes that B changed, even when its first change happens during the
review. This is not pending work and blocks nothing. Claude's own review is
independent. A checkout with earlier pending work keeps that record, bound
to its original directory identity.
If both agents change A, drift in A prevents a clean review and keeps
the original baseline for a fresh read-only review.

A review involving a changed observed checkout asks for read-only inspection across the round, including any manually identified checkout in that round. If the reviewed snapshot has changed by the follow-up Stop, the lifecycle records `ownership_uncertain`. Hooks cannot prevent an agent from writing. An ordinary review of a manually identified checkout still permits in-scope repairs when the observed checkout is outside that review.

An isolated review of a parent project keeps its measurement ticket when the changes involve an observed child. The ticket permits measurement only. The review does not invite repairs or accept a repair marker. The parent’s existing isolated-review disclosure rules still apply.

## Session-bound process writes on Linux

This second opt-in requires Linux, `/proc`, `/usr/bin/strace` (tested with 6.8), permission to trace a child process and the installed `assurance` on PATH. It applies to participating clients sharing this installation. It is unavailable during isolated review.

```sh
assurance observe "$HOME/projects/example" --trace --dry-run
assurance observe "$HOME/projects/example" --trace
```

Start a new turn from home or the checkout. The agent receives a session label and a fresh handle. For an authorized foreground script, the agent substitutes the handle in a **single literal command** in Bash or run_command. For example, with a sample handle it would run

```sh
assurance trace 0123456789abcdef01234567 -- python3 update.py
```

Keep arguments in Python `shlex.join` form. Avoid shell variables, pipelines, redirects, background jobs and extra commands. Tracing can slow a command and wait for long-lived descendants. The launcher can append a receipt line to stdout, so avoid commands whose exact stdout is consumed by a program. **Never grant blanket permission for the launcher.** Check the full command and respect host permissions. A denied launch can fail before the script runs. Missing evidence alone is never a reason to run a write twice.

1. PreToolUse registers the command and working directory under the current session and turn. The launcher must match them within five minutes and consumes one registration.
2. The launcher can wait up to 15 seconds for the session lock before launch and again when saving the receipt. The script runs outside the lock. The launcher checks the installation, turn and enrolled roots, starts a new process tree under `strace -f` and collects successful positive writes to file descriptors. It never attaches to existing processes. A successful command with matching writes gets a single-use receipt.
3. PostToolUse must deliver the receipt intact under the matching session, turn, command and directory before Assured shares the evidence. The receipt includes checkout digests so a computed path written by this process tree can join this turn's work. A review that starts before delivery can miss the association. Failures, interruptions or truncated output can leave changes visible only in the snapshot.

The label identifies the host session. Subagents sharing a host session ID can share that label. It cannot prove who produced the final bytes or distinguish a malicious process running as the same user. Unwrapped commands, independent services, memory-mapped writes, renames (including atomic replacements), deletes, mode changes and index-only changes can lack matching evidence.

To keep snapshots and turn off tracing, run `assurance observe "$HOME/projects/example"` again without `--trace`. To remove both, use `assurance unobserve "$HOME/projects/example"`.

## Data handling

Enrollment stores absolute directories and their filesystem identities in local preferences. Ordinary session records include snapshot paths and fingerprints. A separate local journal holds up to 2,048 recent edit targets as digests, optional requested content digests, provider, random turn identifier and timestamps. It contains no command bodies, file contents or original session IDs. Hashes of predictable inputs can be guessed. Requests older than 24 hours are ignored and pruned on the next journal write. Preference changes clear the journal. Capacity loss during a turn is flagged. The host can receive discovered project paths and the edit evidence, including other clients' requests. Only enroll checkouts you allow those clients to inspect.

During a launch, descriptor metadata can pass through a private pipe for paths outside the checkout. Assured saves no raw trace. Only matching paths under trace-enabled roots contribute fingerprints, including intermediate and ignored files. Pending registrations and receipts use a per-turn file with command and directory digests, path digests and timestamps. Each turn allows up to 32 pending registrations and 32 undelivered receipts. Normal Stop, the next turn or a settings change removes the file. An interrupted session can leave it behind. The shared journal also holds traced writes with a 12-character digest prefix of the provider and session ID. This allows correlation across turns.

## Reproduce the experiments

On Linux with permission to trace children and `strace` installed, run `python3 -I -S -B evaluation/writer_identity.py`. The experiment launches two fixed Python process trees sequentially. Both read every file. One delegates its writes to a child. A third writer runs outside both trees. The test attributes successful `write(2)` calls on these fixtures to A, B, both or neither and checks the resulting files. It never attaches to an existing process.

For the installed flow, run `ASSURANCE_TRACE_TEST=1 python3 -B -m unittest tests.test_process` from the source directory. The opt-in test uses temporary homes, simulated client hooks, two concurrent process trees with identical commands, a late observer and an independent writer.
