"""Synthetic negative and positive controls on the archived 0.1.5 core. No agents."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile

archive = Path(__file__).resolve().parents[2] / 'dist' / 'assurance.pyz'
# Python records the producing OS in each ZipInfo header (0 on Windows, 3 on Unix).
expected = ('3d576a0a747211ebe8461a06f5e4a8a188c19d64e2448e7cb85cc77946599d0f'
            if sys.platform == 'win32' else
            '997b4590780f0368fb24f72988458b7e8ed262ee8888b5490dec21cff9860150')
actual = hashlib.sha256(archive.read_bytes()).hexdigest()
if actual != expected:
    raise ValueError(f'Use the frozen 0.1.5 build. Expected {expected}, got {actual}')
print('Verified 0.1.5 SHA-256', actual)
sys.path.insert(0, str(archive))
from assurance import lifecycle
from assurance.events import Event


def trial(root, provider, mode):
    def event(kind, **kwargs):
        return Event(kind, 'synthetic', str(root), **kwargs)

    state = lifecycle.start(None, event('start'), root, provider, 'standard', None)
    (root / 'app.txt').write_text('change')
    if not lifecycle.stop(state, event('stop'), root, None, 'test'):
        raise ValueError('No initial request')
    token = state['token']
    message = f'assured-review-{token} final'
    if mode != 'absent':
        message += f'\nassured-pair-{token} [["one",1,1],["two",1,2]]'

    def record(*args, **kwargs):
        if not lifecycle.observe(state, event(*args, **kwargs), root, None):
            raise ValueError('Unexpected rejection')

    if provider == 'codex':
        record('reviewer', signal='child_result', output=message)
    else:
        record('reviewer', signal='dispatch', output='started')
        record('delivery', signal='child_message', output=message, sender='child')

    tag = 'assured-check-' + token
    marker = f'assured-{token} checked passed'
    for attempt in range(2):
        cases = []
        for name, ids in [('one', [1]), ('two', [1, 1])]:
            expected = len(set(ids))
            actual = len(ids) if mode == 'wrong' else len(dict.fromkeys(ids))
            rival = actual if mode == 'weak' else len(ids)
            cases.append(['other' if mode == 'swap' and name == 'two' else name, expected, actual, rival])
        if mode == 'old':
            cases = [['one', 1, 1], ['two', 2, 2]]
        if mode == 'unrelated':
            record('command', command='pwd', output=str(root))
        elif mode != 'missing':
            record('command', command='probe ' + tag, output=tag + ' ' + json.dumps(cases),
                   failed=mode == 'failed')
        record('command', command='echo ' + marker, output=marker)
        if not lifecycle.stop(state, event('stop'), root, None, 'test'):
            return state['status'], attempt
    raise ValueError('Exceeded retry limit')


if __name__ == '__main__':
    for provider in ('codex', 'antigravity'):
        for mode in ('matching', 'missing', 'unrelated', 'failed', 'absent', 'wrong', 'weak', 'old', 'swap'):
            with tempfile.TemporaryDirectory() as work:
                # Direct lifecycle calls need the resolved root normally supplied by discover().
                actual = trial(Path(work).resolve(), provider, mode)
            expected = ('review_reported', 0) if mode == 'matching' else (
                'incomplete', int(mode in {'missing', 'unrelated', 'weak', 'old', 'swap'}))
            print(provider, mode, actual)
            if actual != expected:
                raise ValueError('Unexpected result')
