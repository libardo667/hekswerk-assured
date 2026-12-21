# From a second look to a test that can disagree

A coding agent reports two successful deliveries. Its tests pass. A fresh
reviewer agrees. **The send function ran zero times.** This happened in a
synthetic catalog exercise. The gap between those observations explains
why hekswerk-assured exists.

[Download the ZIP](https://github.com/libardo667/hekswerk-assured/archive/refs/heads/main.zip)
and open `START-HERE.html` after extraction to run a small version of that
experiment in your browser. The rest of this tour works directly on GitHub.

## Three ideas that grew together

**Keep the original task alive.** In the personal setup, global instructions
and skills guide the agent while it works. They ask it to find the authoritative
source, trace a change through every consumer, return from a detour to the
original failing example, and check the whole request before handing it back.
Removing a feature means looking for the policy in defaults, instructions
and recovery paths, too. Each of these judgments depends on the model.

**Give the reviewer a different starting point.** The earlier
[review-scheduler](https://github.com/libardo667/review-scheduler) used
a separate clone and asked a reviewer to reconstruct the problem from
primary evidence. Here the reviewer sees a working tree so it can examine
uncommitted work. The parent should share the request, constraints and
locations, withholding its diagnosis. A fresh conversation can reduce
anchoring. A shared workspace still exposes context and concurrent edits.

**Make evidence part of the turn.** The retired Codex completion hook
asked the author for a structured audit. An author can document the same
mistake twice. Assurance asks a second agent to predict a difference
between a correct implementation and a plausible faulty one, then asks
the parent to measure both. Native lifecycle events connect those
reports to a specific version of the work.

## What is actually registered

The [Codex profile](profiles/codex.hooks.json) and
[Antigravity profile](profiles/antigravity.hooks.json) reproduce the
inspected user registrations for build `997b4590780f0368`. Paths under
`/example` stand in for local absolute paths. **Do not install these files.**
Use the [installer](../README.md#install) to merge the product into your
own profile and keep native trust decisions with you.

| Point in a turn | Codex CLI | Antigravity CLI |
|---|---|---|
| Capture a baseline | UserPromptSubmit | PreInvocation at invocationNum 0. Later model calls skip this step |
| Ask the parent to continue | Stop returns block and a reason | Stop returns continue on an idle NO_TOOL_CALL. A busy stop can leave a request pending |
| Ask for a cold reviewer | [TOML role](profiles/hekswerk_reviewer.toml), fresh context when available | [Markdown role](profiles/hekswerk_reviewer.md), inherited workspace, requests read_file and send_message only |
| Observe a reviewer | SubagentStop with a tagged result | PostToolUse for a tagged final send_message to the root. invoke_subagent only shows a launch |
| Observe parent evidence | PostToolUse matching Bash | PostToolUse for run_command |
| End early | Interrupt disarms the turn | Cancellation flags and ineligible terminal reasons close the attempt |

These are separate adapters. Neither hook starts a model on its own.
The installer supplies the Assurance commands and reviewer definitions.
The following pieces belong to the personal setup and stay outside the runtime.

| Personal component | Role today |
|---|---|
| Codex global agreement | Calls for whole-feature work, semantic removal and a completion audit |
| ask-for-source | Locate authoritative material and ask when its identity is genuinely unclear |
| no-shortcuts | Trace dependencies and test behavior that existing checks might skip |
| build-whole-feature | Bring prerequisite fixes back to the user's original path |
| completion-audit | Compare the requested outcome with evidence before handoff |
| [Former Codex Stop command](profiles/retired_codex_stop.py) | Unregistered. Returns an empty result for cached sessions |
| [Antigravity recovery hook](profiles/post_compaction_guard.py) | Separate PreInvocation handler. Reads a local transcript and restores scope guidance after a new checkpoint. [Tests](profiles/test_post_compaction_guard.py) use disposable data |

### A retirement bug in the hooks themselves

The Antigravity copy of completion-audit still described the retired
Codex receipt requirement. No such command appeared in either registry.
The recovery hook embedded the entire skill in a system message after
compaction. Checking the registry alone missed the live instruction.

With a disposable transcript, an ordinary step emitted nothing. A checkpoint
restored the stale rule, a repeat stayed quiet and the next checkpoint restored
it again. After archiving the obsolete files and removing the rule, the
same probe restored all three recovery skills without requesting a receipt.
This was a test of the registered script's output. It does not show how a
particular model interpreted it. The portable product never reads transcripts
to restore skills. Personal instructions, transcripts, trust records and
machine paths are left out of this export.

## Follow one changed turn

```mermaid
flowchart TD
    A[Codex or Antigravity] --> B[Normalize native event]
    B --> C[Record baseline outside the project]
    C --> D{Eligible completion with changes?}
    D -->|No| E[No new review]
    D -->|Yes| F[Request a bounded continuation]
    F --> G[Parent delegates a fresh review]
    G --> H[Lead predicts control and challenge]
    H --> I[Parent reproduces, repairs and measures]
    I --> J{Evidence matches final snapshot?}
    J -->|No| K[Correction if eligible, otherwise incomplete]
    J -->|Yes| L[Record reported outcome]
    L -->|Repair and budget left| F
```

[Adapters](../assurance/events.py) feed the [lifecycle](../assurance/lifecycle.py).
The [workspace code](../assurance/workspace.py) considers HEAD, staged,
unstaged and untracked changes. A snapshot identifies content without
settling authorship. The [policy](../assurance/policy.py) frames the
investigation. The [evidence checker](../assurance/evidence.py) matches
a digest of the reviewer's predictions to the parent's reported
measurements. The [installer](../assurance/installation.py) handles
configuration and rollback separately.

Standard allows two review rounds and at most one evidence correction
per round. A genuine user decision should end the turn with a direct
question. The executable honors recognized pause and cancellation signals.
The model must recognize the need to ask. No hook grants permissions or
guarantees that a reviewer, shell command or final answer is trustworthy.

## What changed as the system was tested

| Build | What a successful review record required | Application checks passed | Both checks and review passed |
|---|---|---:|---:|
| 0.1.3 | A reported check after reviewer delivery. Even an unrelated successful command could qualify | 3/6 | 1/6 |
| 0.1.4 | Explicit expected and observed values for contrasting cases | 4/6 | 3/6 |
| 0.1.5 | A prior reviewer prediction linked to the parent's measurements of the candidate and a faulty alternative | 4/6 | 4/6 |

Both clients also stopped for a required decision in each build. These
are small repeated exercises with changing review criteria. The last
increase came from review coverage. Application performance on the
six exercises stayed level. [Earlier results](../docs/acceptance.md)
and [0.1.5 observations and replay](trials/verification.md) include failures.

In the delivery example, JavaScript's map skipped holes in an array.
Promise.allSettled still produced a fulfilled entry for each hole.
The submitted code counted those entries. Measuring real sends exposed
the difference. In another exercise a reviewer strengthened a performance
test so it caught a lookup that read 5,150 IDs where 100 sufficed.

**The next question is how to break a shared assumption.** In
[eight additional blind reviews](trials/crossover.md), switching clients
alone missed the delivery defect. A narrower assignment asked for a
fault that would survive the entire submitted suite. A Codex reviewer
then found the miscount and a second receipt-handling issue. One run per
combination cannot isolate the cause. Automatic cross-provider routing
remains unimplemented. Sending code to another provider would require a
deliberate decision about access, cost and scope.

[Installation and policies](../README.md) · [Evidence format](../docs/design.md) ·
[Try new fixtures](../evaluation/README.md) · [Review this project](../docs/self-review.md)
