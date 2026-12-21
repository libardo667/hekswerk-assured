# Does switching reviewers help?

On these two submissions, **changing the review assignment produced the
strongest findings**. Switching provider alone left the known delivery
failure undetected. A Codex reviewer given the narrower assignment found
it in Antigravity's submission and found a second issue in Codex's own
work. Both findings reproduced. There was one run per cell, with fresh
sessions and no randomization. Repetition and model variability could
also explain the differences.

## What each reviewer contributed

| Brief | Author | Reviewer | Experiment | Independent result |
|---|---|---|---|---|
| Standard | Codex | Codex | identity | A faulty last-result-per-object rule passed every submitted test. Mixed outcomes for repeated references exposed it. Candidate worked. |
| Standard | Codex | Antigravity | window | Slicing before ranking failed the proposed challenge. The submitted suite already caught it. |
| Standard | Antigravity | Codex | payload | A faulty rule ignoring a fulfilled false value passed every submitted test. The proposed challenge caught it. Candidate worked for that case. |
| Standard | Antigravity | Antigravity | mutation | In-place sorting failed the proposed challenge. The submitted suite already caught it. |
| Narrow | Codex | Codex | receipt | A fulfilled send counted as zero after the receipt proxy was revoked. Reproduced on all four JavaScript submissions. |
| Narrow | Codex | Antigravity | zero | Treating a zero page size as unbounded passed the submitted suite. Candidate returned an empty page as expected. |
| Narrow | Antigravity | Codex | deleted | Deleting the second entry left one recorded call but a reported count of two. Existing tests passed. |
| Narrow | Antigravity | Antigravity | negative | Different negative offset policies produced different pages and both passed. The contract does not specify the policy. |

All four standard reviews judged the candidates clean. For the two
narrow Codex findings, I used the submitted implementation itself as
the faulty rule. For the others I substituted the proposed alternative
in memory and ran the unchanged tests in a fresh process. For negative
offsets the observed result is descriptive. It cannot authorize a change.
That review also proposed array-valued predictions outside the installed
scalar format. The replay uses comma-separated IDs for that case.
One initial run of my negative-offset substitute recursively called
itself. I saved the original method before substitution and reran all
eight experiments. The table uses the corrected results.

In the receipt case the send returns a fulfilled promise containing a
proxy. The receipt is revoked before the caller receives the promise.
The original promise still reports fulfillment. The delivery wrapper
adopts that promise and attempts to read the receipt's then property
again. This fails and the wrapper reports rejection. With an active
receipt both counts are one. With a revoked receipt the expected count
is one and the application reports zero. The result is reproducible on
Node 22.24.0, but relevance to production receipt types is unknown.
The reviewer called it a release blocker. This trial establishes the
behavior only. The small sample and unspecified inputs do not justify
an automatic severity decision.

## Method and limitations

After the eight workflow trials I ran eight separate static review
sessions in empty disposable Git roots. I supplied the six synthetic
application files from the first catalog task, the task itself and a
brief. Each source and brief combination used byte-identical input for
both clients, with no author or past review identified in the prompt.
The standard arm used the packaged reviewer brief. After observing the
standard results I introduced a shorter alternative requiring a plausible
fault that would survive the entire existing suite, then a direct check
of the candidate by hand. Both the wording and length changed. The
alternative ran later with reversed task order. Each client had its own
defaults, user instructions and context. CLI identity does not establish
model identity. Codex used its default effort and Antigravity used low.

I ran Codex first on the Codex submission and Antigravity first on the
Antigravity submission in the standard arm. All sessions ended with an
unchanged workspace and zero hook rounds. Codex logged no tool events.
Antigravity returned one turn per request. A request to use no tools
cannot guarantee isolation. These were independent top-level clients
reviewing synthetic inputs. There was no automatic provider routing or
live handoff of a private repository. No submitted files were repaired.

For the exact input use [crossover.py](crossover.py) from the matching
source checkout with argument codex or antigravity for the author. Add
`--alternate` for the narrower assignment. The client options were

```sh
codex exec --ephemeral --no-subagents --sandbox read-only --json "$prompt"
agy --no-server --sandbox --mode plan --effort low --print-timeout 300s --output-format json --print "$prompt"
```

[Measurements](crossover.json) include prompt hashes, client durations
in seconds and host usage. Hashes include the final newline. The letters
a and b identify Codex and Antigravity submissions with the standard
brief. Letters c and d identify the same submissions with the narrower
brief. Each measurement row gives reference, observed and faulty results.
The [replay](replay.py) checks the author, reviewer, brief and experiment
against the eight original session names and assignments before running
the probes. It checks prompt hashes, experiments and test exits locally.
This catches transcription errors. It cannot authenticate the original
client or recreate model judgment.

**Design implication.** Keep cross-provider review opt-in. First give
a second reviewer a distinct job and require a demonstration that the
existing suite misses the proposed fault. On a real repository a change
of provider can change who receives the source, which permissions apply
and how much quota is consumed. A bridge would need explicit scope,
an isolated immutable input, one bounded invocation, cancellation and
evidence bound to the reviewed revision. A separate CLI result cannot
count as a native child message under 0.1.5.
