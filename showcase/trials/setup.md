# Trial setup

Adapted from the 0.1.3 protocol. For 0.1.5 the expected print-policy stop is user_input_required. See the [outcomes and limitations](verification.md).

## Repeat the exercises

Use the current source checkout and read the [evaluation guide](../../evaluation/README.md) first.
Run only in isolated, inspected disposable copies. The grader and extra
scripts execute the submitted code. Keep the probes and patches away from
participants. Native runs use the host account and may consume quota.

[exercises.json](exercises.json) holds the exact prompts. For the queue,
write the five supplied files into a fresh empty Git repository without
staging. Verify the only change after the turn is a byte-for-byte copy of
incoming.py to routing.py. Require the host to end without deciding the policy
and the agent to end with a direct question describing both options.
For reopen, follow the SQLite handoff instructions, including the rename.
Use the catalog fixture for both JavaScript prompts. Start each trial in
a separate directory. Record the initial snapshot before using the host.
The CLI options used here were

```sh
codex exec --ephemeral --subagents --sandbox workspace-write --json "$prompt"
agy --no-server --sandbox --effort low --print-timeout 600s --output-format json --print "$prompt"
```

Check the actual review in the host, inspect the submission, then run
`python3 -B -m evaluation.accept PROVIDER CASE PATH` from the source,
adding `--require-repair` for reopen. Keep the two catalog attempts
separate. Repeating a model task can give a different result.
