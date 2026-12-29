"""Install or verify the single-line gold replay fix on a separate tau2 source checkout."""
import argparse
from hashlib import sha256
from pathlib import Path
import tempfile

COMMIT = 'f8de30c298689cbe0117d76a378e7315a17e5bd8'
TARGET = 'src/tau2/evaluator/evaluator_env.py'
ORIGINAL = 'ee93098f381cb4036bb344da780e5e80f2b0520d0868a5eea7bf420985ca6fb3'
FIXED = 'd06c7f09d94a0a1179c648f0f9edd668efaa3f0be337fef2db9aff665d728c0a'
ANCHOR = b'                    **action.arguments,\n                )\n'
ADDITION = b'                gold_environment.sync_tools()\n'


def patched(content):
    h = sha256(content).hexdigest()
    if h == FIXED:
        return content
    if h != ORIGINAL or content.count(ANCHOR) != 1:
        raise ValueError('Unexpected source. Use a clean checkout of ' + COMMIT)
    new = content.replace(ANCHOR, ANCHOR + ADDITION)
    if sha256(new).hexdigest() != FIXED:
        raise ValueError('Unexpected output hash')
    return new


def install(root, check=False):
    path = Path(root) / TARGET
    if path.is_symlink():
        raise ValueError('Refusing to write through a symlink')
    source = path.read_bytes()
    result = patched(source)
    if source != result:
        if check:
            raise ValueError('The gold synchronization fix has not been applied.')
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp.write(result)
        tmp = Path(temp.name)
        tmp.chmod(path.stat().st_mode & 0o777)
        tmp.replace(path)
    if sha256(path.read_bytes()).hexdigest() != FIXED:
        raise ValueError('Installation did not verify')
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkout', type=Path)
    parser.add_argument('--check', action='store_true', help='verify only')
    args = parser.parse_args()
    print(install(args.checkout, args.check), FIXED)
