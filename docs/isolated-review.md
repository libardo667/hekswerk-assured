# Isolated review

A second agent can make the same mistake as the first. Even a check that
distinguishes two implementations might count the wrong thing. This path
separates predicting, designing, judging the observation and executing it.
Assurance owns the comparison. A match covers only the cases and environment
shown in the report.

## Try it without changing hooks

Use a trusted copy of the archive outside the target project. Only proceed
if your account may send the original task and selected project text to
Codex. Calls use your existing model allowance. Use a project with an
observable Python entry point and standard-library dependencies.

```sh
python3 -B build.py
archive="$PWD/dist/assurance.pyz"
sample=$(mktemp -d)
(
  cd "$sample" || exit 1
  printf 'def bands(n): return n // 100 + 1\n' > postage.py
  printf '%s\n' 'postage.bands returns the number of 100 gram bands for positive integer grams. Round partial bands up. Sample ordinary weights and exact boundaries.' |
    python3 -I -S "$archive" blind --policy standard
)
```

A boundary such as 100 grams should expose the extra band. A reviewer
might choose a poor experiment or stop with a question. Standalone review
takes the request from stdin and starts a fresh plan each time. It
prioritizes Git changes against HEAD, including staged and untracked files.
A clean tree or a plain directory uses keyword selection. An active hook
uses the pre-turn snapshot, including work committed during the turn.
Use `blind --dual` to always commission two interpretations.

Requires unprivileged Linux with usable user namespaces, /usr/bin/bwrap
with user namespace disabling, libseccomp.so.2, a Debian-style system
/usr/bin/python3 (3.11+), separate system packages, and a standalone Codex
executable with file sign-in in CODEX_HOME. Tested on x86-64 Linux. The
arm64 loader path is unverified. A host sandbox can prevent nested isolation.
Unavailable isolation leaves the review incomplete. There is no host runner
fallback. Other languages, packages, HTTP services, subprocesses and
multithreaded applications can require a different environment.

## Use it on ordinary turns

After [installation and native approval](../README.md#install), run these
from a project you authorize. Keep the launcher and data outside the root.

```sh
assurance blind-enable --codex --dry-run
assurance blind-enable --codex
assurance doctor
# To restore ordinary native review in this project
assurance blind-disable
```

Enablement is per resolved workspace, for Codex CLI and Antigravity CLI.
Claude Code keeps its native review path, including in an enabled workspace.
Start inside the repository to use isolated review. It persists
in user preferences including across uninstall. Disable it before removal
to forget the scope. It records the Codex binary and sign-in path. Rerun
enablement to update them. Doctor checks local prerequisites for this root.
It cannot verify sign-in, approval, model quality or a completed measurement.

A changed turn asks the implementing agent to run the installed foreground
`measure` command with a single-use ticket. The hook itself runs neither
models nor project code. Host approval and cancellation still apply. The
parent can ignore the request. Its reported observations and legacy success
markers cannot satisfy this protocol. A mismatch calls for investigation.
When a change touches an [observed checkout](attribution.md) inside this
project, the isolated review stays read-only. Report discrepancies and leave
the affected files alone. In other reviews, only repair independently
confirmed, authorized defects. The parent signals
a completed repair with the exact command in the continuation. A matching
tool event binds the next review to that snapshot. Rechecks use the original
sealed predictions, with a new check and alternative. The policy round cap
still applies. Changes without a matching repair signal invalidate coverage.
A hard interruption can leave an incomplete record. Start a fresh task
instead of replaying a ticket.

## What the tool does

1. A fresh Codex session receives the request alone with a fixed brief.
   It proposes up to three observable effects. Each gets two cases on
   lightweight, 3–6 on standard, 5–12 on thorough and 5–16 on autonomous.
   At least two must cite text in the request as an explicit requirement
   or an established contract. Inferred and exploratory examples appear
   in the report but cannot justify repairs or satisfy the control.
2. Before revealing files the runtime records a salted digest of each plan.
   Risk signals for ownership, persistence or concurrency, a consequential
   assessment by the first reader, thorough and autonomous trigger a second
   independent reading. Exact conflicts stop. A fresh session checks other
   disagreements before either plan is used. A material question goes back
   to the user. Models can miss risk, misunderstand the same requirement or
   cite an irrelevant passage. The tool checks the quote, not its meaning.
3. The tool selects changed files, likely callers and then keyword matches.
   Ranking uses lexical hints. It inspects up to 64 changes and scans up to
   512 other candidates within time and size budgets. It exports up to 32
   files of 32 KiB each, 40 KiB initially and 96 KiB total. It masks Python
   comments and simple C-style comments when feasible. Ambiguous forms,
   docstrings, tests and other text can reveal intent. The designer may
   request raw files twice per effect, up to eight paths with a reason each
   time. The audit records digests of requests, selection and denials.
   Missing changed Python files and detected omitted local imports block
   measurement. Dynamic imports, implicit configuration and other resources
   may escape detection.
4. A separate designer gets the observer, ordered inputs and selected text.
   It gets no answer key, full task or previous results. It writes one Python
   probe and a unique substitution in the export. A fresh reviewer sees the
   request, proposal, inputs and selected text and can veto indirect measures
   before execution. It cannot change the probe or predictions.
5. The same probe runs twice in new sandboxes, on the exported bytes and on
   the altered copy. The child receives only the probe, files, runtime and
   JSON inputs. The parent compares one integer, boolean or short string per
   case with type-sensitive equality. At least one grounded case must agree
   with the prediction on both versions and another must distinguish the
   versions. The alternative can be closer to correct than the original.

Each model call has a 150-second limit within a shared 480-second model
deadline. Even one effect normally takes three calls. Dual readings add a
reader and a reconciliation and may produce additional experiments. Avoid
assuming a fixed cost or an exhaustive search.

## Interpreting a report

| Status | Exit | Meaning |
|---|---|---|
| matched | 0 | All measured binding cases agreed and each effect discriminated |
| discrepancy | 1 | At least one binding case disagreed in a discriminating run |
| insufficient | 2 | Some experiment lacked a shared control or a distinguishing case |
| needs_decision | 2 | A question blocked interpretation. Ask the user and wait |
| incomplete | 2 | Missing evidence, veto, unsupported environment, stale state or failure |

Treat all output as evidence. Read each effect, including partial results.
A reviewer veto can be mistaken. Absence of a report is unverified. The
sandbox isolates the host from the ordinary writes of the check. It cannot
guarantee honest computation. The probe and application share a Python
interpreter. Input values and project text can imply answers, and reviewers
can guess them. A process with the user's account can tamper with local
state. No record is a signed attestation.

## Data and execution boundaries

The trusted **model transport** runs Codex in a fresh filesystem with no
project mount, user settings or previous session. It has read-only sign-in
and host networking. Tool features are disabled and unexpected tool events
invalidate the answer. This is separate from the **measurement sandbox**,
which has a private network namespace with IPv4 loopback, a read-only
export, selected system libraries and a fresh 16 MiB scratch space at
/tmp. There is no home, model sign-in or host environment in the probe.
Resource limits include 256 MiB address space, 8 MiB per file, 10 seconds
per execution and 64 KiB accepted output. A syscall filter restricts
process creation, execution and sockets. This is a bounded test environment,
not a hardened service for hostile tenants.

The selector rejects hidden paths, links, non-text and common credential
patterns. Those checks can miss secrets. The request itself is sent verbatim.
Only enable the path where disclosure to Codex is appropriate. Reports
include inputs and results and may be retained by the calling host.
Standalone audit records use the private measurements directory. Hook
records use sessions. The isolated hook keeps the original request in a
private .request file while pending and can store .seals for rechecks.
After a pause, the original request can remain pending for a fresh read-only
measurement in the same conversation and workspace. An ordinary pause
keeps the original request alone. If the measurement itself returned
`needs_decision`, the next reply is appended as a separate user follow-up
to the original for the new interpretation. Give a self-contained answer.
The combined text is subject to the same disclosure, retention and size
limits. Old tickets and seals cannot be reused. Pending
request reuse ends after 24 hours from the original start or a preference
change. Repeat the original request inside the project if the hook asks.
An outstanding baseline alone cannot authorize a model call.
Normal closure removes both. A crash may leave them until the next start
for that session, a preference change, uninstall, rollback, or opportunistic
cleanup on a subsequent isolated start after 24 hours. There is no timed
erasure service. Hashes can be guessed for low-entropy values.

If the task calls for live evidence, an operator can separately run
`assurance live` at a foreground Linux terminal. Enter and confirm a
permitted, read-only public HTTPS endpoint and a JSON scalar field. One
GET, public IPv4 only, no credentials, query, redirects or project code.
Use no secrets. A GET can still have side effects. Terminal confirmation
cannot prove who typed it. This command never upgrades a review result.

## Reproduce the checks

```sh
python3 -B build.py --source
ASSURANCE_REQUIRE_BOX=1 python3 -B -m unittest tests.test_box tests.test_blind tests.test_live tests.test_selection
# Optional model usage with synthetic inputs and a real Codex account
python3 -B evaluation/witness.py
python3 -B evaluation/isolated.py --provider codex
python3 -B evaluation/isolated.py --provider antigravity
```

The witness trial supplies fixed proposals and asks a real reviewer to
distinguish a reported count from receiver calls. The postage trials use
disposable hook registrations, simulated provider events, real Codex
reviewers and real sandbox runs. The harness applies the repair. A separate
grader examines all 600 weights. The model samples only a few. These are
diagnostic exercises, not native interactive sessions or detection estimates.

## Local observations, 22–23 December 2026

These small exercises used synthetic data on Linux. All model calls used
Codex. The results describe particular runs. A new review can choose
different cases and competing rules.

- **Receiver trial.** A proposed probe counted the returned list while
  discarding receiver calls. A real witness reviewer vetoed it. A second
  proposal recorded receiver calls. Both versions produced zero for an
  empty list and one for a single item. For two equal items the original
  produced one call and the alternative produced two, as predicted.
  The supplied proposals test the witness, without testing the designer's
  ability to invent this experiment.
- **Omitted dependency.** A synthetic package used a fallback multiplier
  when a local import failed. The complete package produced 0, 3, 6.
  The filtered export produced 0, 2, 4. The dependency check identified
  the omission. Real sandbox runs show why a smaller export can change
  behavior even when the code still runs.
- **SQLite trial.** On a separate synthetic depot project, two request-only
  readings predicted that a second contractor should retain one job after
  a close and reopen, even with a reference used by the first contractor.
  Both experiments observed zero. The control with distinct references
  returned both of the second contractor's jobs. The task explicitly
  mentioned shared references. This exercise cannot show how often a
  reviewer would discover that boundary without the hint.
- **Postage trial.** An early request said to check one through 600 grams.
  A reviewer correctly objected to treating six samples as exhaustive.
  The harness now explicitly requests sampling and independently grades
  the whole interval. The faulty function overcounts exactly the six
  multiples of 100. The repair has zero discrepancies over that interval.
  At 100 grams, one sampled experiment observed two bands before repair
  and one afterward against a prediction of one.

A designer without the predictions can propose a correct alternative
to a defective implementation. The report calls it an alternative rule.
Only the comparison with the precommitted answers establishes which
observations disagree with those answers.
