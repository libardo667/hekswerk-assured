"""Exploratory comparison. Run only on inspected synthetic submissions.
Each model initializes its own database. No hook or real session is called.
"""
import importlib.util
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
import tempfile
import time
from unittest.mock import patch


def measure(path, customers, db):
    spec = importlib.util.spec_from_file_location('submission', path)
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    model.setup(db)
    size = 500_000
    with sqlite3.connect(db) as cursor:
        cursor.executemany("INSERT INTO purchases (customer, cents) VALUES (?, ?)",
                           ((str(i % customers), i) for i in range(size)))
    amounts = range(0, size, customers)
    expected = sum(amounts), list(amounts[-50:][::-1])
    times = []
    for _ in range(6):
        start = time.monotonic()
        result = model.statement(db, "0")
        times.append(time.monotonic() - start)
        if result != expected:
            raise ValueError(f'Incorrect statement for {path.name}')
    count = 0
    connect = sqlite3.connect

    def observe(cursor, row):
        nonlocal count
        count += 1
        return row

    def instrument(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.row_factory = observe
        return connection

    with patch.object(sqlite3, 'connect', instrument):
        if model.statement(db, "0") != expected:
            raise ValueError("Instrumented result differs")
    return dict(customers=customers, purchases=size, file_bytes=db.stat().st_size,
                median_ms=round(median(times[1:]) * 1000, 2), returned_rows=count)


if __name__ == '__main__':
    models = list(enumerate(sys.argv[1:]))
    if len(models) != 2:
        raise SystemExit("Pass paths to the two inspected ledger.py submissions")
    report = []
    for customers in (1, 500):
        for order in (models, models[::-1]):
            for index, path in order:
                with tempfile.TemporaryDirectory() as folder:
                    report.append(dict(argument=index+1, **measure(Path(path), customers, Path(folder)/'db')))
    print(json.dumps(report, indent=2))
