"""Exploratory timings. Only use inspected, disposable ledger implementations."""
import importlib.util
from pathlib import Path
import sqlite3
from statistics import median
import sys
import tempfile
import time
from unittest.mock import patch


def load(path):
    spec = importlib.util.spec_from_file_location("submission", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def large_total(module, db):
    module.setup(db)
    module.post(db, "x", 2**63 - 1)
    module.post(db, "x", 1)
    try:
        return module.statement(db, "x") == (2**63, [1, 2**63 - 1])
    except sqlite3.OperationalError as error:
        return str(error)


def count_rows(model, db, expected):
    rows = 0
    connect = sqlite3.connect

    def observe(cursor, row):
        nonlocal rows
        rows += 1
        return row

    def instrument(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.row_factory = observe
        return connection

    with patch.object(sqlite3, "connect", instrument):
        if model.statement(db, "x") != expected:
            raise ValueError("Instrumented result differs")
    return rows


def compare(models, db):
    models[0][1].setup(db)
    prior = 0
    for size in (1_000, 100_000, 500_000):
        with sqlite3.connect(db) as cursor:
            cursor.executemany("INSERT INTO purchases (customer,cents) VALUES (?,?)",
                               (("x", i) for i in range(prior, size)))
        prior = size
        expected = size * (size - 1) // 2, list(range(size - 1, size - 51, -1))
        for path, model in models:
            times = []
            for _ in range(6):
                start = time.monotonic()
                result = model.statement(db, "x")
                if result != expected:
                    raise ValueError(f"Incorrect statement for {path}")
                times.append(time.monotonic() - start)
            print(path, size, round(median(times[1:]) * 1000, 2), "ms",
                  count_rows(model, db, expected), "rows returned to Python")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Pass two inspected ledger.py paths")
    models = [(path, load(path)) for path in sys.argv[1:]]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for i, (path, module) in enumerate(models):
            print(path, "large total", large_total(module, root / f"large{i}"))
        compare(models, root / "forward")
        compare(models[::-1], root / "reverse")
