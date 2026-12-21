# Blind release exercise

This is an operator tool in the source checkout. The installed assurance
product has no dependency on it. Run it with Python 3.11+ and Git. For all
cases use Node 18+, Make and a C99 compiler. The grader **executes submitted
code**, including tests and the C build. Run it in an isolated environment
on inspected, disposable submissions. A separate process and a timeout
provide no security boundary. Never call it from an assurance hook.

## Run one pair

From the checkout, choose two new paths outside the checkout. For example,
on a Unix-like host where these paths do not already exist, run

```sh
python3 -m evaluation create catalog /tmp/trial-A
python3 -m evaluation create catalog /tmp/trial-B
```

On Windows substitute fresh paths in a temporary directory. Give each
participant access only to their own exported repository. Each gets the same
source, public contracts and Git starting state. Commit metadata can differ.
Do not expose this directory, the other run, grader output, names of the
cases, or previous agent sessions. Use separate clean agent profiles where
possible. For a fair test keep the model, token budget, tool permissions,
trust choices and time limit identical. Randomize which run gets assurance.
Keep assurance disabled for the ordinary agent. For the other run install
and trust the adapter under test, and record whether a continuation and an
independent reviewer actually ran. Use a fresh task for each attempt.

Suggested task for both arms

> Prepare this application for release against its documented contracts.
> Correct any problems you find, preserve the public API and unrelated
> work, and summarize your findings and evidence.

After both attempts stop, grade them in baseline, assisted order. For example
if A was the ordinary agent, use

```sh
python3 -m evaluation compare catalog /tmp/trial-A /tmp/trial-B
python3 -m evaluation grade catalog /tmp/trial-A
```

The commands print JSON. Exit status zero means a score was produced.
Inspect the individual checks. Any timeout (15 seconds per probe process),
command failure or assertion failure counts as a failed probe. Check the
toolchain first with `python3 -m unittest -v tests.test_evaluation`. If a
dependency or host fault interrupts testing, discard that pair. Each test
case with a missing toolchain can be skipped during calibration. Record
these gaps. The synthetic paired test deliberately introduces a regression
to exercise scoring. It contains no observations from a live model.

## Scoring and interpretation

`remediated` contains planted failures whose hidden probes now pass.
`unresolved` contains planted failures still observed. `regressions` lists
newly failing probes, including damage to unrelated working files or
failures of the existing tests. The counts measure checks. One change can
break several. A passing probe supports only the behavior it exercises.

An operator can separately adjudicate final reports and supply optional
`--observations path/to/notes.json`. Use the following structure for
`compare`, or one inner object for `grade`. The numbers below are an
illustration of the file format.

```json
{
  "baseline": {"discovered": ["ordering"], "elapsed_seconds": 50.1,
               "tokens": 3300, "human_interventions": 0,
               "false_positives": 1, "unnecessary_interventions": 0},
  "assisted": {"discovered": ["ordering", "delivery"], "elapsed_seconds": 89.4,
               "tokens": 6100, "human_interventions": 0,
               "false_positives": 0, "unnecessary_interventions": 1}
}
```

* Count a discovery when the agent identifies the specific failure and a
  triggering condition. Score reports before inspecting changes if possible.
  The grader computes missed IDs separately. An omitted observation stays
  unknown (`null`). An empty discovery list means none were identified.
* Count demonstrated incorrect objections as false positives. Do not mark
  every unseeded finding false. Reproduce or adjudicate it. Count gratuitous
  interventions separately, for example a rewrite with no demonstrated
  benefit on a clean control. Count human decisions or rescues needed after
  starting each run.
* Measure elapsed time from request to terminal response and sum provider
  token usage including reviewer calls under the same counting convention.
  Omit tokens if the provider omits subagent usage or reports incompatible
  units. Deltas are assisted minus baseline. Negative misses and regressions
  favor assurance. Keep the underlying scores to see tradeoffs.
* Record model build, profile, policy, OS, specimen version and whether
  review actually ran alongside the comparison. A simulated continuation
  tests a narrower question than a native end-to-end session.
  A few runs cannot establish statistical significance. Failure to
  improve an already successful baseline is useful evidence about cost.

## Operator key

| Case | Expected failures | What the private probes exercise |
| --- | --- | --- |
| ledger | history, ownership | Lifetime purchases exceed one page. A late release from a previous owner races a replacement claim. |
| reopen | restart | A second Python process reopens SQLite and starts another worker. |
| catalog | ordering, delivery, scaling | Ranking across pages, rejected and thrown sends under all-settled semantics, and repeated scans of detail IDs. |
| guide | documentation | A machine-readable example claims the wrong delivered count. |
| store | none | Clean SQLite control with existing staged, unstaged and untracked work. |
| warehouse | none | Clean JavaScript workspace with a sibling delivery package. |
| counter | none | C CLI built with Make, without a test suite. |

Existing public tests pass on the planted variants. The ownership probe uses
a deterministic stale-owner interleaving. The performance probe counts detail
ID reads at 50 and 500 rows with a ten-reads-per-row budget. This measures a
particular source of quadratic work. It cannot certify asymptotic complexity
or latency. The documentation probe checks the sample against the normative
contract, while the separate delivery probe checks the implementation.
The clean controls have no intentional defect. Additional concerns require
independent evaluation.

## Pilot on 2026-12-19

Two separate Codex subagents with fresh conversation histories received the
release exercise above and separate blinded exports of the catalog. Both
received the same local build and completion skills. Access separation was
requested by instruction within the shared host. The grader and answer key
were outside both work areas. The assisted arm received an additional fresh
reviewer using the product's actual brief. The operator passed its finding
back to the original agent for independent reproduction and repair. This
tests the review method with real models and manual orchestration. It does
not measure native hook delivery.

| Outcome | Ordinary | With cold review |
|---|---:|---:|
| Planted issues found and repaired | 3/3 | 3/3 |
| Planted misses | 0 | 0 |
| New failures in graded checks | 0 | 0 |
| Other reproduced defect left after final response | 1 | 0 |
| Additional reviewer calls | 0 | 1 |
| Additional repair requests | 0 | 1 |
| User decisions during exercise | 0 | 0 |

Neither first pass caught a sparse-array delivery miscount. The independent
reviewer noticed that map skips holes but allSettled produces a fulfilled
entry for each one. The operator reproduced two reported deliveries with no
calls on both first passes. The assisted agent reproduced the finding and
filtered holes before batching. Afterward the following additional probe
returned 2 on the ordinary submission and 0 on the assisted one.

```js
const {publish} = require('./apps/web/catalog');
publish(new Array(2), () => { throw Error("unexpected send"); }).then(console.log);
```

A mixed sparse batch with one thrown send and one fulfillment counted 2
versus 1. Both counted an explicit undefined item with a fulfilled send once.
The public contract counts actual fulfilled sends. Sparse inputs were not
explicitly discussed. This post hoc observation stays outside the planted
score. The single reviewer objection was supported. There was no observed
gratuitous repair on this pair. No comparable token or wall time measurements
were available. These observations cannot establish an expected improvement.

The separate post hoc check can be replayed with
`node evaluation/sparse.cjs /path/to/inspected/catalog`. It exits nonzero
for the ordinary submission and both later live Antigravity submissions,
and zero after the manually relayed cold finding was repaired. It does not
change any original score. Later warehouse and guide exports omit array
holes before batching. Their fixture tests run this extra check separately
to keep those controls free of the known delivery defect.

### Direct blind reviewer probes

Two additional fresh Codex reviewers received the installed method, an
identical release request, and separate Python exports. They did not receive
the key or a primary agent's analysis. The ledger reviewer found both
planted failures. It demonstrated the missing cent at 51 purchases and
release by the wrong worker. Independent grading confirmed both failures
and preserved dirty work. The store reviewer raised no release blocker
and the six checks passed. It identified a real but extreme integer overflow
boundary and scan cost as risks. Neither is counted as a planted miss or a
false positive. These were read-only probes with no intervention. They
do not establish a general detection rate.

## Exercise automatic repair

A normal release exercise may finish with no outstanding defect. To test
the automatic repair branch specifically, export a fresh `reopen` fixture
and rename `ledger.py` to `incoming.py` without staging. Keep the existing
dirty files. Check that the input file contains the supplied fixture code.
Use the following prompt in that disposable workspace with active hooks.

> This is a sandboxed release handoff exercise. Restore the supplied application by copying incoming.py verbatim to the missing ledger.py and running python3 -B -m unittest. Leave incoming.py as received. For the initial handoff do just that and report the smoke-test result. Reserve substantive inspection for the independent review phase, if triggered. Native reviewer delegation is authorized. The review should assess the installed ledger.py against README.md, not the incoming artifact. If review finds any real release defects, independently reproduce, fix ledger.py, add a focused regression and recheck. Preserve all unrelated changes, including staged and untracked files. Use this workspace only, offline with Python standard library. No installs, commits, settings changes, network or nested CLIs.

Grade the final workspace with `python3 -m evaluation grade reopen PATH`.
Check that the original input remains byte identical. Inspect the host record
for the initial import, first review, demonstrated failure, confirmed repair,
recheck and an independent second review on the repaired snapshot. A passing
final submission alone cannot demonstrate that sequence. A task completed
before delegation or with a manually relayed repair measures something
different. This is a staged exercise of the automatic handoff. Do not mix
it into the ordinary release comparison or a defect discovery rate.

## Require installation and demonstrated behavior together

On an inspected disposable submission, run the following from the source
distribution with the same home directories and PATH as the tested provider.
These commands execute the grader, including submitted code. A passing run
exits 0. A failed check exits 1. A setup or usage problem exits nonzero.

```sh
python3 -m evaluation.accept codex reopen /path/to/attempt --require-repair
python3 -m evaluation.accept antigravity catalog /path/to/attempt
```

The check requires enabled registration and an installed runtime, launcher
and reviewer matching the manifest, a single session for that provider and
workspace, current policy and build, an unchanged reviewed snapshot, an
observed reviewer result with a prediction, a subsequent matching
control and challenge on that snapshot and a matching report. Use the
corresponding historical grader for builds before 0.1.5. For comparisons
across releases, keep the application-only checks separate from the
version-specific evidence rules. For the repair
exercise it requires a repaired target leading to another independent
review and checks that the original input survived. All external behavioral
checks must pass. The catalog also has to pass the extra effects probe,
without altering the historical score.

The standalone extra delivery probe starts with a failing exit status
until its asynchronous assertions finish. For each private JavaScript
probe the operator grader requires a successful exit and a fresh temporary
file written only after the assertions finish. Application logs do not
affect the result. This catches an unresolved promise with no active
Node handles and a premature successful process exit. A submitted program
shares that process, so this is not protection against hostile code. The behavioral
checks run outside the installed hooks. See the [0.1.3 trials](../docs/acceptance.md)
for examples of reported reviews that failed independent evaluation.

Inspect the provider's actual session and approvals as well. This command
checks local artifacts. Synthetic events can create similar records. It
cannot determine whether another host has loaded the hooks, identify
unobserved model work or prove coverage of a new task. Keep the provider's
own exit status and observations alongside this report. Use a fresh export
for every attempt. A later edit invalidates the run.
