"""Cross-check a stratified subset with uncached official DB.load constructors."""
from unittest.mock import patch
import json
from simulator.run import candidates, runtime, version, connect, completed, require, digest, encode
from source import ROOT, DATA

def main():
    runtime()
    from simulator import engine
    baseline=completed(connect(),version())
    seen=set()
    checked=[]
    def fresh(self,solo_mode=False):
        db=engine.MODELS[self.kind].load(DATA/self.path)
        env=self.construct(db=db,solo_mode=solo_mode)
        if self.kind=='telecom':
            self.instances.append(env)
        return env
    with patch.object(engine.Factory,'__call__',fresh):
        for meta,raw in candidates():
            criteria=json.loads(json.loads(raw)['evaluation_criteria'])
            grouping=(meta['db_path'],tuple(criteria.get('reward_basis') or []))
            if grouping in seen:
                continue
            seen.add(grouping)
            key=meta['row_id']
            require(key in baseline,'run simulator.run before crosscheck')
            result=engine.run_one(raw)
            require(result==baseline[key]['result'],key+' uncached mismatch')
            checked.append(dict(row_id=key,source_id=meta['source_id'],db_path=meta['db_path'],
                                basis=result['basis'],raw_result_sha256=digest(encode(result))))
            print(key,meta['db_path'],'both trials identical',flush=True)
    require(len(seen)==11,'wrong coverage')
    (ROOT/'evidence/uncached.json').write_text(json.dumps(checked,indent=2,sort_keys=True)+'\n')

if __name__=='__main__':
    main()
