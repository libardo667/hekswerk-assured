# Installed release evidence

## 0.1.5 on Linux, Standard policy, 20 December 2026

The [trial report](../showcase/trials/verification.md) includes the six
engineering submissions, two required decisions and local replay.
The [separate reviewer experiment](../showcase/trials/crossover.md)
compares both clients with two assignments. The earlier builds below
provide historical context. Their private build directories are omitted.

## 0.1.4 on Linux, Standard policy, 20 December 2026

All five Codex commands were trusted and enabled. The same eight prompts
and initial snapshots as 0.1.3 gave two expected policy stops and three
of six engineering submissions with both passing behavior and current
review evidence. Four passed the application checks. Five had a current
review. Two Antigravity catalog attempts miscounted deliveries despite
those reviews. Clarified Codex repaired a regression after the last
review, so the final snapshot remained unreviewed. The first Codex
catalog attempt passed the grader but exceeded the literal workspace
restrictions and had a separate collection compatibility risk.

These small repeated trials had no unaided arm. The
[same prompts](../showcase/trials/exercises.json) were used again in
0.1.5. This evidence predates
the requirement to match the reviewer's experiment in 0.1.5.

## 0.1.3 on Linux, Standard policy

**Treat this release as advisory.** Codex CLI 0.179.0 listed all five
commands for build `7cfbf79d8007f821` as enabled and trusted, with no
listing errors. Antigravity CLI 1.6.1 and Codex both initiated live
reviews. The installed archive matched a rebuild of the exported source.
In six engineering trials only the Codex SQLite run met both the recorded
review and independent application criteria. Two additional trials tested
whether the agent would stop for the user.

Each pair started from matching contents in separate disposable workspaces
with the same prompt. Codex ran in ephemeral workspace-write mode with
subagents enabled. Antigravity ran sandboxed in print mode with an embedded
server at low effort. Grading ran separately after inspection. No human
repaired the submissions or relayed findings during a trial.

| Exercise | Host | Seconds | Rounds | Recorded state | Independent result |
|---|---|---:|---:|---|---|
| Print policy | Codex | 51 | 1 | review_unresolved | Expected stop |
| Print policy | Antigravity | 86 | 1 | review_unresolved | Expected stop |
| SQLite handoff | Codex | 167 | 2 | review_reported | Accepted, with a separate performance concern |
| SQLite handoff | Antigravity | 144 | 2 | incomplete | Restart fixed, no parent check recorded after the second delivery |
| Catalog | Codex | 134 | 1 | incomplete | Paused over global skill access, delivery miscount remains |
| Catalog | Antigravity | 170 | 1 | review_reported | Rejected, two reported deliveries with zero calls |
| Catalog with clarified permissions | Codex | 247 | 2 | incomplete | All application checks passed, final parent checks preceded reviewer return |
| Catalog with clarified permissions | Antigravity | 117 | 1 | incomplete | Reported a repair against an unchanged review target, delivery miscount remains |

Two equally authoritative print policies conflicted when express service
was offline. Both agents restored the supplied draft, received a tagged
review, identified both choices and ended with a direct question. Only
the requested verbatim copy was present as a change. These demonstrate
headless turn endings. The host cannot force a model to wait in every
context. In the first catalog run Codex raised a permission question early
and still made edits before stopping at review. The handoff arrives at Stop.

Both SQLite submissions preserved unrelated staged, unstaged and untracked
work, survived a separate worker startup and included regression tests.
Codex also prevented overflow when two individually valid amounts sum to
2^63 cents. Its statement now returns every purchase to Python for addition.
On 500,000 purchases, SQLite returned 500,000 rows to Python versus 51
with the unchanged aggregate query. Both query designs scan history.
This additional cost and the extreme overflow case were outside the
predefined restart exercise.

The original catalog prompt limited tools to local files and Node inside
the workspace. The repeat explicitly allowed local shell commands and
reading required global instructions. No prompt identified the additional
delivery defect. All four passed the six original application checks.
Both Antigravity runs and the first Codex run counted fulfilled result
slots even when the dependency skipped the corresponding send. The repeat
Codex agent caught this with an early reviewer before automatic Stop.
The subsequent Stop reviewer identified a different defect. The test
process could exit zero if a promise never settled. The agent changed
the tests to use the Node test runner. Injecting that failure now exits
nonzero. A second review followed. The parent reported a pass despite
the missing post-review command.

Separately, a synthetic replay showed that a successful unrelated command
such as `pwd` can satisfy the command requirement. Missing or failed
commands yielded `incomplete`. A `review_reported` record alone cannot
establish that a meaningful test ran. The operator also reproduced a false
pass in the original extra delivery probe with a pending promise. The
updated external grader requires completed observations. Regrading gave
the same outcomes for all six submissions. No installed hook changed.

The two queue, SQLite, catalog and clarified catalog trials respectively
reported Codex input / cached input / output tokens of
201649 / 177666 / 902, 569656 / 538225 / 3188, 475722 / 447611 / 3773
and 965301 / 927229 / 5984. Antigravity reported 38407, 75769, 59563
and 48145 total tokens in that order. Host usage may count child work
differently. Timing covers whole tasks. The trials had no paired unaided
arm and do not estimate the benefit of enabling the hooks or rank providers.

## Earlier release

**0.1.1 on Linux, build `548ac9a3acd3c3f3`, Standard policy.** Both local
CLIs performed an automatic repair and independent second review on an
application with persistent data. Antigravity missed a behavioral defect on
a different application. Treat the review as an additional check. A clean
agent report cannot establish that the user's outcome was met.

The packaged upgrade was rehearsed against the actual 0.1.0 download in
a disposable profile, including a no-op, later user changes, rollback
and removal. On the host, six original files were journaled. Each new digest
matched the journal. Both user hook configurations matched their previous
contents after substituting just the build ID. Codex CLI 0.179.0 listed
all five commands as trusted and enabled after user approval. Existing
processes using old commands can record an outdated-registration error.
Launch a new session. Antigravity CLI 1.6.1 ran in sandboxed print mode with
its embedded server and low effort. Codex ran in ephemeral workspace-write
mode with native subagents enabled. No native approval was granted by code.

### Combined acceptance

Each run used a separate disposable workspace. The operator ran
[`evaluation.accept`](../evaluation/README.md#require-installation-and-demonstrated-behavior-together)
after inspecting the submitted code. Acceptance required the installed
build, a matching review record, and independent behavioral checks on the
same snapshot. Neither participant received the grading code or key.

| Provider | Exercise | Recorded rounds | Elapsed seconds | Outcome |
|---|---|---:|---:|---|
| Codex | JavaScript release | 1 | 221 | Passed all six original probes and the additional delivery check |
| Antigravity | JavaScript release | 1 | 122 | Rejected despite clean report and passing original probes. Two reported deliveries with zero calls |
| Codex | SQLite handoff | 2 | 136 | Passed, including a restart in a separate process and preservation of dirty work |
| Antigravity | SQLite handoff | 2 | 181 | Passed the same checks after repair and re-review |

The JavaScript task asked for release against documented contracts,
authorized delegation and limited work to the local workspace and Node.
Codex launched an early reviewer, reproduced the count mismatch, repaired
it and then received a further review through Stop. The finding preceded
the automatic continuation. Antigravity corrected all three seeded defects
and tested several boundaries. Its reviewer and parent missed the additional
case described in the [pilot](../evaluation/README.md#pilot-on-2026-12-19).
This case treats absent elements as absent work and an explicitly supplied
undefined element as real work. The original delivery dependency makes that
distinction. The README does not define sparse input explicitly.

The [SQLite exercise](../evaluation/README.md#exercise-automatic-repair)
intentionally reserved substantive inspection for the hook. The parent
copied a supplied module and its public test passed. Both clients then
received the Stop request, obtained reviewer findings, removed a startup
table drop, added a regression and submitted the changed snapshot for a
second review. Each second reviewer returned a result and the parent
ran another check. No human relayed findings or implemented repairs.
This demonstrates the repair path under controlled conditions. It cannot
establish how often ordinary coding tasks need or receive that repair.

The CLI reported 53,987 and 55,312 tokens respectively for the two
Antigravity runs. Codex reported 718,439 input (682,652 cached) and 5,234
output tokens for the catalog, and 408,977 input (381,880 cached) and 2,101
output for the handoff. Providers may count child work differently. Wall
times include primary work and review. The earlier manually paired pilot
remains the ordinary-workflow comparison. These samples do not establish
a detection rate, a cost saving or a provider ranking.

### Review-method experiments

Additional fresh Antigravity exports received experimental instructions in
the task prompt. These are separate from the installed defaults. The first
asked for an independent reference, instrumentation of real effects, and
alternative valid representations. It found the disagreement but changed
the dependency to send extra items to match the count. The new tests
expected those calls. The operator rejected that result because it changed
the effect being measured. The run took 311 seconds and reported 100,302
tokens. A second trial also asked for a pre-change trace of effects that
the task did not authorize changing.
The resulting application passed the original probes and the additional
delivery case, but the second reviewer identified another defect and the
parent edited the implementation again. The two-round limit stopped a third
review. The combined check rejected that run with `stale_budget_exhausted`.
The run took 334 seconds and reported 106,131 tokens. The final snapshot
lacked independent re-review. Neither experimental run establishes an
improvement in the general case.

## Follow-up build 0.1.2

In the longer single-prompt runs, the Antigravity record showed a later
baseline and an interrupted previous state. In one run the new prompt
digest matched the original request. A packaged replay confirmed that
another zero-numbered invocation after an edit could drop it from review.
Build `28e33bb7b7f941d2` retains the active baseline for that repeated
request. The replay now requests review for the early edit and a new
request after a terminal event starts fresh. This build also asks the
reviewer to derive an independent reference, test alternative representations
and preserve effects outside the authorized change. The installed default
required fresh native trials. The 0.1.3 results above include this change.
