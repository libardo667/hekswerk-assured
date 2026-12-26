"""User commands and the fail-open boundary around host hook protocols."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import shutil
import secrets
import sys
import time

from . import installation as install
from . import attribution, continuity, deployment, lifecycle, process, release
from . import measurement
from .policy import ROUNDS
from .storage import atomic, data_home, encode, locked, preferences, read

VERSION = "0.3.0.dev12"


def parser():
    cli = argparse.ArgumentParser(prog="assurance")
    cli.add_argument("--version", action="version", version=VERSION)
    cli.add_argument("--data", type=Path, help=argparse.SUPPRESS)
    sub = cli.add_subparsers(dest="action", required=True)
    for action in ("install", "uninstall", "rollback", "enable", "disable", "policy", "exclude", "include", "observe", "unobserve"):
        p = sub.add_parser(action)
        p.add_argument("--dry-run", action="store_true")
        if action in ("install", "uninstall"):
            for name in (*install.ADAPTERS, "all"):
                p.add_argument("--" + name, action="store_true")
        if action == "policy":
            p.add_argument("level", choices=ROUNDS)
        if action == "observe":
            p.add_argument("--trace", action="store_true", help="allow explicit Linux process tracing in this checkout")
        if action in ("exclude", "include", "observe", "unobserve"):
            p.add_argument("workspace", type=Path)
    for action in ("guard", "unguard"):
        p = sub.add_parser(action, help="configure or remove deployment review for a Git checkout")
        p.add_argument("workspace", type=Path)
        p.add_argument("--dry-run", action="store_true")
        if action == "guard":
            p.add_argument("--profile", help="name a release from a linked worktree")
            p.add_argument("--candidate", type=Path, help="linked checkout with the committed candidate")
            p.add_argument("--rollout", help="Python rollout script relative to the candidate")
            p.add_argument("--script", action="append", default=[], help="relative path to an installer")
            p.add_argument("--service", action="append", default=[], help="systemd service to protect")
            p.add_argument("--command", action="append", default=[], help="literal deployment command")
    p = sub.add_parser("preflight", help="stage a configured release for independent review")
    p.add_argument("profile")
    p.add_argument("handle")
    deploy = sub.add_parser("deployment", help="inspect and operate reviewed releases")
    commands = deploy.add_subparsers(dest="operation", required=True)
    commands.add_parser("status")
    for op in ("run", "check", "finish", "recover"):
        p = commands.add_parser(op)
        p.add_argument("id")
        if op == "check":
            p.add_argument("--running", action="append", default=[],
                           help="previously running local user service backed by this checkout")
        if op in ("finish", "recover"):
            p.add_argument("revision")
            p.add_argument("--healthy", required=True, action="store_true")
    p = sub.add_parser("trace", help="run a session-bound Linux foreground command")
    p.add_argument("handle")
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p = sub.add_parser("waive", help="explicitly dismiss one pending review without passing it")
    p.add_argument("id")
    p.add_argument("--dry-run", action="store_true")
    for action in ("status", "doctor"):
        sub.add_parser(action)
    p = sub.add_parser("blind", help="isolated Codex review of a request on stdin")
    p.add_argument("--policy", choices=measurement.blind.BUDGET)
    p.add_argument("--dual", action="store_true", help="always commission two interpretations")
    p = sub.add_parser("measure", help="execute a pending isolated review")
    p.add_argument("ticket")
    for action in ("blind-enable", "blind-disable"):
        p = sub.add_parser(action, help="configure isolated reviews in this workspace")
        p.add_argument("--dry-run", action="store_true")
        if action == "blind-enable":
            p.add_argument("--codex", required=True, action="store_true",
                           help="allow Codex to review the request and selected code from Codex CLI and Antigravity CLI")
    sub.add_parser("live", help="operator-only public HTTPS observation outside review")
    p = sub.add_parser("hook")
    p.add_argument("provider", choices=install.ADAPTERS)
    p.add_argument("build")
    return cli


def hook(home, args):
    adapter = install.ADAPTERS[args.provider]
    answer = {}
    try:
        manifest = read(home / "install.json", {})
        if args.provider not in manifest.get("providers", {}):
            return
        data = sys.stdin.buffer.read(4 * 1024**2 + 1)
        if len(data) > 4 * 1024**2:
            raise ValueError("oversized event")
        raw = json.loads(data)
        # A recognized operation stays denied across ignored events, missing
        # sessions, errors and stale builds. Never output auto-approval.
        target = None
        if isinstance(raw, dict) and raw.get("hook_event_name", raw.get("hookEventName")) == "PreToolUse":
            if args.provider == "antigravity" and adapter.outside_cli(raw):
                return
            answer = deployment.denial(args.provider, deployment.UNSCOPED)
            target = deployment.identify(raw, preferences(home))
            if target is None:
                answer = {}
            elif target is not deployment.AMBIGUOUS:
                answer = deployment.denial(args.provider)
        if (args.build != manifest["archive"][:16]
                or install.content_id(install.package()) != manifest["archive"]):
            raise ValueError("outdated registration")
        if target is deployment.AMBIGUOUS:
            return
        reason = lifecycle.handle(home, args.provider, adapter, raw, manifest["git"], manifest["archive"], target)
        if target is None:
            answer = adapter.response(reason)
        elif reason is deployment.PASS:
            answer = {}
        elif reason is deployment.REQUESTED:
            answer = deployment.denial(args.provider, deployment.QUEUED)
        elif isinstance(reason, release.Denied):
            answer = deployment.denial(args.provider, reason.message)
        if isinstance(reason, str) and reason:
            atomic(home / (args.provider + ".last-request"), encode(int(time.time())))
    except Exception as error:
        # Never echo a transcript, prompt, file content, tool result or traceback.
        category = type(error).__name__
        if isinstance(error, ValueError) and str(error) in {
            "repository limit", "start isolated review inside the repository",
            "snapshot byte limit", "file limit", "snapshot time limit", "oversized event",
            "missing workspace", "invalid state integrity", "state inside workspace",
            "outdated registration", "Git unavailable at install", "refusing a filesystem or home root",
            "Git inventory failed", "Git inventory too large", "unsafe index path",
            "indirect parent", "file changed while reading", "invalid invoke_subagent",
            "invalid run_command", "invalid tool event", "invalid invocation", "invalid execution attempt",
            "missing conversation identity", "unexpected Antigravity hook event", "observed checkout replaced", "nested repository limit"
        }:
            category += " " + str(error)
        print("Assurance skipped. Run assurance doctor.", category, file=sys.stderr)
        try:
            atomic(home / (args.provider + ".error"), encode({"time": int(time.time()), "error": category}))
        except OSError:
            pass
    finally:
        print(json.dumps(answer))


def status(home, doctor):
    installed = read(home / "install.json", {})
    active = installed.get("archive", "")
    print("Data", home)
    if active:
        print("Installed build", active[:16])
        print("Registration alone does not confirm native approval or a successful review.")
    prefs = preferences(home)
    scopes = prefs.pop("isolated", {})
    print("Preferences", json.dumps(prefs))
    for name, rule in prefs.get("guards", {}).items():
        try:
            active_guard = (prefs["enabled"] and prefs["policy"] != "off"
                            and attribution.eligible(Path.home().resolve(), Path(name), home, prefs)
                            and attribution.identity(Path(name)) == rule["identity"])
        except (ValueError, OSError):
            active_guard = False
        print("Deployment guard", json.dumps(name), "configured" if active_guard else "check settings or checkout")
    print("Isolated Codex review workspaces", len(scopes))
    problems = []
    if scopes:
        try:
            root = measurement.workspace.discover(str(Path.cwd()))
        except ValueError:
            print("No reviewable workspace here")
        else:
            account = scopes.get(measurement.digest(str(root)))
            print("Isolated review here (Codex CLI and Antigravity CLI)", "configured" if account else "not configured")
            if doctor and account:
                try:
                    measurement.box.preflight()
                    if not all(Path(account[key]).is_file() for key in ("binary", "auth")):
                        problems.append("isolated Codex executable or file sign-in absent")
                except (ValueError, KeyError, OSError):
                    problems.append("isolated sandbox or account configuration unavailable")
    for name, adapter in install.ADAPTERS.items():
        prior = installed.get("providers", {}).get(name)
        if not prior:
            print(name, "not installed")
            continue
        folder = Path(prior["home"])
        print(name, "registered at", folder, "last review request", read(home / (name + ".last-request"), "none"))
        if doctor:
            print(adapter.TRUST)
            if folder != adapter.home().resolve():
                problems.append(name + " config location differs from this environment")
            if not shutil.which(adapter.EXECUTABLE):
                problems.append(
                    f"{adapter.CLIENT} ({adapter.EXECUTABLE}) not found on PATH. "
                    f"If you don't use it, skip this check or remove its hooks with "
                    f"assurance uninstall --{name}."
                )
            try:
                install.merge(name, read(folder / adapter.HOOKS), prior["hooks"], True)
                if install.content_id(install.original(folder / adapter.AGENT)) != prior["agent"]:
                    problems.append(name + " agent missing or edited")
            except (ValueError, KeyError, TypeError, AttributeError, OSError):
                problems.append(name + " registration missing, invalid or edited")
        if (home / (name + ".error")).exists():
            print(name, "last recorded hook error", read(home / (name + ".error")))
    if doctor and installed:
        for path, key in ((home / "assurance.pyz", "archive"), (Path(installed["launcher"]), "wrapper")):
            if install.content_id(install.original(path)) != installed[key]:
                problems.append(f"missing or modified {path}")
        for key in ("git", "interpreter"):
            if not installed.get(key) or not Path(installed[key]).is_file():
                problems.append(key + " unavailable")
        if not shutil.which("assurance"):
            print("Add to PATH", Path(installed["launcher"]).parent)
    for path, row in continuity.entries(home):
        label = "isolated" if row["isolated"] else "native"
        if row.get("failed_target"):
            label += " (failed snapshot, start a prompt with [assurance retry] to retry)"
        print("Pending review", row["provider"], row["id"], "session", path.parent.name[:12],
              "workspace", json.dumps(row["name"] or row["workspace"][:12]), label)
    files = sorted((home / "sessions").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files[:10]:
        try:
            state = lifecycle.load(path)
            version = state.get("build") or "unknown"
            source = ("current" if version == active and state["provider"] in installed.get("providers", {})
                      else "historical")
            latest = read(path.with_suffix(".current"))
            if latest != state["generation"]:
                print(state["provider"], path.stem[:10], "baseline_incomplete", source, version[:16],
                      "earlier snapshot superseded")
                continue
            print(state["provider"], path.stem[:10], state["status"], source, version[:16], "rounds", state["round"],
                  "previous", state["previous"], "snapshot", state.get("last", "")[:12])
            if "trace" in state:
                print("Process evidence session", state["trace"]["session"])
            if state.get("deployment"):
                print("Deployment review scope", json.dumps([k or "." for k in state["deployment"]]))
            if "checkouts" in state:
                print("Home turn, Git checkouts tracked", state["checkouts"])
            if state.get("separate"):
                print("Outside this review", json.dumps(state["separate"]))
            if unknown := continuity.noticed(path)["rows"]:
                print("Changed or unreadable, writer unknown",
                      json.dumps(sorted(name or "this project" for name in unknown)),
                      "(not pending, start a prompt with [assurance retry] to review)")
            if state["history"] and state["history"][-1].get("issue"):
                print("Review gap", state["history"][-1]["issue"])
            if doctor and ("busy_stops" in state or "stop_signal" in state):
                print("Busy stops", state.get("busy_stops", 0), "termination", state.get("stop_signal", "none"))
            if doctor and state["history"]:
                print(json.dumps(state["history"]))
        except (ValueError, KeyError, TypeError):
            problems.append(f"damaged state {path.name}")
    if problems:
        raise ValueError("\n".join(problems))


def main():
    args = parser().parse_args()
    action = args.action
    try:
        home = args.data or data_home()
        if action == "hook":
            return hook(home, args)
        if action in ("status", "doctor"):
            return status(home, action == "doctor")
        if action in ("preflight", "deployment"):
            return release.command(home, args)
        if action == "trace":
            raise SystemExit(process.run(home, args.handle, args.argv))
        if action == "measure":
            return measurement.display(measurement.measure(home, args.ticket))
        if action == "blind":
            return measurement.display(measurement.standalone(home, args.policy, args.dual))
        if action == "live":
            from . import live
            return live.run()
        with nullcontext() if args.dry_run else locked(home / "install.lock"):
            if action == "waive":
                return continuity.waive(home, args.id, args.dry_run)
            if action == "rollback":
                install.rollback(home, args.dry_run)
                if not args.dry_run:
                    measurement.purge(home)
                return
            if action in ("install", "uninstall"):
                selected = [k for k in install.ADAPTERS if args.all or getattr(args, k)]
                if not selected and action == "install":
                    raise ValueError("choose --codex, --antigravity, --claude or --all")
                install.change(home, selected or install.ADAPTERS, action == "uninstall", args.dry_run)
                if action == "uninstall" and not args.dry_run:
                    measurement.purge(home)
                return
            prefs = preferences(home)
            if action in ("guard", "unguard"):
                deployment.configure(home, prefs, args)
            elif action in ("blind-enable", "blind-disable"):
                if action == "blind-enable" and any(
                        str(measurement.workspace.discover(str(Path.cwd()))) in (root, rule.get("candidate"))
                        for root, rule in prefs.get("guards", {}).items()):
                    raise ValueError("deployment guards require native review")
                measurement.configure(home, prefs, action == "blind-enable")
            elif action in ("observe", "unobserve"):
                trace = getattr(args, "trace", False)
                if trace and (sys.platform != "linux" or not process.TRACER.is_file()):
                    raise ValueError("tracing requires Linux with /usr/bin/strace")
                attribution.configure(home, prefs, args.workspace, action == "observe", trace=trace)
            elif action == "policy":
                prefs["policy"] = args.level
            elif action in ("enable", "disable"):
                prefs["enabled"] = action == "enable"
            else:
                excluded = set(prefs["exclude"])
                path = str(args.workspace.expanduser().resolve())
                (excluded.add if action == "exclude" else excluded.discard)(path)
                prefs["exclude"] = sorted(excluded)
            print(json.dumps({k: v for k, v in prefs.items() if k != "isolated"}))
            if not args.dry_run:
                # Any user policy transition disarms outstanding continuations.
                with attribution.journal_lock(home):
                    atomic(home / "epoch", encode(secrets.token_hex(16)))
                    atomic(home / "preferences.json", encode(prefs))
                    (home / attribution.JOURNAL).unlink(missing_ok=True)
                measurement.purge(home)
                for path in (home / "sessions").glob("*.trace"):
                    if process.TAG.fullmatch(path.stem):
                        path.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError) as error:
        if action in {"measure", "blind"}:
            message = str(error) if type(error) is ValueError else type(error).__name__
            print(json.dumps({"status":"incomplete", "reason":message[:160]}))
            raise SystemExit(2)
        sys.exit(f"assurance: {error}")
