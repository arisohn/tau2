"""Independently run a clean patched installation without the A/B loader or profiler."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from evidence import require
from source import ROOT, fingerprint
from simulator import apply_sync
from simulator.run import candidates, digest, encode
from simulator.sync_run import cases, connect, saved, SITE, setup

INSTALLED = ROOT / 'evidence/sync_installed.json'


def installed():
    from simulator.engine import run_one, UPSTREAM
    from tau2.evaluator import evaluator_env
    actual = Path(evaluator_env.__file__).resolve()
    require(actual == UPSTREAM / apply_sync.TARGET and fingerprint(actual) == apply_sync.FIXED,
            'wrong runtime in clean subprocess')
    hashes = {meta['row_id']: digest(encode(run_one(raw))) for meta, raw in candidates()
              if meta['domain'] == 'telecom'}
    (ROOT/'checks.json').write_text(encode(hashes))


def verify():
    setup()
    db = connect()
    stored = saved(db)
    db.close()
    expected = {m['row_id']: digest(encode(json.loads(stored[m['row_id']])['patched']['result']))
                for m, _, _ in cases()}
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as directory:
        d = Path(directory)
        # source.ROOT is derived from source.py. Keep the checked input data shared read-only.
        for name in ('source.py','source.json'):
            shutil.copyfile(ROOT/name, d/name)
        (d/'data').symlink_to(ROOT/'data', target_is_directory=True)
        (d/'evidence').mkdir()
        shutil.copyfile(ROOT/'evidence/rl_candidates.csv', d/'evidence/rl_candidates.csv')
        shutil.copytree(SITE, d/'work/tau2', ignore=shutil.ignore_patterns('__pycache__'))
        subprocess.run([sys.executable, '-m', 'simulator.sync_verify', '--installed'], check=True,
                       cwd=d, env={**os.environ, 'PYTHONPATH':str(ROOT)})
        results = json.loads((d/'checks.json').read_text())
    require(results == expected and len(results) == 254, 'installation differs from paired run')
    tmp = INSTALLED.with_suffix('.partial')
    tmp.write_text(json.dumps(results, indent=2, sort_keys=True)+'\n')
    tmp.replace(INSTALLED)
    print('Clean installed evaluator matched all',len(results),'pairs')


if __name__ == '__main__':
    installed() if sys.argv[1:] == ['--installed'] else verify()
