"""Download and verify the fixed source snapshot before processing any rows."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
MANIFEST = json.loads((ROOT / 'source.json').read_text())
EXPECTED = MANIFEST['rows']
TOTAL = 35513


def fingerprint(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_file(name):
    info = MANIFEST['files'][name]
    target = DATA / name
    return target.is_file() and target.stat().st_size == info['bytes'] and fingerprint(target) == info['sha256']


def fetch(name):
    if verify_file(name):
        return
    target = DATA / name
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + '.part')
    url = f"https://huggingface.co/datasets/{MANIFEST['dataset']}/resolve/{MANIFEST['revision']}/{name}"
    subprocess.run(['curl','--retry','3','--retry-all-errors','--connect-timeout','30','-fsSL',
                    '--proto','=https','--proto-redir','=https',url,'-o',str(tmp)], check=True)
    if fingerprint(tmp) != MANIFEST['files'][name]['sha256']:
        raise ValueError(f'Unexpected SHA256 for {name}')
    tmp.replace(target)


def verify(download=False):
    if EXPECTED != {'sft':33531,'rl':1982} or sum(EXPECTED.values()) != TOTAL:
        raise ValueError("Wrong source row counts")
    with ThreadPoolExecutor(4) as pool:
        if download:
            list(pool.map(fetch, MANIFEST['files']))
        status = list(pool.map(verify_file, MANIFEST['files']))
    broken = [n for n,ok in zip(MANIFEST['files'],status) if not ok]
    if broken:
        raise ValueError(f"Missing or mismatched files {broken}. Run python source.py --fetch")


def records(split):
    with (DATA / f'tau2_{split}_train.jsonl').open('rb') as f:
        for n, line in enumerate(f,1):
            yield n, line


if __name__ == '__main__':
    verify('--fetch' in sys.argv)
    print('OK', MANIFEST['revision'], len(MANIFEST['files']), 'files')
