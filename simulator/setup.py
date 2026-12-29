"""Download Sierra τ² at one commit. Only materialize hashed runtime inputs."""
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
from source import ROOT, fingerprint
from evidence import require
from simulator.run import DIR, COMMIT

URL='https://codeload.github.com/sierra-research/tau2-bench/tar.gz/'+COMMIT

def extract(archive,folder):
    hashes=json.loads((DIR/'upstream.json').read_text())
    matched=set()
    with tarfile.open(archive,'r|gz') as tf:
        for item in tf:
            name=item.name.removeprefix('tau2-bench-'+COMMIT+'/')
            if name not in hashes:
                continue
            require(item.isfile() and name not in matched,'invalid archive')
            path=folder/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(tf.extractfile(item).read())
            require(fingerprint(path)==hashes[name],name)
            matched.add(name)
    require(matched==set(hashes),'upstream files missing')

def setup():
    work=ROOT/'work'
    work.mkdir(exist_ok=True)
    target=work/'tau2'
    if target.exists():
        for name,h in json.loads((DIR/'upstream.json').read_text()).items():
            require((target/name).is_file() and fingerprint(target/name)==h,
                    'Mismatched runtime file '+name+'. Use a new work directory.')
    else:
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            path=Path(tmp)/'source.tar.gz'
            subprocess.run(['curl','-fsSL','--retry','3','--proto','=https','--proto-redir','=https',
                            URL,'-o',str(path)],check=True)
            extract(path,Path(tmp)/'runtime')
            (Path(tmp)/'runtime').rename(target)
    print('Verified official simulator', COMMIT)

if __name__=='__main__':
    setup()
