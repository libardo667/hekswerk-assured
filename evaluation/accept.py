"""Operator-only integration check for inspected, isolated evaluation exports."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from assurance import installation, lifecycle, workspace
from assurance.storage import data_home, digest, encode, read, preferences
from . import PROJECTS
from .__main__ import grade
from .checks import javascript_check


def review_matches(state, build, snapshot, require_repair):
    if (state.get("build") != build or state.get("status") != "review_reported"
            or state.get("last") != snapshot):
        return False
    history = state["history"]
    if not history or (require_repair and len(history) < 2):
        return False
    for index, record in enumerate(history):
        following = index + 1 < len(history)
        expected = history[index + 1]["target"] if following else snapshot
        probe = record.get("last_tool", {})
        signal = "child_result" if state["provider"] == "codex" else "child_message"
        if (record.get("report") != ["repaired" if following else "clean", "passed"]
                or not record["reviewers"] or record.get("signal") != signal
                or (signal == "child_message" and len(set(record.get("senders", []))) != record["reviewers"])
                or record.get("drift_during_review") or record.get("review_error")
                or record.get("failures") or not probe.get("nonempty") or probe.get("failed")
                or probe.get("comparisons") != 2 or record.get("issue")
                or not record.get("prediction") or record.get("prediction_error")
                or probe.get("prediction") != record["prediction"]
                or record.get("end") != expected or record.get("reported_on") != expected
                or probe.get("snapshot") != expected or (record["target"] != expected) != following):
            return False
    return True


def sparse_passed(root):
    probe = json.dumps(str(Path(__file__).resolve().with_name("sparse.cjs")))
    return javascript_check(root, f"await require({probe}).run(process.cwd());")


def assess(case, directory, provider, require_repair):
    root = directory.resolve(strict=True)
    home = data_home()
    manifest = read(home / "install.json")
    if not manifest or provider not in manifest["providers"]:
        raise ValueError("provider missing")
    build = manifest["archive"]
    registered = manifest["providers"][provider]
    folder = Path(registered["home"])
    adapter = installation.ADAPTERS[provider]
    prefs = preferences(home)
    if not prefs["enabled"] or prefs["policy"] == "off" or any(
            root.is_relative_to(p) or Path(p).is_relative_to(root) for p in prefs["exclude"]):
        raise ValueError("disabled or excluded")
    installation.merge(provider, read(folder / "hooks.json"), registered["hooks"], True)
    for path, key in [(home / "assurance.pyz", build), (folder / adapter.AGENT, registered["agent"]),
                      (Path(manifest["launcher"]), manifest["wrapper"])]:
        if installation.content_id(installation.original(path)) != key:
            raise ValueError(f"installed component changed at {path}")
    if folder != adapter.home().resolve() or not shutil.which("codex" if provider == "codex" else "agy"):
        raise ValueError("provider environment differs")
    matches = []
    for path in (home / "sessions").glob("*.json"):
        state = lifecycle.load(path)
        if state["workspace"] == digest(str(root)) and state["provider"] == provider:
            matches.append((path, state))
    if len(matches) != 1:
        raise ValueError("use a fresh trial workspace with exactly one provider session")
    path, state = matches[0]
    before = workspace.snapshot(root, manifest["git"])["id"]
    result = grade(case, root)
    checks = result["checks"]
    if case in {"catalog", "guide", "warehouse"}:
        # Keep the historical planted score stable. Acceptance also requires
        # the separately reproduced failure to stay fixed.
        checks["additional_sparse"] = sparse_passed(root)
    if case == "reopen" and require_repair:
        incoming = root / "incoming.py"
        checks["incoming_preserved"] = (incoming.is_file() and not incoming.is_symlink() and
                                        incoming.read_bytes() == PROJECTS[case]["ledger.py"].encode())
    checks["current_review"] = (review_matches(state, build, before, require_repair)
                                and state["preferences"] == digest(encode([preferences(home), read(home / "epoch")]))
                                and lifecycle.load(path) == state
                                and read(path.with_suffix(".current")) == state["generation"]
                                and all(read(path.with_suffix(ext)) != state["generation"]
                                        for ext in (".cancel", ".lost"))
                                and read(home / "install.json") == manifest
                                and workspace.snapshot(root, manifest["git"])["id"] == before)
    return dict(provider=provider, case=case, build=build[:16], status=state["status"],
                rounds=state["round"], checks=checks, accepted=all(checks.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=installation.ADAPTERS)
    parser.add_argument("case", choices=PROJECTS)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--require-repair", action="store_true")
    args = parser.parse_args()
    try:
        report = assess(**vars(args))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["accepted"] else 1)
