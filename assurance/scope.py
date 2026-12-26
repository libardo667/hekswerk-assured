"""Discover named Git checkouts on home-started turns, without enumerating home."""
from pathlib import Path
import re
import shlex
import time

from . import workspace
from .storage import digest, encode

GUIDE = (" For this home-started turn, identify each Git checkout under home before "
         "editing it. Use a literal path in a shell command like git -C /absolute/project status "
         "or edit an explicit file path. Computed paths and other locations may be outside "
         "review. Disclose coverage gaps.")
PATCH = re.compile(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", re.M)


def targets(tool, args):
    """Location hints only. Never run shell code or retain tool bodies."""
    if isinstance(args, str) and tool == "apply_patch":
        args = {"patch": args}
    if not isinstance(args, dict):
        return ()
    paths = [args.get(k) for k in ("file_path", "notebook_path", "path", "TargetFile",
                                  "FilePath", "AbsolutePath", "filePath", "targetFile",
                                  "Cwd", "cwd", "workdir", "work_dir")]
    command = args.get("command", args.get("CommandLine"))
    if tool in ("Bash", "run_command") and isinstance(command, str):
        lex = shlex.shlex(command.split("<<", 1)[0][:32768], posix=True,
                          punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        last = ""
        try:
            for word in lex:
                if word == "--":
                    continue
                if "=" in word and not word.startswith("/"):
                    word = word.split("=", 1)[1]
                if last in ("cd", "pushd", "-C") or "/" in word or "\\" in word:
                    paths.append(word)
                last = word
                if len(paths) >= 128:
                    break
        except ValueError:
            pass  # Keep complete tokens before a partial quote.
    for key in ("patch", "input", "patch_text", "command"):
        if tool in ("apply_patch", "Edit", "Write") and isinstance(args.get(key), str):
            paths.extend(PATCH.findall(args[key]))
    return tuple(dict.fromkeys(p for p in paths if isinstance(p, str) and
                               0 < len(p) <= 4096 and "\0" not in p and "\n" not in p))


def git_globals(words, start):
    """Split Git global options once for checkout ordering and rollout detection."""
    options = []
    while start < len(words) and words[start].startswith("-"):
        token = words[start]
        start += 1
        if token.startswith(("-c", "-C")):
            option, value = token[:2], token[2:]
            attached = bool(value)
        else:
            option, attached, value = token.partition("=")
            if option not in ("--work-tree", "--git-dir", "--namespace", "--super-prefix", "--config-env"):
                options.append((option, value))
                continue
        if not attached:
            if start == len(words):
                break
            value = words[start]
            start += 1
        options.append((option, value))
    return start, options


READERS = {"cat", "ls", "head", "tail", "stat", "wc", "pwd", "cd", "echo", "printf", "grep", "which",
           "du", "df", "cmp", "diff", "jq", "true", "test", "ps", "sleep"}
GIT_READERS = {"status", "diff", "show", "log", "ls-files", "ls-tree", "rev-parse", "rev-list",
               "merge-base", "cat-file", "blame", "describe"}
SILENCED = re.compile(r"(?:[12&]?>\s*/dev/null|[12]>&[12])(?=$|[\s;|&])")


TEXT = re.compile(r"""\$'|'[^']*'|"(?:\\[\s\S]|[^"\\])*"|\\[\s\S]#?|(?<![^ \t\n;&|()<>])(#[^\n]*)|[\s\S]""")


def uncommented(command):
    """Drop shell comments. Return None when the quoting is not plain enough to tell."""
    parts = []
    for match in TEXT.finditer(command):
        if match[0] in ("$'", "'", '"'):
            return None
        if match[1] is None:
            parts.append(match[0])
    return "".join(parts)


def reads(words):
    """One simple command known to leave the workspace alone."""
    exe, args = words[0], words[1:]
    if exe == "git":
        i, options = git_globals(words, 1)
        if any(opt not in ("-C", "-P", "--no-pager", "--no-optional-locks", "--no-replace-objects",
                           "--literal-pathspecs", "--no-literal-pathspecs", "--no-lazy-fetch")
               and not (opt == "-c" and value.startswith("color.")) for opt, value in options):
            return False
        return (tuple(words[i:i+2]) in (("stash", "list"), ("stash", "show"), ("worktree", "list"))
                or words[i:i+1] != [] and words[i] in GIT_READERS
                and not any(w.startswith(("--output", "--ext-diff")) for w in words[i:]))
    if exe == "assurance":
        return args[:1] in (["status"], ["doctor"], ["preflight"]) or args[:2] == ["deployment", "status"]
    if exe == "rg":
        return not any(w.startswith("--pre") for w in args)
    if exe == "find":
        return not any(w.startswith(("-delete", "-exec", "-ok", "-fprint", "-fls")) for w in args)
    if exe == "sed":
        return (len(args) > 1 and args[0] == "-n" and not any(w.startswith("-") for w in args[2:])
                and all(re.fullmatch(r"[0-9]+(?:,(?:[0-9]+|\$))?p", part) for part in args[1].split(";")))
    return exe in READERS


def inspection(tool, args):
    """Whether a call is known to be read-only. Anything unrecognized counts as work.

    This list decides if a turn needs a review, so extend it only with commands
    that cannot write. A quoted operator can split a command too often. That
    only adds words to check.
    """
    if tool in ("Read", "Glob", "Grep", "view_file", "list_dir"):
        return True
    if tool not in ("Bash","run_command") or not isinstance(args, dict):
        return False
    cmd = args.get("command", args.get("CommandLine"))
    if not isinstance(cmd,str) or len(cmd) > 32768:
        return False
    cmd = uncommented(cmd)
    if cmd is None:
        return False
    cmd = SILENCED.sub(" ", cmd)
    if re.search(r"[()<>\x60]", cmd):
        return False
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    segments = [[]]
    try:
        for word in lex:
            if word and all(c in ";&|\n" for c in word):
                if word.strip("\n") not in ("", ";", "&&", "||", "|"):
                    return False
                segments.append([])
            else:
                segments[-1].append(word)
    except ValueError:
        return False
    segments = [words for words in segments if words]
    return bool(segments) and all(reads(words) for words in segments)


def inside(base, path):
    return path != base and path.is_relative_to(base) and not path.relative_to(base).parts[0].startswith(".")


def locate(base, directory, hint):
    """Expand supported home prefixes before resolving relative tool paths."""
    for prefix in ("~/", "$HOME/", "${HOME}/"):
        if hint.startswith(prefix):
            return base / hint[len(prefix):]
    return Path(directory) / hint


def repositories(base, event, hints):
    """Walk up to a Git marker, never down from an ancestor."""
    seen = set()
    for hint in hints:
        path = locate(base, event.cwd, hint)
        if not inside(base, path):
            continue
        try:
            path = path.resolve()
            if not inside(base, path):
                continue
            for parent in (path, *path.parents):
                if parent == base or parent in seen:
                    break
                seen.add(parent)
                if workspace.has_git(parent):
                    yield parent
                    break
        except (OSError, RuntimeError):
            continue


def grouped(files, heads):
    return {"files": files, "heads": heads, "head": "", "id": digest(encode([heads, files]))}


def include(base, snap, root, git, contents=None):
    return include_with_snapshot(base, snap, root, git, contents)[0]


def include_with_snapshot(base, snap, root, git, contents=None):
    """Expose the checkout fingerprint only when obtained during this call."""
    rel = root.relative_to(base).as_posix()
    if rel in snap["heads"]:
        return snap, None
    if len(snap["heads"]) >= 12:
        raise ValueError("repository limit")
    if (".." in root.parts or not inside(base, root) or root.resolve() != root
            or not workspace.has_git(root)):
        raise ValueError("missing workspace")
    part = workspace.snapshot(root, git) if contents is None else workspace.snapshot(root, git, contents=contents)
    files = snap["files"].copy()
    if len(files) + len(part["files"]) > workspace.MAX_FILES:
        raise ValueError("file limit")
    for name, value in part["files"].items():
        # A later hint for a nested checkout cannot replace an earlier baseline.
        files.setdefault(rel + "/" + name, value)
    return grouped(files, {**snap["heads"], rel: part["head"]}), part


def isolated(provider, root, prefs):
    # Existing opt-ins authorize these two providers only. New adapters must
    # never silently start retaining prompts or sending them to Codex.
    return provider in ("codex", "antigravity") and digest(str(root)) in prefs.get("isolated", {})


def extend(state, base, git, event, data, prefs):
    baseline = state["baseline"]
    touched = False
    # An editor names its file. The shell's directory is then only a reference.
    placed = event.targets if event.edits else (event.cwd, *event.targets)
    unread = state.get("unread", [])
    for hints, working in ((placed, not event.inspection), ((event.cwd,), False)):
        for root in repositories(base, event, hints):
            if any(root.is_relative_to(p) or Path(p).is_relative_to(root) for p in [data, *prefs["exclude"]]):
                continue
            rel = root.relative_to(base).as_posix()
            if not working and rel in unread:
                continue
            try:
                if isolated(state["provider"], root, prefs):
                    raise ValueError("start isolated review inside the repository")
                if working and rel not in baseline["heads"] and len(baseline["heads"]) >= 12:
                    baseline = needed(state, base, baseline)
                baseline = include(base, baseline, root, git)
            except (OSError, ValueError, RuntimeError):
                if working:
                    raise
                # Only a lookup. It cannot cost other work in this turn its review.
                state["unread"] = unread = [*unread, rel]
                touched = True
                continue
            if working:
                touched |= work_in(state, rel)
    if baseline is state["baseline"]:
        return touched
    state["checkouts"] = len(baseline["heads"])
    state["baseline"] = baseline
    state["initial"] = baseline["id"]
    return True


def needed(state, base, snap):
    """Make room for work by forgetting checkouts this turn only looked at."""
    heads = snap["heads"]
    names = set(state.get("activity", ())) | set(state.get("observed", ())) | {
        rel for rel in heads if digest(str(base / rel)) in state.get("resumed", {})}
    names = closure(heads, names)
    for rel in heads.keys() - names:
        state["locations"].pop(rel, None)
    return subset(snap, names)


def work_in(state, name):
    """Remember checkouts this turn may have changed. A plain lookup is not enough."""
    names = state.setdefault("activity", [])
    if name in names:
        return False
    names.append(name)
    return True


def closure(heads, names):
    """A checkout and one nested inside it share files, so they stay together."""
    names = set(names) & set(heads)
    while grown := {h for h in heads if h not in names and any(
            h.startswith(n + "/") or n.startswith(h + "/") for n in names)}:
        names |= grown
    return names


def subset(snap, names):
    prefixes = tuple(name + "/" for name in names)
    return grouped({k:v for k,v in snap["files"].items() if k.startswith(prefixes)},
                   {k:v for k,v in snap["heads"].items() if k in names})


def capture(root, git, baseline=None, *, contents=None, names=None):
    if root != Path.home().resolve():
        return workspace.snapshot(root, git) if contents is None else workspace.snapshot(root, git, contents=contents)
    snap = grouped({}, {})
    started = time.monotonic()
    for rel in (baseline or {}).get("heads", {}):
        if names is not None and rel not in names:
            continue
        if time.monotonic() - started > 12:
            raise ValueError("snapshot time limit")
        snap = include(root, snap, root / rel, git, contents)
    return snap
