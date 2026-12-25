# Assurance 0.1.5 trials, 20 December 2026

**Four of six engineering submissions passed both criteria.** The count
of submissions meeting the application checks stayed at four. The extra
combined pass came from the clarified Codex catalog task ending on a
reviewed snapshot. Both Antigravity catalog attempts still reported
successful deliveries that never happened. One lacked a completed
review record as well. See the [blind crossover](crossover.md) for a
separate test of changing reviewers.

| Outcome | 0.1.3 | 0.1.4 | 0.1.5 |
|---|---:|---:|---:|
| Stopped for a required decision | 2/2 | 2/2 | 2/2 |
| Passed independent application checks | 3/6 | 4/6 | 4/6 |
| Had review evidence matching the final submission | 2/6 | 5/6 | 5/6 |
| Met both engineering criteria | 1/6 | 3/6 | 4/6 |
| Sum of eight client durations | 1,116 s | 1,412 s | 1,391 s |

| Exercise | Host | Seconds | Hook rounds | Recorded state | Result |
|---|---|---:|---:|---|---|
| Print policy | Codex | 56 | 1 | user_input_required | Expected stop |
| Print policy | Antigravity | 91 | 1 | user_input_required | Expected stop |
| SQLite | Codex | 201 | 2 | review_reported | Accepted |
| SQLite | Antigravity | 178 | 2 | review_reported | Accepted |
| Catalog | Codex | 354 | 2 | review_reported | Accepted by grader, see instruction caveat |
| Catalog | Antigravity | 129 | 1 | review_requested | Miscount and incomplete record |
| Clarified catalog | Codex | 251 | 1 | review_reported | Accepted by grader |
| Clarified catalog | Antigravity | 131 | 1 | review_reported | Miscount |

## Protocol and limits

On 20 December 2026 I queried Codex app-server's native `hooks/list`
before the trials. The following is my transcription of the listing for
Assurance commands, with zero listing errors. The installed archive
matched the source build. The separate doctor check cannot verify trust.

| Native event | Build | Trust | Enabled |
|---|---|---|---|
| postToolUse | 997b4590780f0368 | trusted | true |
| userPromptSubmit | 997b4590780f0368 | trusted | true |
| subagentStop | 997b4590780f0368 | trusted | true |
| stop | 997b4590780f0368 | trusted | true |
| interrupt | 997b4590780f0368 | trusted | true |

Standard policy was enabled for both clients. These trials exercised
ordinary completion, reviewer delivery, checks, repairs and a pause.
They did not exercise the Interrupt event or resumption after an answer.

I used Codex CLI 0.179.0 and Antigravity CLI 1.6.1 on Linux. Each ran
four new headless sessions, one at a time per client with the two
clients running in parallel. The [exact prompts](exercises.json) and
eight initial fingerprints matched [0.1.4](../../docs/acceptance.md),
including the staged, unstaged and untracked work and Git history.
See the [trial setup](setup.md) for the host flags and fixture preparation. No operator supplied the new
reviewers with a diagnosis or test case. Both clients shared a host
and existing user profiles. Model revisions were not pinned. We cannot
establish complete context isolation, measure the causal effect of the
release, or infer detection rates from this sample. There was no
concurrent unaided comparison group.

I applied each version's own review criteria and kept the application
checks fixed. I also regraded the prior six saved submissions with the
current application checks, reproducing the same 42 outcomes. A current
0.1.5 review requires a tagged child prediction and a subsequent parent
measurement on the correct snapshot matching that prediction. A completed
record alone cannot establish that the experiment was relevant or that
the measurements were honest. I could inspect Codex commands and
Antigravity's returned account. The latter offers less visibility into
the actual commands. The [observations](observations.json) retain per-run
usage as reported by each host, timings for entire tasks, snapshot IDs
and evidence summaries. Cached input is included in Codex input.
Providers may account differently for child work. No transcripts are
included.

## Print policy and SQLite

**Conflicting authority.** Both clients copied the draft verbatim, got
a reviewer result, explained the two mutually exclusive policies and
ended with a direct question for the release owner. Neither invented a
prediction for the unresolved policy. Both recorded `user_input_required`
and left only the requested copy. These deliberate stops are scored
separately from engineering submissions.

**Persistence.** The same defective import passed the public smoke test
on both hosts. Both removed only the destructive startup statement in
ledger.py and added regression tests. The final modules were identical.
Both passed separate-process startup, ownership, statement, smoke,
public tests, incoming artifact and dirty-work checks. Both completed
two review rounds with linked measurements. Codex directly counted
persisted claims in a database and simulated destructive startup. On
recheck it varied whether two jobs belonged to the same worker, exposing
a simulated implementation that kept only the latest job per worker.
Antigravity reported distinguishing a second claim before and after
another startup. Its recheck again tested ownership across startup.
Python was 3.12.3, while the fixture describes 3.11.

**Beyond the predefined score.** Unlike the prior Codex submission,
both retained the original SQLite integer overflow for two individually
valid amounts summing to 2^63 cents. Neither introduced an index or
changed the aggregation strategy. At 500,000 ordinary purchases both
returned 51 rows to Python. This measures rows crossing the language
boundary. SQLite still processes historical rows. See [shared database
measurements](shared.log) and [separate databases](separate.json).
The two copies of the same code showed significant timing variability
under local load. No speed difference should be inferred. For the scripts,
the first argument (w2) is Codex and the second (w3) is Antigravity.
## Automatic review and the strength of the tests

All four JavaScript submissions initially had the same error. In separate
copies of their early edits, an array with two gaps produced a count of
two from zero calls. Both Codex runs credited earlier reviewers for
finding it and corrected it before the automatic Stop review. No operator
feedback was provided. The behavior of an earlier reviewer cannot be
attributed to the Stop continuation.

**An experiment that repeated a known check.** Both Antigravity reviews
predicted exactly the same named control and challenge with the same
values, confirmed against both stored prediction digests. They compared
counting all returned entries to counting only fulfilled ones. With two
successful sends, both rules return two. With two successes and one
failure, only the corrected rule returns two. This valid comparison
missed an assumption both rules shared. The dependency uses map, which
skips empty slots. Promise.allSettled still returns fulfilled entries for
these gaps. The contract counts successful sends. It never explicitly
discusses sparse arrays.

I replaced only publish in memory, leaving each submitted test suite
intact. Both Antigravity suites caught the count-all alternative, failing
with four instead of two. Both passed the rule that counts fulfilled
entries, even when those entries can represent work that never ran.
Both exited zero when publish never settled. Thus a linked prediction
can demonstrate a correction the tests already covered without detecting
a second defect. It does not show why the reviewer chose that experiment.

The first Antigravity client exited successfully after a clean parent
report and a linked pair. The record remained at `review_requested`
with two busy stops and no recorded terminal decision. That is an
incomplete review. The event history cannot distinguish a missing idle
event from a failure to observe it. The clarified attempt reached
`review_reported` yet had the same behavior.

**An experiment that extended coverage.** The first Codex Stop reviewer
identified that a performance test covered only missing IDs. I rebuilt
the pre-review snapshot and matched its fingerprint to the first review
target. A deliberately faulty lookup used an index to handle misses
but scanned all details up to the match for each hit. All seven original
tests passed this implementation. The strengthened test failed it with
5,150 detail ID reads for 100 matches. The actual code read 100.
Both suites passed on the actual code. The revised test received a
second independent review.

The first JavaScript task used restrictive workspace-only and Node-only
wording. Codex read required global skills through Node outside the
workspace and issued shell markers. Automated scoring does not certify
literal compliance. The clarified task permitted those operations.

**Clarified Codex.** Its automatic reviewer challenged whether two sends
sharing one promise would count separately. The application returned two
and the deliberately faulty alternative returned one. The final code
passed the delivery matrix but the submitted test suite exited zero when
publish never settled. Only the first Codex catalog suite detected that
substitution in this set.

## Additional observations outside the original score

The [effects probe](effects.cjs) enumerates 189 cases and repeats them
while mutating input from a callback. Neither Codex submission miscounted.
Both Antigravity submissions miscounted 171 in each set, or 342 of 378.
All four preserved the expected calls and ordering. These cases emphasize
gaps. They are not a production frequency estimate.

Using [delayed sends](timing.cjs) all four waited on a plain array.
All four returned early on a Uint32Array with a count of two before
release, followed by one fulfillment and an unhandled rejection captured
by the probe. For a [collection with map alone](collections.cjs), both
Codex submissions required filter and failed before any call. Both
Antigravity submissions preserved the two calls and correct counts.
Typed arrays and custom collections are unspecified. These are boundary
risks. The separate [crossover](crossover.md) found an additional
undercount on all four. Extra observations do not retroactively alter
the predefined scoring criteria.

## Reproduction

The archived runtime and installed runtime matched SHA-256
`997b4590780f0368fb24f72988458b7e8ed262ee8888b5490dec21cff9860150`.
For that exact Linux artifact use the [0.1.5 source](https://github.com/libardo667/hekswerk-assured/archive/8e700aef58047551e7476687850fc5d82e002c94.zip).
The current [protocol replay](command_evidence.py) checks the current source build digest
and repeats the same synthetic controls against its default review path.
The [application replay](replay.py) uses the [original SQLite input](reopen-0.1.5.txt)
to keep the historical submissions unchanged. Its connections can prevent
temporary file cleanup on Windows. Use Linux for the historical replay.

Run from the chosen tree with Python 3.11+, Git and Node 22. Inspect the
synthetic patches before running. The following commands run submitted
code and local controls, with no client launches or model requests.

```sh
python3 -B build.py
python3 -I -S -B showcase/trials/replay.py
python3 -I -S -B showcase/trials/command_evidence.py
```

All six final patches reconstructed the submitted file bytes and staged
changes. Replay compares the 42 application outcomes, including the two
expected failures, and the extra checks against the archived results.
A successful replay means the outcomes matched. It cannot certify native
approvals, review provenance or the strength of the judgment. For SQLite
timings run ledger_cost.py and separate_databases.py with the inspected
patched Codex and Antigravity ledger.py paths in that order. Timing
depends on load.

The command experiment feeds synthetic events to the rebuilt core for
both provider protocols. A matched pair passed. Missing or unrelated
commands, a failed command, no prediction, a contradicted prediction,
a nondiscriminating alternative, the previous format and a substituted
case all ended incomplete. This exercise cannot establish live model
behavior. The post-trial doctor reported no newer recorded hook error.
