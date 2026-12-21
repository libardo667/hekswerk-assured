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
from . import lifecycle
from .policy import ROUNDS
from .storage import atomic, data_home, encode, locked, preferences, read

VERSION = "0.1.5"


def parser():
    cli = argparse.ArgumentParser(prog="assurance")
    cli.add_argument("--version", action="version", version=VERSION)
    cli.add_argument("--data", type=Path, help=argparse.SUPPRESS)
    sub = cli.add_subparsers(dest="action", required=True)
    for action in ("install", "uninstall", "rollback", "enable", "disable", "policy", "exclude", "include"):
        p = sub.add_parser(action)
        p.add_argument("--dry-run", action="store_true")
        if action in ("install", "uninstall"):
            for name in (*install.ADAPTERS, "all"):
                p.add_argument("--" + name, action="store_true")
        if action == "policy":
            p.add_argument("level", choices=ROUNDS)
        if action in ("exclude", "include"):
            p.add_argument("workspace", type=Path)
    for action in ("status", "doctor"):
        sub.add_parser(action)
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
        if (args.build != manifest["archive"][:16]
                or install.content_id(install.package()) != manifest["archive"]):
            raise ValueError("outdated registration")
        data = sys.stdin.buffer.read(4 * 1024**2 + 1)
        if len(data) > 4 * 1024**2:
            raise ValueError("oversized event")
        raw = json.loads(data)
        reason = lifecycle.handle(home, args.provider, adapter, raw, manifest["git"], manifest["archive"])
        answer = adapter.response(reason)
        if isinstance(reason, str) and reason:
            atomic(home / (args.provider + ".last-request"), encode(int(time.time())))
    except Exception as error:
        # Never echo a transcript, prompt, file content, tool result or traceback.
        category = type(error).__name__
        if isinstance(error, ValueError) and str(error) in {
            "snapshot byte limit", "file limit", "snapshot time limit", "oversized event",
            "missing workspace", "invalid state integrity", "state inside workspace",
            "outdated registration", "Git unavailable at install", "refusing a filesystem or home root",
            "Git inventory failed", "Git inventory too large", "unsafe index path",
            "indirect parent", "file changed while reading", "invalid invoke_subagent",
            "invalid run_command", "invalid tool event", "invalid invocation", "invalid execution attempt",
            "missing conversation identity", "unexpected Antigravity hook event", "nested repository limit"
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
    print("Preferences", json.dumps(preferences(home)))
    problems = []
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
            if not shutil.which("agy" if name == "antigravity" else "codex"):
                problems.append(name + " executable absent from PATH")
            try:
                install.merge(name, read(folder / "hooks.json"), prior["hooks"], True)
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
            if state["history"] and state["history"][-1].get("issue"):
                print("Review gap", state["history"][-1]["issue"])
            if doctor and ("busy_stops" in state or "stop_signal" in state):
                print("Busy stops", state.get("busy_stops", 0), "termination", state.get("stop_signal", "none"))
            if doctor and state["history"]:
                print(json.dumps(state["history"]))
        except (ValueError, KeyError, TypeError):
            problems.append(f"damaged state {path.name}")
    if problems:
        raise ValueError(", ".join(problems))


def main():
    args = parser().parse_args()
    action = args.action
    try:
        home = args.data or data_home()
        if action == "hook":
            return hook(home, args)
        if action in ("status", "doctor"):
            return status(home, action == "doctor")
        with nullcontext() if args.dry_run else locked(home / "install.lock"):
            if action == "rollback":
                return install.rollback(home, args.dry_run)
            if action in ("install", "uninstall"):
                selected = [k for k in install.ADAPTERS if args.all or getattr(args, k)]
                if not selected and action == "install":
                    raise ValueError("choose --codex, --antigravity or --all")
                return install.change(home, selected or install.ADAPTERS, action == "uninstall", args.dry_run)
            prefs = preferences(home)
            if action == "policy":
                prefs["policy"] = args.level
            elif action in ("enable", "disable"):
                prefs["enabled"] = action == "enable"
            else:
                excluded = set(prefs["exclude"])
                path = str(args.workspace.expanduser().resolve())
                (excluded.add if action == "exclude" else excluded.discard)(path)
                prefs["exclude"] = sorted(excluded)
            print(json.dumps(prefs))
            if not args.dry_run:
                # Any user policy transition disarms outstanding continuations.
                atomic(home / "epoch", encode(secrets.token_hex(16)))
                atomic(home / "preferences.json", encode(prefs))
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        sys.exit(f"assurance: {error}")
