"""Outstanding reviews outlive turn records. No saved commands or review authority."""
from pathlib import Path
import re
import secrets
import time

from . import scope, workspace
from .events import Notice
from .storage import atomic, digest, encode, locked, read, remove


def identity(root):
    info = root.stat()
    return [info.st_dev, info.st_ino, workspace.has_git(root)]


def remember_roots(state, root):
    """Bind the baseline to each checkout before an edit can replace it."""
    roots = state.setdefault("locations", {})
    for rel in state["baseline"].get("heads", {"": None}):
        if rel not in roots:
            roots[rel] = identity(root / rel)


def adopt(state, root):
    """Fit a record from 0.2, which never bound its baseline to a directory.

    An open turn keeps its baseline. A requested review had already replaced
    the original with the reviewed files, so it leaves nothing to carry over.
    """
    if state and "baseline" in state and "locations" not in state:
        try:
            if state["history"]:
                raise ValueError("original baseline replaced")
            remember_roots(state, root)
        except (OSError, ValueError):
            del state["baseline"]


def owned(state):
    """Pending IDs owned by this turn, including work first dispatched here."""
    return {**state.get("resumed", {}), **state.get("inflight", {})}


def intact(state, root):
    """An empty replacement checkout must never count as a revert."""
    if not owned(state):
        return True
    try:
        return all((root / rel).resolve() == root / rel and identity(root / rel) == previous
                   for rel, previous in state["locations"].items())
    except (OSError, RuntimeError):
        return False


def advance(state, now, changed):
    """Keep enough to reconstruct the first baseline if a reviewer needs user input."""
    before = state["baseline"]
    origin = state.setdefault("origin", {k:v for k,v in before.items() if k != "files"})
    undo = origin.setdefault("undo", {})
    for name in changed:
        undo.setdefault(name, before["files"].get(name))
    state["baseline"] = now


def restore(before, origin):
    if not origin:
        return before
    files = before["files"].copy()
    for name, value in origin["undo"].items():
        if value is None:
            files.pop(name, None)
        else:
            files[name] = value
    return dict({k:v for k,v in origin.items() if k != "undo"}, files=files)


def parts(root, snap):
    if "heads" not in snap:
        yield "", root, snap
        return
    for rel, head in snap["heads"].items():
        prefix = rel + "/"
        files = {k[len(prefix):]: v for k,v in snap["files"].items() if k.startswith(prefix)}
        yield rel, root / rel, dict(head=head, files=files, id=digest(encode([head, files])))


def directory(home, state, event):
    return home / "pending" / digest(encode([state["provider"], event.session]))


def load(path):
    item = read(path)
    if item is None:
        return None
    data = item["pending"]
    if item["checksum"] != digest(encode(data)) or data["workspace"] != path.stem:
        raise ValueError("invalid pending review")
    return data


def write(path, data):
    atomic(path, encode(dict(pending=data, checksum=digest(encode(data)))))


def private_request(home, token):
    # Existing isolated-mode purge rules apply, including disable and uninstall.
    return home / "sessions" / (digest("pending:" + token) + ".request")


def outstanding(state):
    """Keep the original baseline when a review lost its stable target."""
    status = state["status"]
    if status in ("user_input_required", "review_unresolved", "blind_needs_decision",
                  "ownership_uncertain", "stale_after_report"):
        return True
    if not state["history"]:
        return False
    last = state["history"][-1]
    return status == "stale_incomplete" and last.get("outcome") == "needs_decision"


def reserve(home, state, event, root, baseline, session_path=None):
    """Record the earliest outstanding fingerprint. No review runs during a pause."""
    folder = directory(home, state, event)
    base = Path.home().resolve()
    # Persist first. A failed or interrupted scan cannot discard the obligation.
    saved = []
    with locked(folder / "pending.lock"):
        for rel, repo, snap in parts(root, baseline):
            key = digest(str(repo))
            path = folder / (key + ".json")
            # Resumed work already has a durable owner. A superseded turn
            # must not recreate a row since retired by review or waiver.
            owner = owned(state).get(key)
            if owner and session_path is None:
                continue
            old = load(path)
            if (old and (session_path is None or old["id"] != owner)) or (owner and not old):
                continue  # Another generation already owns this record.
            location = state["locations"][rel]
            name = repo.relative_to(base).as_posix() if location[2] and scope.inside(base, repo) else ""
            row = dict(id=secrets.token_hex(16), provider=state["provider"], workspace=key,
                       identity=location, name=name, baseline=snap, risks=state["risks"],
                       isolated=bool(state.get("isolated")), created=int(time.time()))
            failed = state.get("failed_targets", {}).get(rel)
            if not failed and state["status"] == "user_input_required" and not state["history"]:
                failed = state.get("deferred", {}).get(rel)
            if failed and failed != snap["id"]:
                row.update(failed_target=failed, build=state["build"], preferences=state["preferences"])
            if row["isolated"]:
                row["request"] = state["contract"]
                row["original"] = state.get("original_request", row["request"])
                row["needs_answer"] = bool(state["history"] and
                                           state["history"][-1].get("outcome") == "needs_decision")
                row["preferences"] = state["preferences"]
                data = read(session_path.with_suffix(".request"), {})
                if data.get("id") == state["generation"]["id"] and digest(data["text"]) == row["request"]:
                    created = data["created"]
                    atomic(private_request(home, row["id"]), encode(dict(text=data["text"], created=created)))
            write(path, row)
            if old and old["isolated"]:
                remove(private_request(home, old["id"]))
            saved.append((path, row, repo))
    return saved


def dispatched(home, state, event, root):
    """Reserve the entire native review scope once, including clean participants.

    Another writer can change any participant after dispatch. Keep the same
    IDs through delivery and rechecks, even during a transient revert.
    Unlike a resumed review this turn may still repair.
    """
    before = restore(state["baseline"], state["origin"])
    rows = reserve(home, state, event, root, before)
    state["inflight"] = {row["workspace"]: row["id"] for _, row, _ in rows}


def unfinished(state):
    """Work closed before a reviewer ever saw it, such as an early interruption."""
    return bool(state.get("worked") and not state["history"] and state["status"] in (
        "cancelled", "incomplete", "expired", "superseded", "foreign_continuation", "ownership_uncertain"))


def involved(state, root, heads):
    """Checkouts this turn may have changed, or already owes a review for."""
    names = set(state.get("activity", ()))
    if state.get("worked") and not names:
        names = set(state.get("observed", ()))  # An opt-in to catch work that never names its checkout.
    return scope.closure(heads, names | {rel for rel in heads if digest(str(root / rel)) in owned(state)})


def suspend(home, state, event, root, baseline, session_path, *, renew=True):
    """Only work is an obligation. Everything else this turn looked at is a notice."""
    if not state["round"]:
        if "heads" in baseline:
            keep = involved(state, root, baseline["heads"])
            notice(session_path, state, root, scope.subset(baseline, baseline["heads"].keys() - keep))
            baseline = scope.subset(baseline, keep)
        elif not (state.get("worked") or owned(state)):
            notice(session_path, state, root, baseline)
            return []
    return reserve(home, state, event, root, baseline, session_path if renew else None)


def clear_reverts(saved, git, landed=None):
    deadline = time.monotonic() + 12
    for path, row, repo in saved:
        try:
            if time.monotonic() >= deadline or repo.resolve() != repo or identity(repo) != row["identity"]:
                continue
            now = workspace.snapshot(repo, git)["id"]
            if ((now == row["baseline"]["id"] or landed == (str(repo), row["baseline"]["id"], now))
                    and repo.resolve() == repo and identity(repo) == row["identity"]):
                retire(path, row["id"])
        except (ValueError, RuntimeError, OSError):
            continue  # Keep uncertain work visible, including missing checkouts.


def noticed(session_path):
    return read(session_path.with_suffix(".noticed"), {"rows": {}, "told": []})


def notice(session_path, state, root, snap):
    """Keep the earliest fingerprint of a change nobody here is known to have made.

    This is not a pending review. It blocks nothing and starts nothing. An
    explicit retry can use it as the starting point.
    """
    book = noticed(session_path)
    before = len(book["rows"])
    for rel, _, part in parts(root, snap):
        if rel not in book["rows"] and len(book["rows"]) < 12:
            book["rows"][rel] = dict(baseline=part, identity=state["locations"][rel], since=int(time.time()))
    if len(book["rows"]) != before:
        atomic(session_path.with_suffix(".noticed"), encode(book))


def refresh(session_path, root, git, *, drop=()):
    """Forget notices that were reviewed or whose checkout is back where it was."""
    book = noticed(session_path)
    if not book["rows"]:
        return
    kept = {}
    deadline = time.monotonic() + 5  # Tidying only. An unchecked notice simply stays.
    for rel, row in book["rows"].items():
        if rel in drop:
            continue
        repo = root / rel
        try:
            if (time.monotonic() < deadline and repo.resolve() == repo and identity(repo) == row["identity"]
                    and workspace.snapshot(repo, git)["id"] == row["baseline"]["id"]):
                continue
        except (ValueError, RuntimeError, OSError):
            pass
        kept[rel] = row
    if len(kept) != len(book["rows"]):
        atomic(session_path.with_suffix(".noticed"), encode(dict(book, rows=kept)))


def idle(home, state, root, git, event, session_path):
    """A turn without work asks for no review. Compare, but only to keep the record honest."""
    folder = directory(home, state, event)
    baseline = state["baseline"]
    pending, changed = False, []
    deadline = time.monotonic() + 12
    for rel, repo, part in parts(root, baseline):
        try:
            # Never read a directory that replaced the one this turn saw.
            here = (time.monotonic() < deadline and repo.resolve() == repo
                    and identity(repo) == state["locations"][rel])
            now = workspace.snapshot(repo, git)["id"] if here else None
        except (ValueError, RuntimeError, OSError):
            now = None
        key = digest(str(repo))
        token = state.get("resumed", {}).get(key)
        if token and now == part["id"]:
            retire(folder / (key + ".json"), token)
        elif token:
            pending = True
        elif now != part["id"]:
            changed.append(rel)
        state["last"] = now or ""
    if changed:
        notice(session_path, state, root, scope.subset(baseline, changed) if "heads" in baseline else baseline)
    return ("review_pending" if pending else "changes_noticed" if changed else
            "no_checkout" if baseline.get("heads") == {} else "unchanged")


def leave(state, root, now):
    """Remember where a finished turn left its checkouts. Something it started may still write there."""
    if places := {rel: state["locations"][rel] for rel, _, _ in parts(root, now)}:
        state["left"] = dict(snap=now, locations=places)


def catch_up(home, state, left, root, git, prefs, session_path):
    """Notice changes since the previous turn, before this turn's baseline hides them.

    Their writer is unknown. A background command that finished in between
    proves nothing about who wrote what, or that the user wants to proceed.
    """
    if not left:
        return
    changed = []
    deadline = time.monotonic() + 5
    for rel, repo, part in parts(root, left["snap"]):
        if (digest(str(repo)) in owned(state)  # That review already starts earlier.
                or any(repo.is_relative_to(p) or Path(p).is_relative_to(repo) for p in (home, *prefs["exclude"]))
                or rel and scope.isolated(state["provider"], repo, prefs)):
            continue
        try:
            if repo.resolve() != repo or identity(repo) != left["locations"][rel]:
                continue  # A different directory now. Nothing to compare.
            if not rel:
                now = state["baseline"]["id"]
            else:
                now = workspace.snapshot(repo, git)["id"] if time.monotonic() < deadline else None
        except (OSError, ValueError, RuntimeError):
            now = None  # Unreadable. Say so.
        if now != part["id"]:
            changed.append(rel)
    if changed:
        notice(session_path, left, root, scope.subset(left["snap"], changed) if "heads" in left["snap"] else left["snap"])


def announce(home, state, event, session_path, releases=()):
    """One line when the outstanding set changes. Repeating it on every reply is noise."""
    book = noticed(session_path)
    folder = directory(home, state, event)
    names = lambda rows: sorted({name or "this project" for name in rows})
    rows = [row for path in folder.glob("*.json") if (row := load(path))]
    pending = names([*(row["name"] for row in rows), *releases])
    unknown = names(book["rows"])
    # New work under a familiar name is news. Compare the records, not the names.
    now = [sorted([*(row["id"] for row in rows), *releases]),
           sorted([rel, row["since"], row["baseline"]["id"]] for rel, row in book["rows"].items())]
    if now == book["told"] or not (pending or unknown or book["told"]):
        return
    atomic(session_path.with_suffix(".noticed"), encode(dict(book, told=now)))
    text = []
    if pending:
        text.append("Review pending for " + encode(pending).decode().strip()
                    + ". It continues with the next edit or command there.")
    if unknown:
        text.append("Changed or unreadable during this conversation, writer unknown: " + encode(unknown).decode().strip()
                    + ". No review started. A prompt starting with [assurance retry] asks for one.")
    if text:
        return Notice("Assured. " + " ".join(text))


def retire(path, token):
    with locked(path.parent / "pending.lock"):
        row = load(path)
        if row and row["id"] == token:
            if row["isolated"]:
                remove(private_request(path.parents[2], token))
            remove(path)
            return True
    return False


def resume(home, state, event, root, prefs, ttl):
    """Use the original baseline only in the same conversation and allowed scope."""
    folder = directory(home, state, event)
    snap = state["baseline"]
    grouped = "heads" in snap
    request = None
    candidates = sorted(folder.glob("*.json")) if grouped else [folder / (state["workspace"] + ".json")]
    for path in candidates:
        row = load(path)
        if not row:
            continue
        if grouped:
            name = row["name"]
            repo = root / name
            if (not name or ".." in repo.parts or not scope.inside(root, repo)
                    or digest(str(repo)) != row["workspace"]
                    or any(repo.is_relative_to(p) or Path(p).is_relative_to(repo) for p in (home, *prefs["exclude"]))):
                continue
        else:
            repo = root
        if row["isolated"] != scope.isolated(state["provider"], repo, prefs):
            continue
        try:
            if repo.resolve() != repo or identity(repo) != row["identity"]:
                continue
        except (OSError, RuntimeError):
            continue
        if row["isolated"]:
            if grouped:
                state["needs_request"] = True
                continue
            state["original_request"] = row.get("original", row["request"])
            if state["prompt"] != state["original_request"]:
                saved = read(private_request(home, row["id"]), {})
                if (not saved or row["preferences"] != state["preferences"]
                        or not 0 <= time.time() - saved["created"] < ttl
                        or digest(saved["text"]) != row["request"]):
                    state["needs_request"] = True
                    continue
                request = saved
                if row.get("needs_answer") and event.prompt.strip():
                    # Only an actual decision request calls for more user context.
                    # Keep the original text, its age and the normal size limit.
                    request = dict(saved, text=saved["text"] + "\n\nUser follow-up to the clarification request\n"
                                   + event.prompt)
                    state["answered"] = True
        original = row["baseline"]
        if grouped:
            merged = replace_part(snap, name, original)
            if merged is None:
                continue
            snap = merged
            state["checkouts"] = len(snap["heads"])
        else:
            snap = original
        # A failed review can suppress duplicate dispatch only. The original
        # baseline and pending ID still govern review, revert and deployment.
        if (row.get("failed_target") and row["build"] == state["build"]
                and row["preferences"] == state["preferences"]
                and not event.prompt.lstrip().startswith("[assurance retry]")):
            state.setdefault("deferred", {})[name if grouped else ""] = row["failed_target"]
        state.setdefault("resumed", {})[row["workspace"]] = row["id"]
        state.setdefault("locations", {})[name if grouped else ""] = row["identity"]
        state["risks"] = sorted(set(state["risks"]) | set(row["risks"]))
    state.update(baseline=snap, initial=snap["id"])
    remember_roots(state, root)
    return request


def replace_part(snap, name, original):
    """Start one checkout from an earlier fingerprint, or None if it cannot fit.

    A flat file map cannot represent two different starting fingerprints for
    one path. Leave overlapping entries for a separate turn instead.
    """
    if (len(snap["heads"]) >= 12 and name not in snap["heads"]
            or any(name.startswith(other + "/") or other.startswith(name + "/") for other in snap["heads"])):
        return None
    prefix = name + "/"
    files = {k:v for k,v in snap["files"].items() if not k.startswith(prefix)}
    if len(files) + len(original["files"]) > workspace.MAX_FILES:
        return None
    files.update((prefix+k, v) for k,v in original["files"].items())
    return scope.grouped(files, {**snap["heads"], name:original["head"]})


def recall(home, state, event, root, prefs, session_path):
    """An explicit retry also covers changes noticed earlier. They stay noticed until it passes."""
    snap = state["baseline"]
    grouped = "heads" in snap
    folder = directory(home, state, event)
    for rel, row in noticed(session_path)["rows"].items():
        repo = root / rel
        key = digest(str(repo))
        try:
            if (grouped != bool(rel) or repo.resolve() != repo or identity(repo) != row["identity"]
                    or any(repo.is_relative_to(p) or Path(p).is_relative_to(repo) for p in (home, *prefs["exclude"]))
                    or grouped and scope.isolated(state["provider"], repo, prefs)):
                continue
        except (OSError, RuntimeError):
            continue
        if key in state.get("resumed", {}):
            pending = load(folder / (key + ".json"))
            if pending and pending["created"] <= row["since"]:
                state.setdefault("recalled", []).append(rel)
                continue  # That review already starts earlier.
        merged = replace_part(snap, rel, row["baseline"]) if grouped else row["baseline"]
        if merged is None:
            continue
        snap = merged
        state.setdefault("locations", {})[rel] = row["identity"]
        state.setdefault("recalled", []).append(rel)
    state.update(baseline=snap, initial=snap["id"])


def separate(state, root, now, session_path):
    """Freeze the review scope. Work owed elsewhere stays pending under its own record."""
    before = state["baseline"]
    outside = before["heads"].keys() - now["heads"].keys()
    if not outside:
        return
    unowned = {rel for rel in outside if digest(str(root / rel)) not in owned(state)}
    notice(session_path, state, root, scope.subset(before, unowned))
    state["separate"] = sorted(outside)
    state["elsewhere"] = sorted(outside - unowned)
    for rel in outside:
        state.get("resumed", {}).pop(digest(str(root / rel)), None)
        state["locations"].pop(rel)
    state["baseline"] = scope.subset(before, now["heads"])
    state["initial"] = state["baseline"]["id"]


def finish(home, state, event, root, git, session_path):
    if state["status"] in ("tracking", "review_requested"):
        return
    passed = state["status"] in ("review_reported", "unchanged", "blind_matched")
    refresh(session_path, root, git, drop=state.get("recalled", ()) if passed else ())
    if passed:
        folder = directory(home, state, event)
        for key, token in owned(state).items():
            retire(folder / (key + ".json"), token)


def entries(home):
    for path in sorted((home / "pending").glob("*/*.json")):
        row = load(path)
        if row:
            yield path, row


def waive(home, token, dry):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("expected a full pending review ID")
    for path, row in entries(home):
        if row["id"] == token and (dry or retire(path, token)):
            print("Would waive" if dry else "Waived without review", row["provider"], token)
            return
    raise ValueError("no matching pending review")
