# Public reserve disclosures

This worker measures incremental BTC at the same snapshots as the Bitcoin
dashboard. It produces only totals. A reporting group here is a committed
spending script. A report can publish a complete script even when some of
the signing keys were already known. The measure cannot establish ownership,
solvency, the first appearance of a particular signer or the probability of loss.

## What counts

* The initial study covers 29 milestones from 700,000 through 980,000.
  It includes a [BitMEX demonstration](https://farside.co.uk/proof-of-reserves-liabilities-bitmex-demonstration/)
  first eligible at 695,636, two [Block](https://block.xyz/proof-of-reserves)
  releases and 18 complete [OKX](https://www.okx.com/proof-of-reserves/download)
  reserve files with verified archive CRCs. The Block totals include its
  customer, Square and treasury proofs where published. Counting Cash App
  again would duplicate evidence.
* Archive coverage is incomplete. The October and November 2026 partial
  OKX files are excluded. An address, auditor attestation, liability tree,
  customer-only proof or signature alone does not supply the required script.
  Historical observation dates are conservative evidence boundaries.
* A script qualifies at the first Bitcoin height whose median time past
  reaches the UTC cutoff. New reports use midnight UTC following successful
  observation and reconciliation. A report's balance date can be earlier.
  The worker never assigns a discovery to an earlier reporting period.
* Count each distinct funded P2SH or P2WSH group once, from eligibility
  until Bitcoin discloses it. Use its unspent Bitcoin balance at each
  snapshot, including later deposits. Remaining balances move to the
  Bitcoin baseline at disclosure. Repeated publications add no extra BTC.
  BCH uses P2PKH and P2WPKH, so both increments can be added independently.

## Operation

The private user LaunchAgent `com.wickedsmartbitcoin.quantum-offchain`
runs `worker.py BASE watch` at login. BASE is
`~/Projects/onchain/quantum-offchain` (mode 0700). It respects the onchain
storage maintenance flag and its own `BASE/pause`. It needs the onchain
Python environment, local Bitcoin CLI, read-only access to the existing
Bitcoin data and installed v3 headers and RocksDB. No new node is needed.

Every six hours a child process checks the Block and OKX download pages.
Only supported issuer URLs and package formats are accepted. Unavailable
files, unknown formats and failed checks leave previous evidence intact.
The worker checks reference blocks, funded script commitments, and reported
amounts or transaction inputs against a read-only PostgreSQL snapshot.
It does not audit signatures or issuer liabilities. Accepted packages are
retained privately by digest in `evidence/`. A new issuer or changed file
format requires a reviewed adapter. BitMEX contributes historical data only.

### Missing OKX editions

The worker always requests the [listed reserve file](https://www.okx.com/en-us/proof-of-reserves/download)
first. When a versioned OKX ZIP after V1 returns HTTP 404, it can also check
the original V1 on the same issuer host. The listing must identify a unique
audit for that URL, with the same timestamp in UTC+8. The earlier ZIP must
contain exactly the matching V1 CSV. The Bitcoin reference block and its
successor must bracket the report time. The usual integrity, script and
amount checks still apply. Outages, damaged ZIPs and failed reconciliations
cannot trigger this fallback.

For example, audit 506224545 for December 3, 2026 linked to V2, which
returned HTTP 404. V1 covered block 978,490. Its total differs from the
current summary. Only the independently reconciled disclosures qualify.
The worker uses the first successful verification date for eligibility.
It never assumes a previous edition represents the final reserve balance.

The private ledger tracks both URLs separately and records the audit,
original edition and observation time. Check `sources.okx.missing` for the
outcome of each fallback. An accepted V1 leaves the listed URL eligible
for the next poll. A later edition with the same or fewer disclosed scripts
from an already covered set at the same block adds no proof or BTC.
An edition without scripts cannot erase a previous public disclosure.

### Bitcoin snapshots

For each Bitcoin height the native reader opens an independent RocksDB
secondary of the v3 clone. It can read back through the 144-block undo
journal and checks the block hash against Bitcoin Core. It uses the same
migration weight calculation as v3. The worker keeps all 10,000-block
milestones and recent rows within six heights of the tip. It replaces
`ready.json` atomically after validation. The regular second onchain stage
can then publish `assets/quantum_offchain.json` when the target matches.

Version 2 has a SHA-256 digest of the compact JSON rows. Each row contains
height, Bitcoin hash, supply sats, Bitcoin-only exposed sats, header time,
eligible package count, latest eligibility height, UTC cutoff in seconds,
and a grid. Each grid row starts with the group balance threshold in BTC
followed by four values each for P2SH, P2WSH and their union. Those values
are satoshis, UTXOs, groups and migration weight units. Historical rows
support the five presets. Live rows also support the dashboard slider.

## Verification and recovery

Run the fixture and release checks from development. The browser checks
require the packaged site and Chrome.

```sh
python3 -B -m unittest scripts.test_offchain scripts.test_bch
python3 -B scripts/quantum_bch/check_release.py --offchain
python3 -B scripts/quantum_bch/check_release.py
bash scripts/build_pages_dist.sh --skip-card-fallbacks
results="$(mktemp -d)"
python3 -B scripts/test_quantum_unified_browser.py --offchain --profiles desktop mobile --output "$results/offchain.json"
python3 -B scripts/test_quantum_unified_browser.py --bch --profiles desktop mobile --output "$results/bch.json"
```

Inspect `service/updates.log`, `service/errors.log` and the source outcomes
in the private report ledger for poll failures. A missing or incompatible
handoff leaves Bitcoin publication independent. Subsequent blocks can
publish the next valid aggregate. Never edit public rows or markers by hand.

Back up `research/`, `seed.json`, `archive.json`, `reports.json`, `evidence/`
and `ready.json` together privately. The research directory contains the
reconciled rows, checks, snapshot CSV and frozen membership at 981,359.
Bootstrap checks both input digests and is for an empty installation only.
It cannot replace later evidence or restore missing milestones. Restore
the last complete backup for recovery. If an uncaptured milestone is older
than the undo journal, reconcile it from an isolated historical state
before resuming publication.

For an authorized installation, build with `bash scripts/quantum_offchain/build.sh
"$base/service" "$base/../quantum-v3/service/native"`. Keep the reviewed
`worker.py`, `reports.py`, `agent.py` and `scripts/automation/_bch.py`
together with that binary in the private service directory. The first
installation uses `worker.py "$base" bootstrap --study "$base/research"
--checks "$base/research/checks.json"` with the onchain interpreter.
`agent.py "$base"` generates a plist for review. Only this separate
LaunchAgent needs to be installed. Keep private evidence and working
files outside the web repository and Pages distribution.
