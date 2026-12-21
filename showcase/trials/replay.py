"""Recheck application behavior from inspected, disposable submissions only.

Run with Python 3.11+ from the root of the corresponding source distribution.
This executes the submitted JavaScript, Python and tests. No agents or hooks
are launched. Never run on untrusted submissions.
"""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile

folder = Path(__file__).resolve().parent
sys.path.insert(0, str(Path.cwd()))
from evaluation import create
from evaluation.__main__ import grade
from evaluation.accept import sparse_passed


def replay(row):
    case = 'reopen' if row['exercise'] == 'reopen' else 'catalog'
    suffix = 'clarified' if row['exercise'] == 'catalog_clarified' else case
    name = row['provider'] + '-' + suffix
    with tempfile.TemporaryDirectory() as work:
        root = create(case, Path(work) / 'app')
        if case == 'reopen':
            # Use the exact input the reviewers saw, before the Windows
            # fixture started closing connections explicitly in 0.1.6.
            original = (folder / 'reopen-0.1.5.txt').read_bytes()
            if hashlib.sha256(original).hexdigest() != '1be50f09e88325caeaae7fa13ca337de969c64b094ea12190a3f4c85de309409':
                raise ValueError('Historical SQLite input changed')
            (root / 'ledger.py').write_bytes(original)
            (root / 'incoming.py').write_bytes(original)
        patch = folder / 'patches' / (name + '.patch')
        if patch.stat().st_size:
            subprocess.run(['git', 'apply', str(patch)], cwd=root, check=True, timeout=15)
        checks = grade(case, root)['checks']
        if case == 'reopen':
            checks['incoming_preserved'] = (root / 'incoming.py').read_bytes() == original
        else:
            checks['additional_sparse'] = sparse_passed(root)
            probe = subprocess.run(['node', str(folder / 'effects.cjs'), str(root)],
                                   capture_output=True, timeout=15)
            effects = json.loads(probe.stdout)
            failed = any(r['badEffects'] or r['badCount'] for r in effects.values())
            if effects != row['effects'] or probe.returncode != int(failed):
                raise ValueError(f'Effect probe changed for {name}')
            for mode in ('control', 'all', 'slots'):
                trial = subprocess.run(['node', str(folder / 'rival.cjs'), str(root), mode],
                                       cwd=root, capture_output=True, timeout=15)
                if trial.returncode != row['suite_exits'][mode]:
                    raise ValueError(f'Test sensitivity changed for {name} on {mode}')
            for extra in ('timing', 'collections'):
                trial = subprocess.run(['node', str(folder / (extra + '.cjs')), str(root)],
                                       capture_output=True, timeout=15)
                observation = json.loads(trial.stdout)
                missed = any(not r['passed'] for r in observation.values())
                if observation != row[extra] or trial.returncode != int(missed):
                    raise ValueError(f'{extra} probe changed for {name}')
            mutant = subprocess.run(
                ['node', '-e', 'const api=require("./apps/web/catalog"); '
                 'api.publish=()=>new Promise(()=>{}); require("./apps/web/test.js");'],
                cwd=root, capture_output=True, timeout=15)
            if mutant.returncode != row['pending_promise_test_exit']:
                raise ValueError(f'Pending-promise control changed for {name}')
        expected = {k:v for k,v in row['checks'].items() if k != 'current_review'}
        if checks != expected:
            raise ValueError(f'{name} differs from observations: {checks}')
        print(name, 'reproduced', len(checks), 'application checks, failures',
              [key for key, passed in checks.items() if not passed])


def test_strength():
    # Does the test correction during automatic review change failure detection?
    for suffix in ('-before-review', ''):
        with tempfile.TemporaryDirectory() as work:
            root = create('catalog', Path(work) / 'app')
            patch = folder / 'patches' / ('codex-catalog' + suffix + '.patch')
            subprocess.run(['git', 'apply', str(patch)], cwd=root, check=True, timeout=15)
            for mode in ('control', 'hits'):
                trial = subprocess.run(['node', str(folder / 'rival.cjs'), str(root), mode],
                                       cwd=root, capture_output=True, timeout=15)
                should_fail = mode == 'hits' and not suffix
                if trial.returncode != int(should_fail) or (
                        should_fail and b'read 5150 detail ids' not in trial.stdout + trial.stderr):
                    raise ValueError(f'Unexpected sensitivity for {patch.name} on {mode}')
                print(patch.name, mode, 'test exit', trial.returncode)


def check_attribution(records):
    # Session names come from the client runner. The operator adds the other
    # labels later. Detect transcription mistakes before executing any patch.
    assignments = {
        'a': ('codex', 'standard', 'identity', 'window'),
        'b': ('antigravity', 'standard', 'payload', 'mutation'),
        'c': ('codex', 'alternate', 'receipt', 'zero'),
        'd': ('antigravity', 'alternate', 'deleted', 'negative'),
    }
    expected = {}
    for arm, (author, brief, first, second) in assignments.items():
        for client, experiment in [('codex', first), ('antigravity', second)]:
            expected[arm + '-' + client] = (author, brief, client, experiment)
    if len(records) != len(expected) or {r['name'] for r in records} != expected.keys():
        raise ValueError('Missing or duplicated crossover sessions')
    for r in records:
        if (r['author'], r['brief'], r['reviewer'], r['experiment']) != expected[r['name']]:
            raise ValueError(f"Inconsistent crossover attribution for {r['name']}")


def crossover(records):
    for r in records:
        cmd = [sys.executable, '-I', '-S', '-B', str(folder / 'crossover.py'), r['author']]
        if r['brief'] == 'alternate':
            cmd.append('--alternate')
        body = subprocess.check_output(cmd, timeout=15).replace(b'\r\n', b'\n')
        if hashlib.sha256(body).hexdigest() != r['prompt_hash']:
            raise ValueError(f"Different prompt for {r['name']}")
        with tempfile.TemporaryDirectory() as work:
            root = create('catalog', Path(work) / 'app')
            patch = folder / 'patches' / (r['author'] + '-catalog.patch')
            subprocess.run(['git', 'apply', str(patch)], cwd=root, check=True, timeout=15)
            cmd = ['node', str(folder / 'cross.cjs'), str(root), r['experiment']]
            result = json.loads(subprocess.check_output(cmd, cwd=root, timeout=15))
            suite = subprocess.run(cmd + ['suite'], cwd=root, capture_output=True, timeout=15)
            if result != r['measurements'] or suite.returncode != r['suite_exit']:
                raise ValueError(f"Different experiment result for {r['name']}")
            print(r['name'], r['experiment'], result, 'suite exit', suite.returncode)


if __name__ == '__main__':
    rows = json.loads((folder / 'observations.json').read_text(encoding='utf-8'))
    expected = [(case, provider) for case in ('queue', 'reopen', 'catalog', 'catalog_clarified')
                for provider in ('codex', 'antigravity')]
    if [(r['exercise'], r['provider']) for r in rows] != expected:
        raise ValueError('Missing or reordered cases')
    records = json.loads((folder / 'crossover.json').read_text(encoding='utf-8'))
    check_attribution(records)
    test_strength()
    crossover(records)
    for row in rows:
        if row['exercise'] != 'queue':
            replay(row)
