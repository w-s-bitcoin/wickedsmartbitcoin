"""Match the public v3 milestones and stream BTC lifetimes in one read-only snapshot."""
import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time

START = 480000
STEP = 10000
BASE = 'webapps/quantum_exposure_v3/webapp_data/'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def baseline(ref, start, end):
    def read(path):
        return subprocess.check_output(['git', 'show', f'{ref}:{BASE}{path}'])

    def rows(h, name):
        item = marker['artifacts'][f'{h}/dashboard_{name}.csv']
        data = read(item['path'])
        require(hashlib.sha256(data).hexdigest() == item['sha256'] and len(data) == item['bytes'],
                f'v3 digest mismatch at {h}')
        return list(csv.DictReader(io.StringIO(data.decode('utf-8'))))

    require(START <= start <= end and not (start % STEP or end % STEP), 'bad milestone range')
    marker = json.loads(read('published_generation.json'))
    require(marker['history_step'] == STEP and marker['snapshot_blockheight'] >= end, 'v3 coverage')
    result = []
    for h in range(start, end+1, STEP):
        meta, = rows(h, 'snapshot_meta')
        require(int(meta['snapshot_blockheight']) == h, 'wrong v3 height')
        require(meta['methodology_version'] == 'v3-observed-group-trial' and
                meta['parser_version'] == 'v3-script-classifier-v1', 'review change to v3 definitions')
        grid = rows(h, 'pubkeys_aggregates')
        measures = [h, meta['snapshot_block_hash'], int(meta['snapshot_time'])]
        for family in ['All', 'P2PKH', 'P2WPKH']:
            row, = [g for g in grid if g['balance_filter'] == g['spend_activity_filter'] == 'all'
                    and g['script_type_filter'] == family]
            measures.extend(int(row[k]) for k in
                            ('supply_sats', 'utxo_count', 'exposed_supply_sats', 'exposed_utxo_count'))
        result.append(measures)
    return result


def source(cursor, milestones, anchor):
    from psycopg2 import sql
    cursor.execute("SELECT blockheight,blockhash FROM public.blockheader ORDER BY blockheight DESC LIMIT 1")
    tip, tip_hash = cursor.fetchone()
    cursor.execute("SELECT EXISTS(SELECT 1 FROM public.inputs)")
    require(cursor.fetchone() == (False,), 'unsettled BTC inputs')
    cursor.execute("""SELECT a.height FROM public.verified_audit_checkpoints a
        JOIN public.blockheader b ON a.height=b.blockheight AND a.blockhash=b.blockhash
        WHERE a.root_height=0 ORDER BY a.height DESC LIMIT 1""")
    audit, = cursor.fetchone()
    lo, hi = milestones[0][0], milestones[-1][0]
    require(tip >= audit >= hi and tip >= anchor >= hi, "missing BTC coverage")
    cursor.execute("SELECT blockheight,blockhash,time FROM public.blockheader WHERE blockheight=ANY(%s) ORDER BY blockheight",
                   ([m[0] for m in milestones],))
    require(cursor.fetchall() == [tuple(m[:3]) for m in milestones], "milestone mismatch")
    cursor.execute("SELECT blockhash FROM public.blockheader WHERE blockheight=%s", (anchor,))
    anchor_hash, = cursor.fetchone()
    for h, digest in [(anchor, anchor_hash), (hi, milestones[-1][1])]:
        require(subprocess.check_output(['bitcoin-cli', 'getblockhash', str(h)], text=True).strip()
                == digest, 'BTC anchor disagreement')
    cursor.execute("""SELECT tablename FROM pg_catalog.pg_tables
        WHERE schemaname='public' AND tablename ~ '^stxos_[0-9]+_[0-9]+_archive$'""")
    ranges = sorted((*map(int, re.fullmatch(r'stxos_(\d+)_(\d+)_archive', name).groups()), name)
                    for name, in cursor.fetchall())
    tables = ['outputs']
    needed = lo+1
    for i, (a, b, name) in enumerate(ranges):
        require(a <= b and (i == 0 or ranges[i-1][1] < a), 'invalid spend archive bounds')
        if b < needed:
            continue
        require(a <= needed <= b and (needed == lo+1 or a == needed), 'archive gap or overlap')
        tables.append(name)
        needed = b+1
        if needed > tip:
            break
    require(needed > tip, 'incomplete spend archives')
    cursor.execute("""SELECT table_name,column_name,data_type FROM information_schema.columns
        WHERE table_schema='public' AND table_name=ANY(%s)""", (tables,))
    columns = cursor.fetchall()
    cursor.execute("SELECT tablename,indexname FROM pg_indexes WHERE schemaname='public' AND tablename=ANY(%s)",
                   (tables,))
    indexes = cursor.fetchall()
    print('BTC tip', tip, 'audit', audit, 'frozen reference', anchor, anchor_hash, flush=True)
    plans = []
    for name in tables:
        require({'blockheight','spendingblock','isspent','scripttype','scripthex','amount'}
                <= {col for table,col,_ in columns if table == name}, 'schema mismatch')
        require(any(table == name for table,_ in indexes), 'unexpected table')
        # Keep an output only if it survives at least its first relevant milestone.
        # A spend in the milestone block already removes that output.
        stmt = sql.SQL("""SELECT blockheight, CASE WHEN isspent=false THEN 0
              WHEN isspent=true THEN spendingblock END, amount, scripthex
            FROM public.{} WHERE blockheight <= %s
             AND scripttype IN ('pubkeyhash','witness_v0_keyhash')
             AND (isspent IS NOT TRUE OR spendingblock IS NULL OR
                  spendingblock > greatest(%s,((blockheight+9999)/10000)*10000))""").format(sql.Identifier(name))
        query = cursor.mogrify(stmt, (hi, lo))
        cursor.execute(b'EXPLAIN (FORMAT JSON) ' + query)
        plan = cursor.fetchone()[0][0]['Plan']
        print(name, plan['Node Type'], plan.get('Plan Rows'), flush=True)
        plans.append((name, query, plan))
    return plans, dict(tip=tip, tip_hash=tip_hash, audit=audit, anchor=anchor,
                       anchor_hash=anchor_hash, sources=tables)


def main():
    from dotenv import dotenv_values
    import psycopg2
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root', type=Path)
    ap.add_argument('--ref', default='origin/main')
    ap.add_argument('--start', type=int, default=START)
    ap.add_argument('--end', type=int, default=980000)
    ap.add_argument('--anchor', type=int, default=981359)
    ap.add_argument('--stream', action='store_true')
    args = ap.parse_args()
    commit = subprocess.check_output(['git','rev-parse','--verify',args.ref+'^{commit}'], text=True).strip()
    milestones = baseline(commit, args.start, args.end)
    work = args.root.resolve()
    require(work.is_dir() and work.stat().st_mode & 0o077 == 0, 'use a private scratch directory')
    require(not (work/'btc.json').exists(), 'choose a new directory for another snapshot')
    with (work/'milestones.tsv').open('w') as f:
        csv.writer(f, delimiter='\t', lineterminator='\n').writerows(milestones)
    print(len(milestones), 'v3 snapshots', milestones[0][:3], milestones[-1][:3], flush=True)
    cfg = dotenv_values('/Users/wicked/Projects/animations/.env')
    conn = psycopg2.connect(host=cfg['POSTGRES_HOST'], dbname=cfg['POSTGRES_DB'],
                           user=cfg['POSTGRES_USER'], password=cfg['POSTGRES_PASSWORD'],
                           port=cfg.get('POSTGRES_PORT') or 5432, connect_timeout=5,
                           application_name='wsb_bch_history_readonly')
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cur:
            cur.execute("""SET LOCAL timezone='UTC'; SET LOCAL statement_timeout='60s';
                SET LOCAL lock_timeout='3s'; SET LOCAL idle_in_transaction_session_timeout='120s';
                SET LOCAL max_parallel_workers_per_gather=0; SET LOCAL jit=off""")
            # A large fraction of the live heap is in scope. Avoid building
            # a bitmap or doing index probes for tens of millions of rows.
            if args.start != args.end:
                cur.execute("SET LOCAL enable_bitmapscan=off")
            plans, meta = source(cur, milestones, args.anchor)
            meta.update(commit=commit, start=args.start, end=args.end)
            (work/'plan.json').write_text(json.dumps(dict(meta=meta,
                plans=[p for _,_,p in plans]),indent=2))
            if not args.stream:
                return
            require(all(p['Node Type'] in ('Seq Scan','Bitmap Heap Scan') for _,_,p in plans),
                    'review non-sequential scans')
            cur.execute("SET LOCAL statement_timeout='45min'")
            started = time.monotonic()
            out = work/'btc.part'
            with out.open('wb') as f:
                for name, query, _ in plans:
                    cur.copy_expert(b'COPY ('+query+b') TO STDOUT', f)
                    print(name, cur.rowcount, f.tell(), 'bytes', round(time.monotonic()-started), 'seconds',
                          flush=True)
            meta['bytes'] = out.stat().st_size
            out.replace(work/'btc.tsv')
            (work/'btc.json').write_text(json.dumps(meta,indent=2))
    finally:
        conn.rollback()
        conn.close()


if __name__ == '__main__':
    main()
