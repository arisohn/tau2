"""Optional local materialization after the final CSV has been verified."""
import argparse
import json
from pathlib import Path
import re

from audit import verify_export, DEST
from source import ROOT, EXPECTED, records
from evidence import read_csv, require, write_csv
from simulator.rewards import SELECTED_FIELDS


def public_message(msg):
    out={k:v for k,v in msg.items() if k not in ('reasoning','thinking')}
    if out['role']=='system':
        text=out['content'].replace('LLM JUDGE SHOULD NOT CARE OF THIS.\n','')
        text=re.sub(r'\*\*CRITICAL: ALWAYS Think Before You Act\*\*.*?2\. In each turn, you MUST choose ONLY ONE action after thinking:',
                    'In each turn, you MUST choose ONLY ONE action:',text,flags=re.S)
        text=text.replace('3. You CANNOT send a message AND make a tool call','You CANNOT send a message AND make a tool call')
        require('<think>' not in text and 'LLM JUDGE' not in text,'unexpected system instruction')
        out['content']=text
    return out


def export(out):
    verify_export()
    index={r['row_id'] for r in read_csv(DEST/'use.csv')}
    out.mkdir(parents=True,exist_ok=True)
    for split in EXPECTED:
        dest=out/(split+'.jsonl')
        count=0
        with dest.with_suffix('.partial').open('w') as f:
            for n,raw in records(split):
                key=f'{split}:{n:05d}'
                if key not in index:
                    continue
                index.remove(key)
                if split=='sft':
                    row=json.loads(raw)
                    result={'row_id':key,'messages':[public_message(m) for m in row['messages']],
                            'answer':public_message(row['answer'])}
                    f.write(json.dumps(result,separators=(',',':'),ensure_ascii=False)+'\n')
                else:
                    f.write(raw.decode('utf-8'))
                count+=1
        dest.with_suffix('.partial').replace(dest)
        print(dest,count)
    require(not index,'missing exports')
    rewards=[r for r in read_csv(DEST/'rl_validation.csv') if r['rl_use']=='1']
    dest=out/'rl_rewards.csv'
    write_csv(dest.with_suffix('.partial'),SELECTED_FIELDS,rewards,bom=True)
    dest.with_suffix('.partial').replace(dest)
    print(dest,len(rewards))

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,default=ROOT/'work/selected')
    args=parser.parse_args()
    if args.out.resolve()==(ROOT/'data').resolve():
        raise ValueError('Choose a separate output folder')
    export(args.out)
