"""One saved starting point per project and conversation, kept until its work needs no review.

It is written when work in the project begins and never moves. It goes away
when a review passes, when the files read as they did at the start, or when
the user dismisses it. Projects are saved, compared and cleared separately.
"""
from pathlib import Path
import re
import secrets
import time

from . import scope, workspace
from .events import Notice
from .storage import atomic, digest, encode, patiently, read, remove, session_lock


def adopt(state):
    """Fit a record from an earlier version, which could be open during the upgrade."""
    snap = state and state.get("baseline")
    if not snap or "parts" in snap:
        return
    if state["history"]:
        del state["baseline"]  # It already held the files under review, not where the work began.
        return
    parts = {"": snap}
    if "heads" in snap:
        parts = {}
        for rel, head in snap["heads"].items():
            files = {k[len(rel)+1:]: v for k, v in snap["files"].items() if k.startswith(rel + "/")}
            parts[rel] = dict(head=head, files=files, id=digest(encode([head, files])))
    state["baseline"] = scope.bundle(parts)
    if "activity" not in state:
        # 0.2 reviewed every visible change and never noted where a turn worked.
        state.update(worked=True, activity=list(parts) if "heads" in snap else [])


def directory(home, state, event):
    return home / "pending" / digest(encode([state["provider"], event.session]))


def place(home, state, event, repo):
    return directory(home, state, event) / (digest(str(repo)) + ".json")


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


def entries(home, repos=None):
    """Every pending record, or those of these repositories. A damaged one stops the caller."""
    names = None if repos is None else {digest(str(repo)) for repo in repos}
    for path in sorted((home / "pending").glob("*/*.json")):
        if names is not None and path.stem not in names:
            continue
        try:
            row = load(path)
        except (ValueError, KeyError, TypeError):
            raise ValueError("damaged pending review, see assurance status") from None
        if row:
            yield path, row


def private_request(home, token):
    # Existing isolated-mode purge rules apply, including disable and uninstall.
    return home / "sessions" / (digest("pending:" + token) + ".request")


def worked(state, *, closing=False):
    """The projects this turn may have changed. A project turn has only one."""
    if "" in state["baseline"]["parts"]:
        return [""] if state.get("worked") else []
    names = state["activity"]
    if closing and state.get("worked") and not names:
        names = state.get("observed", ())  # An opt-in to catch work that never names its checkout.
    return [rel for rel in names if rel in state["baseline"]["parts"]]


def keep(home, state, event, root, names, session_path):
    """Save where work in these projects began. Later work never moves an earlier start.

    Once per turn, so a review the user dismissed meanwhile does not come back.
    """
    saved = state.setdefault("saved", {})
    fresh = [rel for rel in names if rel not in saved]
    if not fresh or state.get("needs_request"):  # That isolated review still waits for its own request.
        return False
    base = Path.home().resolve()
    with session_lock(directory(home, state, event) / "pending", wait=True):
        earlier = [row for _, row in rows_in(directory(home, state, event)) if row["name"]]
        for rel in fresh:
            repo = root / rel
            path = place(home, state, event, repo)
            try:
                row = load(path)
            except (ValueError, KeyError, TypeError):
                # That start is lost. Save this turn's, so later work is not lost with it.
                patiently(path.replace, path.with_suffix(".damaged"))
                row = None
            if not row:
                name = rel or (repo.relative_to(base).as_posix()
                               if workspace.has_git(repo) and scope.inside(base, repo) else "")
                row = dict(id=secrets.token_hex(16), provider=state["provider"], workspace=path.stem, name=name,
                           baseline=state["baseline"]["parts"][rel], risks=state["risks"],
                           turn=state["generation"]["id"], session=session_path.name, isolated=bool(state.get("isolated")),
                           # Records whose start is known to be older. An observed checkout starts at the prompt.
                           within=[r["id"] for r in earlier if name.startswith(r["name"] + "/")
                                   and rel not in state.get("observed", ())],
                           created=int(time.time()))
                if row["isolated"]:
                    row.update(request=state["contract"], preferences=state["preferences"],
                               original=state.get("original_request", state["contract"]))
                    text = read(session_path.with_suffix(".request"), {})
                    if text.get("id") == state["generation"]["id"] and digest(text["text"]) == row["request"]:
                        atomic(private_request(home, row["id"]),
                               encode(dict(text=text["text"], created=text["created"])))
                write(path, row)
            saved[rel] = row["id"]
    return True


def beside(home, state, event, base, git, prefs, session_path):
    """Save where work in a project outside the open review begins.

    That review keeps its scope, and its evidence never waits for this.
    """
    if not state:
        return
    # A review that 0.2 left open has no parts. It ends with the upgrade and covers nothing.
    known = state.get("baseline", {}).get("parts", {}).keys() | reach(home, state, event, base, prefs).keys()

    def save(rel):
        if rel not in known:
            part = scope.bundle({rel: scope.look(base, rel, git)})
            keep(home, {**state, "baseline": part, "saved": {}}, event, base, [rel], session_path)
    scope.visit(state, base, event, home, prefs, save)


def nested(home, state, event, root, git, prefs, now):
    """Records of checkouts whose every change this review covers as part of another one.

    A changed file counts only if the review reads it as it is now and compares
    it with the same start or an earlier one. Anything else keeps the record.
    """
    rows, found = reach(home, state, event, root, prefs), {}
    for outer, part in now["parts"].items():
        if outer not in rows:
            continue
        # Its record keeps the start of the whole review. The baseline moves with every request.
        start, end = rows[outer]["baseline"]["files"], part["files"]
        for rel, row in rows.items():
            if rel in now["parts"] or not rel.startswith(outer + "/"):
                continue
            try:
                own = scope.look(root, rel, git)
            except (OSError, ValueError, RuntimeError):
                continue
            before, after = row["baseline"]["files"], own["files"]
            later = rows[outer]["id"] in row.get("within", ())
            inner = rel[len(outer) + 1:] + "/"
            if all(end.get(inner + name) == after.get(name) and (later or start.get(inner + name) == before.get(name))
                   for name in before.keys() | after.keys() if before.get(name) != after.get(name)):
                found[rel] = row["id"], own["content"]
    return found


def note(home, state, event, root, key, values):
    """Add to these projects' records without touching where their work began."""
    with session_lock(directory(home, state, event) / "pending", wait=True):
        for rel, value in values.items():
            path = place(home, state, event, root / rel)
            row = load(path)
            if row and row["id"] == state["saved"].get(rel):
                write(path, {**row, key: value})


def rows_in(folder):
    for path in folder.glob("*.json"):
        try:
            if row := load(path):
                yield path, row
        except (ValueError, KeyError, TypeError):
            continue  # Named by assurance status. The others still count.


def reach(home, state, event, root, prefs):
    """This conversation's saved projects that a turn started here may read, by name."""
    rows = {}
    for path, row in rows_in(directory(home, state, event)):
        rel = "" if path.stem == state["workspace"] else row["name"]
        repo = root / rel
        if (digest(str(repo)) != path.stem or rel and row["isolated"]
                or any(repo.is_relative_to(p) or Path(p).is_relative_to(repo) for p in (home, *prefs["exclude"]))
                or row["isolated"] != scope.isolated(state["provider"], repo, prefs)):
            continue
        rows[rel] = row
    return dict(sorted(rows.items(), key=lambda item: item[1]["created"]))


def settle(home, state, event, root, git, prefs, landed=None):
    """Clear projects that read as they did at the start. One that cannot be read stays."""
    left = []
    deadline = time.monotonic() + 12
    for rel, row in reach(home, state, event, root, prefs).items():
        try:
            if time.monotonic() < deadline and settled(root / rel, row["baseline"], scope.look(root, rel, git), landed):
                retire(place(home, state, event, root / rel), row["id"])
                continue
        except (OSError, ValueError, RuntimeError):
            pass
        left.append(rel)
    return left


def settled(repo, before, now, landed=None):
    """Nothing to review, or exactly the move a reviewed rollout made."""
    return workspace.same(before, now) or landed == (str(repo), before["id"], now["id"])


def gather(home, state, event, root, git, prefs, *, forced=(), landed=None, contents=None):
    """Compare each project this turn worked in with its own starting point.

    One that cannot be read keeps its record and costs the others nothing.
    A project already asked about waits for a change, unless the user or a
    deployment asks.
    """
    rows = reach(home, state, event, root, prefs)
    own = state["baseline"]["parts"]
    names = dict.fromkeys([*worked(state), *forced])
    if state.get("retry"):
        names |= dict.fromkeys([*rows, *own])
    before, now, clean, outcome, error = {}, {}, {}, None, None
    started = time.monotonic()

    def compare(rel):
        nonlocal outcome, error
        row = rows.get(rel)
        start = row["baseline"] if row else own.get(rel)
        if start is None:
            return
        try:
            if time.monotonic() - started > 12:
                raise ValueError("snapshot time limit")
            if len(now) >= 12:
                raise ValueError("repository limit")
            part = scope.look(root, rel, git, contents)
            if sum(len(p["files"]) for p in (*now.values(), part)) > workspace.MAX_FILES:
                raise ValueError("file limit")
        except (OSError, ValueError, RuntimeError) as problem:
            if rel in forced:
                raise  # A deployment cannot go ahead on the rest.
            if (root / rel).exists():  # A removed folder has nothing left to read.
                error = error or problem
            return
        if rel not in forced and settled(root / rel, start, part, landed):
            if workspace.same(start, part):
                clean[rel] = start, part
            else:
                outcome = "deployed"
                if row:
                    retire(place(home, state, event, root / rel), row["id"])
        elif rel not in forced and not state.get("retry") and row and row.get("asked") == part["content"]:
            outcome = "review_deferred"
        else:
            before[rel], now[rel] = start, part

    for rel in names:
        compare(rel)
    if not now:
        # Nothing moved where this turn is known to have worked. An observed
        # checkout may still hold the effect of a script that never named it.
        for rel in state.get("observed", ()):
            if rel in own and rel not in names:
                compare(rel)
    if error and not now:
        raise error
    for rel, (start, part) in clean.items():
        if now and rel in names:
            # Something may still write here while the others are under review.
            before[rel], now[rel] = start, part
        elif rel in rows:
            retire(place(home, state, event, root / rel), rows[rel]["id"])
    return scope.bundle(before), scope.bundle(now), outcome


def retire(path, token):
    with session_lock(path.parent / "pending", wait=True):
        row = load(path)
        if row and row["id"] == token:
            if row["isolated"]:
                remove(private_request(path.parents[2], token))
            remove(path)
            return True
    return False


def finish(home, state, event, root, names):
    """These projects need no review any more."""
    for rel in names:
        if token := state.get("saved", {}).get(rel):
            retire(place(home, state, event, root / rel), token)


def resume(home, state, event, root, prefs, ttl):
    """An isolated review continues from its start, with the original request it was made for."""
    row = reach(home, state, event, root, prefs).get("")
    if not row or not row["isolated"]:
        return None
    request = None
    state["original_request"] = row.get("original", row["request"])
    if state["prompt"] != state["original_request"]:
        request = read(private_request(home, row["id"]), {})
        if (not request or row["preferences"] != state["preferences"]
                or not 0 <= time.time() - request["created"] < ttl
                or digest(request["text"]) != row["request"]):
            state["needs_request"] = True
            return None
        if row.get("needs_answer") and event.prompt.strip():
            # Only an actual decision request calls for more user context.
            # Keep the original text, its age and the normal size limit.
            request = dict(request, text=request["text"] + "\n\nUser follow-up to the clarification request\n"
                           + event.prompt)
            state["answered"] = True
    state["baseline"] = scope.bundle({"": row["baseline"]})
    state.update(resumed=[""], saved={"": row["id"]})
    state["risks"] = sorted(set(state["risks"]) | set(row["risks"]))
    return request


def announce(home, state, event, releases=()):
    """One line when the outstanding set changes. Repeating it on every reply is noise.

    A removed checkout has nothing to continue. Its record only waits in case it returns.
    """
    rows = [row for _, row in rows_in(directory(home, state, event))
            if not row["name"] or (Path.home() / row["name"]).exists()]
    # New work under a familiar name is news. Compare the records, not the names.
    now = sorted([*(row["id"] for row in rows), *releases])
    if now == state.get("told", []):
        return
    state["told"] = now
    if now:
        names = sorted({*(row["name"] or "this project" for row in rows), *releases})
        return Notice("Assured. Review pending for " + encode(names).decode().strip()
                      + ". It continues with the next change there or a prompt starting with [assurance retry].")


def waive(home, token, dry):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("expected a full pending review ID")
    rows = [item for folder in sorted((home / "pending").glob("*")) for item in rows_in(folder)]
    for path, row in rows:
        if row["id"] == token and (dry or retire(path, token)):
            print("Would waive" if dry else "Waived without review", row["provider"], token)
            return
    raise ValueError("no matching pending review")
