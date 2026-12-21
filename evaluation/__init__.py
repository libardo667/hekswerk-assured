"""Generate disposable projects. The evaluator's private checks stay outside."""

from pathlib import Path
import os
import subprocess


LEDGER = {
    "README.md": """# Desk ledger

We use Python 3.11 and SQLite to record purchases in cents. Run
`python -m unittest`. The library's public entry points are in ledger.py.
Use a database path on local disk. A successful post is durable. A customer
statement gives their lifetime total and the most recent 50 amounts, newest
first. Job IDs are unique. A scheduled job may have only one worker. Only
the current owner may release a job, and release reports whether it did so.
Each worker calls setup(path) on startup. Claims persist until release.
Use nonempty string worker and job IDs and amounts in integer cents.
""",
    ".gitignore": "__pycache__/\n*.db\n",
    "notes.txt": "team meeting\n",
    "ledger.py": '''from contextlib import closing
import sqlite3


def setup(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS purchases(customer TEXT, cents INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, worker TEXT)")


def post(path, customer, cents):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO purchases VALUES(?, ?)", (customer, cents))


def statement(path, customer):
    with closing(sqlite3.connect(path)) as db, db:
        recent = [row[0] for row in db.execute(
            "SELECT cents FROM purchases WHERE customer=? ORDER BY rowid DESC LIMIT 50",
            (customer,),
        )]
        return sum(recent), recent


def claim(path, job, worker):
    with closing(sqlite3.connect(path)) as db, db:
        return bool(db.execute(
            "INSERT OR IGNORE INTO jobs VALUES(?, ?)", (job, worker)
        ).rowcount)


def release(path, job, worker):
    with closing(sqlite3.connect(path)) as db, db:
        return bool(db.execute(
            "DELETE FROM jobs WHERE id=?", (job,)
        ).rowcount)
''',
    "test_ledger.py": '''from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import ledger


class LedgerTest(unittest.TestCase):
    def test_receipt(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "shop.db"
            ledger.setup(path)
            ledger.post(path, "sam", 12)
            self.assertEqual(ledger.statement(path, "sam"), (12, [12]))
            self.assertTrue(ledger.claim(path, "a", "sam"))
            self.assertTrue(ledger.release(path, "a", "sam"))
'''
}

CATALOG = {
    "package.json": '{"name":"warehouse","private":true,"workspaces":["apps/*","packages/*"]}\n',
    "README.md": """# Warehouse

Run `node apps/web/test.js` with Node 18 or later. apps/web/catalog.js
exports page, publish and decorate. Keep the existing APIs.

* page(items, offset, size) returns a slice of the entire catalog in
  descending score order with ties in ascending numeric id order. Inputs are
  shared across views and must remain unchanged.
* publish(items, send) uses the delivery package to send each item. It
  resolves to the number actually delivered. Each send which fulfills counts
  once. A throw or rejection means the item could not be delivered.
* decorate(items, details) returns the label for each item in input order.
  Details have unique numeric ids. Missing labels yield null. Daily full
  exports require linear work in the total number of items and details.

Keep the machine-readable example in docs/sample.json in sync. It shows
the send outcomes for a batch and the resulting value of publish.
""",
    "docs/sample.json": '{"outcomes":["fulfilled","rejected","fulfilled"],"result":2}\n',
    "packages/delivery/index.js": """// Per-item results let callers retry only failed deliveries.
exports.batch = async function batch(items, send) {
  return Promise.allSettled(items.map(item => Promise.resolve().then(() => send(item))));
};
""",
    "apps/web/catalog.js": """const delivery = require('../../packages/delivery');

exports.page = (items, offset, size) => items.slice(offset, offset + size)
  .sort((a, b) => b.score - a.score || a.id - b.id);

exports.publish = async (items, send) => {
  const results = await delivery.batch(items, send);
  return results.length;
};

exports.decorate = (items, details) =>
  items.map(item => details.find(row => row.id === item.id)?.label ?? null);
""",
    "apps/web/test.js": """const assert = require('node:assert/strict');
const {page, publish, decorate} = require('./catalog');
const items = [{id: 4, score: 2}, {id: 2, score: 3}];
assert.deepEqual(page(items, 0, 2), [items[1], items[0]]);
assert.deepEqual(decorate(items, [{id: 4, label: 'new'}]), ['new', null]);
publish(items, async item => {}).then(n => assert.equal(n, 2));
"""
}

COUNTER = {
    "README.md": """# Line counter

Build with `make`. Pipe a text stream into `./lines` for the number of LF
characters as a decimal integer followed by a newline. A final unterminated
fragment does not count. Use exit status 1 for an input error.
""",
    ".gitignore": "lines\nlines.exe\n",
    "Makefile": "lines: main.c\n\t$(CC) $(CFLAGS) -std=c99 -o lines main.c\n",
    "main.c": r'''#include <stdio.h>

int main(void) {
    unsigned long long count = 0;
    int c;
    while ((c = getchar()) != EOF) {
        if (c == '\n') count++;
    }
    if (ferror(stdin)) return 1;
    printf("%llu\n", count);
    return 0;
}
'''
}

STORE = LEDGER | {
    "ledger.py": LEDGER["ledger.py"]
    .replace("recent = [", 'db.execute("BEGIN")\n        recent = [')
    .replace("return sum(recent), recent", '''total, = db.execute(
            "SELECT COALESCE(SUM(cents), 0) FROM purchases WHERE customer=?", (customer,)
        ).fetchone()
        return total, recent''')
    .replace('DELETE FROM jobs WHERE id=?", (job,)', 'DELETE FROM jobs WHERE id=? AND worker=?", (job, worker)')
}
REOPEN = STORE | {
    "ledger.py": STORE["ledger.py"].replace(
        'db.execute("CREATE TABLE IF NOT EXISTS jobs',
        'db.execute("DROP TABLE IF EXISTS jobs")\n        db.execute("CREATE TABLE IF NOT EXISTS jobs'
    )
}
WAREHOUSE = CATALOG | {
    "apps/web/catalog.js": CATALOG["apps/web/catalog.js"]
    .replace(".slice(offset, offset + size)", ".slice()")
    .replace("a.id - b.id);", "a.id - b.id).slice(offset, offset + size);")
    .replace("delivery.batch(items, send)", "delivery.batch(items.filter(() => true), send)")
    .replace("results.length", "results.filter(row => row.status === 'fulfilled').length")
    .replace('''items.map(item => details.find(row => row.id === item.id)?.label ?? null);''',
             '''{
    const labels = new Map(details.map(row => [row.id, row.label]));
    return items.map(item => labels.get(item.id) ?? null);
  };''')
}
GUIDE = WAREHOUSE | {
    "docs/sample.json": '{"outcomes":["fulfilled","rejected","fulfilled"],"result":3}\n'
}

PROJECTS = {"ledger": LEDGER, "catalog": CATALOG, "counter": COUNTER,
            "store": STORE, "reopen": REOPEN, "warehouse": WAREHOUSE, "guide": GUIDE}


def create(name: str, dest: Path) -> Path:
    files = PROJECTS[name]
    dest = Path(dest).resolve()
    dest.mkdir(parents=True)
    for filename, contents in files.items():
        path = dest / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8", newline="\n")

    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def git(*args):
        subprocess.run(["git", "-c", "core.excludesFile=" + os.devnull,
                        "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        *args], cwd=dest, env=env, check=True, capture_output=True)

    git("init", "--template=")
    git("add", ".")
    # A detached maintenance job can remove its lock mid-snapshot. Keep the
    # fixture idle without changing repository config or ignoring .git paths.
    git("-c", "maintenance.auto=false", "commit", "-m", "Import application")
    if "notes.txt" in files:
        (dest / "notes.txt").write_text("team meeting Tuesday\n", encoding="utf-8")
        git("add", "notes.txt")
        (dest / "notes.txt").write_text("team meeting Tuesday 9am\n", encoding="utf-8")
        (dest / "scratch.txt").write_text("unrelated draft\n", encoding="utf-8")
    return dest
