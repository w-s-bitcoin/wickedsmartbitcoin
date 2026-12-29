# Bitcoin Cash disclosures and the v3 Bitcoin milestones

This offline measurement asks how much unspent P2PKH and P2WPKH value the
Bitcoin-only v3 series would additionally classify as exposed if it observed
standard public key disclosures on Bitcoin Cash. It produces aggregate totals.
It makes no claim about control, recoverability, or the likelihood of loss.

## Interpretation

- Use Bitcoin heights 480,000, 490,000 and so on. The first divergent BCH
  block is 478,559. Count older Bitcoin outputs while they remain unspent.
  Include change, coinbase and zero-value outputs under the same v3 rules.
- For each Bitcoin header time take the longest contiguous post-split BCH
  prefix with no later header time. This avoids look-ahead even when header
  clocks move backwards. Header time is a proxy for observation time.
- Recognize conventional two-push signature and public key inputs, pay-to-key
  scripts and simple multisig scripts, including standard scripts pushed at
  the end of an input. Skip coinbase input data. Use the exact serialized
  key hash, as in the v3 shared key group. A repeated observation never adds
  value. A deposit after a disclosure qualifies at its first funded snapshot.
- A Bitcoin output counts from creation through the last milestone strictly
  before its spend and strictly before its v3 group's first Bitcoin disclosure.
  During this interval count the output only if BCH has disclosed the key by
  that milestone. A key disclosed on both chains adds nothing once it appears
  on Bitcoin. Sum Bitcoin values once per output, in integer satoshis.
- The pre-split column concerns the creation of the **Bitcoin output**.
  The other column covers later deposits. Neither column identifies why a
  transaction was made. The combined column adds the increment to the
  published v3 total across all Bitcoin script families.
- BTC P2SH, P2WSH, alternate encodings of the same point, unusual scripts,
  token-prefixed BCH locking scripts, other forks and off-chain disclosures
  are outside this increment. It is a scoped estimate. The script parser
  recognizes public bytes by form and does not re-execute spending scripts.
  The BTC baseline is the recorded v3 methodology, including its limitations.

## Sources and checks

The public network reader uses BCH Node's
[mainnet parameters](https://github.com/bitcoin-cash-node/bitcoin-cash-node/blob/master/src/chainparams.cpp).
It checks ancestry from the last common block, the BCH split checkpoint,
and [BCH block 982,000](https://blockchair.com/bitcoin-cash/block/982000).
It checks message checksums and each block's transaction Merkle root.
This trusts the independent anchor and does not independently enforce BCH
consensus. No Bitcoin identifiers, balances, or wallet information are sent
to peers. Only the post-split part of the chain is requested.

The Bitcoin reader pins a Git commit and checks the v3 milestone metadata
and aggregate digests, local node hashes, ingestion snapshot and audit height.
It streams only lifetimes crossing at least one requested milestone. Its
single read-only transaction uses the outputs table and archives covering
spends after the earliest milestone. The native reader opens a **frozen**
v3 RocksDB in read-only mode for first disclosure heights. Never use the
live writer's database. For each family and height the total satoshis, total
UTXOs, exposed satoshis and exposed UTXOs must all match v3 before the
comparison can run. The number of exposed groups is not a UTXO count.

## Repeating the analysis on this Mac

Run from the development repository root. Use a fresh, private work directory
outside any web root or Git checkout. Keep the block cache separate for reuse.
Only the aggregate CSV, reconciliation CSV and verification JSON are reports.
The work directory includes large private scratch files. The cache holds
public post-fork blocks and compact BCH observations. Keep both local.

Dependencies are the existing onchain Python environment, Bitcoin Core CLI,
Clang, OpenSSL and RocksDB. The build accepts OPENSSL_PREFIX and ROCKSDB_PREFIX.
The tests use synthetic data without a network or database.

```sh
umask 077
work=$(mktemp -d /private/tmp/wsb-bch.XXXXXXXX)
base=/Users/wicked/Projects/onchain/quantum-bch-history
cache="$base/cache"
src=scripts/quantum_bch
py=/Users/wicked/Projects/onchain/bin/python
ref=444b6131b77bc40445a3f4b720aeabf8c6dc8ea6
store=/Users/wicked/Projects/onchain/quantum-v3/run-981359/state
mkdir -p "$cache"
bash "$src/build.sh" "$work"
BCH_BUILD="$work" python3 -B "$src/test_history.py"

# Inspect read plans, then stream and reconcile. The first command runs no COPY.
"$py" -B "$src/bitcoin.py" "$work" --ref "$ref"
"$py" -B "$src/bitcoin.py" "$work" --ref "$ref" --stream
python3 -B "$src/report.py" "$work" prepare "$store"

# Network phase can run independently of the Bitcoin read.
python3 -B "$src/blocks.py" "$cache" --through 1797180399
"$work/fork" "$cache/headers-982000.bin" "$cache/blocks" "$cache/events" 478559 981563
python3 -B "$src/report.py" "$work" report "$cache" "$work/results"
"$py" -B "$src/crosscheck.py" "$work" "$cache" 480000 500000 600000 900000 980000 \
    --compare "$work/results/bch-increment-480000-980000.csv"
```

The optional NumPy check intersects active BTC intervals and the set of BCH
observations separately at each chosen height. It reuses the source records,
so agreement tests the aggregation and date logic, not the source parsers.
For a timing control, pass `500000 --timing-control 980000` in place of the
heights and comparison option. This holds the BTC population fixed and
deliberately admits later BCH data. Never include that control in the series.

A failed or interrupted transfer resumes at 500-block batch boundaries.
The parser exits with status 2 for a missing batch. Exit 1 means validation
failed. Check the input before retrying. Preserve a verified generation when
a later run fails. Never substitute zeroes for missing data.

## A later milestone

Use a fresh work and result directory. Pin a v3 commit containing the new
milestone. Supply the same new height to both `--start` and `--end` on
`bitcoin.py` and supply `--anchor` for a consistent frozen v3 store covering
it. This restricts the BTC scan to current outputs and relevant later spend
archives. Supply the new milestone's Unix header time to `blocks.py --through`.
Choose an independently verified BCH header after that date and provide its
`--end` height and `--anchor` hash to both the network reader and the report
subcommand. Use that header file and the reader's printed last BCH height
for the parser. Reuse the same private cache. Complete batches are reused
and only a partial trailing batch and new batches need fetching. A changed
ancestor requires offline reconciliation in a fresh cache.

The offline result does not depend on a BCH daemon or any change to the site
publisher. Keep BTC and BCH cutoffs with the result. If a new Bitcoin milestone
is unavailable or the BCH source is behind, retain the previous report.

## Dashboard supplement and recurring updates

The site reads `assets/quantum_bch.json`. It includes one row for every BTC
milestone from 480,000, plus up to six recent BTC heights for readers switching
generations. The digest covers the compact JSON rows in order. Each row carries
the BTC height, block hash, supply, exposed supply, UTC block time, BCH cutoff
height, block hash, UTC block time and balance grid. Amounts use satoshis.
Each grid row contains a minimum whole-BTC group balance followed by three sets
of four numbers, for P2PKH, P2WPKH and their union. Each set lists additional
satoshis, UTXOs, reporting groups and migration weight units. The union counts
a shared group once and packs both families together. These groups have no
recorded Bitcoin spend. Only the public aggregate file belongs on the site.

The private user agent `com.wickedsmartbitcoin.quantum-bch` uses the same
home as the historical cache. Its executable and scripts are in `service/`.
It does not need a BCH daemon. Every six hours an independent process reads
the Blockchair BCH stats checkpoint, verifies the linked header suffix and
requests only newly covered BCH blocks. Six trailing blocks are reserved for
confirmation. A change below that boundary stops the extension for review.
The older point remains available during a network failure. The BTC reader
uses the shorter of the confirmed BCH prefix and the prefix bounded by the
BTC block time. A cutoff can lag the displayed Bitcoin block.

On each update from the v3 service, the reader opens a separate read-only
RocksDB secondary with its own temporary log directory. It uses the matching
v3 record codec and migration model. The journal provides changes since the
previous BTC block. Newly observed BCH disclosures also trigger a balance
check even if the BTC group had no new transactions. A cold start rebuilds
from the current state. A future milestone is retained when the tip moves on.
When BCH catches up, the worker can finalize that milestone inside the
144-block journal. If the worker misses an entire milestone beyond the
journal, rebuild that point offline before resuming publication. Do not fill
a missing height with another block's balances.

### Preparing the private worker

Use the completed reconciliation above and the verified output under
`$base/480000-980000`. Keep the original post-split data through BCH 981,563.
Compile against the installed private v3 headers. Recheck the database format
before upgrading either service. For the first installation in a fresh,
owner-only directory, prepare these files with the variables above.

```sh
bin="$base/service"
mkdir -p "$bin"
bash "$src/build_overlay.sh" "$work" /Users/wicked/Projects/onchain/quantum-v3/service/native
BCH_BUILD="$work" "$py" -B "$src/test_history.py"
cp "$work/overlay" "$work/fork" "$src/blocks.py" "$src/refresh.py" scripts/automation/_bch.py "$bin/"
PYTHONPATH="$src" "$py" -B - "$base" <<'PY'
import json, sys, subprocess
from pathlib import Path
from report import FIRST, BATCH, source_coverage, digest
base = Path(sys.argv[1])
cache, last = base/'cache', 981563
audit = json.loads((base/'480000-980000/verification.json').read_bytes())
if source_coverage(cache,last)['batch_sha256'] != audit['bch']['batch_sha256']:
    raise ValueError('BCH source check failed')
batches = [str(cache/'events'/f'{a}-{min(a+BATCH-1,last)}.events') for a in range(FIRST,last+1,BATCH)]
subprocess.run([base/'service/overlay','index',base/'seed.bin'],input='\n'.join(batches),text=True,check=True)
(base/'seed.sha256').write_text(digest(base/'seed.bin')+'\n')
PY
"$py" -B "$src/refresh.py" "$base" archive --bin "$bin" --scratch "$work"
"$py" -B "$bin/refresh.py" "$base" sync
"$py" -B "$bin/refresh.py" "$base" once
"$py" -B "$src/agent.py" "$base"
```

Review the generated plist before installing it under the user's LaunchAgents.
Run one instance only. The agent waits during storage maintenance and while
`$base/pause` exists. Review `service/updates.log` and `service/errors.log`
and compare the last row in `ready.json` to the current BTC marker.
`coverage.json` records the external checkpoint and index checksums.
Phase two of the normal onchain publisher checks the optional handoff and
copies the single file atomically. Missing or mismatched data leaves the
prior publication intact. To disable the supplement, boot out only this
LaunchAgent. No changes to the BTC importer or the v3 service are needed.

Before a source release, run `python3 -B scripts/quantum_bch/check_release.py`
against a development tree with the matching feed. After packaging, run
`python3 scripts/test_quantum_unified_browser.py --bch --profiles desktop mobile --output /tmp/quantum-bch-check.json`.
