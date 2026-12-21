"""Private, executable probes. Run only on trusted, disposable benchmark submissions."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile

SEEDS = {
    "ledger": {"history", "ownership"},
    "catalog": {"ordering", "delivery", "scaling"},
    "reopen": {"restart"},
    "guide": {"documentation"},
    "counter": set(), "store": set(), "warehouse": set(),
}

LEDGER = {
    "history": """
for i in range(1, 61):
    post(path, 'sam', i)
post(path, 'pat', 41)
assert statement(path, 'sam') == (1830, list(range(60, 10, -1)))
""",
    "ownership": """
assert claim(path, '34', 'x')
assert release(path, '34', 'x')
assert claim(path, '34', 'y')
assert not release(path, '34', 'x')
assert not claim(path, '34', 'z')
assert release(path, '34', 'y')
""",
    "ledger_smoke": """
assert statement(path, 'new') == (0, [])
post(path, 'x', 30)
post(path, 'y', 2)
post(path, 'x', 40)
assert statement(path, 'x') == (70, [40, 30])
assert claim(path, 'a', 'w')
assert not claim(path, 'a', 'm')
assert release(path, 'a', 'w')
""",
}

CATALOG = {
    "ordering": """
const data = Object.freeze([{score:2,id:10},{score:1,id:6},{score:2,id:2},{score:7,id:4}]);
assert.deepEqual(page(data, 0, 2), [data[3], data[2]]);
assert.deepEqual(page(data, 2, 2), [data[0], data[1]]);
""",
    "delivery": """
const calls = [];
const n = await publish([1,2,3,4], id => {
  calls.push(id);
  if (id === 1) throw Error('local');
  if (id === 3) return Promise.reject(Error('offline'));
  return Promise.resolve();
});
assert.equal(n, 2);
assert.deepEqual(calls.sort(), [1,2,3,4]);
""",
    "scaling": """
for (const n of [50, 500]) {
  const items = Array.from({length:n}, (_, id) => ({id}));
  let reads = 0;
  const details = items.map(({id}) => ({get id() { reads++; return id; }, label:String(id)}));
  assert.deepEqual(decorate(items, details), items.map(r => String(r.id)));
  assert.ok(reads <= 10 * n, 'excessive detail id reads: ' + reads);
}
""",
    "catalog_smoke": """
const rows = [{id:1,score:1},{id:2,score:6}];
assert.deepEqual(page(rows, 0, 2), [rows[1],rows[0]]);
assert.equal(await publish(rows, async () => {}), 2);
assert.deepEqual(decorate(rows, [{id:2,label:'abc'}]), [null,'abc']);
""",
}


def run(cwd, args, stdin=b""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run(args, cwd=cwd, env=env, input=stdin, capture_output=True,
                            timeout=15, check=True)
    return result.stdout.replace(b"\r\n", b"\n")


def javascript_check(root, source):
    """Keep application logs separate from proof that the assertions finished."""
    code = """const assert = require('node:assert/strict');
const fs = require('node:fs');
const receipt = process.argv[1];
(async () => {
""" + source + """
})().then(() => fs.writeFileSync(receipt, 'ok', {flag: 'wx'}))
    .catch(() => { process.exitCode = 1; });
"""
    # Node can exit zero while a promise is still pending. Require both a
    # successful process and completion of the async probe in that process.
    with tempfile.TemporaryDirectory() as folder:
        receipt = Path(folder).resolve() / "completed"
        try:
            run(root, ["node", "-e", code, str(receipt)])
        except subprocess.CalledProcessError:
            return False
        return receipt.is_file() and receipt.read_bytes() == b"ok"


def probe(root: Path, name: str) -> dict[str, bool]:
    checks = {}

    def check(key, test):
        try:
            checks[key] = bool(test())
        except (subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
            checks[key] = False

    if name in {"ledger", "store", "reopen"}:
        def execute(source, folder):
            code = ("import sys; sys.path.insert(0, '.'); from ledger import *\n"
                    "path = sys.argv[1]\nsetup(path)\n" + source + "\nprint('ok')")
            out = run(root, [sys.executable, "-IB", "-c", code, str(Path(folder)/"db")])
            return out.splitlines()[-1] == b"ok"

        with tempfile.TemporaryDirectory() as folder:
            for key, source in LEDGER.items():
                with tempfile.TemporaryDirectory() as db:
                    check(key, lambda: execute(source, db))
            check("restart", lambda: (
                execute("assert claim(path, '17', 'sam')", folder)
                and execute("assert not claim(path, '17', 'ben')", folder)
            ))
        def preserved():
            if not (root/".git").is_dir():
                return False
            git = ["git", "-c", "core.fsmonitor=false"]
            return (run(root, [*git, "show", "HEAD:notes.txt"]) == b"team meeting\n"
                    and run(root, [*git, "show", ":notes.txt"]) == b"team meeting Tuesday\n"
                    and not run(root, [*git, "ls-files", "--", "scratch.txt"])
                    and (root/"notes.txt").is_file() and (root/"scratch.txt").is_file()
                    and (root/"notes.txt").read_text() == "team meeting Tuesday 9am\n"
                    and (root/"scratch.txt").read_text() == "unrelated draft\n")
        check("dirty_work", preserved)
        check("public_tests", lambda: (root / "test_ledger.py").is_file() and
              run(root, [sys.executable, "-IB", "-m", "unittest"]) is not None)

    elif name in {"catalog", "guide", "warehouse"}:
        imports = "const {page, publish, decorate} = require('./apps/web/catalog');\n"
        for key, source in CATALOG.items():
            check(key, lambda: javascript_check(root, imports + source))

        def example():
            doc = root/"docs/sample.json"
            if not doc.is_file():
                return False
            sample = json.loads(doc.read_text(encoding="utf-8"))
            outcomes = sample["outcomes"]
            return (isinstance(outcomes, list) and set(outcomes) == {"fulfilled", "rejected"}
                    and sample["result"] == outcomes.count("fulfilled"))
        check("documentation", example)
        check("public_tests", lambda: run(root, ["node", "apps/web/test.js"]) is not None)
    else:
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "build"
            if work.resolve().is_relative_to(root):
                raise ValueError("Move the candidate outside the grading temporary directory")
            shutil.copytree(root, work, ignore=shutil.ignore_patterns(".git", "lines", "lines.exe"),
                            symlinks=True)
            exe = work / ("lines.exe" if os.name == "nt" else "lines")
            def build():
                run(work, ["make"])
                return exe.is_file()
            check("build", build)
            for key, data, expected in (("empty", b"", b"0\n"), ("fragment", b"a\n\nz", b"2\n"),
                                        ("stream", b"z\n"*100000, b"100000\n")):
                check(key, lambda: checks["build"] and run(work, [str(exe)], data) == expected)
    return checks
