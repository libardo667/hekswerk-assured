# Changelog

## 0.2.2 · 25 December 2026

A passing command in another checkout could clear a failed command with
the same text. All three clients now require a retry in the same resolved
working directory. Equivalent paths to that directory still count.
The comparison uses the location reported by the host.

## 0.2.1 · 25 December 2026

- Give Claude Code users a copyable permission line during activation.
  `assurance doctor` names each missing executable and explains how to
  skip an unused client or remove just its hooks.
- Expand `$HOME`, `${HOME}` and `~` before applying Codex's tool working
  directory. A checkout named that way can now trigger review from home.
- Keep command evidence attached to a resumed home review when Codex
  reports a repository as the command's working directory. A failed
  command can no longer disappear at that boundary.
- Standalone isolated review compares tracked files in bounded chunks
  even above the export limit. An omitted changed Python file makes the
  review incomplete whether or not its edit was staged. The 32 KiB
  per-file disclosure limit stays in place.

## 0.2.0 · 25 December 2026

- [Claude Code](docs/claude.md) can request a reviewer, wait for background
  agents and keep the original workspace across shell directory changes.
  `install --all` now includes Claude Code. To upgrade the original pair
  only, use `install --codex --antigravity`. Inspect hooks after upgrading.
  Keep backups private because they can include the entire settings file.
- [Turns started at home](README.md#starting-from-home) can cover multiple
  named Git checkouts without scanning the home directory. Identify each
  checkout before editing. Computed paths and unobserved tools can be missed.
- [Isolated review](docs/isolated-review.md) is an opt-in Linux path for
  Codex CLI and Antigravity CLI. It sends the request and selected source
  to Codex, separates predictions from probe design and measures Python
  behavior in disposable sandboxes. Claude Code keeps its native reviewer.
- The separate `live` command requires operator confirmation for a single
  public HTTPS observation. It cannot change a review result.

The original trial results describe 0.1.5. See the individual guides for
the evidence and limits of each new path.

## 0.1.6

Fixed Windows launcher removal and exit status propagation. Closed sample
SQLite connections explicitly. Normalized ZIP metadata and source file order.
Kept Git maintenance out of disposable fixture imports during snapshot tests.
This maintenance release adds no model trials.

## 0.1.5

The reviewer predicts how a plausible faulty alternative will behave.
The parent reports measurements for both implementations. Four of six
submissions passed application checks and all four also met the review criteria.

## 0.1.4

Required explicit expected and observed values for contrasting cases.
Four of six submissions passed application checks. Three also met the review criteria.

## 0.1.3

Recorded a check after reviewer delivery. An unrelated successful command
could qualify. Three of six submissions passed application checks. One
also met the review criteria.

[Trial comparison and limitations](showcase/README.md#what-changed-as-the-system-was-tested)
covers the repeated exercises. The review criteria changed between builds.
These counts do not estimate general detection rates.
