"""Private reserve-publication worker. The publisher reads only ready.json."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
if (HERE.parent / 'automation').is_dir():
    sys.path.insert(0, str(HERE.parent / 'automation'))
from _bch import compact, encode, decode, require, SLIDER

POLL = 6 * 3600
SEED_HEIGHT = 981359
SEED_HASH = "000000000000000000013ff9104d6d3d62bdad9e7420d5fb944ae2939bc87a40"
ARCHIVE_DIGEST = "106f86da2894b4ec59072e2c26eee5c65d215a9795d8cb0e5c2bc7e753c94b78"
MEMBERS_DIGEST = "6fb62a663c2fb1b7245d0b689b9644aaf31fddd18e03c016f47909283713aa45"


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rpc(*args):
    return subprocess.check_output(["bitcoin-cli", *map(str, args)], text=True,
                                   stderr=subprocess.DEVNULL, timeout=12).strip()


def header(h):
    block = rpc('getblockhash', h)
    info = json.loads(rpc('getblockheader', block))
    require(info['height'] == h and info['hash'] == block, 'Bitcoin header mismatch')
    return info


def programs(raw):
    out = set()
    i = 0
    while i < len(raw):
        size = {12: 21, 14: 33}[raw[i]]
        key = raw[i:i+size]
        require(len(key) == size and key not in out, "invalid membership")
        out.add(key)
        i += size
    require(out, "empty membership")
    return out


def read_seal(path):
    obj = json.loads(path.read_bytes())
    require(digest(compact(obj['data'])) == obj['sha256'], "private ledger damaged")
    return obj['data']


def save_seal(path, data):
    atomic(path, compact(dict(data=data, sha256=digest(compact(data)))))


def bootstrap(base, directory, checks):
    """Install the reconciled 29 milestones once, never overwrite an active worker."""
    require(not any((base/name).exists() for name in ('archive.json', 'ready.json', 'seed.json', 'reports.json')),
            'already initialized')
    data = json.loads(checks.read_bytes())
    require(len(data['okx']) == 18 and all(x['source']['crc32'] for x in data['okx']),
            'expected the complete-file study')
    events = [(695636, '2021-08-14'), (947087, '2026-04-29'), (972854, '2026-10-24')]
    events += [(r['meta']['pub'], r['source']['cutoff']) for r in data['okx']]
    rows = json.loads((directory/'rows.json').read_bytes())
    for row in rows:
        applied = [(h, day) for h, day in events if h <= row[0]]
        h, day = max(applied)
        require(row[5:7] == [len(applied), h], 'wrong publication boundary')
        row.insert(7, int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()))
    raw = encode(rows, offchain=True)
    require(len(decode(raw, offchain=True)) == 29 and rows[-1][0] == 980000
            and rows[-1][-1][0][9:12] == [2309446970933, 150, 85], 'unexpected study')
    members = (directory/'members.bin').read_bytes()
    require(digest(raw) == ARCHIVE_DIGEST and digest(members) == MEMBERS_DIGEST, 'study input changed')
    keys = programs(members)
    require(len(keys) == 85, 'invalid frozen membership')
    atomic(base/'archive.json', raw)
    save_seal(base/'seed.json', dict(archive=digest(raw), keys=sorted(k.hex() for k in keys),
                                    q3=data['prior_checks']['inputs']['q3.zip']))
    save_seal(base/'reports.json', dict(files={}, reports={}, polled=0, sources={}))
    print("Installed verified milestones", len(rows), "retained groups", len(keys))


def eligible(seed, ledger, mtp):
    keys = set(bytes.fromhex(x) for x in seed['keys'])
    dates = []
    for report in ledger['reports'].values():
        if report['cutoff'] <= mtp:
            keys.update(bytes.fromhex(x) for x in report['keys'])
            dates.append(report['cutoff'])
    return b''.join(sorted(keys)), dates


def first_height(when, height, old):
    if old and old[7] == when and header(old[6])['mediantime'] >= when > header(old[6]-1)['mediantime']:
        return old[6]
    lo, hi = SEED_HEIGHT, height
    while lo < hi:
        mid = (lo + hi)//2
        if header(mid)['mediantime'] < when:
            lo = mid + 1
        else:
            hi = mid
    require(header(lo)['mediantime'] >= when > header(lo-1)['mediantime'], 'bad cutoff')
    return lo


def live(base, service, seed, ledger, archive, h, prior):
    info = header(h)
    raw, dates = eligible(seed, ledger, info['mediantime'])
    count, cutoff, when = archive[-1][5:8]
    if dates:
        count += len(dates)
        when = max(dates)
        cutoff = first_height(when, h, prior)
    with tempfile.TemporaryDirectory(dir=base) as temp:
        result = subprocess.check_output([base/'service/balances', service/'clone', temp, str(h)],
                                         input=raw, timeout=90).decode().split()
    require(result[:2] == [str(h), info['hash']] and rpc('getblockhash', h) == info['hash'],
            'Bitcoin fork or lag')
    values = list(map(int, result[4:]))
    require(len(values) == 13*len(SLIDER), "incomplete grid")
    grid = [values[i:i+13] for i in range(0, len(values), 13)]
    return [h, info['hash'], int(result[2]), int(result[3]), info['time'], count, cutoff, when, grid]


def publish(base, service, height):
    seed = read_seal(base/'seed.json')
    raw = (base/'archive.json').read_bytes()
    require(digest(raw) == seed['archive'] and rpc('getblockhash', SEED_HEIGHT) == SEED_HASH,
            'historical boundary changed')
    archive = decode(raw, offchain=True)
    ledger = read_seal(base/'reports.json')
    dest = base/'ready.json'
    old = decode(dest.read_bytes(), offchain=True) if dest.exists() else archive
    require(old[:len(archive)] == archive and height >= SEED_HEIGHT, 'historical mismatch')
    points = {r[0]:r for r in old if r[0] <= height and (r[0] % 10000 == 0 or r[0] > height-6)}
    for h in range(990000, height+1, 10000):
        if h not in points or h == height or (h >= height-144 and rpc('getblockhash', h) != points[h][1]):
            points[h] = live(base, service, seed, ledger, archive, h, old[-1])
    if height % 10000:
        points[height] = live(base, service, seed, ledger, archive, height, old[-1])
    rows = [points[h] for h in sorted(points)]
    checked = encode(rows, offchain=True)
    decode(checked, offchain=True)
    require(rpc('getblockhash', height) == rows[-1][1], 'tip changed')
    atomic(dest, checked)
    print('Ready BTC', height, 'reports', rows[-1][5], 'additional sats', rows[-1][-1][0][9], flush=True)
    return rows[-1][1]


def watch(base, service):
    last = pending = None
    retry = check_hash = 0
    while True:
        try:
            if (base.parent/'.storage-maintenance').exists() or (base/'pause').exists():
                time.sleep(15)
                continue
            if pending is not None and pending.poll() is not None:
                retry = time.time() + (900 if pending.returncode else POLL)
                pending = None
            if pending is None and time.time() >= retry:
                retry = read_seal(base/'reports.json')['polled'] + POLL
                if time.time() >= retry:
                    pending = subprocess.Popen([sys.executable, '-B', __file__, base, 'poll'])
            status = json.loads((service/'status.json').read_bytes())
            h = status['node']
            if h and status['state'] in ('waiting', 'offered', 'preparing', 'following'):
                changed = not last or last[0] != h or (status.get('block') and last[1] != status['block'])
                if not changed and time.monotonic() >= check_hash:
                    changed = rpc('getblockhash', h) != last[1]
                    check_hash = time.monotonic() + 60
                if changed:
                    last = (h, publish(base, service, h))
                    check_hash = time.monotonic() + 60
            time.sleep(1.5)
        except Exception as exc:
            print('Reserve refresh deferred', type(exc).__name__, file=sys.stderr, flush=True)
            time.sleep(5)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('action', choices=['bootstrap','poll','once','watch'])
    parser.add_argument('--study', type=Path)
    parser.add_argument('--checks', type=Path)
    parser.add_argument('--service', type=Path)
    parser.add_argument('--height', type=int)
    args = parser.parse_args()
    base = args.base.resolve()
    service = args.service or base.parent/'quantum-v3/service'
    require(base.stat().st_uid == os.getuid() and not base.stat().st_mode & 0o077, 'private directory required')
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 8192:
        resource.setrlimit(resource.RLIMIT_NOFILE, (8192,hard))
    if args.action == 'bootstrap':
        bootstrap(base, args.study, args.checks)
    elif args.action == 'once':
        publish(base, service, args.height or int(rpc('getblockcount')))
    elif args.action == 'poll':
        from reports import poll
        poll(base)
    else:
        watch(base, service)


if __name__ == '__main__':
    main()
