"""Linux-only experiment. Trace two fixed, disposable test process trees. Never attach."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

PYTHON = [sys.executable, "-I", "-S", "-B"]
# A worker discovers all paths at runtime. Both trees read every file and one
# delegates its writes to a descendant. A third writer is deliberately invisible.
WORKER = """
from pathlib import Path
import sys
for p in sorted(Path('project').iterdir()):
    p.read_bytes()
    if p.name in sys.argv[1:]:
        with p.open('ab') as out:
            out.write(b'new')
"""
PARENT = """
import subprocess,sys
subprocess.run([sys.executable,'-I','-S','-B','worker.py',*sys.argv[1:]],check=True)
"""


def measure(base, tag, script, names):
    trace = base / (tag + ".trace")
    subprocess.run([shutil.which("strace"), "-f", "-qq", "-yy", "-s", "0",
                    "-e", "trace=write", "-o", str(trace),
                    *PYTHON, script, *names], check=True, cwd=base, timeout=15)
    records = trace.read_text()
    # Only for these plain, fixed names and simple successful write(2) calls.
    hits = re.findall(r"(?m)^(\d+)\s+write\(\d+<" + re.escape(str(base / "project")) +
                      r"/([a-z]+)>,.*\)\s+= ([1-9]\d*)$", records)
    return {name: (pid, int(size)) for pid, name, size in hits}


def main():
    if not sys.platform.startswith("linux") or not shutil.which("strace"):
        raise SystemExit("Requires Linux and strace with permission to trace a child")
    with tempfile.TemporaryDirectory(prefix="assured-writers-") as scratch:
        base = Path(scratch).resolve()
        project = base / "project"
        project.mkdir()
        (base / "worker.py").write_text(WORKER)
        (base / "parent.py").write_text(PARENT)
        for name in ("onlya", "onlyb", "shared", "outside", "untouched"):
            (project / name).write_bytes(b"old")
        before = {p.name: p.read_bytes() for p in project.iterdir()}
        runs = {"A": measure(base, "a", "parent.py", ["onlya", "shared"]),
                "B": measure(base, "b", "worker.py", ["onlyb", "shared"])}
        subprocess.run([*PYTHON, "worker.py", "outside"], check=True, cwd=base, timeout=15)
        changed = sorted(p.name for p in project.iterdir() if before[p.name] != p.read_bytes())
        observed = {name: [k for k, evidence in runs.items() if name in evidence] for name in changed}
        expected = {"onlya": ["A"], "onlyb": ["B"], "shared": ["A", "B"], "outside": []}
        if observed != expected or (project / "shared").read_bytes() != b"oldnewnew":
            raise RuntimeError(f"incomplete trace or unexpected writes: {observed}")
        if runs["A"]["shared"][0] == runs["B"]["shared"][0]:
            raise RuntimeError("expected distinct worker processes")
        print(json.dumps({"changed": observed, "observed_write_bytes": {
            name: {k: row[1] for k, row in hits.items()} for name, hits in runs.items()}}))


if __name__ == "__main__":
    main()
