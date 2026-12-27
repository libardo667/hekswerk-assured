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
    if tool in SHELLS and isinstance(command, str):
        lex = shlex.shlex(command.split("<<", 1)[0][:32768], posix=True,
                          punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        if tool == "PowerShell":
            lex.escape = ""
        last = ""
        try:
            for word in lex:
                if tool == "PowerShell":
                    word = word.replace("\\", "/")  # Both separate folders there.
                if word == "--":
                    continue
                if "=" in word and not word.startswith("/"):
                    word = word.split("=", 1)[1]
                if last in ("cd", "pushd", "-C", "Set-Location") or "/" in word or "\\" in word:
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


SHELLS = ("Bash", "PowerShell", "run_command")
READERS = {"cat", "ls", "head", "tail", "stat", "wc", "pwd", "cd", "echo", "printf", "grep", "which",
           "du", "df", "cmp", "diff", "jq", "true", "test", "ps", "sleep"}
CMDLETS = {"get-childitem", "get-content", "get-item", "get-location", "select-string", "set-location", "test-path",
           "write-output"}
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
    return exe in READERS or exe.lower() in CMDLETS


def inspection(tool, args, reviewing=False):
    """Whether a call is known to be read-only. Anything unrecognized counts as work.

    The reviewer only checks, so what it runs in a shell is not this conversation's work.

    This list decides if a turn needs a review, so extend it only with commands
    that cannot write. A quoted operator can split a command too often. That
    only adds words to check.
    """
    if tool in ("Read", "Glob", "Grep", "view_file", "list_dir"):
        return True
    if tool not in SHELLS or not isinstance(args, dict):
        return False
    if reviewing:
        return True
    cmd = args.get("command", args.get("CommandLine"))
    if not isinstance(cmd,str) or len(cmd) > 32768:
        return False
    # Script blocks and typographic quotes can hide a command from these rules.
    if tool == "PowerShell" and re.search(r"[{}]|[^\x00-\x7f]", cmd):
        return False
    cmd = uncommented(cmd)
    if cmd is None:
        return False
    cmd = SILENCED.sub(" ", cmd)
    if re.search(r"[()<>\x60]", cmd):
        return False
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=";&|\n")
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    if tool == "PowerShell":
        lex.escape = ""  # An ordinary character there, also before a quote or separator.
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


def bundle(parts):
    """Fingerprints of separate checkouts by their name under home, or "" for a project turn."""
    content = {rel: part.get("content", part["id"]) for rel, part in parts.items()}
    return {"parts": parts, "content": digest(encode(content))}


def look(root, rel, git, contents=None):
    """One checkout on its own. A nested one is also part of the checkout around it."""
    repo = root / rel
    if rel and (".." in repo.parts or not inside(root, repo) or repo.resolve() != repo or not workspace.has_git(repo)):
        raise ValueError("missing workspace")
    return workspace.snapshot(repo, git) if contents is None else workspace.snapshot(repo, git, contents=contents)


def capture(root, git, names, contents=None):
    """Read every named checkout again, or fail as a whole. A review needs one stable target."""
    parts = {}
    started = time.monotonic()
    for rel in names:
        if time.monotonic() - started > 12:
            raise ValueError("snapshot time limit")
        parts[rel] = look(root, rel, git, contents)
    return bundle(parts)


def changes(before, after):
    """Changed paths relative to the turn's directory."""
    return sorted({f"{rel}/{path}" if rel else path for rel, part in after["parts"].items()
                   for path in workspace.changes(before["parts"][rel], part)})


def isolated(provider, root, prefs):
    # Existing opt-ins authorize these two providers only. New adapters must
    # never silently start retaining prompts or sending them to Codex.
    return provider in ("codex", "antigravity") and digest(str(root)) in prefs.get("isolated", {})


def visit(state, base, event, data, prefs, action):
    """Act on each checkout this call may change, before it runs.

    One that fails is reported after the others had their turn.
    """
    error = None
    if event.inspection:
        return
    # An editor names its file. The shell's directory is then only a reference.
    for root in repositories(base, event, event.targets if event.edits else (event.cwd, *event.targets)):
        if any(root.is_relative_to(p) or Path(p).is_relative_to(root) for p in [data, *prefs["exclude"]]):
            continue
        try:
            if isolated(state["provider"], root, prefs):
                raise ValueError("start isolated review inside the repository")
            action(root.relative_to(base).as_posix())
        except (OSError, ValueError, RuntimeError) as problem:
            error = error or problem
    if error:
        raise error


def extend(state, base, git, event, data, prefs):
    """Take a baseline of each checkout this call may change."""
    def add(rel):
        include(state, base, rel, git)
        work_in(state, rel)
    visit(state, base, event, data, prefs, add)


def include(state, base, rel, git):
    """Add a checkout to this turn's baseline once. Returns a fingerprint taken now, if any."""
    parts = state["baseline"]["parts"]
    if rel not in parts:
        if len(parts) >= 12:
            raise ValueError("repository limit")
        state["baseline"] = bundle({**parts, rel: look(base, rel, git)})
        return state["baseline"]["parts"][rel]


def work_in(state, name):
    """Remember checkouts this turn may have changed. A plain lookup is not enough."""
    if name not in state["activity"]:
        state["activity"].append(name)
