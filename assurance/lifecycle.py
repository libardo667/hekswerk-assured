"""One bounded state machine per provider, workspace and conversation."""
import re
import secrets
import time
from contextlib import ExitStack
from pathlib import Path

from . import evidence as checks, policy, workspace
from . import attribution, continuity, deployment, process, release, scope
from .events import Guidance, InvalidEvidence
from .storage import atomic, digest, encode, locked, patiently, preferences, read, remove, session_lock

LIVE = {"tracking", "review_requested"}
TTL = 24 * 3600


def load(path):
    item = read(path)
    if item is None:
        return None
    state = item["state"]
    if item["schema"] != 1 or item["checksum"] != digest(encode(state)):
        raise ValueError("invalid state integrity")
    return state


def save(path, state):
    state["updated"] = int(time.time())
    atomic(path, encode({"schema": 1, "state": state, "checksum": digest(encode(state))}))


def close(state, status):
    state["status"] = status
    state.pop("baseline", None)
    state.pop("origin", None)
    state.pop("prompt", None)


def start(old, event, root, provider, mode, git):
    previous = None
    if old:
        previous = "interrupted" if old["status"] in LIVE else old["status"]
    snap = scope.capture(root, git)
    return dict(provider=provider, workspace=digest(str(root)), turn=digest(event.turn),
                prompt=digest(event.prompt), policy=mode, status="tracking", previous=previous,
                started=int(time.time()), round=0, baseline=snap, initial=snap["id"],
                risks=policy.signals(event.prompt), history=[], invocation=event.invocation)


def is_repeat(state, event):
    if not state:
        return False
    if event.turn:
        return state["turn"] == digest(event.turn)
    if state["status"] not in LIVE:
        return False
    # Antigravity can restart invocation numbering while still acting on
    # the original prompt, including before the first completion attempt.
    return state["prompt"] == digest(event.prompt) and time.time() - state["started"] <= TTL


def tagged(state, event):
    return bool(re.search(rf"(?<![\w-])assured-review-{state['token']}(?![\w-])", event.output))


def read_only(state, record):
    return bool(state.get("resumed") or state.get("recalled") or state.get("linked_pause") or record.get("read_only"))


def observe(state, event, root, git):
    """Observe native tool events, never run the reported command or trust its text."""
    if event.kind == "command" and event.command.strip().startswith("echo assured-pause-"):
        pause = "assured-pause-" + state["generation"]["id"][:16]
        if (event.command.strip() == "echo " + pause and not event.failed
                and re.search(r"(?m)^[ \t]*" + pause + r"[ \t\r]*$", event.output)):
            close(state, "user_input_required")
            return True
        if state["status"] == "tracking":
            return False
    if state.get("isolated") or state["status"] != "review_requested":
        return False
    record = state["history"][-1]
    reviewer = event.kind in {"reviewer", "delivery"}

    def fingerprint():
        current = scope.capture(root, git, state["baseline"])["id"]
        if ((reviewer or read_only(state,record)) and current != record["target"]
                or record.get("correction_target", current) != current):
            record["drift_during_review"] = True
        return current

    if reviewer:
        if event.kind == "delivery":
            if not record["reviewers"]:
                return False
            if not re.match(rf"assured-review-{state['token']}\s+final\b", event.output.strip()):
                return False
            senders = record.setdefault("senders", [])
            sender = digest(event.sender)
            if sender not in senders:
                senders.append(sender)
            record["deliveries"] = len(senders)
        else:
            # Even a named child can belong to a prior independent review.
            if event.signal == "child_result" and not tagged(state, event):
                return False
            record["reviewers"] += event.count
        record["signal"] = event.signal
        # A dispatch is parent-authored. Only a native child's tagged result
        # may supply a prediction. Never let a later message replace it.
        if event.signal in {"child_result", "child_message"}:
            pair = checks.prediction(state["token"], event.output)
            if pair is not None:
                if not pair or record.setdefault("prediction", pair) != pair:
                    record["prediction_error"] = True
        for key in ("last_tool", "invalid_comparison", "report", "reported_on"):
            record.pop(key, None)
        if event.failed or not event.output.strip():
            record["review_error"] = True
        fingerprint()
    else:
        pattern = rf"echo assured-{state['token']} (checked|clean|repaired|unresolved|unavailable) (passed|failed|incomplete)"
        match = re.fullmatch(pattern, event.command.strip())
        record.pop("report", None)
        record.pop("reported_on", None)
        if match and not event.failed and re.search(
                r"(?m)^[ \t]*" + r"\s+".join(match[0].split()[1:]) + r"[ \t\r]*$", event.output):
            record["reported_on"] = fingerprint()
            outcome, result = match.groups()
            if outcome == "checked":
                outcome = "clean" if record["reported_on"] == record["target"] else "repaired"
            record["report"] = [outcome, result]
        elif record["reviewers"] and not event.command.strip().startswith("echo assured-"):
            # A checkout's success cannot clear another checkout's failure.
            # Leave workspace routing anchored to the session, even on roaming hosts.
            directory = scope.locate(Path.home(), event.cwd, event.tool_cwd).resolve()
            tool = {
                "input_hash": digest(encode([str(directory), event.command])),
                "output_hash": digest(event.output),
                "failed": event.failed, "nonempty": bool(event.output.strip()),
                "snapshot": fingerprint(),
            }
            # Incidental commands neither supply nor replace a measured comparison.
            if "assured-check-" + state["token"] in event.command:
                tool["comparisons"] = checks.comparison(
                    state["token"], event.command, event.output, record.get("prediction"))
                if tool["comparisons"] is None:
                    tool["failed"] = True
                elif tool["comparisons"]:
                    tool["prediction"] = record["prediction"]
                record["last_tool"] = tool
            # Keep failures on this snapshot until that command succeeds in the same directory
            # or changed work receives a new check.
            if record.get("checked") != tool["snapshot"]:
                record["checked"] = tool["snapshot"]
                record["failures"] = []
                if record.get("last_tool", {}).get("snapshot") != tool["snapshot"]:
                    record.pop("last_tool", None)
            failures = record["failures"]
            if tool["failed"] or tool.get("comparisons") == 0:
                # Format errors can be corrected with a new probe. Command failures
                # and contradictions require the same command to succeed.
                record.pop("last_tool", None)
            if tool.get("comparisons") == 0:
                record["invalid_comparison"] = True
            elif tool.get("comparisons"):
                record.pop("invalid_comparison", None)
            if tool["failed"] and tool["input_hash"] not in failures:
                failures.append(tool["input_hash"])
            elif (not tool["failed"] and tool["nonempty"] and tool.get("comparisons", 1)
                  and tool["input_hash"] in failures):
                failures.remove(tool["input_hash"])
    return True


def delivered(record):
    """Every launch requires a distinct final result."""
    return (bool(record["reviewers"]) and record.get("signal") != "dispatch"
            and (record.get("signal") != "child_message" or record["deliveries"] == record["reviewers"]))


def choose(data, state, root, git, contents, release_prompt, session_path):
    """Snapshot what this turn worked on. Other checkouts keep their own records."""
    baseline = state["baseline"]
    forced = bool(state.get("deployment") or state.get("retry") or release_prompt)
    deferred = {} if forced else state.get("deferred", {})
    landed = release.landed(data, state)
    if "heads" not in baseline:
        now = scope.capture(root, git, contents=contents)
        if landed == (str(root), baseline["id"], now["id"]):
            return now, "deployed"
        return now, "review_deferred" if deferred.get("") == now["id"] else None
    heads = baseline["heads"]
    names = set(state.get("activity", ())) | set(state.get("deployment", ()))
    if release_prompt or landed:
        names |= {rel for rel in heads if str(root / rel) in (release.roots(data, state) if release_prompt else landed)}
    names = set(heads) if state.get("retry") else scope.closure(heads, names)
    now = scope.capture(root, git, baseline, contents=contents, names=names)
    if not forced and now["id"] == scope.subset(baseline, names)["id"]:
        # Nothing moved where this turn is known to have worked. An observed
        # checkout may still hold the effect of a script that never named it.
        names |= scope.closure(heads, state.get("observed", ()))
        now = scope.capture(root, git, baseline, contents=contents, names=names)
    outcome = None
    for rel, repo, part in list(continuity.parts(root, now)):
        original = scope.subset(baseline, [rel])
        if deferred.get(rel) == part["id"]:
            outcome = "review_deferred"
        elif landed and landed[0] == str(repo) and landed[2] == part["id"] and any(
                p["id"] == landed[1] for _, _, p in continuity.parts(root, original)):
            outcome = "deployed"
        else:
            continue
        now = scope.subset(now, now["heads"].keys() - {rel})
    continuity.separate(state, root, now, session_path)
    return now, outcome


def stop(state, event, root, git, dispatch, data, epoch, session_path, guards=None):
    if state["status"] not in LIVE:
        return
    if event.continued and not state["round"] and not state.get("after_release"):
        close(state, "foreign_continuation")
        return
    contents = {} if "observing_since" in state else None
    first = not state["round"]
    release_prompt = release.review(data, state, preferences(data), event, git) if first and state.get("release_handle") else None
    if first:
        if not (release_prompt or state.get("deployment") or state.get("retry") or state.get("worked")):
            close(state, continuity.idle(data, state, root, git, event, session_path))
            return
        now, outcome = choose(data, state, root, git, contents, release_prompt, session_path)
    else:
        now = scope.capture(root, git, state["baseline"], contents=contents)
    state["last"] = now["id"]
    if state["round"]:
        record = state["history"][-1]
        record["end"] = now["id"]
        outcome, result = record.get("report", (None, None))
        tool = record.get("last_tool", {})
        record.pop("issue", None)
        if (read_only(state,record) and record["target"] != now["id"] or
                record.get("drift_during_review") or
                record.get("correction_target", now["id"]) != now["id"]):
            close(state, "ownership_uncertain")
            return
        if outcome in ("unavailable", "unresolved") or record.get("review_error"):
            if (outcome == "unresolved" and result == "failed"
                    and record.get("reported_on") == record["target"] == now["id"]
                    and record.get("prediction") and not record.get("prediction_error")
                    and not record.get("review_error") and delivered(record)):
                state["failed_targets"] = {rel: part["id"] for rel, _, part in continuity.parts(root, now)}
            close(state, "review_unresolved")
            return
        if record.get("reported_on", now["id"]) != now["id"]:
            close(state, "stale_after_report")
            return
        if not delivered(record):
            record["issue"] = "missing reviewer result"
            close(state, "incomplete")
            return
        changed = now["id"] != record["target"]
        expected = "repaired" if changed else "clean"
        if not record.get("prediction") or record.get("prediction_error"):
            record["issue"] = "missing, invalid or conflicting reviewer prediction"
            close(state, "incomplete")
            return
        if record.get("failures"):
            record["issue"] = "failed command or contradictory observations on current snapshot"
        elif result != "passed" or outcome != expected:
            record["issue"] = "missing or inconsistent parent report"
        elif record.get("invalid_comparison"):
            record["issue"] = "invalid measurements or reviewer pair mismatch"
        elif (tool.get("snapshot") != now["id"] or tool.get("failed") or
              not tool.get("nonempty") or tool.get("comparisons") != 2 or
              tool.get("prediction") != record["prediction"]):
            record["issue"] = "no matching comparison after final reviewer on current snapshot"
        if "issue" in record:
            # Only an explicit pass on a stable, delivered review can trigger
            # one evidence-only retry. Never resume silence or an unresolved stop.
            if (result == "passed" and not record.get("correction")
                    and not record.get("failures")):
                record["correction"] = record["issue"]
                record["correction_target"] = now["id"]
                record.pop("report", None)
                record.pop("reported_on", None)
                record.pop("last_tool", None)
                return policy.correction(state, record["issue"])
            close(state, "stale_incomplete" if changed and not record.get("failures") else "incomplete")
            return
        if not changed:
            continuity.leave(state, root, now)
            close(state, "review_reported")
            return
        if state["round"] >= policy.ROUNDS[state["policy"]]:
            close(state, "stale_budget_exhausted")
            return
    if not first and state.get("release_handle"):
        release_prompt = release.review(data, state, preferences(data), event, git)
    if release_prompt:
        dispatch = release_prompt + dispatch
    elif first and not state.get("deployment") and (now["id"] == state["initial"] or outcome and "heads" not in now):
        continuity.leave(state, root, now)
        close(state, outcome or ("review_pending" if state.get("elsewhere") else
                                 "no_checkout" if not state.get("locations") and not state.get("separate") else
                                 "unchanged"))
        return
    if state.get("elsewhere"):
        dispatch = ("Outside this review (untrusted checkout names): " + encode(state["elsewhere"]).decode()
                    + "Changes there remain pending separately. Do not review, edit or clear them here.\n" + dispatch)
    paths = workspace.changes(state["baseline"], now)
    changed_roots = {}
    if "heads" in now:
        before = state["baseline"]["heads"]
        changed_roots = {
            rel: tip for rel, tip in before.items()
            if now["heads"][rel] != tip or any(p.startswith(rel + "/") for p in paths)
        }
        dispatch = ("Paths relative to the user's home. Changed Git roots and original HEADs "
                    "(untrusted JSON): " + encode(changed_roots).decode().strip() + "\n" + dispatch)
    if guards:
        changed = changed_roots if "heads" in now else {""}
        dispatch = deployment.prepare(data, state, event, root, now, changed, guards) + dispatch
    state["base_head"] = state["baseline"]["head"]
    continuity.advance(state, now, paths)
    state["round"] += 1
    state["status"] = "review_requested"
    state["token"] = secrets.token_hex(8)
    state["specialists"] = policy.select(state["policy"], state["risks"], root, paths)
    state["history"].append(dict(target=now["id"], reviewers=0, paths=len(paths)))
    observations = None
    if attribution.affected(state, paths, changed_roots):
        observations = attribution.describe(data, epoch, state, root, paths, contents)
        state["history"][-1]["read_only"] = True
    return policy.continuation(state, dispatch, paths, observations)


def anchored(home, provider, event):
    """The directory where this turn started, even after the shell moves."""
    path = home / "sessions" / (digest(encode([provider, event.session])) + ".anchor")
    turn, cwd = read(path, [None, None])
    if event.kind == "start" and not (event.roams and cwd and (event.resumes or turn == digest(event.turn))):
        if event.roams:
            atomic(path, encode([digest(event.turn), event.cwd]))
        elif cwd != event.cwd:
            remove(path)  # Written again once this directory is known to be in scope.
        return event.cwd
    if event.roams:
        return cwd or event.cwd
    if event.child and cwd and tracking(home, provider, event, cwd):
        return cwd  # A child reports its own directory and turn. It works for this one.
    return event.cwd


def tracking(home, provider, event, cwd):
    """Whether this conversation has an open turn that started in this directory."""
    try:
        place = Path(cwd).resolve()
        root = place if place == Path.home().resolve() else workspace.discover(cwd)
        state = load(home / "sessions" / (digest(encode([provider, event.session, str(root)])) + ".json"))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return False
    return bool(state and state["status"] == "tracking")


def elsewhere(base, root, event):
    """An editor names its files. One outside this turn's checkouts is not work on them."""
    if not event.edits or not event.targets:
        return False
    if root == base:
        return not any(scope.repositories(base, event, event.targets))
    try:
        paths = [scope.locate(base, event.cwd, hint) for hint in event.targets]
        return not any(p.is_relative_to(root) or p.resolve().is_relative_to(root) for p in paths)
    except (OSError, RuntimeError):
        return False


def handle(home, provider, adapter, raw, git, build=None, target=None):
    from . import measurement

    prefs = preferences(home)
    epoch = read(home / "epoch")
    if not prefs["enabled"] or prefs["policy"] == "off":
        return
    malformed = None
    try:
        event = adapter.normalize(raw)
    except InvalidEvidence as error:
        event = error.event
        malformed = error
    if not event or event.child and target is not None:
        return  # A child can never spend or request deployment evidence.
    cwd = anchored(home, provider, event)
    base = Path.home().resolve()
    deferred = Path(cwd).is_absolute() and Path(cwd).resolve() == base and base.parent != base
    if not deferred and provider == "codex" and event.kind in ("scope", "command"):
        # Some tools expose their own cwd. Only follow a matching home turn.
        key = digest(encode([provider, event.session, str(base)]))
        session = home / "sessions" / (key + ".json")
        pending = read(session.with_suffix(".current"))
        turn = digest(event.turn)
        deferred = bool(pending and pending.get("turn") == turn)
        # Reentry binds a new turn ID to the existing review generation.
        # The original ID remains in .current for cancellation and race checks.
        if not deferred and pending and session.with_suffix(".review").exists():
            active = load(session)
            deferred = bool(active and active["generation"] == pending
                            and active["status"] == "review_requested" and active["turn"] == turn)
    if deferred:
        if any(base.is_relative_to(p) for p in prefs["exclude"]):
            return
        root = base  # Session identifier only. Never inventory this directory.
    else:
        try:
            root = workspace.discover(cwd)
        except ValueError:
            if event.kind == "scope" and target is None:
                return  # The prompt already reported an unusable directory.
            raise
        for excluded in prefs["exclude"]:
            path = Path(excluded)
            if root.is_relative_to(path) or path.is_relative_to(root):
                return
        if home.is_relative_to(root):
            raise ValueError("state inside workspace")
    if event.kind == "start" and not event.roams:
        anchor = home / "sessions" / (digest(encode([provider, event.session])) + ".anchor")
        if read(anchor) != [digest(event.turn), cwd]:
            atomic(anchor, encode([digest(event.turn), cwd]))
    key = digest(encode([provider, event.session, str(root)]))
    path = home / "sessions" / (key + ".json")
    current = path.with_suffix(".current")
    cancel = path.with_suffix(".cancel")
    binding = path.with_suffix(".binding")
    review = path.with_suffix(".review")
    lost = path.with_suffix(".lost")
    work = path.with_suffix(".work")
    evidence = event.kind in {"command", "reviewer", "delivery"}
    if malformed:
        if review.exists():
            pending = load(path)
            if (pending and pending["status"] == "review_requested"
                    and (not event.turn or pending["turn"] == digest(event.turn))):
                atomic(lost, encode(pending["generation"]))
        raise malformed
    receipt = event.kind == "command" and event.command.startswith("assurance trace ") and prefs.get("trace")
    if evidence and not review.exists() and not receipt and not event.command.strip().startswith("echo assured-pause-"):
        return
    generation = read(current)
    works = event.kind == "scope" and not event.inspection and bool(generation) and not elsewhere(base, root, event)
    if event.kind == "scope":
        if target is None and review.exists():
            return  # The scope is frozen. Reviewer evidence cannot wait for this lock.
        # Only the first work in a turn needs the lock. The marker is removed
        # when a turn closes, so later work finds that out and starts again.
        first = works and read(work) != generation
        if not first and not deferred and target is None and not (event.command or event.edits and any(
                attribution.overlaps(root, Path(p)) for p in prefs.get("observe", ()))):
            return
    # Invalidate the previous baseline *before* acquiring the lock or scanning.
    # An interrupted or failed new scan must never revive an older turn.
    if event.kind == "start":
        try:
            last = load(path)
        except (ValueError, KeyError, TypeError):
            last = None
        # The host re-enters a turn for our own continuation, and for a
        # background agent that finished. Neither is a new request.
        own = bool(last) and event.prompt.startswith("[hekswerk-assured " + last.get("token", "-") + "]")
        if last and not own and not event.resumes:
            release.withdraw(home, last)
        if last and last.get("generation") == generation:
            if own or event.resumes and last["status"] in LIVE and last.get("build") == build:
                def open_turn():
                    return (last["status"] == "review_requested" or last.get("after_release")
                            or event.resumes and last["status"] in LIVE)
                if open_turn() and event.turn:
                    with locked(path.with_suffix(".lock")):
                        last = load(path)
                        if last["generation"] == generation and open_turn():
                            last["turn"] = digest(event.turn)
                            # Interrupt does not wait for this lock. Advertise
                            # the incoming turn before replacing the record.
                            atomic(binding, encode([generation, last["turn"]]))
                            try:
                                save(path, last)
                            finally:
                                remove(binding)
                return
            if is_repeat(last, event) and release.current(home,last) and (event.turn or (
                    last.get("build") == build and last["preferences"] == digest(encode([prefs, epoch])))):
                return
        # Publish the turn identity before the baseline can block. An interrupt
        # can arrive while there is still no session record for this generation.
        generation = {"id": secrets.token_hex(16), "turn": digest(event.turn)}
        atomic(current, encode(generation))
    elif event.kind == "cancel":
        incoming = read(binding)
        last = load(path)
        if not last or last["generation"] != generation:
            if isinstance(generation, dict) and generation["turn"] == digest(event.turn):
                atomic(cancel, encode(generation))
            return
        if event.turn and digest(event.turn) != last["turn"]:
            if incoming == [generation, digest(event.turn)]:
                atomic(cancel, encode(generation))
            return
        atomic(cancel, encode(generation))

    def store(state):
        save(path, state)
        if state["status"] not in LIVE:
            remove(work)

    def begin(old):
        """Take a baseline, for a new prompt or for work after the turn had closed."""
        since = time.time_ns()
        roots = attribution.selected(home, prefs, root)
        state = start(old, event, root, provider, prefs["policy"], git)
        attribution.enroll(state, root, roots, git, since)
        state.update(build=build, generation=generation, preferences=digest(encode([prefs, epoch])))
        request = continuity.resume(home, state, event, root, prefs, TTL)
        continuity.catch_up(home, state, old and old.get("left"), root, git, prefs, path)
        return state, roots, request

    def reopen(old):
        """Another Stop hook or a slow subagent kept working after this turn closed.

        The host has not run this tool yet, so its changes are still ahead.
        """
        if old.get("isolated") and (continuity.directory(home, old, event) / (old["workspace"] + ".json")).exists():
            return old  # Already pending from an earlier baseline, together with its request.
        stopped = "cancelled" if old["status"] == "cancelled" or read(cancel) == generation else old["status"]
        for signal in (cancel, lost):  # Before the scan. A new interruption can arrive during it.
            if read(signal) == generation:
                remove(signal)
        state, _, _ = begin(old)
        state["risks"] = sorted(set(state["risks"]) | set(old["risks"]))
        if event.child:
            state["turn"] = old["turn"]
        if old.get("isolated"):
            state.update(isolated=True, contract=old["contract"],
                         original_request=old.get("original_request", old["contract"]))
            stopped = "foreign_continuation"  # Its request is gone. Keep the work pending.
        if stopped in ("cancelled", "user_input_required", "foreign_continuation"):
            state["held"] = stopped
        save(path, state)
        return state

    def disarm(state):
        # A failed scan cannot attest a pass. Preserve the earlier fingerprints
        # directly, without scanning the racing or replaced checkout again.
        original = continuity.restore(state["baseline"], state.get("origin"))
        close(state, "incomplete")
        process.forget(home, state)
        store(state)
        remove(review)
        if state.get("isolated"):
            remove(path.with_suffix(".request"))
            remove(path.with_suffix(".seals"))
        else:
            continuity.suspend(home, state, event, root, original, path, renew=False)

    def checked_roots(state):
        if "observing_since" not in state:
            return []
        try:
            # A separated checkout has its own identity-bound pending record.
            # Only validate observations still participating in this review.
            return attribution.selected(home, prefs, root, separate=state.get("separate", ()))
        except (OSError, ValueError, RuntimeError):
            disarm(state)
            raise

    def invalidated():
        return (read(current) != generation or read(cancel) == generation or
                preferences(home) != prefs or read(home / "epoch") != epoch)

    with ExitStack() as stack:
        try:
            # Parallel pre-tool calls must finish capturing baselines before edits.
            # A prompt that gave up here would leave its whole turn without one.
            stack.enter_context(session_lock(path, wait=event.kind in ("start", "scope") or bool(receipt)))
        except OSError:
            if works:
                atomic(work, encode(generation))
            if evidence or event.kind == "scope":
                # The holder might be processing Stop. Signal loss without
                # waiting for the lock or editing its copy of the session.
                atomic(lost, encode(generation))
            raise
        try:
            state = load(path)
        except (ValueError, KeyError, TypeError):
            if event.kind != "start":
                raise
            patiently(path.replace, path.with_suffix(".damaged"))
            state = None
        continuity.adopt(state, root)
        if works and state:
            if state["status"] not in LIVE and target is None:
                state = reopen(state)
            elif state["status"] == "tracking" and state.get("build") != build and "baseline" in state and not state["history"]:
                # Upgraded in the middle of a turn, perhaps by this very agent. No review is at stake yet.
                state["build"] = build
                save(path, state)
            if state["status"] in LIVE:
                atomic(work, encode(generation))
        reason = None
        baseline = state and state.get("baseline")
        origin = state and state.get("origin")

        def owe():
            """Save what a closed turn still owes a review. Every way of closing one ends here."""
            # Starting a turn clears the marker, so any marker is later work.
            if work.exists():
                state["worked"] = True
            if not baseline or not (continuity.outstanding(state) or continuity.unfinished(state)):
                return []
            original = continuity.restore(baseline, origin)
            if "heads" in original:  # Separated checkouts already have their own record.
                original = scope.subset(original, original["heads"].keys() & state["locations"].keys())
            return continuity.suspend(home, state, event, root, original, path)

        if state and work.exists():
            state["worked"] = True
        if event.kind == "start":
            if baseline and state["status"] == "tracking" and state.get("worked") and not state["history"]:
                # The previous turn ended without a Stop. Its edits are still owed a review.
                continuity.clear_reverts(continuity.suspend(home, state, event, root, baseline, path),
                                         git, release.landed(home, state))
            # Older builds only saved the obligation on prompt replacement.
            if (baseline and state["status"] == "review_requested" and not state.get("isolated")
                    and "inflight" not in state):
                continuity.reserve(home, state, event, root, continuity.restore(baseline, origin))
            if read(work) != generation:
                remove(work)
            remove(review)
            remove(path.with_suffix(".request"))
            remove(path.with_suffix(".seals"))
            process.forget(home, state)
            state, roots, pending_request = begin(state)
            if event.prompt.lstrip().startswith("[assurance retry]"):
                state["retry"] = True
                continuity.recall(home, state, event, root, prefs, path)
            if not deferred and scope.isolated(provider, root, prefs):
                measurement.begin(state, event, path, pending_request)
            process.configure_turn(state, roots, prefs, event)
            release.start(home, path, state, event, prefs)
        elif not state or state["status"] not in LIVE:
            return
        elif state.get("build") != build:
            close(state, "superseded")
        elif event.turn and digest(event.turn) != state["turn"] and not event.child and not (
                event.kind == "reviewer" and state["status"] == "review_requested"
                and tagged(state, event)):
            return
        elif state["generation"] != generation or state["preferences"] != digest(encode([prefs, epoch])):
            close(state, "superseded")
        elif invalidated():
            state["stop_signal"] = event.signal or "interrupt"
            close(state, "cancelled")
        elif read(lost) == generation:
            close(state, "incomplete")
        elif not continuity.intact(state, root):
            # Keep the observation diagnostic and disarm before a foreign scan.
            checked_roots(state)
            close(state, "ownership_uncertain")
        elif event.kind == "busy":
            # Native parent may yield while an asynchronous reviewer is running.
            state["busy_stops"] = state.get("busy_stops", 0) + 1
        elif time.time() - state["started"] > TTL:
            close(state, "expired")
        elif event.kind == "scope":
            if state["round"]:
                return
            roots = checked_roots(state)
            try:
                if isinstance(target, release.Call):
                    result = release.guard(home, state, target)
                    if result is deployment.PASS and target.rid:
                        state["rollout"] = target.rid
                        live = Path(release.load(release.record(home, target.rid))["inputs"]["live"])
                        if deferred and live.is_relative_to(root):
                            scope.work_in(state, live.relative_to(root).as_posix())
                        save(path, state)
                    if not invalidated() and read(lost) != generation:
                        return result
                    return
                if target is not None:
                    result = deployment.check(home, prefs, state, event, target, root, git, TTL)
                    if deferred:
                        scope.work_in(state, target.relative_to(root).as_posix())
                    # A retry may be the first reference to this checkout.
                    # Persist the baseline before the installer changes it.
                    save(path, state)
                    if result and not invalidated() and read(lost) != generation:
                        return result
                    return
                process.arm(home, path, state, event)
                attribution.record(home, epoch, state, roots, event)
                if not deferred or not scope.extend(state, base, git, event, home, prefs):
                    return
                continuity.remember_roots(state, root)
            except Exception:
                # The turn loses its review, never the record of what it changed.
                close(state, "incomplete")
                process.forget(home, state)
                owe()
                store(state)
                raise
        elif evidence:
            checked_roots(state)
            if receipt and state["status"] == "tracking":
                if process.accept(home, epoch, state, event):
                    save(path, state)
                return
            if state.get("isolated") and not event.command.strip().startswith("echo assured-pause-"):
                if not measurement.repair_notice(state, event, root, git):
                    return
                save(path, state)
                return
            try:
                if not observe(state, event, root, git):
                    return
            except Exception:
                # An observed event supersedes prior evidence even if its
                # snapshot fails. Keep the hook diagnostic and disarm the round.
                disarm(state)
                raise
        elif event.kind == "stop":
            checked_roots(state)
            if state.get("held"):
                close(state, state["held"])  # Late work stays pending. It does not undo that decision.
            elif state.get("isolated"):
                # A reply to the reviewer's own question is what that review was waiting for.
                if state["round"] or any(state.get(k) for k in ("worked", "retry", "answered")):
                    reason = measurement.stop(state, event, root, git, path)
                else:
                    close(state, continuity.idle(home, state, root, git, event, path))
            else:
                try:
                    reason = stop(state, event, root, git, adapter.DISPATCH, home, epoch, path, prefs.get("guards"))
                    if reason and "inflight" not in state:
                        continuity.dispatched(home, state, event, root)
                except (OSError, ValueError, RuntimeError):
                    if state["status"] in LIVE:
                        disarm(state)
                    raise
        if state.get("baseline"):
            baseline, origin = state["baseline"], state.get("origin")
        owed = owe()
        if state["status"] != "cancelled":
            continuity.clear_reverts(owed, git, release.landed(home, state))
        if not continuity.intact(state, root):
            close(state, "ownership_uncertain")
            reason = None
        if invalidated():
            close(state, "cancelled")
            reason = None
        elif read(lost) == generation:
            close(state, "incomplete")
            reason = None
        owed = owed or owe()  # These checks can close the turn too.
        if state["status"] != "tracking":
            process.forget(home, state)
        if state["status"] not in LIVE and not state.get("release"):
            state.pop("locations", None)
        store(state)
        if reason:
            atomic(review, b"")
        elif state["status"] not in LIVE:
            remove(review)
            if state.get("isolated"):
                remove(path.with_suffix(".request"))
                remove(path.with_suffix(".seals"))
        if state["status"] == "cancelled":
            release.conclude(home, state)
            # Codex allows an interrupt three seconds. Everything durable is already saved.
            continuity.clear_reverts(owed, git, release.landed(home, state))
            return None
        if invalidated() or read(lost) == generation:
            return None
        continuity.finish(home, state, event, root, git, path)
        deployment.finish(home, state, event, root)
        continuation = release.conclude(home, state, event)
        if continuation and not invalidated() and read(lost) != generation:
            # Retain this session for exactly one normal foreground continuation.
            state.update(status="tracking", after_release=state.pop("release"),
                         baseline=baseline, initial=baseline["id"], round=0,
                         prompt=digest(continuation), history=[], previous="review_reported")
            for name in ("deployment", "resumed", "recalled", "retry", "inflight", "linked_pause", "trace"):
                state.pop(name, None)
            save(path, state)
            return continuation
        if event.kind == "start" and state["status"] == "tracking":
            guidance = scope.GUIDE if deferred else ""
            guidance += release.guidance(state, prefs)
            if "observing_since" in state:
                guidance += " Reviews involving observed changes are read-only. Edit requests do not establish authorship."
            if "trace" in state:
                guidance += (f" Process evidence session {state['trace']['session']}. "
                             f"For authorized foreground scripts use assurance trace {state['trace']['tag']} -- PROGRAM ARG... "
                             "as a single literal command. Respect all host permissions. Never retry a write on missing evidence.")
            if state.get("deferred"):
                guidance += (" Failed review still pending. Unchanged failed snapshots wait for edits or a "
                             "user prompt starting with [assurance retry]. No deployment permission.")
            elif state.get("resumed"):
                guidance += (" An earlier review is pending. It continues at Stop once this turn edits or runs a "
                             "command in that checkout. Conversation needs no review and is not review evidence.")
            if state.get("needs_request"):
                guidance += " An isolated review remains pending. Repeat its original request inside the project to resume."
            return Guidance(policy.opening(generation["id"][:16]) + guidance)
        if event.kind == "stop" and not reason and not state["round"] and state["status"] not in LIVE:
            return continuity.announce(home, state, event, path, release.waiting(home, state))
        return reason
