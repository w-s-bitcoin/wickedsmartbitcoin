"""Admit only issuer-published spending scripts reconciled to the local chain."""
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import re
import time
import zipfile

from worker import atomic, digest, header, read_seal, require, rpc, save_seal

LISTINGS = {
    'block': 'https://block.xyz/proof-of-reserves',
    'okx': 'https://www.okx.com/en-us/proof-of-reserves/download',
}
FILES = {
    'block': re.compile(r'(?:https://block\.xyz)?(/proof-of-reserves/proofs/[A-Za-z0-9_.-]+\.zip)'),
    'okx': re.compile(r'https://static\.okx\.com/cdn/okx/por/chain/[A-Za-z0-9_.-]+\.zip'),
}
OKX_VERSION = re.compile(r'https://static\.okx\.com/cdn/okx/por/chain/por_csv_([0-9]{10})_V([1-9][0-9]?)\.zip')


class MissingFile(ValueError):
    """Only an HTTP 404 on an issuer-listed file permits an earlier edition."""


def first_edition(page, url):
    """Bind the original edition to the same OKX audit and UTC+8 snapshot."""
    match = OKX_VERSION.fullmatch(url)
    if not match or int(match[2]) == 1:
        return None
    text = page.replace(r'\"', '"').replace(r'\/', '/')
    marker = re.search(r'"auditList"\s*:\s*\[', text)
    if not marker:
        return None
    audits, _ = json.JSONDecoder().raw_decode(text, marker.end()-1)
    matches = [a for a in audits if a.get('download') == url]
    require(len(matches) == 1, 'ambiguous OKX audit')
    audit = matches[0]
    stamp = match[1]
    cutoff = datetime.strptime(stamp, '%Y%m%d%H').replace(tzinfo=timezone(timedelta(hours=8)))
    epoch = int(cutoff.timestamp())
    require(re.fullmatch('[0-9]{1,20}', str(audit['auditId'])) and audit['createTime'] == epoch*1000,
            'OKX audit date mismatch')
    return dict(url=url.rsplit('_V', 1)[0]+'_V1.zip', listed=url, stamp=stamp,
                audit=str(audit['auditId']), snapshot=epoch)


def links(issuer, text):
    matches = set(FILES[issuer].findall(text.replace(r'\/', '/')))
    require(0 < len(matches) <= 100, 'unexpected issuer listing')
    if issuer == 'block':
        return sorted('https://block.xyz'+m for m in matches)
    return sorted(matches)


def fetch(url, limit, etag=None):
    import requests
    headers = {'If-None-Match': etag} if etag else {}
    with requests.get(url, headers=headers, stream=True, allow_redirects=False, timeout=(10, 40)) as r:
        if etag and r.status_code == 304:
            return None, etag
        if r.status_code == 404:
            raise MissingFile('issuer HTTP 404')
        require(r.status_code == 200, f'issuer HTTP {r.status_code}')
        content = io.BytesIO()
        for part in r.iter_content(262144):
            require(content.tell()+len(part) <= limit, 'oversize release')
            content.write(part)
        return content.getvalue(), r.headers.get('ETag')


def check_script(script, n):
    require(len(script) == 3+34*n and script[0] == 82 and script[-2:] == bytes([80+n,174])
            and all(script[i] == 33 and script[i+1] in (2,3) for i in range(1, len(script)-2, 34)),
            'unexpected multisig format')


def sh(script):
    return b'\x0c'+hashlib.new('ripemd160', hashlib.sha256(script).digest()).digest()


def read_block_tx(record):
    import base58
    stream = io.BytesIO(bytes.fromhex(record['signed_transaction_hex']))

    def read(n):
        require(0 <= n <= 4_000_000, 'invalid length')
        b = stream.read(n)
        require(len(b) == n, 'truncated transaction')
        return b

    def number(n):
        return int.from_bytes(read(n), 'little')

    def size():
        v = number(1)
        return v if v < 253 else number(2**(v-252))

    def var():
        return read(size())

    read(4)
    require(read(2) == b'\0\1', 'expected witness')
    inputs = []
    for _ in range(size()):
        inputs.append(((read(32)[::-1].hex(), number(4)), var()))
        read(4)
    total = 0
    for _ in range(size()):
        total += number(8)
        var()
    require(total == record['amount_satoshis'] and len(inputs) >= 4
            and inputs[-3] == inputs[0] and inputs[-1][0] == ('0'*64, 4294967295)
            and inputs[-2][0] not in {i[0] for i in inputs[:-2]}, 'unexpected proof framing')
    real = {}
    for i, (out, wrapper) in enumerate(inputs):
        witness = [var() for _ in range(size())]
        if i >= len(inputs)-3:
            continue
        require(out not in real and len(witness) == 4 and not witness[0]
                and all(68 <= len(sig) <= 74 and sig[0] == 48 for sig in witness[1:3]), 'invalid witness')
        script = witness[-1]
        check_script(script, 4)
        require(wrapper == b'\x22\0\x20'+hashlib.sha256(script).digest(), 'wrong witness commitment')
        code = sh(wrapper[1:])
        real[out] = (base58.b58encode_check(b'\x05'+code[1:]).decode(), code)
    read(4)
    require(not stream.read(), 'unexpected extra bytes')
    return real, total


def block_proof(z):
    files = [json.loads(z.read(name)) for name in z.namelist() if name.endswith('.json')]
    require(files and len({v['recent_bitcoin_block_hash'] for v in files}) == 1, 'mixed proof anchors')
    anchor = files[0]['recent_bitcoin_block_hash']
    require(re.fullmatch('[0-9a-f]{64}', anchor), 'invalid block')
    h = json.loads(rpc('getblockheader', anchor))['height']
    policies, transactions, seen = {}, [], set()
    for v in files:
        require(v['version'] == 1 and v['status'] == 'COMPLETE'
                and v['cold_wallet_type'] in {'CUSTOMER','SQUARE','TREASURY'}, 'unknown Block format')
        amount = 0
        for record in v['transactions']:
            real, value = read_block_tx(record)
            require(not seen.intersection(real), 'duplicate reserve input')
            seen.update(real)
            amount += value
            transactions.append((real, value))
            for name, code in real.values():
                require(policies.setdefault(name, code) == code, 'ambiguous script')
        require(amount == v['total_reserves_satoshis'] and amount > 0, 'wrong proof sum')
    return h, anchor, policies, None, transactions


def okx_proof(z):
    names = [x for x in z.namelist() if x.lower().endswith('.csv')
             and 'staking' not in x.lower() and not x.startswith('__MACOSX/')]
    require(len(names) == 1, 'ambiguous CSV')
    policies, amounts, heights = {}, {}, set()
    with z.open(names[0]) as f:
        reader = csv.reader(io.TextIOWrapper(f, encoding='utf-8-sig', newline=''))
        for row in reader:
            cols = {name.lower().strip():i for i,name in enumerate(row)}
            if {'coin','network','address','snapshot height','amount'} <= cols.keys():
                break
        else:
            raise ValueError('missing reserve header')
        script_col = next((v for k,v in cols.items() if 'redeem script' in k), None)
        for row in reader:
            if not row or row[cols['coin']] != 'BTC' or row[cols['network']] != 'BTC':
                continue
            heights.add(int(row[cols['snapshot height']]))
            if script_col is None or not row[script_col].strip():
                continue
            script = bytes.fromhex(row[script_col].strip())
            check_script(script, 2 if len(script) == 71 else 3)
            name = row[cols['address']]
            require(re.fullmatch(r'3[1-9A-HJ-NP-Za-km-z]{25,34}|bc1q[a-z0-9]{58}', name), 'unsupported family')
            code = sh(script) if name.startswith('3') else b'\x0e'+hashlib.sha256(script).digest()
            raw = Decimal(row[cols['amount']])*100000000
            require(raw.is_finite() and 0 <= raw <= 2100000000000000 and raw == int(raw), 'invalid BTC amount')
            if name in policies:
                require(policies[name] == code and raw == 0 and row[cols['type']] == 'Native Staking',
                        'unexpected duplicate')
                continue
            policies[name], amounts[name] = code, int(raw)
    require(len(heights) == 1, 'mixed height')
    h = heights.pop()
    return h, None, policies, amounts, []


def reconcile(h, anchor, policies, amounts, transactions):
    """Check both the address and locking condition against funded BTC outputs at h."""
    import psycopg2
    from psycopg2 import sql
    from dotenv import dotenv_values
    require(0 < h <= int(rpc('getblockcount')) and len(policies) <= 300000, 'out of range')
    block = rpc('getblockhash', h)
    require(anchor is None or anchor == block, 'wrong reference block')
    config = dotenv_values(Path.home()/'Projects/animations/.env')
    db = psycopg2.connect(host=config['POSTGRES_HOST'], dbname=config['POSTGRES_DB'],
                          user=config['POSTGRES_USER'], password=config['POSTGRES_PASSWORD'],
                          port=config.get('POSTGRES_PORT') or 5432, connect_timeout=5,
                          application_name='wsb_reserve_reconciliation')
    try:
        db.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with db.cursor() as c:
            c.execute("""SET LOCAL timezone='UTC'; SET LOCAL statement_timeout='60s';
              SET LOCAL lock_timeout='3s'; SET LOCAL idle_in_transaction_session_timeout='120s';
              SET LOCAL enable_bitmapscan=off; SET LOCAL max_parallel_workers_per_gather=0; SET LOCAL jit=off""")
            c.execute('SELECT blockhash, EXISTS(SELECT 1 FROM public.inputs) FROM public.blockheader WHERE blockheight=%s',(h,))
            require(c.fetchone() == (block, False), 'unsettled reference block')
            c.execute("SELECT max(blockheight) FROM public.blockheader")
            tip, = c.fetchone()
            c.execute("""SELECT tablename FROM pg_catalog.pg_tables WHERE schemaname='public'
                         AND tablename ~ '^stxos_[0-9]+_[0-9]+_archive$'""")
            ranges = sorted((*map(int,t.split('_')[1:3]),t) for t, in c)
            require(ranges[0][0] == 0 and ranges[-1][1] >= tip
                    and all(b+1 == x for (_,b,_),(x,_,_) in zip(ranges,ranges[1:])), 'archive gap')
            tables = ['outputs']+[name for a,b,name in ranges if b > h and a <= tip]
            observed, listed = Counter(), {}
            wanted = {out for outputs,_ in transactions for out in outputs}
            names = sorted(policies)
            for table in tables:
                query = sql.SQL("""SELECT address,amount,scripthex,transactionid,vout FROM public.{}
                  WHERE address=ANY(%s) AND address IS NOT NULL AND blockheight<=%s
                  AND scripttype IN ('scripthash','witness_v0_scripthash')
                  AND scripttype NOT IN ('pubkey','pubkeyhash','witness_v0_keyhash')
                  AND (isspent IS NOT TRUE OR spendingblock>%s)""").format(sql.Identifier(table))
                for i in range(0,len(names),768):
                    params = (names[i:i+768], h, h)
                    if i == 0:
                        c.execute(sql.SQL('EXPLAIN (FORMAT JSON) ')+query, params)
                        plan = c.fetchone()[0][0]['Plan']
                        require(plan['Node Type'] == 'Index Scan' and 'address' in plan['Index Name'], 'unindexed lookup')
                    c.execute(query, params)
                    for name, value, script, tx, n in c:
                        code = policies[name]
                        expected = 'a914'+code[1:].hex()+'87' if code[0] == 12 else '0020'+code[1:].hex()
                        require(expected == script, 'commitment mismatch')
                        observed[name] += int(value)
                        if (tx,n) in wanted:
                            require((tx,n) not in listed, 'duplicate outpoint')
                            listed[tx,n] = (name, int(value))
            require(observed.keys() == policies.keys(), 'unfunded policy')
            if amounts is not None:
                require(dict(observed) == amounts, 'balance mismatch')
            for entries, value in transactions:
                require(sum(listed[o][1] for o in entries) == value
                        and all(listed[o][0] == entries[o][0] for o in entries), 'proof input mismatch')
    finally:
        db.rollback()
        db.close()
    require(rpc('getblockhash', h) == block, 'reference reorg')


def admit(issuer, raw, ledger, seed, now=time.time, *, edition=None):
    sha = digest(raw)
    if sha == seed['q3'] or sha in ledger['reports']:
        return 'known'
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(0 < len(z.infolist()) <= 32 and sum(i.file_size for i in z.infolist()) < 1200000000,
                'unsafe archive size')
        if edition:
            require(issuer == 'okx' and z.namelist() == [f"okx_por_{edition['stamp']}_V1.csv"],
                    'wrong first edition')
        h, anchor, policies, amounts, transactions = (block_proof if issuer == 'block' else okx_proof)(z)
    if edition:
        reference = header(h)
        require(reference['time'] <= edition['snapshot'] < header(h+1)['time'],
                'OKX block does not bracket audit time')
        anchor = reference['hash']
    if not policies:
        return 'no-public-scripts'
    reconcile(h, anchor, policies, amounts, transactions)
    keys = sorted({p.hex() for p in policies.values()})
    if issuer == 'okx' and any(r['issuer'] == issuer and r['height'] == h
                               and set(keys).issubset(r['keys']) for r in ledger['reports'].values()):
        return 'known'
    # Receipt time is recorded after all checks. The calling poller retains the
    # byte-exact package privately before committing the new ledger entry.
    # First successful public observation, never the issuer's accounting date.
    stamp = int(now())
    cutoff = (stamp//86400+1)*86400
    ledger['reports'][sha] = dict(issuer=issuer, height=h, observed=stamp, cutoff=cutoff,
                                  keys=keys)
    if edition:
        ledger['reports'][sha]['edition'] = edition
    return 'accepted'


def ingest(base, issuer, url, ledger, seed, edition=None):
    prior = ledger['files'].get(url, {})
    raw, etag = fetch(url, 300000000, prior.get('etag'))
    if raw is None:
        return 'unchanged'
    sha = digest(raw)
    if sha == prior.get('sha256'):
        return 'unchanged'
    candidate = dict(ledger, reports=ledger['reports'].copy())
    status = admit(issuer, raw, candidate, seed, edition=edition)
    if status == 'accepted':
        evidence = base/'evidence'
        evidence.mkdir(mode=0o700, exist_ok=True)
        atomic(evidence/(sha+'.zip'), raw)
        ledger['reports'] = candidate['reports']
    ledger['files'][url] = dict(sha256=sha, etag=etag, status=status)
    if status == 'accepted':
        save_seal(base/'reports.json', ledger)
    return status


def poll(base):
    seed = read_seal(base/'seed.json')
    ledger = read_seal(base/'reports.json')
    for issuer, page in LISTINGS.items():
        statuses = Counter()
        missing = {}
        try:
            listing = fetch(page, 8000000)[0].decode()
            urls = links(issuer, listing)
            for url in urls:
                try:
                    try:
                        status = ingest(base, issuer, url, ledger, seed)
                    except MissingFile:
                        if issuer != 'okx':
                            raise
                        edition = first_edition(listing, url)
                        if not edition:
                            raise
                        # Keep the broken link separate. Never cache V1 under a
                        # later edition's URL or stop checking for its repair.
                        earlier = edition['url']
                        missing[url] = dict(edition, result='deferred')
                        status = ingest(base, issuer, earlier, ledger, seed, edition)
                        missing[url]['result'] = ledger['files'][earlier]['status']
                        print('okx listed HTTP 404, audit', edition['audit'], 'V1', status, flush=True)
                        status = 'first-edition-' + status
                    statuses[status] += 1
                except Exception as exc:
                    statuses['deferred'] += 1
                    # Do not log source rows or connection details.
                    reason = str(exc) if str(exc).startswith('issuer HTTP ') else type(exc).__name__
                    print(issuer, 'file deferred', url.rsplit('/',1)[1], reason, flush=True)
        except Exception as exc:
            statuses['listing-failed'] += 1
            print(issuer, 'listing deferred', type(exc).__name__, flush=True)
        ledger['sources'][issuer] = dict(at=int(time.time()), outcomes=dict(statuses))
        if missing:
            ledger['sources'][issuer]['missing'] = missing
        print(issuer, dict(statuses), flush=True)
    ledger['polled'] = int(time.time())
    save_seal(base/'reports.json', ledger)
