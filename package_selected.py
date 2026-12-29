"""Validate every exported record before packaging the local training candidates."""
import hashlib
import json
import shutil
import zipfile

from evidence import read_csv, require
from source import ROOT, DATA, MANIFEST, fingerprint
from simulator.rewards import SELECTED_FIELDS

def package():
    path=ROOT/'work/selected'
    approved=read_csv(ROOT/'results/use.csv')
    reference={r['row_id']:r for r in read_csv(ROOT/'results/audit.csv')}
    pairs=read_csv(ROOT/'results/rl_validation.csv')
    allowed=[r['row_id'] for r in pairs if r['sim_status']=='PASS']
    require(len(pairs)==1344 and len({r['row_id'] for r in pairs})==1344,'wrong RL cohort')
    require([r['row_id'] for r in approved if r['rl_use']=='1']==allowed,'simulation filter mismatch')
    require(all((r['reference_reward'],r['noop_reward'],r['reward_pair_pass'])==('1','0','1')
                for r in pairs if r['sim_status']=='PASS'),'reward pair mismatch')
    rewards=path/'rl_rewards.csv'
    require(read_csv(rewards)==[{k:r[k] for k in SELECTED_FIELDS}
                                for r in pairs if r['sim_status']=='PASS'],'training rewards differ')
    paths={'use.csv':ROOT/'results/use.csv','source.json':ROOT/'source.json','rl_rewards.csv':rewards}
    recovered=[r for r in pairs if r['sync_patch_required']=='1']
    require(len(recovered)==136 and recovered==read_csv(ROOT/'results/telecom_sync.csv')
            and all(r['rl_use']=='1' and r['reward_basis']=='DB|COMMUNICATE'
                    and r['reference_db_match']=='1' and r['pre_sync_rl_reason']=='R_SIM_SYNC'
                    for r in recovered), 'telecom release mismatch')
    for name in ('apply_sync.py','telecom_sync.patch'):
        paths[name]=ROOT/'simulator'/name
    for f in (ROOT/'dataset_info').iterdir():
        paths[f.name]=f
    for name,meta in MANIFEST['files'].items():
        if name.startswith('tau2_rl_database/'):
            require(fingerprint(DATA/name)==meta['sha256'],name)
            paths[name]=DATA/name
    for split in ('sft','rl'):
        source=path/(split+'.jsonl')
        ids=[r for r in approved if r[split+'_use']=='1']
        with source.open('rb') as stream:
            for raw,row in zip(stream,ids,strict=True):
                data=json.loads(raw)
                key=row['row_id']
                require(reference[key][split+'_use']=='1',key)
                if split=='sft':
                    require(data['row_id']==key and set(data)=={'row_id','messages','answer'},key)
                    require(all(not {'thinking','reasoning'}.intersection(m)
                                for m in [*data['messages'],data['answer']]),key)
                    require('<think>' not in data['messages'][0]['content'] and
                            'LLM JUDGE' not in data['messages'][0]['content'],key)
                else:
                    require(data['id']==row['source_id'] and data['db_path'] in paths,key)
                    require(hashlib.sha256(raw).hexdigest()==reference[key]['row_sha256'],key)
        print('Validated',split,len(ids),flush=True)
        paths[source.name]=source
    archive=ROOT/'tau2-selected.zip'
    tmp=archive.with_suffix('.partial.zip')
    with zipfile.ZipFile(tmp,'w') as z:
        for name,source in sorted(paths.items()):
            # Fixed member metadata makes repeated packaging independent of file mtimes.
            member=zipfile.ZipInfo('tau2-selected/'+name)
            member.compress_type=zipfile.ZIP_DEFLATED
            member.external_attr=0o100644 << 16
            with source.open('rb') as raw, z.open(member,'w') as target:
                shutil.copyfileobj(raw,target,1024*1024)
    with zipfile.ZipFile(tmp) as z:
        require(z.testzip() is None and len(z.namelist())==len(paths),'CRC or missing member')
    tmp.replace(archive)
    print(archive,archive.stat().st_size)
if __name__=='__main__':
    package()
