"""Check every shared BTC block and the incremental totals against the v3 grid."""
import csv
import hashlib
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'automation'))
from _bch import decode, require, DEST, OFFCHAIN_DEST


def check_release(root, offchain=False):
    name = "Off-chain" if offchain else "BCH"
    first = 700000 if offchain else 480000
    families = ("P2SH","P2WSH","All") if offchain else ("P2PKH","P2WPKH","All")
    path = OFFCHAIN_DEST if offchain else DEST
    data = root/'webapps/quantum_exposure_v3/webapp_data'
    marker = json.loads((data/'published_generation.json').read_bytes())
    rows = {r[0]:r for r in decode((root/path).read_bytes(), offchain=offchain)}
    heights = sorted(int(h) for h in marker['metadata']['methodology_by_snapshot'] if int(h) >= first)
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
            for i,family in zip((1,5,9),families):
                ref = records[key,family,'never_spent']
                for j,field in enumerate(('supply_sats','utxo_count','pubkey_count')):
                    require(level[i+j] <= int(ref[field])-int(ref['exposed_'+field]),
                            f'{name} increment exceeds available {family} {field} at {height}')
                    count += 1
    print('Matched',len(heights),'Bitcoin snapshots including',heights[-1],
          'and checked',count,'bounds.',name,'coverage',rows[heights[-1]][5])


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--offchain", action="store_true")
    args = parser.parse_args()
    check_release(args.root, args.offchain)
