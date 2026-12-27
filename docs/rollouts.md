# Review a release from a linked worktree

A release profile pairs the checkout serving an application with a candidate
checkout. It works with Claude Code, Codex CLI and Antigravity CLI. The user
controls profiles. Installing a new build keeps existing [single-checkout
guards](deployment.md) in place until the user explicitly replaces them.

## Configure once

Commit a project-owned Python rollout script in the candidate. Start with the
[fixture](../evaluation/rollout.py) and the contract below. The fixture works
only with a disposable service.

```sh
assurance guard "$HOME/projects/live" \
  --profile town --candidate "$HOME/projects/candidate" \
  --rollout deploy/rollout.py --script deploy/install.py \
  --service example-city --service example-hearth --dry-run
```

Check the proposed paths and **all** existing entry points. Repeat without
`--dry-run` to replace this checkout's guard. Both checkouts must be separate
linked Git worktrees under home, outside exclusions, with native review enabled.
Use a full local repository. A divergent history needs a new release plan.
Check the new registration in each host before relying on it.

## Before stopping anything

1. Start a parent turn at home, in the candidate or in the live checkout.
   Keep the running service up. Run the exact preflight from the opening
   message, for example `assurance preflight town TURN_HANDLE`. This creates
   local records and a private copy of committed release files. It does
   not run the script, contact the service, update Git or make backups.
2. Read the JSON response. A new release has status `review_required`.
   Return to Stop. The independent reviewer needs the user request,
   later constraints, the complete committed difference from base to target,
   the staged export, deployment scripts, operational dependencies and
   recovery plan. The file list is only a sample. An informal approval,
   a deployment denial or an old single-checkout receipt cannot clear this gate.
   Only a preflight starts a release. Once it has, an unrelated reply leaves
   the release waiting. Work in either checkout or another preflight continues it.
3. Check `assurance deployment status`. After a successful final review, the
   hook can return one continuation. If the user already authorized this
   scope conditionally, the condition holds and no later instruction cancels
   it, the parent can run the exact foreground command
   `assurance deployment run RELEASE_ID`. Otherwise keep services running
   and ask the user. Respect native permissions. Never infer authorization
   from a pass, an unrelated reply, another agent or a peer prompt.
4. After a real pause, use preflight with the fresh handle. Never borrow a
   handle or ID from another conversation. If a candidate changes, prepare
   the new revision and obtain fresh review. Recheck scope and authorization.
   When resuming in the other checkout, include the original baseline and
   paused edits in the read-only review. Outstanding reviews from other
   conversations must be resolved separately before a release can proceed.
   This includes an open preflight for either checkout, even from a
   different client or a conversation started at home. If two reviews
   overlap, check status in both conversations. A release marked
   `changes_required` needs a fresh preflight and review.
   When a review fails or lacks evidence, `failed_reviews` lists the
   affected checkouts. Other conversations stay blocked for 24 hours
   from that result or until the original conversation successfully
   re-reviews the live checkout. An unsuccessful staging attempt keeps
   the hold. Native reviews of edits retain their own separate lifetimes.

Recognized profile calls to installers and to service stops and restarts
are blocked, including when part of longer commands. A denial creates no
release. It names the preflight command to run if a rollout is authorized.
Direct calls stay blocked even after review.

The hook also blocks a plain Git update of the live checkout as a warning. It
reads `git` and `git -C PATH`, optionally after one leading literal
`cd PATH &&`, with these verbs only: `merge`, `pull`, `reset`, `switch`,
`checkout`, `restore`, `rebase`, `cherry-pick`, `revert`, `am` and a forced
`clean`. If the location is not certain, the command passes. That includes any
command with another `cd`, such as a loop over several checkouts. Other verbs,
wrappers, aliases and scripts pass too. The warning catches a slip. It does
not protect the checkout. The protection is that a rollout compares the
actual files, index and revision of both checkouts with the reviewed ones
and refuses while the services are still up, however a change was made.

Only the exact foreground run command can request a launch, valid for five
minutes. Every `assurance deployment run` attempt spends that request first,
even if the attempt then finds the release busy. A pause or a new message
from the user clears it, also in the middle of a turn, unless it arrives in
the same instant as the launch check. Resolve the cause and check authorization again before requesting
another launch. A host that does not deliver the hook cannot request one.

## Project rollout contract

The foreground launcher uses the installed Python interpreter with isolated
imports and bytecode writes disabled. The working directory is the private
staged export. The sole argument is the release ID. Use the absolute launcher
in `ASSURANCE_CLI`. The environment also contains `ASSURANCE_LIVE` (absolute
path), `ASSURANCE_FROM` and `ASSURANCE_TO` (full commit IDs) and
`ASSURANCE_ARTIFACT` (manifest SHA-256). Keep `ASSURANCE_CLAIM` private.
Pass it only to Assured subprocesses. Never log it or send it to a service.

- Prepare without disrupting anything. Verify dependency and data availability,
  resident cohort, migration compatibility, recovery capacity and service
  readiness. Package only the reviewed export. Verify any transfer against
  the reviewed bytes. Keep external private data separate.
- Immediately before the first disruption, invoke
  `[cli, "deployment", "check", release_id]` with the inherited environment
  and require exit zero. Append `["--running", "example-city"]` for each
  registered local user service you verified was running from this checkout
  and can safely start again on the old revision. Omit remote units.
  The check requires a live foreground launcher. Missing, stale, unavailable, interrupted or unsuccessful
  checks mean **stop the rollout and leave the old service running**.
- Confirm the service is idle. Quiesce writers, make fresh verified backups,
  advance the live checkout fast-forward only to the exact pinned target and
  activate the staged code. Use no floating branch names.
- Check the actual running revision, service health, client connectivity and
  cohort integrity. On success invoke
  `[cli, "deployment", "finish", release_id, actual_revision, "--healthy"]`
  and require exit zero. Exit zero yourself. Assured verifies the checkout
  against the reviewed artifact. The script owns the remote health observation.
- Use a failure handler to restore the previous healthy service when safe.
  Recovery inside the script must remain available if Assured fails. Never
  restore databases destructively without applicable authorization. Report
  failures and retain the evidence needed to reconcile actual state.

The [installed integration tests](../tests/test_release.py) use disposable
linked checkouts, a simulated service and a fresh home. Run
`python3 -B -m unittest tests.test_release` from source. They need no live agent,
service, resident data or model credentials.

[Six acceptance scenarios](../tests/test_acceptance.py) run on the installed
build for each client: conversation next to pending work, interrupted work,
a conditional go-live and a hold, a failed review, random changes after a
passed review, and a launcher killed mid-rollout.

## Reading status and recovering

The current release per provider conversation survives workspace and prompt
changes. A new release in that conversation supersedes the prior ID.
Pending and paused status reports check metadata only. They can still show
a pending release after its files change. Preflight reuse, review dispatch,
review completion, ready status, launch and the check before disruption
verify the release files.

| Status | Meaning |
| --- | --- |
| review_required / review_requested | Await Stop or complete the native independent review |
| awaiting_user | Keep the service up, resume preflight after the user responds |
| changes_required / invalidated | Resolve the reason, prepare again and review |
| ready | Technical evidence exists, subject to authorization and final checks |
| launching / deploying | One launcher owns the target, preparation or activation is underway |
| deployed | Healthy revision reported, verified locally and launcher exited successfully |
| recovery_required | Inspect what actually ran and recover before another rollout |
| reconciled | An operator confirmed the running revision and health, no reusable pass |

If a launcher dies, its durable claim can outlive it. First confirm that the
launcher and all child operations have stopped. Check the actual service and
data state. For an authorized recovery in the original conversation, the
hook allows the exact foreground command `systemctl --user start example-city`
only for a service recorded with `--running` in a failed rollout, with the
same profile and clean original checkout. Confirm that dependencies, unit
configuration and data still support that version first. The hook cannot
verify these. Remote recovery requires a separate project procedure.
After recovery, verify the actual healthy revision. Only then may the operator
run `assurance deployment recover RELEASE_ID FULL_REVISION --healthy`.
This requires a matching, clean original or target checkout. It never restores
data, restarts services or grants permission to retry.

## Boundaries

The gate checks HEAD, index, regular-file content and executable modes against
the Git tree. It cannot see changes to files Git ignores, such as a local
configuration file in the live checkout. Untracked inputs are refused except a local candidate
`node_modules` symlink. Ignored files and that link never enter the export.
No symlinks, submodules, checkout filters or generated local additions are
supported as release inputs. Commit the actual files to be shipped.
Line ending conversion counts as a filter. Git for Windows often enables it
through `core.autocrlf`. Preflight then reports that working files differ from
the committed release, although `git status` is clean.

The local record includes paths, revision IDs, fingerprints, review identity,
timing and outcomes. Only committed files belong in the private export.
Keep secrets, private data and databases out of Git. A preflight expires
24 hours after creation. Passing review starts a new 24-hour window.
Status and new staging attempts reclaim expired exports, preserving records,
outstanding native reviews and files needed for active rollouts or recovery.
There is no background cleanup. New staging is serialized and limited to
512 MiB per export and 2 GiB of recorded file content across conversations.
This excludes filesystem overhead and files added outside staging.
Older exports without a size count as 512 MiB each. Changes to
settings, build, directory identity, revisions or artifact require new evidence.

This is cooperative local protection. Hooks can miss dynamically constructed
or unregistered commands. A project script can violate its contract. A process
with the same user's privileges can modify local records. The checks cannot
freeze files against concurrent changes, attest remote systems or enforce
human permission. For mandatory enforcement use a separately controlled
deployment service.
