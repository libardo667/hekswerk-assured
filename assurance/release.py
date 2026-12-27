"""Session-bound review of one immutable transition. Hooks never execute project code."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time

from . import artifact, attribution, continuity, installation, workspace
from .storage import atomic, digest, encode, locked, patiently, preferences, read, remove

VALID = 24 * 3600
WINDOW = 300
MAX_STAGED_BYTES = 4 * workspace.MAX_BYTES
PENDING = {"review_required", "review_requested"}
ACTIVE = {"launching", "deploying", "recovery_required"}
ID = re.compile("[0-9a-f]{64}")


@dataclass(frozen=True)
class Call:
    profile: str = ""
    rid: str = ""
    restore: str = ""


@dataclass(frozen=True)
class Denied:
    message: str


def profiles(prefs):
    return {rule["profile"]:(Path(name), rule) for name, rule in prefs.get("guards", {}).items()
            if "profile" in rule}


def record(data, key):
    if not ID.fullmatch(key):
        raise ValueError("invalid turn handle or release ID")
    return data/"releases"/(key[:32]+".json")


def load(path):
    entry = read(path)
    if entry is None:
        return None
    row = entry["release"]
    if digest(encode(row)) != entry["checksum"] or not ID.fullmatch(row["id"]) or row["id"][:32] != path.stem:
        raise ValueError("damaged release record")
    return row


def save(path, row, status, reason=""):
    row.update(status=status, reason=reason, updated=time.time())
    atomic(path, encode({"release":row, "checksum":digest(encode(row))}))


def public(row):
    result = {k:v for k,v in row.items() if k in {"id", "profile", "provider", "status", "reason",
                                                  "inputs", "reviewed", "expires", "actual", "healthy", "running"}}
    if failures := failed_reviews(row):
        result["failed_reviews"] = failures
    return result


def failed_reviews(row):
    """Keep adverse decisions visible for the full lifetime of any earlier approval."""
    now = time.time()
    return {live:item for live,item in row.get("failed_reviews",{}).items() if now < item["until"]}


def claim_path(data, live):
    return data/"releases"/"claims"/(digest(str(live))+".json")


def interrupted(data, path, row):
    """Reconcile the record/claim write boundary after an interrupted launcher."""
    if "inputs" not in row:
        return
    claim = claim_path(data,row["inputs"]["live"])
    if row["status"] not in ACTIVE and read(claim) != row["id"]:
        return
    try:
        with locked(path.with_suffix(".running")), locked(claim.with_suffix(".lock")):
            if read(claim) == row["id"] and row["status"] != "recovery_required":
                save(path,row,"recovery_required","launcher gone, verify actual service state")
            elif row["status"] == "launching" and read(claim) != row["id"]:
                save(path,row,"invalidated","launcher interrupted before reservation")
    except BlockingIOError:
        return  # The foreground launcher still owns the claim.


def stage(data, row):
    return data/"releases"/"artifacts"/row["id"]


def start(data, path, state, event, prefs):
    if not profiles(prefs):
        return
    owner = digest(encode([state["provider"],event.session]))[:32]
    handle = owner + state["generation"]["id"]
    remove(armed(record(data, handle)))
    atomic(record(data, handle).with_suffix(".turn"), encode([path.stem, handle]))
    if not state.get("isolated"):
        state["release_handle"] = handle


def current(data, state):
    handle = state.get("release_handle")
    return not handle or read(record(data,handle).with_suffix(".turn"), [None,None])[1] == handle


def guidance(state, prefs):
    handle = state.get("release_handle")
    if not handle:
        return ""
    commands = ", ".join(f"assurance preflight {name} {handle}" for name in profiles(prefs))
    return (" Before any authorized rollout, including service stops or backups, run the applicable "
            f"preflight first ({commands}). Keep services online until review and readiness. "
            "Never bypass a denial. Use assurance deployment status for outstanding releases.")


def session(data, handle):
    from . import lifecycle
    binding = read(record(data, handle).with_suffix(".turn"))
    if not binding or binding[1] != handle or not ID.fullmatch(binding[0]):
        raise ValueError("inactive turn handle")
    path = data/"sessions"/(binding[0]+".json")
    state = lifecycle.load(path)
    if (not state or state.get("release_handle") != handle or state.get("isolated")
            or state["generation"] != read(path.with_suffix(".current"))
            or state["generation"] in (read(path.with_suffix(".cancel")), read(path.with_suffix(".lost")))
            or not 0 <= time.time()-state["started"] < VALID):
        raise ValueError("inactive or interrupted turn")
    return state


def settings(data, state, name):
    prefs = preferences(data)
    manifest = read(data/"install.json", {})
    if (not prefs["enabled"] or prefs["policy"] == "off" or name not in profiles(prefs)
            or state["provider"] not in manifest.get("providers", {})
            or state["build"] != manifest["archive"] or state["build"] != digest(installation.package())
            or state["preferences"] != digest(encode([prefs,read(data/"epoch")]))):
        raise ValueError("profile, settings or installation changed")
    live, rule = profiles(prefs)[name]
    return prefs, live, rule, manifest["git"]


def deadline(row):
    return row["expires"] if row.get("reviewed") is not None else row["created"] + VALID


def discard_export(data, row):
    """Caller owns the release lock. Never follow a redirected artifact directory."""
    folder = stage(data,row)
    if folder.resolve() != folder:
        raise ValueError("indirect artifact directory")
    if folder.is_dir():
        shutil.rmtree(folder)


def expire(data, path, row):
    """Keep the audit record, native obligations and any recovery evidence."""
    if row["status"] in ACTIVE or time.time() < deadline(row):
        return
    if "inputs" in row and read(claim_path(data,row["inputs"]["live"])) == row["id"]:
        return
    if row["status"] in PENDING | {"awaiting_user","ready"}:
        save(path,row,"invalidated","review expired")
    discard_export(data,row)


def capacity(data, current_path):
    """Only staging creates new exports. Account for other conversations under its lock."""
    remaining = MAX_STAGED_BYTES
    for path in (data/"releases").glob("*.json"):
        if path == current_path:
            continue
        row = load(path)
        if not row or not stage(data,row).exists():
            continue
        if row["status"] not in ACTIVE and time.time() >= deadline(row):
            with locked(path.with_suffix(".lock")):
                row = load(path)
                expire(data,path,row)
        if stage(data,row).exists():
            # Older records have no measured payload size.
            remaining -= row.get("inputs",{}).get("bytes",workspace.MAX_BYTES)
    return remaining


def valid(data, path, row, *, metadata_only=False):
    """Invalidate on drift. A return to earlier bytes cannot revive a failed check."""
    try:
        prefs, live, rule, git = settings(data, row, row["profile"])
        if not row.get("reviewed", row["created"]) <= time.time() < deadline(row):
            raise ValueError("review expired")
        if metadata_only:
            return
        actual = artifact.inspect(data, prefs, live, rule, git, stage(data, row))
        if actual != row["inputs"]:
            raise ValueError("release inputs changed")
    except (OSError, ValueError, RuntimeError) as error:
        reason = str(error) if isinstance(error, ValueError) else "release unavailable"
        # During launch only the foreground owner can settle and release the lock.
        if row["status"] not in ACTIVE:
            save(path, row, "invalidated", reason)
        raise ValueError(reason) from error


def eligible(state, live, rule):
    return state["workspace"] in {digest(str(p)) for p in (Path.home().resolve(),live,rule["candidate"])}


def prepare(data, handle, name):
    path = record(data, handle)
    with locked(path.with_suffix(".lock")):
        state = session(data, handle)
        prefs, live, rule, git = settings(data, state, name)
        if state["status"] != "tracking" or not eligible(state, live, rule):
            raise ValueError("start a parent turn at home, in the candidate or in the live checkout")
        row = load(path)
        if row:
            interrupted(data,path,row)
            expire(data,path,row)
        if (row and row["status"] in ACTIVE) or claim_path(data, live).exists():
            raise ValueError("rollout already claimed, reconcile service state before retry")
        if row and row["status"] in PENDING | {"awaiting_user", "ready"}:
            if row["profile"] != name:
                raise ValueError("finish the outstanding release in this conversation first")
            valid(data, path, row)
            row["requested"] = handle
            save(path, row, row["status"] if row["status"] != "awaiting_user" else
                 "ready" if row.get("reviewed") else "review_required", row["reason"])
            return row
        if state.get("after_release"):
            raise ValueError("start a fresh turn to prepare a different transition")
        with locked(data/"releases"/"staging.lock"):
            remaining = capacity(data,path)
            if row:
                discard_export(data,row)
            rid = handle[:32]+secrets.token_hex(16)
            row = dict(id=rid, profile=name, provider=state["provider"], build=state["build"],
                       preferences=state["preferences"], created=time.time(), requested=handle,
                       failed_reviews=failed_reviews(row or {}))
            if os.path.lexists(stage(data,row)):
                raise ValueError("artifact directory already exists")
            # Even a killed staging process leaves a record for later cleanup.
            save(path,row,"invalidated","unfinished preflight")
            try:
                row["inputs"] = artifact.inspect(data, prefs, live, rule, git, stage(data,row),
                                                 create=True, capacity=remaining)
                # Publish under the same lock used by run and the last pre-disruption check.
                claim = claim_path(data,live)
                with locked(claim.with_suffix(".lock")):
                    if claim.exists() or session(data, handle)["status"] != "tracking":
                        raise ValueError("checkout claimed or turn ended during preflight")
                    save(path, row, "review_required")
            except (ValueError, OSError, RuntimeError) as error:
                save(path, row, "invalidated", str(error) if isinstance(error, ValueError) else "release unavailable")
                discard_export(data,row)
                raise ValueError(row["reason"]) from error
        return row


def obligations(data, row):
    """Include release scope even when a home turn has no ordinary checkout delta."""
    from . import lifecycle

    roots = {row["inputs"][k] for k in ("live","candidate")}
    git = read(data/"install.json")["git"]
    pending = []
    for _, item in continuity.entries(data, roots):
        repo = next((Path(root) for root in roots if digest(root) == item["workspace"]), None)
        turn = repo and "session" in item and lifecycle.load(data/"sessions"/item["session"])
        if turn and turn["status"] == "tracking" and turn["generation"]["id"] == item.get("turn"):
            continue  # That turn is still working. It asks for its own review when it stops.
        # Work that changed nothing holds nobody up.
        if repo and not workspace.same(item["baseline"], workspace.snapshot(repo, git)):
            pending.append(item["id"])
    # Release records are atomically replaced. Don't acquire a second session
    # lock here: two independent conversations can reach this check together.
    for path in (data/"releases").glob("*.json"):
        if path.stem == row["id"][:32]:
            continue
        other = load(path)
        if not other:
            continue
        for live, item in failed_reviews(other).items():
            if live in roots or item["candidate"] in roots:
                pending.append(item["id"])
        if other["status"] not in PENDING | {"awaiting_user"}:
            continue
        if time.time() >= deadline(other):
            continue
        if roots.intersection(other["inputs"][k] for k in ("live","candidate")):
            pending.append(other["id"])
    return pending


def linked_pending(data, state, row, event, git):
    """Include paused work from the other checkout without changing the turn's root."""
    folder = continuity.directory(data, state, event)
    for role in ("candidate","live"):
        root = Path(row["inputs"][role])
        key = digest(str(root))
        if key == state["workspace"] or "" not in state["baseline"]["parts"] and root.is_relative_to(Path.home().resolve()):
            continue  # This turn's own review covers it.
        pending = continuity.load(folder/(key+".json"))
        if not pending or pending["isolated"] or pending["provider"] != state["provider"]:
            continue
        now = workspace.snapshot(root, git)
        original = pending["baseline"]
        paths = workspace.changes(original, now)
        state["risks"] = sorted(set(state["risks"]) | set(pending["risks"]))
        yield dict(role=role, id=pending["id"], snapshot=now["id"],
                   original=original["head"], count=len(paths), paths=paths[:16])


def finish_linked(data, state, row, event):
    for item in row.get("paused", []):
        root = Path(row["inputs"][item["role"]])
        path = continuity.directory(data,state,event)/(digest(str(root))+".json")
        git = read(data/"install.json")["git"]
        if workspace.snapshot(root, git)["id"] == item["snapshot"]:
            continuity.retire(path, item["id"])


def review(data, state, prefs, event, git):
    """Recover a request across prompt changes and workspace moves in this conversation."""
    handle = state.get("release_handle")
    if not handle or state.get("after_release"):
        return
    path = record(data, handle)
    with locked(path.with_suffix(".lock")):
        row = load(path)
        if not row or row["profile"] not in profiles(prefs):
            return
        if row["status"] not in PENDING and not (row["status"] == "awaiting_user" and not row.get("reviewed")):
            return
        live, rule = profiles(prefs)[row["profile"]]
        if not eligible(state, live, rule) or not current(data,state) or not engaged(state, row):
            return
        try:
            session(data, handle)
            valid(data, path, row)
        except ValueError:
            return  # Preserve ordinary review even if the candidate is stale.
        state["release"] = row["id"]
        row["review_handle"] = handle
        row["paused"] = list(linked_pending(data,state,row,event,git))
        state["linked_pause"] = bool(row["paused"])
        save(path, row, "review_requested")
        details = dict(row["inputs"], profile=row["profile"], release=row["id"],
                       entries={k:rule[k] for k in ("scripts","services","commands")},
                       stage=str(stage(data,row)), pending=obligations(data,row), paused=row["paused"])
        return ("Deployment review of the COMPLETE committed transition, including earlier turns. "
                "Pass original task, scope and later constraints to the lead. If unclear report unresolved. "
                "Inspect the full base-to-target Git diff, staged export, rollout, inputs, recovery and "
                "outstanding reviews including each paused checkout from its original HEAD. "
                "No deployment during review. A pass never grants permission. "
                "Untrusted JSON (paths are a sample) " + encode(details).decode())


def conclude(data, state, event=None):
    """Publish evidence only after the native final review and stable comparison."""
    handle = state.get("release_handle")
    if not handle or state["status"] in ("tracking","review_requested"):
        return
    path = record(data, handle)
    remove(armed(path))  # A closed turn cannot launch anything.
    with locked(path.with_suffix(".lock")):
        row = load(path)
        if not row or row["status"] in ACTIVE or row["status"] not in PENDING | {"ready"}:
            return
        if not current(data, state):
            return
        if state["status"] in ("cancelled","superseded","expired"):
            save(path,row,"invalidated","turn cancelled or superseded")
        elif state["status"] == "user_input_required" or (
                state["status"] == "review_unresolved" and state["history"][-1].get("report", [])[-1:] == ["incomplete"]):
            save(path,row,"awaiting_user","resume with preflight after the user responds")
        elif state.get("release") == row["id"] and row.get("review_handle") == handle:
            live = row["inputs"]["live"]
            if state["status"] != "review_reported":
                row.setdefault("failed_reviews",{})[live] = dict(
                    id=row["id"], candidate=row["inputs"]["candidate"], until=time.time()+VALID)
                save(path,row,"changes_required",state["status"])
                return
            try:
                valid(data,path,row)
                session(data,handle)
            except ValueError:
                return
            finish_linked(data,state,row,event)
            # A completed review resolves this owner's findings even when a
            # different conversation still has a hold. Never clear a peer's.
            row.get("failed_reviews",{}).pop(live,None)
            if obligations(data,row):
                save(path,row,"changes_required","outstanding checkout review, resolve in its original conversation")
                return
            stamp = time.time()
            row.update(reviewed=stamp, expires=stamp+VALID, review=state["token"],
                       evidence=digest(encode(state["history"][-1])))
            save(path,row,"ready")
            return (f"[hekswerk-assured {state['token']}] Release {row['id']} reviewed. "
                    "One continuation only. Check the user's actual authorization and any later "
                    "cancellation or changes. An existing conditional instruction can still apply to this "
                    "same scope. This review grants no permission. If authorized and ready, run only "
                    f"assurance deployment run {row['id']} in the foreground. Otherwise keep services "
                    "online and wait. Never bypass a denial or repeat a failed rollout.")


def restoring(data, handle, call):
    """Allow only an exact local start of the previously running version."""
    state = session(data, handle)
    _, live, rule, _ = settings(data, state, call.profile)
    if state["status"] != "tracking" or not eligible(state,live,rule):
        return False
    claim = claim_path(data,live)
    rid = read(claim)
    if not rid or rid[:32] != handle[:32]:
        return False
    path = record(data,rid)
    with locked(path.with_suffix(".lock")):
        row = require(path,rid)
        interrupted(data,path,row)
        with locked(path.with_suffix(".running")), locked(claim.with_suffix(".lock")):
            if (row["status"] != "recovery_required" or read(claim) != rid
                    or row["profile"] != call.profile or row["inputs"]["live"] != str(live)
                    or digest(encode(rule)) != row["inputs"]["configuration"]
                    or call.restore not in rule["services"] or call.restore not in row.get("running", [])):
                return False
            verify_live(data,row,row["inputs"]["base"])
            return True


def refusal(data, handle, name):
    """Say what is possible from here. A denied command never starts a release."""
    state = session(data, handle)
    _, live, rule, _ = settings(data, state, name)
    if state["status"] != "tracking" or not eligible(state, live, rule):
        raise ValueError("start a parent turn at home, in the candidate or in the live checkout")
    row = load(record(data, handle))
    if row and row["profile"] == name and row["status"] in PENDING | {"ready"} and time.time() < deadline(row):
        if row["status"] == "ready":
            return Denied("Direct deployment blocked. If authorized use assurance deployment run "+row["id"])
        return Denied(f"Deployment blocked before disruption. Release {row['status']}. "
                      "Finish this turn for review. Keep services online.")
    return Denied("Deployment blocked before disruption. This call did not request a review. "
                  f"For an authorized rollout run assurance preflight {name} {handle} "
                  "and finish the turn for review. Keep services online.")


def armed(path):
    """One native launch request. Kept outside the record so it can be spent without its lock."""
    return path.with_suffix(".armed")


def withdraw(data, state):
    """Any new message from the user may be a change of mind, also in the middle of a turn."""
    if handle := state.get("release_handle"):
        remove(armed(record(data, handle)))


def spend(path, rid):
    """Consume the request before anything can make this attempt fail."""
    spent = path.with_suffix(".spent-" + secrets.token_hex(8))
    try:
        patiently(os.replace, armed(path), spent)
    except FileNotFoundError:
        raise ValueError("missing or expired native rollout request") from None
    try:
        saved, handle, at = read(spent)
    finally:
        remove(spent)
    if saved != rid or not 0 <= time.time()-at < WINDOW:
        raise ValueError("missing or expired native rollout request")
    return handle


def guard(data, state, call):
    from .deployment import PASS
    handle = state.get("release_handle")
    try:
        if not handle:
            raise ValueError("no eligible parent turn")
        if call.restore and restoring(data,handle,call):
            return PASS
        if call.rid:
            path = record(data, handle)
            with locked(path.with_suffix(".lock")):
                row = load(path)
                if not row or row["id"] != call.rid or "inputs" not in row:
                    raise ValueError("no matching release for this conversation")
                if claim_path(data,row["inputs"]["live"]).exists():
                    raise ValueError("rollout in progress or recovery required")
                ready(data, path, row, handle)
                atomic(armed(path), encode([call.rid, handle, time.time()]))
                return PASS
        return refusal(data, handle, call.profile)
    except (ValueError, OSError, RuntimeError) as error:
        why = str(error) if isinstance(error, ValueError) else "release busy or unavailable"
        tip = f"assurance preflight {call.profile} {handle}" if call.profile and handle else "assurance deployment status"
        return Denied(f"Deployment blocked. {why}. Check {tip}. Keep services online.")


def ready(data, path, row, handle):
    state = session(data, handle)
    if row["status"] != "ready" or state["status"] != "tracking" or not row.get("reviewed"):
        raise ValueError("release requires review or recovery")
    _, live, rule, _ = settings(data, state, row["profile"])
    if not eligible(state, live, rule) or row["provider"] != state["provider"]:
        raise ValueError("wrong release session or checkout")
    if obligations(data, row):  # Unrelated work in this conversation has its own record.
        raise ValueError("outstanding work needs review")
    valid(data, path, row)


def require(path, rid):
    row = load(path)
    if not row or row["id"] != rid:
        raise ValueError("unknown or superseded release")
    return row


def verify_live(data, row, revision):
    inputs = row["inputs"]
    git = read(data/"install.json")["git"]
    live = Path(inputs["live"])
    if attribution.identity(live) != inputs["live_identity"]:
        raise ValueError("live checkout replaced")
    head, files = artifact.tree(live, git, time.monotonic()+10)
    expected = inputs["artifact"] if revision == inputs["target"] else inputs["before"]
    if head != revision or revision not in (inputs["base"],inputs["target"]) or digest(encode(files)) != expected:
        raise ValueError("running revision or checkout differs from reported recovery or release")


def landed(data, state):
    """The live move this turn's reviewed rollout made. Exactly that needs no second review."""
    rid = state.get("rollout")
    row = load(record(data, rid)) if rid else None
    if (row and row["id"] == rid and row["status"] == "deployed"
            and row["launch_handle"] == state.get("release_handle")):
        return row["inputs"]["live"], row["old_snapshot"], row["new_snapshot"]


def roots(data, state):
    row = load(record(data, state["release_handle"]))
    return {row["inputs"][k] for k in ("live", "candidate")}


def waiting(data, state):
    """Releases of this conversation whose review has not finished."""
    handle = state.get("release_handle")
    row = load(record(data, handle)) if handle else None
    return ["release " + row["profile"]] if row and row["status"] in PENDING and time.time() < deadline(row) else []


def engaged(state, row):
    """Continue a release when asked for it or when working on it, not on any reply."""
    if row.get("requested") == state.get("release_handle"):
        return True
    places = {row["inputs"][k] for k in ("live", "candidate")}
    base = Path.home().resolve()
    return bool(state.get("worked")) and (
        state["workspace"] in {digest(p) for p in places}
        or any(str(base / name) in places for name in state.get("activity", ())))


def settle(data, path, row, status, reason=""):
    claim = claim_path(data, row["inputs"]["live"])
    if read(claim) != row["id"]:
        raise ValueError("reconcile rollout ownership before proceeding")
    save(path,row,status,reason)
    remove(claim)


def require_launcher(path):
    # Separate from .running, which a second run, status or recovery can acquire.
    # Only the parent holds this lock, and only while supervising the script.
    try:
        with locked(path.with_suffix(".alive")):
            raise ValueError("rollout launcher no longer running")
    except BlockingIOError:
        return


def report(data, args):
    path = record(data,args.id)
    with locked(path.with_suffix(".lock")):
        row = require(path,args.id)
        claim = claim_path(data,row["inputs"]["live"])
        with locked(claim.with_suffix(".lock")):
            if row["status"] not in ACTIVE or read(claim) != args.id:
                raise ValueError("no matching rollout in progress")
            if args.operation == "recover":
                # Explicit operator reconciliation after checking actual service health.
                verify_live(data,row,args.revision)
                row.update(actual=args.revision,healthy=True)
                settle(data,path,row,"reconciled","operator confirmed recovery")
                return
            if row["nonce"] != digest(os.environ.get("ASSURANCE_CLAIM","")):
                raise ValueError("check must come from the reviewed rollout")
            if args.operation == "check":
                if row["status"] != "launching":
                    raise ValueError("claim consumed or expired")
                handle = row["launch_handle"]
                if session(data, handle)["status"] != "tracking" or obligations(data,row):
                    raise ValueError("release session interrupted or review outstanding")
                valid(data,path,row)
                if session(data, handle)["status"] != "tracking" or obligations(data,row):
                    raise ValueError("release interrupted or review outstanding")
                _, _, rule, _ = settings(data,row,row["profile"])
                running = {s.removesuffix(".service") for s in args.running}
                if running.difference(rule["services"]):
                    raise ValueError("unregistered local service")
                row["running"] = sorted(running)
                require_launcher(path)
                save(path,row,"deploying")
                print(json.dumps(public(row)))
                return
            if row["status"] != "deploying" or args.revision != row["inputs"]["target"]:
                raise ValueError("check required before activation of the reviewed revision")
            verify_live(data,row,args.revision)
            require_launcher(path)
            row.update(actual=args.revision,healthy=True)
            save(path,row,"deploying","health reported, awaiting process exit")


def run(data, rid, handle):
    """Only this explicit foreground command, requested natively, starts the project script."""
    path = record(data,rid)
    with locked(path.with_suffix(".lock")):
        row = require(path,rid)
        inputs = row["inputs"]
        claim = claim_path(data,inputs["live"])
        with locked(claim.with_suffix(".lock")):
            if claim.exists():
                raise ValueError("another rollout holds this checkout")
            ready(data,path,row,handle)
            manifest = read(data/"install.json")
            old = workspace.snapshot(Path(inputs["live"]),manifest["git"])
            verify_live(data,row,inputs["base"])
            nonce = secrets.token_hex(32)
            row.update(nonce=digest(nonce), launch_handle=handle,old_snapshot=old["id"])
            save(path,row,"launching")
            atomic(claim, encode(rid))
    stage_dir = stage(data,row)
    success = False
    try:
        env = dict(os.environ, ASSURANCE_CLAIM=nonce, ASSURANCE_CLI=manifest["launcher"],
                   ASSURANCE_LIVE=inputs["live"], ASSURANCE_FROM=inputs["base"],
                   ASSURANCE_TO=inputs["target"], ASSURANCE_ARTIFACT=inputs["artifact"])
        with locked(path.with_suffix(".alive")):
            result = subprocess.run([sys.executable,"-I","-B",str(stage_dir/inputs["rollout"]),rid],
                                    cwd=stage_dir, env=env)
        success = result.returncode == 0
    finally:
        with locked(path.with_suffix(".lock")), locked(claim.with_suffix(".lock")):
            row = require(path,rid)
            if row["status"] == "launching":
                settle(data,path,row,"invalidated","rollout exited before check")
            elif row["status"] == "deploying":
                save(path,row,"recovery_required","verify service state and reconcile before retry")
                if success and row.get("healthy") and row.get("actual") == inputs["target"]:
                    row["new_snapshot"] = workspace.snapshot(Path(inputs["live"]),manifest["git"])["id"]
                    verify_live(data,row,inputs["target"])
                    settle(data,path,row,"deployed")
            if row["status"] != "deployed":
                raise ValueError(f"rollout incomplete: {row['status']}")
    print(json.dumps(public(row)))


def command(data,args):
    if args.action == "preflight":
        print(json.dumps(public(prepare(data,args.handle,args.profile))))
    elif args.operation == "status":
        report_rows = []
        for path in sorted((data/"releases").glob("*.json")):
            with locked(path.with_suffix(".lock")):
                row = load(path)
                interrupted(data,path,row)
                expire(data,path,row)
                if row["status"] in PENDING | {"ready","awaiting_user"}:
                    try:
                        valid(data,path,row,metadata_only=row["status"] != "ready")
                    except ValueError:
                        pass
                report_rows.append(public(row))
        print(json.dumps(report_rows))
    elif args.operation in ("run","recover"):
        path = record(data,args.id)
        handle = spend(path,args.id) if args.operation == "run" else None
        # A dead launcher drops this OS lock but leaves the durable claim.
        with locked(path.with_suffix(".running")):
            if args.operation == "run":
                run(data,args.id,handle)
            else:
                report(data,args)
    else:
        report(data,args)
