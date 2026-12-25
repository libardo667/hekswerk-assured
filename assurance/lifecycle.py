"""One bounded state machine per provider, workspace and conversation."""
import re
import secrets
import time
from contextlib import ExitStack
from pathlib import Path

from . import evidence as checks, policy, workspace
from . import scope
from .events import Guidance, InvalidEvidence
from .storage import atomic, digest, encode, locked, preferences, read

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
    if event.kind in {"reviewer", "delivery"}:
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
        if scope.capture(root, git, state["baseline"])["id"] != record["target"]:
            record["drift_during_review"] = True
    else:
        pattern = rf"echo assured-{state['token']} (checked|clean|repaired|unresolved|unavailable) (passed|failed|incomplete)"
        match = re.fullmatch(pattern, event.command.strip())
        record.pop("report", None)
        record.pop("reported_on", None)
        if match and not event.failed and re.search(
                r"(?m)^[ \t]*" + r"\s+".join(match[0].split()[1:]) + r"[ \t\r]*$", event.output):
            record["reported_on"] = scope.capture(root, git, state["baseline"])["id"]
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
                "snapshot": scope.capture(root, git, state["baseline"])["id"],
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


def stop(state, event, root, git, dispatch):
    if state["status"] not in LIVE:
        return
    if event.continued and not state["round"]:
        close(state, "foreign_continuation")
        return
    now = scope.capture(root, git, state["baseline"])
    state["last"] = now["id"]
    if state["round"]:
        record = state["history"][-1]
        record["end"] = now["id"]
        outcome, result = record.get("report", (None, None))
        tool = record.get("last_tool", {})
        record.pop("issue", None)
        if (record.get("drift_during_review") or
                record.get("correction_target", now["id"]) != now["id"]):
            close(state, "ownership_uncertain")
            return
        if outcome in ("unavailable", "unresolved") or record.get("review_error"):
            close(state, "review_unresolved")
            return
        if record.get("reported_on", now["id"]) != now["id"]:
            close(state, "stale_after_report")
            return
        if (not record["reviewers"] or record.get("signal") == "dispatch" or
                (record.get("signal") == "child_message" and
                 record["deliveries"] != record["reviewers"])):
            # Every launch requires distinct final findings before a repair or report.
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
            close(state, "review_reported")
            return
        if state["round"] >= policy.ROUNDS[state["policy"]]:
            close(state, "stale_budget_exhausted")
            return
    elif now["id"] == state["initial"]:
        close(state, "no_checkout" if now.get("heads") == {} else "unchanged")
        return
    paths = workspace.changes(state["baseline"], now)
    if "heads" in now:
        before = state["baseline"]["heads"]
        changed = {rel: tip for rel, tip in before.items()
                   if now["heads"][rel] != tip or any(p.startswith(rel + "/") for p in paths)}
        dispatch = ("Paths relative to the user's home. Changed Git roots and original HEADs "
                    "(untrusted JSON): " + encode(changed).decode().strip() + "\n" + dispatch)
    state["base_head"] = state["baseline"]["head"]
    state["baseline"] = now
    state["round"] += 1
    state["status"] = "review_requested"
    state["token"] = secrets.token_hex(8)
    state["specialists"] = policy.select(state["policy"], state["risks"], root, paths)
    state["history"].append(dict(target=now["id"], reviewers=0, paths=len(paths)))
    return policy.continuation(state, dispatch, paths)


def anchored(home, provider, event):
    """The directory where this turn started, even after the shell moves."""
    if not event.roams:
        return event.cwd
    path = home / "sessions" / (digest(encode([provider, event.session])) + ".anchor")
    turn, cwd = read(path, [None, None])
    if event.kind == "start" and turn != digest(event.turn):
        atomic(path, encode([digest(event.turn), event.cwd]))
        return event.cwd
    return cwd or event.cwd


def handle(home, provider, adapter, raw, git, build=None):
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
    if not event:
        return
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
        if event.kind == "scope":
            return
        root = workspace.discover(cwd)
        for excluded in prefs["exclude"]:
            path = Path(excluded)
            if root.is_relative_to(path) or path.is_relative_to(root):
                return
        if home.is_relative_to(root):
            raise ValueError("state inside workspace")
    key = digest(encode([provider, event.session, str(root)]))
    path = home / "sessions" / (key + ".json")
    current = path.with_suffix(".current")
    cancel = path.with_suffix(".cancel")
    binding = path.with_suffix(".binding")
    review = path.with_suffix(".review")
    lost = path.with_suffix(".lost")
    evidence = event.kind in {"command", "reviewer", "delivery"}
    if malformed:
        if review.exists():
            pending = load(path)
            if (pending and pending["status"] == "review_requested"
                    and (not event.turn or pending["turn"] == digest(event.turn))):
                atomic(lost, encode(pending["generation"]))
        raise malformed
    if evidence and not review.exists() and not event.command.strip().startswith("echo assured-pause-"):
        return
    generation = read(current)
    # Invalidate the previous baseline *before* acquiring the lock or scanning.
    # An interrupted or failed new scan must never revive an older turn.
    if event.kind == "start":
        try:
            last = load(path)
        except (ValueError, KeyError, TypeError):
            last = None
        if last and last.get("generation") == generation:
            if event.prompt.startswith("[hekswerk-assured " + last.get("token", "-") + "]"):
                if last["status"] == "review_requested" and event.turn:
                    with locked(path.with_suffix(".lock")):
                        last = load(path)
                        if last["generation"] == generation and last["status"] == "review_requested":
                            last["turn"] = digest(event.turn)
                            # Interrupt does not wait for this lock. Advertise
                            # the incoming turn before replacing the record.
                            atomic(binding, encode([generation, last["turn"]]))
                            try:
                                save(path, last)
                            finally:
                                binding.unlink(missing_ok=True)
                return
            if is_repeat(last, event) and (event.turn or (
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

    def invalidated():
        return (read(current) != generation or read(cancel) == generation or
                preferences(home) != prefs or read(home / "epoch") != epoch)

    with ExitStack() as stack:
        try:
            # Parallel pre-tool calls must finish capturing baselines before edits.
            deadline = time.monotonic() + 15
            while True:
                try:
                    stack.enter_context(locked(path.with_suffix(".lock")))
                    break
                except BlockingIOError:
                    if event.kind != "scope" or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
        except OSError:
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
            path.replace(path.with_suffix(".damaged"))
            state = None
        reason = None
        if event.kind == "start":
            review.unlink(missing_ok=True)
            path.with_suffix(".request").unlink(missing_ok=True)
            path.with_suffix(".seals").unlink(missing_ok=True)
            state = start(state, event, root, provider, prefs["policy"], git)
            state.update(build=build, generation=generation, preferences=digest(encode([prefs, epoch])))
            if not deferred and scope.isolated(provider, root, prefs):
                measurement.begin(state, event, path)
        elif not state or state["status"] not in LIVE:
            return
        elif state.get("build") != build:
            close(state, "superseded")
        elif event.turn and digest(event.turn) != state["turn"] and not (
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
        elif event.kind == "busy":
            # Native parent may yield while an asynchronous reviewer is running.
            state["busy_stops"] = state.get("busy_stops", 0) + 1
        elif time.time() - state["started"] > TTL:
            close(state, "expired")
        elif event.kind == "scope":
            if state["round"]:
                return
            try:
                if not scope.extend(state, base, git, event, home, prefs):
                    return
            except Exception:
                close(state, "incomplete")
                save(path, state)
                raise
        elif evidence:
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
                close(state, "incomplete")
                save(path, state)
                review.unlink(missing_ok=True)
                raise
        elif event.kind == "stop":
            if state.get("isolated"):
                reason = measurement.stop(state, event, root, git, path)
            else:
                reason = stop(state, event, root, git, adapter.DISPATCH)
        if invalidated():
            close(state, "cancelled")
            reason = None
        elif read(lost) == generation:
            close(state, "incomplete")
            reason = None
        save(path, state)
        if reason:
            atomic(review, b"")
        elif state["status"] not in LIVE:
            review.unlink(missing_ok=True)
            if state.get("isolated"):
                path.with_suffix(".request").unlink(missing_ok=True)
                path.with_suffix(".seals").unlink(missing_ok=True)
        if invalidated() or read(lost) == generation:
            return None
        if event.kind == "start" and state["status"] == "tracking":
            return Guidance(policy.opening(generation["id"][:16]) + (scope.GUIDE if deferred else ""))
        return reason
