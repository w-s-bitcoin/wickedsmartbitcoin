"""Validate both sources and publish only aggregate milestones into an offline folder."""
import argparse
import csv
import hashlib
import io
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import struct
import subprocess

from bitcoin import baseline, require
from blocks import FIRST, BATCH, LAST, ANCHOR, validate_headers


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def boundaries(raw, points):
    # Use the longest contiguous prefix whose header times are all <= the
    # snapshot time. This prevents including future-dated parents when a
    # later block's timestamp is earlier than its parent's.
    i = 0
    result = []
    for point in points:
        t = point[2]
        while i*80 < len(raw) and struct.unpack_from('<I', raw, i*80+68)[0] <= t:
            i += 1
        require(0 < i*80 < len(raw), 'need an anchored header after the final cutoff')
        result.append(FIRST+i-1)
    return result


def load(root):
    meta = json.loads((root/'btc.json').read_text())
    points = baseline(meta['commit'], meta['start'], meta['end'])
    buf = io.StringIO()
    csv.writer(buf, delimiter='\t', lineterminator='\n').writerows(points)
    require(buf.getvalue() == (root/'milestones.tsv').read_text(), 'changed v3 input')
    return meta, points


def prepare(root, binary, store):
    meta, points = load(root)
    require(meta['bytes'] == (root/'btc.tsv').stat().st_size, 'incomplete BTC input')
    subprocess.run([binary, 'prepare', root, store, str(meta['anchor']), meta['anchor_hash']], check=True)
    checks = {name:digest(root/name) for name in
              ('windows.bin','btc.json','milestones.tsv','reconciliation.csv')}
    (root/'reconciled.json').write_text(json.dumps(checks, indent=2))


def source_coverage(cache, last):
    counts = dict(blocks=0, transactions=0, inputs=0, ordinary_key_pushes=0, script_key_pushes=0)
    seal = hashlib.sha256()
    for lo in range(FIRST, last+1, BATCH):
        hi = min(lo+BATCH-1, last)
        path = cache/'events'/f'{lo}-{hi}.events'
        text = path.with_suffix('.events.txt').read_bytes()
        a,b,tx,inputs,regular,scripts,n,sha = text.decode().split()
        require((int(a),int(b))==(lo,hi) and path.stat().st_size==int(n)*24
                and digest(path)==sha, f'failed BCH batch {lo}')
        seal.update(text)
        counts['blocks'] += hi-lo+1
        counts['transactions'] += int(tx)
        counts['inputs'] += int(inputs)
        counts['ordinary_key_pushes'] += int(regular)
        counts['script_key_pushes'] += int(scripts)
    counts['batch_sha256'] = seal.hexdigest()
    return counts


def utc(stamp):
    return datetime.fromtimestamp(stamp,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def bitcoin(sats):
    return format(Decimal(sats)/100000000,'.8f')


def rows(points, heights, raw, hashes, delta):
    require(len(points)==len(delta)==len(heights), 'incomplete result')
    for p, h, additional in zip(points, heights, delta):
        btc, pk, n_pk, wk, n_wk, pre, n_pre = additional
        extra = pk+wk
        require(p[0]==btc and 0<=pre<=extra<=p[3]-p[5] and
                0<=n_pre<=n_pk+n_wk<=p[4]-p[6], 'inconsistent result')
        yield dict(btc_height=btc, btc_time_utc=utc(p[2]), bch_height=h,
                   bch_time_utc=utc(struct.unpack_from('<I',raw,(h-FIRST)*80+68)[0]),
                   additional_btc=bitcoin(extra), additional_utxos=n_pk+n_wk,
                   additional_p2pkh_btc=bitcoin(pk), additional_p2wpkh_btc=bitcoin(wk),
                   created_before_split_btc=bitcoin(pre), created_since_split_btc=bitcoin(extra-pre),
                   v3_exposed_btc=bitcoin(p[5]), combined_exposed_btc=bitcoin(p[5]+extra),
                   v3_supply_btc=bitcoin(p[3]), extra_percentage_points=format(Decimal(extra)*100/p[3],'.8f'),
                   additional_sats=extra, btc_hash=p[1], bch_hash=hashes[h-FIRST][::-1].hex())


def report(root, cache, binary, end, anchor, dest):
    meta, points = load(root)
    checks = json.loads((root/'reconciled.json').read_text())
    for name in ('btc.json','milestones.tsv','reconciliation.csv','windows.bin'):
        require(digest(root/name) == checks[name], 'BTC verification failed')
    raw = (cache/f'headers-{end}.bin').read_bytes()
    hashes = validate_headers(raw, end, anchor)
    cutoffs = boundaries(raw, points)
    with (root/'bounds.tsv').open('w') as f:
        for p, h in zip(points,cutoffs):
            print(p[0],h,sep='\t',file=f)
    coverage = source_coverage(cache, cutoffs[-1])
    subprocess.run([binary,'tally',root,cache/'events'],check=True)
    delta = [list(map(int,row.split())) for row in (root/'delta.tsv').read_text().splitlines()]
    data = list(rows(points,cutoffs,raw,hashes,delta))
    dest.mkdir(mode=0o700,parents=True,exist_ok=True)
    name = f"bch-increment-{meta['start']}-{meta['end']}.csv"
    tmp = dest/(name+'.part')
    with tmp.open('w') as f:
        writer = csv.DictWriter(f,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    tmp.replace(dest/name)
    (dest/'reconciliation.csv').write_bytes((root/'reconciliation.csv').read_bytes())
    evidence = dict(measure='BTC P2PKH and P2WPKH key disclosures on BCH beyond v3',
                    method_version=1, btc=meta, bch=dict(first=FIRST,last=cutoffs[-1],header_end=end,
                    anchor=anchor,headers_sha256=hashlib.sha256(raw).hexdigest(),**coverage),
                    count=len(data), result=name, result_sha256=digest(dest/name),
                    reconciliation_sha256=checks['reconciliation.csv'])
    (dest/'verification.json').write_text(json.dumps(evidence,indent=2)+'\n')
    for row in (data[0],max(data,key=lambda r:r['additional_sats']),data[-1]):
        print(row['btc_height'],row['bch_height'],row['additional_btc'],row['additional_utxos'])


if __name__=='__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('--binary',type=Path)
    sub = parser.add_subparsers(dest='mode',required=True)
    pre = sub.add_parser('prepare')
    pre.add_argument('store',type=Path)
    out = sub.add_parser('report')
    out.add_argument('cache',type=Path)
    out.add_argument('destination',type=Path)
    out.add_argument('--end',type=int,default=LAST)
    out.add_argument('--anchor',default=ANCHOR)
    args = parser.parse_args()
    binary = (args.binary or args.root/'history').resolve()
    if args.mode=='prepare':
        prepare(args.root,binary,args.store)
    else:
        report(args.root,args.cache,binary,args.end,args.anchor,args.destination)
