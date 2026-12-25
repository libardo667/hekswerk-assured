"""Plan changes in memory. Journal byte-exact originals before replacing anything."""
import base64
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import time
import zipfile

from . import antigravity, claude, codex
from .policy import BRIEF
from .storage import atomic, digest, encode, read, unique

ADAPTERS = {"codex": codex, "antigravity": antigravity, "claude": claude}


def package():
    source = Path(__file__).parent
    if not source.is_dir():  # Already running as the installed zipapp.
        return source.parent.read_bytes()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        def write(name, data):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3  # Fixed ZIP metadata for the same build ID on all hosts.
            archive.writestr(entry, data)

        write("__main__.py", "from assurance.cli import main\nmain()\n")
        for path in sorted(source.glob("*.py")):
            write("assurance/" + path.name, path.read_bytes())
    return stream.getvalue()


def shell(args):
    if any(any(c in a for c in "\n\r\0") for a in args):
        raise ValueError("invalid command path")
    if os.name == "nt":
        if any(any(c in a for c in '%!&|<>^"') for a in args):
            raise ValueError("unsafe Windows command path")
        return subprocess.list2cmdline(args)
    return shlex.join(args)


def original(path):
    if path.parent.name == "agents" and path.parent.is_symlink():
        raise ValueError(f"refusing symlink {path.parent}")
    if path.is_symlink():
        raise ValueError(f"refusing symlink {path}")
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"expected regular file {path}")
    return path.read_bytes()


def b64(data):
    return None if data is None else base64.b64encode(data).decode()


def unpack(data):
    return None if data is None else base64.b64decode(data, validate=True)


def decode(data):
    obj = {} if data is None else json.loads(data, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError("hook configuration needs an object")
    # json.loads accepts NaN and infinities, which cannot be written as JSON.
    encode(obj)
    return obj


def merge(name, current, registration, remove=False, positions=None):
    # Preserve the registration's slot across upgrades. Codex approvals can
    # depend on the group index, including those of unrelated handlers.
    positions = {} if positions is None else positions
    if "hooks" in registration:  # Codex and Claude group handlers by event
        hooks = current.setdefault("hooks", {})
        for event, groups in registration["hooks"].items():
            items = hooks.setdefault(event, [])
            if not isinstance(items, list):
                raise ValueError(f"expected an array at {event}")
            for group in groups:
                if remove:
                    if items.count(group) != 1:
                        raise ValueError(f"missing, edited or duplicate hook for {event}")
                    positions[event] = items.index(group)
                    items.pop(positions[event])
                elif group in items or "hekswerk-assured" in json.dumps(items):
                    raise ValueError(f"unmanaged assurance hook for {event}")
                else:
                    items.insert(positions.get(event, len(items)), group)
            if not items:
                del hooks[event]
    else:
        for key, value in registration.items():
            if remove:
                if current.get(key) != value:
                    raise ValueError(f"missing or edited group {key}")
                del current[key]
            elif key in current:
                raise ValueError(f"unmanaged hook group {key}")
            else:
                current[key] = value
    return positions


def render(config):
    # Keep the owner's text readable. Escape only what UTF-8 cannot carry.
    text = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    try:
        return text.encode()
    except UnicodeEncodeError:
        return (json.dumps(config, indent=2) + "\n").encode()


def content_id(data):
    return digest(data) if data is not None else None


def mode_matches(path, data, mode):
    return data is None or os.name == "nt" or stat.S_IMODE(path.stat().st_mode) == mode


class Plan:
    def __init__(self, home):
        self.home = home
        self.changes = {}
        self.originals = {}
        self.modes = {}

    def inspect(self, path):
        if path not in self.originals:
            self.originals[path] = original(path)
            self.modes[path] = (stat.S_IMODE(path.stat().st_mode)
                                if self.originals[path] is not None else 0o600)
        return self.originals[path]

    def add(self, path, data, mode=None):
        before = self.inspect(path)
        if path in self.changes:
            raise ValueError(f"conflicting paths {path}")
        prior_mode = self.modes[path]
        new_mode = prior_mode if mode is None else mode
        if before != data or new_mode != prior_mode and os.name != "nt":
            self.changes[path] = (before, data, prior_mode, new_mode)

    def commit(self, dry):
        if not self.changes:
            print("No changes")
            return
        for path, (_, data, _, _) in self.changes.items():
            print("remove" if data is None else "write", path)
        if dry:
            return
        journal = self.home / "backups" / (str(time.time_ns()) + ".json")
        before = [{"path": str(path), "before": b64(old), "mode": mode,
                   "after": content_id(new), "after_mode": newmode}
                  for path, (old, new, mode, newmode) in self.changes.items()]
        atomic(journal, encode(before))
        print("Backup", journal)
        done = []
        try:
            for path, (old, new, mode, newmode) in self.changes.items():
                if original(path) != old or not mode_matches(path, old, mode):
                    raise ValueError(f"concurrent edit at {path}")
                if new is None:
                    path.unlink()
                else:
                    atomic(path, new, newmode)
                done.append(path)
        except BaseException:
            for path in reversed(done):
                old, new, mode, newmode = self.changes[path]
                if original(path) == new and mode_matches(path, new, newmode):
                    if old is None:
                        path.unlink()
                    else:
                        atomic(path, old, mode)
            # Keep the backup for inspection, but a completely reversed
            # transaction must not mask the last successful rollback target.
            if all(original(path) == old and mode_matches(path, old, mode)
                   for path, (old, _, mode, _) in self.changes.items()):
                journal.rename(journal.with_suffix(".reverted"))
            raise


def rollback(home, dry):
    plan = Plan(home)
    last = max((home / "backups").glob("*.json"), default=None)
    if not last:
        raise ValueError("no prior transaction")
    for entry in read(last):
        path = Path(entry["path"])
        data = unpack(entry["before"])
        current = plan.inspect(path)
        if current == data and mode_matches(path, current, entry["mode"]):
            continue
        # Older journals lack the resulting mode. Existing files normally
        # retain their original permissions. Refuse ambiguous changes.
        expected = entry.get("after_mode", entry["mode"] if data is not None else plan.modes[path])
        if content_id(current) != entry["after"] or not mode_matches(path, current, expected):
            raise ValueError(f"rollback would overwrite later changes at {path}")
        plan.add(path, data, entry["mode"])
    plan.commit(dry)


def change(home, selected, remove, dry):
    plan = Plan(home)
    manifest = home / "install.json"
    installed = decode(plan.inspect(manifest))
    registry = installed.get("providers", {})
    archive = home / "assurance.pyz"
    binary = package()
    bindir = Path(os.environ.get("ASSURANCE_BIN", home / "bin" if "ASSURANCE_HOME" in os.environ
                                 or os.name == "nt" else Path.home() / ".local/bin"))
    if not bindir.is_absolute():
        raise ValueError("ASSURANCE_BIN must be absolute")
    launcher = Path(installed.get("launcher", bindir / ("assurance.cmd" if os.name == "nt" else "assurance")))
    args = [sys.executable, "-I", "-S", str(archive), "--data", str(home)]
    # Leave the batch context before Python can remove or replace this file.
    # cmd expands the arguments first. Only the empty GOTO's diagnostic is
    # redirected. Python runs synchronously and supplies the final exit code.
    wrapper = (("@(goto) 2>nul & " + shell(args) + " %*\r\n") if os.name == "nt"
               else "#!/bin/sh\nexec " + shell(args) + ' "$@"\n').encode()
    for path, field in ((launcher, "wrapper"), (archive, "archive")):
        if content_id(plan.inspect(path)) != installed.get(field):
            raise ValueError(f"unmanaged or modified {path}")
    if not remove:
        plan.add(launcher, wrapper, 0o700)
        selected = set(selected) | set(registry)  # all installed hooks follow a shared runtime
    for name in sorted(selected):
        adapter = ADAPTERS[name]
        prior = registry.get(name)
        if remove and not prior:
            continue
        directory = Path(prior["home"]) if prior else adapter.home()
        if not directory.is_absolute():
            raise ValueError("provider configuration path must be absolute")
        directory = directory.resolve()
        hooks = directory / adapter.HOOKS
        agent = directory / adapter.AGENT
        before = plan.inspect(hooks)
        current = decode(before)
        old_agent = plan.inspect(agent)
        positions = {}
        if prior:
            if content_id(old_agent) != prior["agent"]:
                raise ValueError(f"modified agent at {agent}")
            positions = merge(name, current, prior["hooks"], True)
        elif old_agent is not None:
            raise ValueError(f"existing agent at {agent}")
        if remove:
            original_bytes = unpack(prior["original"])
            pristine = decode(original_bytes)
            if "hooks" in prior["hooks"]:
                for event, groups in pristine.get("hooks", {}).items():
                    if groups == [] and event in prior["hooks"]["hooks"]:
                        current["hooks"].setdefault(event, [])
            if "hooks" in prior["hooks"] and not current["hooks"] and "hooks" not in pristine:
                del current["hooks"]
            output = (original_bytes if encode(current) == encode(pristine)
                      else render(current))
            plan.add(hooks, output)
            plan.add(agent, None)
            del registry[name]
        else:
            adapter.check_collision(directory)
            command = shell(args + ["hook", name, digest(binary)[:16]])
            registration = adapter.registration(command)
            merge(name, current, registration, positions=positions)
            definition = adapter.agent(BRIEF).encode()
            plan.add(agent, definition)
            previous = decode(before)
            if encode(current) != encode(previous):
                if name == "antigravity":
                    current = {k: current[k] for k in previous if k in current} | current
                plan.add(hooks, render(current))
            registry[name] = dict(home=str(directory), agent=digest(definition), hooks=registration,
                                  original=prior["original"] if prior else b64(before))
            print(name, adapter.TRUST)
    if registry:
        if not remove:
            git = shutil.which("git")
            installed.update(launcher=str(launcher), wrapper=digest(wrapper), archive=digest(binary),
                             git=str(Path(git).resolve()) if git and Path(git).is_absolute() else None,
                             interpreter=sys.executable)
        installed["providers"] = registry
        plan.add(manifest, encode(installed))
        if not remove:
            # Switch the shared runtime only after retiring old hook commands
            # and recording the new digest. A mixed installation skips hooks.
            plan.add(archive, binary)
    elif installed:
        for path in (manifest, archive, launcher):
            plan.add(path, None)
    plan.commit(dry)
