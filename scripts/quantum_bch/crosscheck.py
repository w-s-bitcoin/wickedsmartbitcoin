"""Check selected milestones independently using one set intersection per cutoff."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np

from blocks import FIRST, BATCH
from bitcoin import require

WINDOW = np.dtype([('program','V20'),('start','<u2'),('stop','<u2'),('sats','<i8'),
                   ('family','u1'),('old','u1'),('unused','V6')])
EVENT = np.dtype([('program','V20'),('height','<u4')])


def calculate(root, cache, end, heights, timing_control=None):
    milestones = np.loadtxt(root/'milestones.tsv',usecols=(0,2),dtype='int64',ndmin=2)
    headers = np.dtype([('before','V68'),('timestamp','<u4'),('after','V8')])
    stamps = np.fromfile(cache/f'headers-{end}.bin',dtype=headers)['timestamp']
    w = np.memmap(root/'windows.bin', dtype=WINDOW, mode='r')
    for h in heights:
        idx, = np.flatnonzero(milestones[:,0]==h)
        # A separate timing control holds the early BTC population fixed
        # and measures the effect of using later BCH evidence. Never publish
        # those values as part of the as-of series.
        asof = idx if timing_control is None else int(np.flatnonzero(milestones[:,0]==timing_control)[0])
        require(asof>=idx,'control cutoff must be later')
        cutoff = FIRST+int(np.flatnonzero(stamps>milestones[asof,1])[0])-1
        # Include only observations available at this particular milestone.
        chunks = []
        for start in range(FIRST,cutoff+1,BATCH):
            available = sorted((cache/'events').glob(f'{start}-*.events'))
            require(available and int(available[-1].stem.split('-')[1])>=min(cutoff,start+BATCH-1),
                    f'missing observations at {start}')
            obs = np.fromfile(available[-1],dtype=EVENT)
            chunks.append(obs['program'][obs['height']<=cutoff])
        keys = np.unique(np.concatenate(chunks))
        del chunks
        sats = outputs = before = 0
        for offset in range(0,len(w),2000000):
            part = w[offset:offset+2000000]
            active = part[(part['start']<=idx)&(part['stop']>idx)]
            positions = np.searchsorted(keys,active['program'])
            hits = active[keys[np.minimum(positions,len(keys)-1)]==active['program']]
            sats += int(hits['sats'].sum())
            outputs += len(hits)
            before += int(hits['sats'][hits['old']==1].sum())
        if timing_control is None:
            yield dict(btc_height=int(h),bch_height=cutoff,additional_sats=sats,
                       additional_utxos=outputs,inherited_sats=before)
        else:
            yield dict(btc_height=int(h),bch_height=cutoff,control_only_sats=sats,
                       bch_observed_through_btc=timing_control)


def compare(rows, path):
    from decimal import Decimal
    with path.open() as f:
        results = {int(row['btc_height']):row for row in csv.DictReader(f)}
    for r in rows:
        main = results[r['btc_height']]
        require(all(r[k]==int(main[k]) for k in ('bch_height','additional_sats','additional_utxos'))
                and Decimal(main['created_before_split_btc'])*100000000==r['inherited_sats'],
                'cross-check disagreement')
    print('Matched',len(rows),'snapshots')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('cache',type=Path)
    parser.add_argument('--end',type=int,default=982000)
    parser.add_argument('heights',type=int,nargs='+')
    parser.add_argument('--compare',type=Path)
    parser.add_argument('--timing-control',type=int)
    args=parser.parse_args()
    if args.compare and args.timing_control:
        parser.error('timing control cannot be used for as-of comparisons')
    rows=[]
    for row in calculate(args.root,args.cache,args.end,args.heights,args.timing_control):
        print(json.dumps(row),flush=True)
        rows.append(row)
    if args.compare:
        compare(rows,args.compare)
