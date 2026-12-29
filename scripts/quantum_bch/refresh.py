"""Build the aggregate supplement. The private service never writes into a checkout."""
import argparse
import csv
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import resource
import struct
import subprocess
import sys
import time
import tempfile

from blocks import FIRST, BATCH, LAST, check, download, headers, sha2

HERE = Path(__file__).resolve().parent
if (HERE.parent / 'automation').is_dir():
    sys.path.insert(0, str(HERE.parent / 'automation'))
from _bch import decode, encode, SLIDER

FIXED = 981563
INTERVAL = 6 * 3600


def atomic(path, data):
    tmp = path.with_suffix('.part')
    tmp.write_bytes(data)
    tmp.replace(path)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def grid(values):
    check(len(values) % 13 == 0, 'short aggregate')
    return [list(map(int, values[i:i+13])) for i in range(0, len(values), 13)]


def archive(base, scratch, binary):
    from report import load, boundaries, source_coverage
    src = base/'480000-980000'
    audit = json.loads((src/'verification.json').read_bytes())
    old = src/audit['result']
    check(digest(old) == audit['result_sha256'], 'historical audit changed')
    meta, points = load(scratch)
    seal = json.loads((scratch/'reconciled.json').read_bytes())
    check(meta['commit'] == audit['btc']['commit']
          and all(digest(scratch/path) == seal[path] for path in
                  ('btc.json', 'milestones.tsv', 'reconciliation.csv', 'windows.bin'))
          and seal['reconciliation.csv'] == audit['reconciliation_sha256'], 'BTC reconciliation')
    cache = base/'cache'
    raw = (cache/f'headers-{LAST}.bin').read_bytes()
    check(hashlib.sha256(raw).hexdigest() == audit['bch']['headers_sha256']
          and source_coverage(cache, FIXED)['batch_sha256'] == audit['bch']['batch_sha256'],
          'BCH reconciliation')
    bounds = boundaries(raw, points)
    cuts = scratch/'bounds.tsv'
    cuts.write_text(''.join(f'{p[0]} {b}\n' for p,b in zip(points,bounds,strict=True)))
    result = subprocess.check_output([binary/'overlay','history',base/'seed.bin',
                                     scratch/'windows.bin',cuts], text=True)
    rows = []
    with old.open() as f:
        for p,cut,line,ref in zip(points,bounds,result.splitlines(),csv.DictReader(f),strict=True):
            g = grid(line.split()[1:])
            check(int(line.split()[0]) == p[0] == int(ref['btc_height']) and cut == int(ref['bch_height'])
                  and p[1] == ref['btc_hash'] and g[0][9] == int(ref['additional_sats'])
                  and g[0][10] == int(ref['additional_utxos'])
                  and g[0][1] == Decimal(ref['additional_p2pkh_btc'])*100000000
                  and g[0][5] == Decimal(ref['additional_p2wpkh_btc'])*100000000,
                  f'historical mismatch at {p[0]}')
            rows.append([p[0],p[1],p[3],p[5],p[2],cut,*block_info(raw,cut),g])
    check(len(decode(encode(rows))) == 51, 'historical coverage')
    atomic(base/'archive.json', encode(rows))


def block_info(raw, height):
    i = (height-FIRST)*80
    header = raw[i:i+80]
    check(len(header) == 80, 'missing BCH header')
    return sha2(header)[::-1].hex(), struct.unpack_from('<I', header, 68)[0]


def sync(base, binary, checkpoint=None):
    cache = base/'cache'
    receipt = base/'coverage.json'
    previous = json.loads(receipt.read_bytes()) if receipt.exists() else {'cut': FIXED, 'batches': []}
    if checkpoint:
        end, anchor = checkpoint
    else:
        response = subprocess.check_output(['/usr/bin/curl','--fail','--silent','--show-error',
            '--max-time','30','--retry','2','https://api.blockchair.com/bitcoin-cash/stats'])
        data = json.loads(response)['data']
        end, anchor = int(data['best_block_height']), data['best_block_hash']
    cut = end - 6
    if cut <= previous['cut']:
        return
    raw, hashes = headers(cache, end, anchor, provisional=6)
    begin = previous['cut']+1
    download(cache, hashes, cut, 2, begin)
    subprocess.run([binary/'fork',cache/f'headers-{end}.bin',cache/'blocks',cache/'events',
                    str(begin),str(cut)], check=True)
    batches = previous['batches'] + [[a,min(a+BATCH-1,cut)] for a in range(begin,cut+1,BATCH)]
    paths = []
    through = FIXED
    for lo,hi in batches:
        path = cache/'events'/f'{lo}-{hi}.events'
        a,b,*_,n,sha = path.with_suffix('.events.txt').read_text().split()
        check((int(a),int(b)) == (lo,hi) and lo == through+1 and hi >= lo
              and path.stat().st_size == int(n)*24 and digest(path) == sha, 'BCH batch verification')
        through = hi
        paths.append(str(path))
    check(through == cut, 'incomplete history')
    index = base/f'recent-{cut}.bin'
    tmp = index.with_suffix('.part')
    subprocess.run([binary/'overlay','index',tmp], input='\n'.join(paths),text=True,check=True)
    tmp.replace(index)
    coverage = dict(cut=cut, anchor=anchor, end=end, batches=batches, at=time.time(),
                    index=digest(index), headers=hashlib.sha256(raw).hexdigest())
    atomic(receipt,json.dumps(coverage).encode())
    # Only replace our own superseded rolling files. Keep the original audit.
    if 'end' in previous:
        (base/f"recent-{previous['cut']}.bin").unlink(missing_ok=True)
        (cache/f"headers-{previous['end']}.bin").unlink(missing_ok=True)


def rpc(*args):
    return subprocess.check_output(['bitcoin-cli', *map(str,args)],text=True,timeout=10).strip()


def cutoff(raw, limit, stamp):
    # The initial history establishes the time bound through FIXED. Header
    # times can run backwards. Stop at the first parent after the BTC time.
    for h in range(FIXED+1,limit+1):
        if struct.unpack_from('<I',raw,(h-FIRST)*80+68)[0] > stamp:
            return h-1
    return limit


def live_row(base, binary, raw, limit, h, prior):
    block = rpc('getblockhash',h)
    stamp = json.loads(rpc('getblockheader',block))['time']
    cut = cutoff(raw,limit,stamp)
    seed = ''
    if (prior and h-143 <= prior[0] <= h and prior[5] <= cut and len(prior[-1]) == len(SLIDER)
            and rpc('getblockhash',prior[0]) == prior[1]):
        seed = ' '.join(map(str,[prior[0],prior[1],prior[5],*(x for level in prior[-1] for x in level)]))
    with tempfile.TemporaryDirectory(dir=base) as secondary:
        command = [binary/'overlay','live',base/'seed.bin',base.parent/'quantum-v3/service/clone',
                   secondary,str(h),str(cut),base/f'recent-{limit}.bin']
        output = subprocess.check_output(command,input=seed,text=True,timeout=1200).split()
    check(output[:3] == [str(h),block,str(cut)] and rpc('getblockhash',h) == block, 'BTC hash mismatch')
    return [h,block,int(output[3]),int(output[4]),stamp,cut,*block_info(raw,cut),grid(output[5:])]


def publish(base, binary, height):
    source = base/'coverage.json'
    ready = base/'ready.json'
    info = json.loads(source.read_bytes())
    limit = info['cut']
    raw = (base/'cache'/f"headers-{info['end']}.bin").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == info['headers']
          and digest(base/f'recent-{limit}.bin') == info['index'], 'corrupt BCH input')
    rows = decode((ready if ready.exists() else base/'archive.json').read_bytes())
    by_height = {r[0]:r for r in rows if r[0] <= height}
    # Finalize provisional milestones as soon as the next BCH header
    # bounds their clock. Never project a newer BTC balance backwards.
    for milestone in range(990000,height+1,10000):
        old = by_height.get(milestone)
        if old and old[5] < limit and (milestone < height-144 or cutoff(raw,limit,old[4]) == old[5]) and (
                milestone < height-144 or rpc('getblockhash',milestone) == old[1]):
            continue
        if old and old[5] == limit and rpc('getblockhash',milestone) == old[1]:
            continue
        by_height[milestone] = live_row(base,binary,raw,limit,milestone,old or by_height[max(by_height)])
    if height % 10000:
        by_height[height] = live_row(base,binary,raw,limit,height,by_height[max(by_height)])
    rows = [r for h,r in sorted(by_height.items()) if h%10000 == 0 or h > height-6]
    data = encode(rows)
    decode(data)
    check(rpc('getblockhash',height) == rows[-1][1], 'changed BTC tip')
    atomic(ready,data)
    print('Ready BTC', height, 'BCH', rows[-1][5], 'additional sats', rows[-1][-1][0][9],flush=True)


def watch(base, binary):
    service = base.parent/'quantum-v3/service'
    maintenance = base.parent/'.storage-maintenance'
    last = current = None
    pending = None
    retry = 0
    while True:
        try:
            if maintenance.exists() or (base/'pause').exists():
                time.sleep(15)
                continue
            info = json.loads((base/'coverage.json').read_bytes())
            if pending and pending.poll() is not None:
                retry = time.time() + 900
                pending = None
            if not pending and time.time() > max(retry,info['at']+INTERVAL):
                pending = subprocess.Popen([sys.executable,'-B',__file__,base,'sync','--bin',binary])
            status = json.loads((service/'status.json').read_bytes())
            h = status.get('node')
            if h and status.get('state') in ('waiting','offered','preparing','following'):
                if last != (h,info['cut']) or (status.get('block') and status['block'] != current):
                    publish(base,binary,h)
                    current = decode((base/'ready.json').read_bytes())[-1][1]
                    last = (h,info['cut'])
            time.sleep(1.5)
        except Exception as exc:
            print('BCH refresh deferred',type(exc).__name__,str(exc)[:150],file=sys.stderr,flush=True)
            time.sleep(4)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base',type=Path)
    parser.add_argument('action',choices=['archive','sync','once','watch'])
    parser.add_argument('--bin',type=Path,default=HERE)
    parser.add_argument('--scratch',type=Path)
    parser.add_argument('--height',type=int)
    args = parser.parse_args()
    base = args.base.resolve()
    check(base.stat().st_uid == os.getuid() and not base.stat().st_mode & 0o077,'private directory required')
    soft,hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 8192:
        resource.setrlimit(resource.RLIMIT_NOFILE,(8192,hard))
    if args.action == 'archive':
        archive(base,args.scratch,args.bin)
    elif args.action == 'sync':
        sync(base,args.bin)
    else:
        check(digest(base/'seed.bin') == (base/'seed.sha256').read_text().strip(), 'changed static index')
        if args.action == 'once':
            publish(base,args.bin,args.height or int(rpc('getblockcount')))
        else:
            watch(base,args.bin)


if __name__ == '__main__':
    main()
