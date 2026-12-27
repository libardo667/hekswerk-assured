"""Pin linked Git worktrees and export verified regular files without checkout filters."""
import hashlib
import os
from pathlib import Path
import re
import stat
import time

from . import attribution, workspace
from .storage import digest, encode


def repositories(live, candidate, git):
    paths = []
    for root in (live, candidate):
        if not git or not Path(git).is_absolute():
            raise ValueError("Git unavailable at install")
        # Older Git versions can fetch missing objects during a read.
        keys = workspace.git(root, git, "config", "--name-only", "--list").lower().splitlines()
        if any(k == b"extensions.partialclone" or k.endswith(b".promisor") for k in keys):
            raise ValueError("release review requires a full local repository")
        raw = workspace.git(root, git, "rev-parse", "--path-format=absolute",
                            "--git-common-dir", "--absolute-git-dir")
        common, local = (Path(os.fsdecode(s)).resolve() for s in raw.splitlines())
        paths.append((common, local))
    if paths[0][0] != paths[1][0] or paths[0][1] == paths[1][1]:
        raise ValueError("choose two different linked worktrees of one repository")
    return [str(paths[0][0]), str(paths[0][1]), str(paths[1][1])]


def configure(data, prefs, live, rule, args, git):
    candidate = args.candidate.expanduser().absolute()
    name = args.profile
    path = Path(args.rollout)
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", name)
            or not attribution.eligible(Path.home().resolve(), candidate, data, prefs)
            or attribution.overlaps(live, candidate)):
        raise ValueError("choose a simple profile name and an eligible linked candidate under home")
    if (path.is_absolute() or ".." in path.parts or path.suffix != ".py"
            or (candidate/path).resolve() != candidate/path or not (candidate/path).is_file()):
        raise ValueError("choose a regular Python rollout relative to the candidate root")
    for root, other in prefs["guards"].items():
        if Path(root) == live:
            continue
        if (name == other.get("profile") or attribution.overlaps(candidate, Path(root))
                or other.get("candidate") and attribution.overlaps(candidate, Path(other["candidate"]))):
            raise ValueError("overlapping candidate or duplicate profile name")
    rule.update(profile=name, candidate=str(candidate), rollout=path.as_posix(),
                candidate_identity=attribution.identity(candidate),
                repository=repositories(live, candidate, git))


def tree(root, git, deadline, *, export=None, candidate=False, capacity=None):
    index, commit = workspace.inventory(root, git, deadline)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("commit the release first")
    records = workspace.git(root, git, "ls-tree", "-r", "-z", commit)
    files = {}
    for entry in records.split(b"\0"):
        if not entry:
            continue
        meta, raw = entry.split(b"\t", 1)
        mode, kind, oid = meta.decode("ascii").split()
        name = os.fsdecode(raw)
        if (mode not in ("100644", "100755") or kind != "blob" or ".git" in Path(name.lower()).parts
                or Path(name).as_posix() != name or "\\" in name or ":" in name):
            raise ValueError("release requires portable regular Git files")
        if index.pop(name, None) != f"{mode} {oid} 0":
            raise ValueError("index differs from committed release")
        files[name] = (mode, oid)
    # A local dependency link is never followed or included in the export.
    if candidate and index.get("node_modules") == "" and (root/"node_modules").is_symlink():
        del index["node_modules"]
    if index:
        raise ValueError("unaccounted release inputs, commit or remove them first")
    remaining = workspace.MAX_BYTES
    manifest = {}
    for name, (mode, oid) in files.items():
        path = workspace.safe(root, name)
        info = path.lstat()
        remaining -= info.st_size
        if remaining < 0 or time.monotonic() > deadline:
            raise ValueError("release inventory limit")
        if capacity is not None and workspace.MAX_BYTES - remaining > capacity:
            raise ValueError("release staging limit reached")
        if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and
                bool(info.st_mode & stat.S_IXUSR) != (mode == "100755")):
            raise ValueError("release file type or mode changed")
        content = workspace.content(path, info.st_size + 1)
        blob = hashlib.new("sha1" if len(oid) == 40 else "sha256", usedforsecurity=False)
        blob.update(f"blob {len(content)}\0".encode())
        blob.update(content)
        if blob.hexdigest() != oid:
            raise ValueError("working files differ from committed release")
        manifest[name] = [mode, digest(content)]
        if export:
            target = workspace.safe(export, name)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with target.open("xb") as out:
                out.write(content)
            target.chmod(0o700 if mode == "100755" else 0o600)
    return commit, manifest


def verify_export(stage, manifest, deadline):
    if stage.resolve() != stage or not stage.is_dir():
        raise ValueError("missing or indirect release artifact")
    pending = set(manifest)
    dirs = {parent for name in manifest for parent in Path(name).parents}
    stack = [stage]
    remaining = workspace.MAX_BYTES
    while stack:
        folder = stack.pop()
        for path in folder.iterdir():
            rel = path.relative_to(stage)
            if time.monotonic() > deadline or path.is_symlink():
                raise ValueError("indirect artifact or inspection timeout")
            if path.is_dir() and rel in dirs:
                stack.append(path)
                continue
            name = rel.as_posix()
            if name not in pending or not path.is_file():
                raise ValueError("unexpected file in release artifact")
            pending.remove(name)
            mode, fingerprint = manifest[name]
            info = path.stat()
            remaining -= info.st_size
            if (remaining < 0 or (os.name != "nt" and stat.S_IMODE(info.st_mode) !=
                                  (0o700 if mode == "100755" else 0o600))
                    or workspace.content(path, info.st_size + 1, fingerprint=hashlib.sha256()) != fingerprint):
                raise ValueError("release artifact changed")
    if pending:
        raise ValueError("incomplete release artifact")
    return workspace.MAX_BYTES - remaining


def inspect(data, prefs, live, rule, git, stage, *, create=False, capacity=None):
    deadline = time.monotonic() + 10
    dev = Path(rule["candidate"])
    for root, identity in ((live, rule["identity"]), (dev, rule["candidate_identity"])):
        if (not attribution.eligible(Path.home().resolve(), root, data, prefs)
                or attribution.identity(root) != identity):
            raise ValueError("release checkout excluded or replaced")
    if repositories(live, dev, git) != rule["repository"]:
        raise ValueError("release repository changed")
    base, before = tree(live, git, deadline)
    if create:
        if stage.resolve() != stage:
            raise ValueError("indirect artifact directory")
        stage.mkdir(mode=0o700, parents=True)
    target, after = tree(dev, git, deadline, export=stage if create else None, candidate=True, capacity=capacity)
    if base == target or workspace.git(live, git, "merge-base", base, target).strip().decode() != base:
        raise ValueError("expected a new fast-forward candidate")
    if any(name not in after for name in [rule["rollout"], *rule["scripts"]]):
        raise ValueError("commit all configured deployment scripts in the candidate")
    size = verify_export(stage, after, deadline)
    for root, commit in ((live, base), (dev, target)):
        if workspace.git(root, git, "rev-parse", "HEAD").strip().decode() != commit:
            raise ValueError("release moved during inspection")
    changed = sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
    return dict(base=base, target=target, before=digest(encode(before)), artifact=digest(encode(after)), bytes=size,
                live_identity=rule["identity"], candidate_identity=rule["candidate_identity"],
                rollout=rule["rollout"], script=after[rule["rollout"]][1], count=len(changed),
                paths=changed[:16], configuration=digest(encode(rule)), candidate=str(dev), live=str(live))
