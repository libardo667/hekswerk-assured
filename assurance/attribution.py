"""Opt-in local evidence. A native edit request can corroborate intent, never ownership."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import os
import re
import time

from . import scope, workspace
from .storage import atomic, digest, encode, locked, read

LIMIT = 2048
TTL_NS = 86400 * 10**9
JOURNAL = "edit-requests.json"


def eligible(base, root, data, prefs):
    if (not scope.inside(base, root) or ".." in root.parts or
            digest(str(root)) in prefs.get("isolated", {})):
        return False
    return not any(root.is_relative_to(p) or Path(p).is_relative_to(root)
                   for p in (data, *prefs["exclude"]))


def identity(root):
    if root.resolve() != root or not workspace.has_git(root):
        raise ValueError("missing workspace")
    info = root.stat()
    return [info.st_dev, info.st_ino]


def configure(data, prefs, path, enable, *, trace=False):
    root = path.expanduser().absolute()
    selected = prefs.setdefault("observe", {})
    # Path equality uses the platform's case rules, unlike string dictionary keys.
    aliases = [name for name in selected if Path(name) == root]
    if not enable:
        # Keep stale and replaced entries removable by their original names.
        if not aliases:
            resolved = root.resolve()
            aliases = [name for name in selected if Path(name) == resolved]
        if not aliases:
            raise ValueError("checkout is not observed")
        prefs["trace"] = [p for p in prefs.get("trace", ()) if p not in aliases]
        for key in aliases:
            del selected[key]
        return
    if not eligible(Path.home().resolve(), root, data, prefs):
        raise ValueError("choose a non-excluded, non-isolated Git checkout under home")
    if any(root != Path(p) and overlaps(root, Path(p)) for p in selected):
        raise ValueError("overlapping observed checkouts")
    current = identity(root)
    prefs["trace"] = [p for p in prefs.get("trace", ()) if p not in aliases]
    if trace:
        prefs["trace"].append(str(root))
        print("Linux tracing enabled for explicit foreground launches in participating sessions. "
              "Use only for commands you authorize. Never grant blanket launcher permission.")
    for key in aliases:
        del selected[key]
    selected[str(root)] = current
    if len(selected) > 12:
        raise ValueError("repository limit")
    print("All clients using this data directory will include this checkout on home turns. "
          "Reviews involving observed changes are read-only.")


def overlaps(root, candidate):
    return root.is_relative_to(candidate) or candidate.is_relative_to(root)


def selected(data, prefs, root, *, separate=()):
    base = Path.home().resolve()
    outside = {root / name for name in separate}
    roots = []
    for name, prior in prefs.get("observe", {}).items():
        candidate = Path(name)
        if candidate in outside or not overlaps(root, candidate) or not eligible(base, candidate, data, prefs):
            continue
        if identity(candidate) != prior:
            raise ValueError("observed checkout replaced")
        roots.append(candidate)
    return roots


def enroll(state, root, roots, git, since):
    if not roots:
        return
    state["observing_since"] = since
    # Project snapshots can cover an embedded checkout, or start within one.
    state["observed"] = [p.relative_to(root).as_posix() if p.is_relative_to(root) else "."
                         for p in roots]
    if root == Path.home().resolve():
        snap = state["baseline"]
        for candidate in roots:
            if time.time_ns() - since > 12 * 10**9:
                raise ValueError("snapshot time limit")
            snap = scope.include(root, snap, candidate, git)
        state.update(baseline=snap, initial=snap["id"], checkouts=len(snap["heads"]))


def affected(state, paths, changed_roots):
    """Match path components, including embedded Git markers and HEAD-only changes."""
    observed = {os.path.normcase(name) for name in state.get("observed", ())}
    if not observed:
        return False
    if "." in observed:
        return True
    prefixes = tuple(name + os.sep for name in observed)
    for group in (changed_roots, paths):
        for name in group:
            key = os.path.normcase(name)
            if key in observed or key.startswith(prefixes):
                return True
    return False


def intents(tool, params):
    """Use only the editor's target fields. Shell arguments can name read-only inputs."""
    if tool == "apply_patch":
        if isinstance(params, dict):
            params = next((params[k] for k in ("patch", "input", "patch_text", "command")
                           if isinstance(params.get(k), str)), "")
        if isinstance(params, str):
            return tuple((name, "") for name in scope.PATCH.findall(params))
    if not isinstance(params, dict):
        return ()
    if tool in ("Write", "Edit", "NotebookEdit", "MultiEdit"):
        name = params.get("notebook_path" if tool == "NotebookEdit" else "file_path")
        content = params.get("content") if tool == "Write" else None
    elif tool in ("write_to_file", "replace_file_content", "multi_replace_file_content", "write_file", "edit_file"):
        name = next((params[k] for k in ("TargetFile", "FilePath", "AbsolutePath", "filePath",
                                         "targetFile", "path", "file_path") if params.get(k)), None)
        content = params.get("CodeContent") if tool == "write_to_file" else None
    else:
        return ()
    if not isinstance(name, str) or not name:
        return ()
    return ((name, digest(content) if isinstance(content, str) else ""),)


@contextmanager
def journal_lock(data):
    # Different clients already hold different session locks. Neither may lose the other's row.
    deadline = time.monotonic() + 2
    with ExitStack() as stack:
        while True:
            try:
                stack.enter_context(locked(data / "edit-requests.lock"))
                break
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        yield


def filtered(data, era, now):
    journal = read(data / JOURNAL, {})
    if not journal or journal.get("era") != era:
        return [], 0
    rows = []
    dropped = journal.get("dropped", 0)
    for row in journal["rows"]:
        if not (isinstance(row, list) and len(row) == 5 and type(row[0]) is int
                and row[2] in ("claude", "codex", "antigravity")
                and all(isinstance(row[k], str) for k in (1, 3, 4))
                and re.fullmatch("[0-9a-f]{64}", row[1])
                and re.fullmatch("[0-9a-f]{32}", row[3])
                and (not row[4] or re.fullmatch("[0-9a-f]{64}|process:[0-9a-f]{12}", row[4]))):
            dropped = now
        elif row[0] >= now - TTL_NS:
            rows.append(row)
    return rows, dropped


def record(data, epoch, state, roots, event):
    """Append once per direct edit request under a short cross-session lock."""
    if not roots or not event.edits:
        return
    now = time.time_ns()
    rows = []
    for hint, expected in event.edits:
        if not hint or "\0" in hint or len(hint) > 4096:
            continue
        directory = scope.locate(Path.home(), event.cwd, event.tool_cwd)
        path = scope.locate(Path.home(), directory, hint)
        if ".." in path.parts or not any(path.is_relative_to(root) for root in roots):
            continue
        rows.append([now, digest(str(path)), state["provider"], state["generation"]["id"], expected])
    append(data, epoch, rows)


def append(data, epoch, rows):
    if not rows:
        return
    with journal_lock(data):
        if read(data / "epoch") != epoch:
            return
        old, dropped = filtered(data, epoch, time.time_ns())
        rows = old + rows
        if len(rows) > LIMIT:
            dropped = max(dropped, max(row[0] for row in rows[:-LIMIT]))
        atomic(data / JOURNAL, encode(dict(era=epoch, rows=rows[-LIMIT:], dropped=dropped)))


def describe(data, epoch, state, root, paths, contents):
    """Positions refer to the Stop sample. Emit no additional filenames or session IDs."""
    since = state["observing_since"]
    now = time.time_ns()
    rows, dropped = filtered(data, epoch, now)
    lookup = {}
    for stamp, key, provider, generation, expected in rows:
        if not since <= stamp <= now:
            continue
        who = "this turn" if generation == state["generation"]["id"] else "another turn"
        label = f"{provider} ({who})"
        if expected.startswith("process:"):
            label += " process write, session " + expected.split(":")[1]
        elif expected:
            label += " bytes match" if contents.get(key) == expected else " bytes differ or unavailable"
        lookup.setdefault(key, set()).add((generation, label))
    summary = []
    for i, path in enumerate(paths[:20], 1):
        candidates = lookup.get(digest(str(root / path)), set())
        labels = sorted(label for _, label in candidates)
        prefix = "multiple turns, " if len({g for g, _ in candidates}) > 1 else ""
        if len(labels) > 4:
            labels = labels[:4] + ["more requests"]
        summary.append(f"{i}. " + prefix + (", ".join(labels) or "unattributed"))
    return summary, dropped >= since
