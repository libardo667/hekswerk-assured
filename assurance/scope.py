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


def inside(base, path):
    return path != base and path.is_relative_to(base) and not path.relative_to(base).parts[0].startswith(".")


def locate(base, directory, hint):
    """Expand supported home prefixes before resolving relative tool paths."""
    for prefix in ("~/", "$HOME/", "${HOME}/"):
        if hint.startswith(prefix):
            return base / hint[len(prefix):]
    return Path(directory) / hint


def repositories(base, event):
    """Walk up to a Git marker, never down from an ancestor."""
    seen = set()
    for hint in (event.cwd, *event.targets):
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


def include(base, snap, root, git):
    rel = root.relative_to(base).as_posix()
    if rel in snap["heads"]:
        return snap
    if len(snap["heads"]) >= 12:
        raise ValueError("repository limit")
    if (".." in root.parts or not inside(base, root) or root.resolve() != root
            or not workspace.has_git(root)):
        raise ValueError("missing workspace")
    part = workspace.snapshot(root, git)
    files = snap["files"].copy()
    if len(files) + len(part["files"]) > workspace.MAX_FILES:
        raise ValueError("file limit")
    for name, value in part["files"].items():
        # A later hint for a nested checkout cannot replace an earlier baseline.
        files.setdefault(rel + "/" + name, value)
    return grouped(files, {**snap["heads"], rel: part["head"]})


def isolated(provider, root, prefs):
    # Existing opt-ins authorize these two providers only. New adapters must
    # never silently start retaining prompts or sending them to Codex.
    return provider in ("codex", "antigravity") and digest(str(root)) in prefs.get("isolated", {})


def extend(state, base, git, event, data, prefs):
    baseline = state["baseline"]
    for root in repositories(base, event):
        if any(root.is_relative_to(p) or Path(p).is_relative_to(root) for p in [data, *prefs["exclude"]]):
            continue
        if isolated(state["provider"], root, prefs):
            raise ValueError("start isolated review inside the repository")
        baseline = include(base, baseline, root, git)
    if baseline is state["baseline"]:
        return False
    state["checkouts"] = len(baseline["heads"])
    state["baseline"] = baseline
    state["initial"] = baseline["id"]
    return True


def capture(root, git, baseline=None):
    if root != Path.home().resolve():
        return workspace.snapshot(root, git)
    snap = grouped({}, {})
    started = time.monotonic()
    for rel in (baseline or {}).get("heads", {}):
        if time.monotonic() - started > 12:
            raise ValueError("snapshot time limit")
        snap = include(root, snap, root / rel, git)
    return snap
