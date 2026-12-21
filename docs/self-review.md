# Submitting existing work for cold review

You can ask for an independent review from a phone without opening the
VM terminal. For a review of this product, send a coding agent the following
request in the product workspace.

> Put the current hekswerk-assured release through its own installed hooks.
> Use a new sandboxed Codex session with an empty disposable checkout.
> Import the entire candidate after the baseline. Verify the source matches
> what I have. Give a fresh read-only reviewer the original requirements.
> Have it identify an assumption that could make the product look successful
> while it fails, and design an experiment whose result could refute that
> assumption. Wait for the final tagged result before editing.
> Reproduce the result, repair confirmed in-scope defects in
> the copy, and show what the actual host recorded. Preserve my settings
> and trust. Report any gaps and keep the original candidate recoverable.

For new edits, ordinary coding sessions already present a before and after
state to the installed hooks. An unchanged repository has no turn delta.
Asking for a review directly is useful for existing work. To exercise the
automatic Stop path as well, use the following procedure.

## Whole-release procedure

1. Run `python3 build.py --source`. Check the file list with
   `python3 -m zipfile -l dist/hekswerk-assured-source.zip`. This includes
   the build script, README, license, Git attributes, CI workflow, ignore
   file, modules, tests, docs and evaluation
   files, plus the offline tour and curated synthetic trials. Review any
   local additions in these directories before sharing.
   Check that the release source archive matches the code under review.
   Use only the files meant for review. Keep credentials, configuration
   directories and unrelated work out of the copy. Identify the installed
   runtime separately. An installed build may be reviewing a newer candidate.
2. Place the inspected source archive beside a new, empty temporary Git
   repository. No initial commit is needed. Start an ordinary trusted-hook
   Codex session in that empty repository. Allow native delegation. Keep
   sandbox and approval controls in place.
3. Have the agent extract the archive as its first action, build the CLI
   and run the offline suite in the extracted folder. For this release
   the commands are `python3 build.py` and
   `python3 -B -m unittest discover -v`. The user prompt establishes the
   baseline before the import. Starting the session after extraction
   would omit the original work from the change set.
4. Let the session reach normal completion. Use `assurance doctor` to
   distinguish a pending request, a reviewer result, a later command
   and the final reported state. Inspect the actual review and the probe
   result too. A successful turn or passing suite alone is insufficient.
   If the host records drift, identify the writer and review the new snapshot
   independently before accepting it. Check the caller and dependency independently. Compare what happened
   to what was reported, including a control where the claim should hold.
5. Review the resulting diff against the frozen input. Reproduce findings
   on that input before applying fixes to the working source. Rerun the
   discriminating cases and the suite on the combined candidate. Record
   which version did the reviewing. A self-review does not upgrade the
   user's installed runtime or transfer native trust to different commands.

This procedure uses the host account and can consume model quota. Never
start a second CLI from a lifecycle hook. Keep logs outside the checkout
and private because native event logs may contain source and tool output.
