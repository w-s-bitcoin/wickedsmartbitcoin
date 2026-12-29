"""Check every shared BTC block and the incremental totals against the v3 grid."""
import csv
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'automation'))
from _bch import decode, require, DEST


def check_release(root):
    data = root/'webapps/quantum_exposure_v3/webapp_data'
    marker = json.loads((data/'published_generation.json').read_bytes())
    rows = {r[0]:r for r in decode((root/DEST).read_bytes())}
    heights = sorted(int(h) for h in marker['metadata']['methodology_by_snapshot'] if int(h) >= 480000)
    require(heights[-1] == marker['snapshot_blockheight'], 'tip missing from v3')
    count = 0
    for height in heights:
        _,block,supply,exposed,stamp,cut,anchor,when,grid = rows[height]
        meta = marker['metadata']['methodology_by_snapshot'][str(height)]
        require(block == meta['block_hash'] and meta['methodology_version'] == 'v3-observed-group-trial'
                and meta['parser_version'] == 'v3-script-classifier-v1', 'BTC snapshot mismatch')
        item = marker['artifacts'][f'{height}/dashboard_pubkeys_aggregates.csv']
        raw = (data/item['path']).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == item['sha256'], 'v3 grid changed')
        records = {(x['balance_filter'],x['script_type_filter'],x['spend_activity_filter']): x
                   for x in csv.DictReader(io.StringIO(raw.decode()))}
        total = records['all','All','all']
        require(supply == int(total['supply_sats']) and exposed == int(total['exposed_supply_sats']),
                f'BTC baseline differs at {height}')
        for level in grid:
            key = f'ge{level[0]}' if level[0] else 'all'
            if (key,'All','all') not in records:
                continue
            for i,family in ((1,'P2PKH'), (5,'P2WPKH'), (9,'All')):
                ref = records[key,family,'never_spent']
                for j,field in enumerate(('supply_sats','utxo_count','pubkey_count')):
                    require(level[i+j] <= int(ref[field])-int(ref['exposed_'+field]),
                            f'BCH increment exceeds available {family} {field} at {height}')
                    count += 1
    print('Matched',len(heights),'Bitcoin snapshots including',heights[-1],
          'and checked',count,'bounds. BCH coverage',rows[heights[-1]][5])


if __name__ == '__main__':
    check_release(Path(sys.argv[1] if len(sys.argv) > 1 else '.'))
