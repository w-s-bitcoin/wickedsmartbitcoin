# Production data automation

**The original Quantum dashboard was archived on 2026-10-06.** Its scheduler is not
installed, and the external block-ingestion hook has been removed. The published
legacy snapshot is frozen at **961000**; no validated v2 snapshot was published.
The incomplete v2 projection stopped at anchor **962000**, with **262,192,306**
processed occurrences and creation cursor height **378478**. See the
[archived findings](../../quantum_exposure_findings.html). Keep the original
scheduler and ingestion hooks disabled. The [current dashboard](#per-block-quantum-publication)
has a separate producer.

Production entry points use the independent `wickedsmartbitcoin-production`
clone on `main`. The ordinary `wickedsmartbitcoin` folder is for development. The retired Quantum worker
remains there as archive material:

| File | Trigger | Work |
| --- | --- | --- |
| `_run_1h.py` | User LaunchAgent, at :02 in the maintainer's local schedule | Bitcoin metrics notebook; Node Count, Dominance, DCA Cost Basis, DCA Comparison and UoA |
| `_run_onchain.py` | External `pipeline_recovery.py` after ingestion or an outstanding publication | Top KPIs, full Patoshi and recent spends, Target & Block Hashes, issuance and Casascius; BIP-110 analysis only until its finalization height |
| `_git_deploy.py` | Called by either runner | Publish staged data on main, then mirror published data into dev |
| `webapps/quantum_exposure/pipeline/run_quantum_worker.py` | Retired; no scheduler installed | Historical design for projection and website/standalone delivery |

The configured hourly user LaunchAgent checks PostgreSQL readiness and the
external `.storage-maintenance` gate, uses a nonblocking `flock`, and has a
55-minute timeout. Bitcoin's `blocknotify` invokes the
external ingestion wrapper; the onchain runner is not a cron entry. These
scheduler/caller settings live on the production host, outside this repository.

The retired Quantum pipeline is not invoked by either producer runner or by external block
ingestion. The retained worker and delivery code are inactive archive material.
The [Quantum operating guide](../../webapps/quantum_exposure/pipeline/OPERATIONS_V2.md)
documents the old design and its unfinished acceptance status.

## Per-block Quantum publication

The regular onchain runner can pick up an independently prepared v3 export
after issuance and Casascius succeed. The first phase, hourly work and
Patoshi-only reconciliation are unchanged. On-time snapshots share the
regular second push. The frozen Quantum archive and the current dashboard
have separate paths.

The dedicated user LaunchAgent `com.wickedsmartbitcoin.quantum` runs
independently at background priority. It compares the local node with a
settled read-only database snapshot and retains 144 blocks for rollback.
After preparing a complete export it opens a short handoff for that height
alone. The agent keeps running across blocks and logins. The onchain
publisher never waits for it to finish. If the handoff is late, mismatched
or incomplete, the other dashboards proceed and Quantum keeps the last
complete generation.

For a late handoff at the current tip, the private service waits for the
regular Pages deployment to finish. It verifies the public markers, the
exact GitHub commit, an idle publisher and the settled chain before a
separate Quantum-only fast-forward. A skipped deployment does not qualify.
Recovery uses a private Git directory and records its proposed commit
before pushing so a restart can check the outcome. It does not acquire
production locks. If another block arrives first, the next snapshot
includes the intervening blocks.

The private service directory is under `onchain/quantum-v3/service`.
See its operating notes for health, catch-up and suspension. Keep that
directory, observations, private mappings and the store outside the site.

The handoff is off unless an owner-only `onchain/quantum-v3/per-block`
directory beside the repositories contains a valid `window.json`.
Its `start` and `end` are Unix seconds. The permanent producer sets
`base` to one below the prepared height and `last` to that height.
Ordinary trials remain limited to
six heights above `base` through `last` and two hours. An explicit
`mode` of `checkpoint-cycle` requires exactly 24 eligible heights and
expires within eight hours. A full checkpoint at `base + 1` anchors
the other 23 updates. This mode requires a verified retention ledger.
The private producer validates the anonymous export first and atomically
renames the public bundle into a directory named for the full block hash.
Its private `ready.json` records the SHA-256 of the installed marker as
`parent`, the candidate marker digest as `marker`, the detail count as
`rows` and the previous summary height as `previous` (or null).
A milestone handoff sets `history_step` to 10000 in the manifest. Its
`history` receipt lists every positive multiple of 10,000 strictly below
the new tip. The index and 160-row grids cover exactly those heights and
the tip once. The archive catalogs stay empty. Once the parent uses this
policy, the stage rejects a return to rolling history. Legacy windows
without a milestone parent can still carry up to 144 earlier summaries.

Use `_v3_history.restore_milestones` with a canonical block hash lookup
and the installed object reader to prepare the historical directories.
An absent or replaced milestone requires an offline rebuild before
publishing. Generate the new tip separately and call
`_v3_history.write_catalogs` with the historical CSV columns. It returns
the receipt heights. Keep the empty identity and archive catalogs. Every
earlier summary must already exist byte-for-byte on the site. Only verified
new objects and the final marker enter staging.

The producer uses `_v3_transport.encode` to gzip the historical prefix
once between milestones. The final grid travels in the marker, which also
binds the complete reconstructed CSV. The detail patch encodes unchanged
CSV row runs against a full checkpoint. Each patch is independent.
A gap of 24 heights, a large patch or an explicit checkpoint request
produces a fresh full object. The stage verifies the parent checkpoint,
compressed bytes and reconstructed CSV. Each manifest carries a `retention` list and its parent generation ID.
The list contains up to 24 buckets. Each bucket holds the immutable
paths last used by one earlier publication, including checkpoint files
needed for decoding. Reusing a path cancels its retirement. Replay
previously verified markers in the first private handoff only. The seed
file `prior_markers.json` is excluded from staging. An empty seed is
valid for a new site. Unknown files are never swept.
The runner never launches the producer or waits for a missing snapshot.

Remove the window to stop new handoffs. Already accepted complete stages
follow normal deployment retries. A failed or late export leaves the last
complete v3 view available. After installing a new marker, only the
onchain deployer retires verified, tracked v3 objects dropped from the
installed ledger. This protects the current and 24 previous releases,
including all their summaries. The existing output journal records each
removal for interrupted publication recovery. An ambiguous transition
skips cleanup. The public window is independent of private rollback state.
Removing objects shrinks the live tree. Git history can retain old blobs.

## Checkout isolation

The installed copy of [wsb_publisher.py](host/wsb_publisher.py) lives beside
`pipeline_recovery.py` in the external onchain project. Both block notifications
and the watchdog enter the existing ingestion wrapper. Following ingestion,
the coordinator takes the checkout lock before reading site markers. The
hourly LaunchAgent keeps its existing :02 schedule, PostgreSQL check, maintenance
gate, timeout and cron lock. Its last command runs the installed launcher
with argument `1h`. The unmanaged ingest fallback uses the same launcher with
argument `onchain`. Keep only one copy of each schedule loaded.

The two jobs share `.wsb-recovery/checkout.lock` for site activity. This keeps
Git preflight and checkout recovery separate from concurrent writers. The
hourly process never takes the ingestion lock. The original deployment lock,
complete hourly marker and lease checks still protect each push. The host
pins the producer, deployer and data mirror paths. Site runner CLIs refuse
calls without the installed checkout context.

If the clone has staged, unstaged or untracked edits, a different branch,
unpublished commits or an unexpected origin, recovery prepares and verifies a
fresh clone of GitHub main before moving the entire previous directory into
a private sibling `wsb-recovery-*/preserved`. That folder includes the original
index, local commits and ignored files. Look in `.wsb-recovery/checkout-recovery.log`
for the location. Inspect preserved work in a development worktree. Failed
downloads leave the existing clone in place. Missing checkouts are recreated.
Unexpected links, linked worktrees, active writers and Git index locks require
a later retry or operator review. Never remove an active lock.

The external project is outside this repository. [The integration patch](host/onchain.patch)
records the changes to its coordinator, fallback, tests and guide. For a fresh
installation, back up the host files first, check the patch against the matching
pre-migration version with `git apply --check` in the onchain folder and install
the reviewed launcher there. Do this under both scheduling locks with producers
idle. Reload only the hourly LaunchAgent after changing its runner path.
A Pages deployment never installs files on the host.

## Restart and recovery

On the production Mac both Bitcoin Core block notifications and the
`com.wickedsmartbitcoin.recovery` user LaunchAgent enter the same
`onchain/update_bitcoin_data.sh` wrapper. The agent runs at login and every
five minutes while the user session is active. A shared nonblocking writer
lock covers the wrapper's ingestion and publication work. The coordinator
waits for Core to finish syncing and respects the storage maintenance gate.

The external coordinator reads the committed database tip after each batch,
checks its hash against Core and runs maintenance and any due audit before
calling the site producer. The managed invocation suppresses the older
per-process publication hook. A failed publication remains due even if no
new block appears. The hourly agent keeps its original schedule and lock.
The watchdog can request an extra run through launchd after an outage or
if hourly publication falls behind. It also checks the public feeds after
allowing for Pages build time. See `RECOVERY.md` in the onchain project for
operating details, offline tests, price sources and failure handling.

Read current status without starting any jobs with
`/Users/wicked/Projects/onchain/bin/python /Users/wicked/Projects/onchain/pipeline_recovery.py --status`.
Do not use the site runners as probes.

## Local paths and configuration

The animation source tree remains at `/Users/wicked/Projects/animations`.
The runners load its external `.env`; do not copy it into this repository.

| Setting | Purpose |
| --- | --- |
| `MAIN_DIR` | External animation/notebook source root |
| `ANIMATIONS_ENV_FILE` | Override the external configuration file path |
| `ANIMATIONS_REPO_DIR` | Override the runner's producer/output checkout; defaults to the checkout containing the runner |
| `ANIMATIONS_SYNC_DEV_DATA` | Enable/disable the deployer's best-effort dev data mirror |
| `ANIMATIONS_DEV_REPO_DIR`, `ANIMATIONS_DEV_BRANCH` | Destination worktree and branch for that mirror |
| `ANIMATIONS_DEV_DATA_SYNC_SCRIPT` | Override the mirror helper path |

The sibling deployer always operates on the checkout containing
`_git_deploy.py`. Keep `ANIMATIONS_REPO_DIR` pointed at that same production
checkout. It is not an isolated-output or dry-run option.

All runners use shared `/tmp/animations_*` lock/priority paths and
`/tmp/animations_deploy_staging`. A development checkout shares these paths
with production on the same host. Do not run a second checkout's automation as
a test.

## Publication lifecycle

The hourly runner stages outputs and exposes a `.complete` marker after its
required phases succeed. The deployer ignores incomplete hourly stages.
The onchain producer exposes each phase by renaming a complete directory
and reports a failed deploy to the coordinator. Both producers use the same
PID and advisory lock handling as the deployer.

Under the worktree Git directory, `wsb-output-journal` records the original
HEAD and generated file identities before installation. Interrupted installs
can recover even after temporary staging is lost. Only matching file content
and mode at the recorded base or exact retained artifacts qualify. The
`wsb-publish-intent` file records the accepted upstream commit, index tree
and expected parents before a data commit. After a push outage the next
producer can resume on a clean main when the automation identity, paths,
tree, parents and upstream still match. This also covers an interrupted
amend in the same minute. Neither journal authorizes overwriting unrelated
edits or an unexpected upstream change.

### Per-block dashboard recovery

The first onchain phase publishes top KPIs, both Patoshi feeds and
`assets/target_hashes_tail.json`. Target uses up to 144 blocks of overlap
with the latest hourly CSV plus every newer header through the ingested tip.
The packager checks the anchor, height continuity, parent hashes and final
hash before publishing its binary history, previews and manifest. Only the
packaged history is served. The hourly notebook still supplies historical
shards for Target, EOE and other consumers.

The second phase publishes issuance and Casascius together. The isolated
Casascius workspace includes the tracker, checkpoint, generator and required
inputs. Each scan covers (previous height, tip] in windows of at most 144
blocks. It checks updated balances and spend archives, then verifies the
tracker digest against the panel and state. A block with no activity still
advances the checkpoint. Hourly prices remain a separate input for valuations.
Missing archives, inconsistent hashes and missing managed checkpoints stop
publication. The last 20 checkpoints carry only the tracker changes needed to
undo a replaced branch. A deeper mismatch requires manual review.

The watchdog checks Target, Casascius and Patoshi heights and hashes
against the database locally and on Pages. A lagging feed remains due
even if no more block notifications arrive. An outage is published at the
latest complete boundary after scanning the intervening blocks.


Casascius overall summary counts include all tracker rows, even when their coin
type is unknown. Per-type summaries include only classified rows. Regenerate
the right-panel payload and its embedded publication metadata together with
`python3 webapps/casascius_explorer/scripts/generate_right_panel_data.py` after
changing the tracker or summary logic; this generator only reads local inputs.
The DCA Cost Basis producer reads the newly staged `daily_price.csv` when the
hourly run has one, so its price, snapshot timestamp, and block height describe
the same generation. It reads the published checkout file when the source has
not changed.
UoA runs before DCA Comparison, whose home-card preview reads the run's staged
Bitcoin and FX CSVs. If either producer has no staged replacement, Comparison
uses that input's last published file instead.

### Patoshi reconciliation

The block runner owns the full snapshot and the last 144 blocks of early
reward spends. It pins a read-only, repeatable-read database snapshot to the
staged height and hash. Each ordinary linked block with no new spend advances
the publication metadata and Updated indicator while retaining the verified
CSV. A first spend, missed interval, replaced block, missing checkpoint or
new UTC hour triggers reconciliation of all 100,000 reward origins and their
canonical spending timestamps. This includes spends outside the overlay.
The operator's notebook labels and trajectory scores remain independent
inputs. Changes in those inputs also trigger a rebuild at reconciliation.

The five-minute recovery agent checks the published UTC reconciliation hour.
At a stationary tip it sets `WSB_PATOSHI_ONLY` to the verified height and hash
and uses the same locked publisher without running unrelated producers.
The deployer excludes Patoshi files from older hourly stages. The CSV, when
changed, and recent-spend JSON precede the full metadata publication marker.
The dashboard accepts a newer marker without downloading the CSV again if
the hash and data signature match. A failed scan leaves the last complete
generation visible and the missing publication due for retry.

Onchain work has priority. Current-chain top KPIs are built from the complete
ingested `blockheader` snapshot and can publish before slower issuance work.
Finalized BIP-110 payloads are kept frozen according to the configured
finalization boundary; ending that analysis does not stop the other onchain
outputs.

The deployer selects staged generations, checks the production worktree,
reconciles main with origin, copies payloads before their publication markers,
and stages only selected output paths. Unrelated staged, unstaged, or untracked
work blocks publication. Staged generations are retained until publication
succeeds so failures can be retried.

A failed attempt can leave generated files in the worktree or index. Another
source's deployment recovers those leftovers only when their content and file
mode match a retained staged artifact or the existing HEAD version. It restores
those paths to HEAD and keeps their staged generation for a later retry. A
different manual edit blocks recovery.

A data publication creates an `Update data` commit or amends the latest
automation commit. Amended history is pushed with a lease bound to the origin
commit accepted during reconciliation, so a background fetch cannot weaken it.
A new or amended data commit uses
`WSB Data Sync <automation@wickedsmartbitcoin.local>` as both author and committer. Amendments
replace any previous personal author; automated recovery merges use the same
identity. These overrides apply only to automation subprocesses and leave manual
Git configuration and existing source commits unchanged. Consecutive data pushes
retain one data commit until a source change starts a new publication sequence.
A rejected push
causes one reconciliation and retry using the retained outputs. Changes in this
area must preserve both concurrent source-code updates and generated data.

If a prior data commit was amended upstream while production has a newer local
data commit, either producer may merge those sibling commits before staging.
Recovery requires a clean `main` checkout and two sibling `Update data` commits
that touch only published data. For a later local publication timestamp,
changed data paths must either match exactly, or the remote paths
must be a subset whose payloads and modes already match the local tree. This
also covers an hourly amend that includes an earlier onchain publication.
When publication timestamps tie, recovery requires identical Git trees,
including all file modes. This covers a retry of the same publication in
one minute. The merge retains the validated local generation and records
upstream ancestry. Other divergence still blocks the run for inspection.
Failed Git preflight does not create an onchain staging directory. Empty staging
directories from older failed runs do not hold priority over hourly work; active
onchain locks always do. Nonempty onchain stages get a five-minute head
start measured from the oldest pending output. After that interval, an
explicit hourly publish can advance its own disjoint data while retaining
every pending onchain file for retry. Conflicting outputs remain blocked.
The watchdog checks hourly freshness and Pages even after a site publication
failure following successful ingestion. Separate failure clocks in
`state.json` under `channels` track onchain, hourly and Pages alerts.

After success, `scripts/sync_main_data_to_dev.py` prepares and validates a
data-only snapshot, then installs it through a fast-forward on `dev/work`.
When the resulting checkout is clean and its complete tree matches the pinned
published main commit, the helper reuses that commit instead of retaining a
separate development snapshot. It also collapses an existing identical, clean
snapshot when no new data needs copying. The final branch update checks the
expected old commit and never writes the index or working files.

Staged, unstaged, or untracked development work keeps its snapshot history and
is preserved in place. Overlapping data edits defer the sync. Committed source
differences or locally completed publication markers also keep a separate
snapshot; the helper does not import source-code changes from main or discard
development changes to force the trees to match. Active merges, rebases, and
other Git operations defer syncing. Dirty work is rechecked after installation
so edits made during sync also prevent history cleanup.

## Pages build and deployment queue

`.github/workflows/deploy-pages.yml` runs on each push to `main` and explicit
workflow dispatches, including the post-merge version update. Builds are
independent, with no workflow-wide lock or build cancellation. A delayed older
run cannot hold up or cancel a newer build. Before checkout and again before
artifact upload, each run reads the current `refs/heads/main` from GitHub and
compares the complete SHA with its triggering commit. Superseded runs skip the
remaining work. Checkout stays pinned to the triggering commit, so the artifact
and its deployment identity describe the same generation.

Only the `deploy` job uses concurrency group `pages`, preserving compatibility
with an earlier workflow still using that group. It does not cancel an active
deployment. `queue: max` keeps multiple pending jobs: GitHub orders jobs by when
they enter the queue, so the default single pending slot could let a delayed old
build displace the newest artifact. Once a deploy job obtains the slot, it reads
`main` again immediately before `deploy-pages`; outdated artifacts skip without
publishing, while API failures fail closed. Exact SHA equality also handles the
automation's amended commits; ancestry, timestamps, and commit subjects are not
freshness checks.

Checkout omits legacy Casascius item scripts and the historical full-row CSVs
that packaging discards. The full frozen 961000 table stays available.
`scripts/build_checked_pages.sh` overlaps portable checks in isolated fixtures
with the real build. The explorer, EOE references and target histories build
in separate directories. All must pass before upload. The daily image cache
and capture behavior still apply to eligible builds. Build jobs have a
15-minute timeout. Deploy jobs have a five-minute limit, with four minutes for
the Pages action to complete or cancel its own deployment. GitHub scheduling
and service delays remain external; the guard is not an atomic compare-and-publish,
so a push after the final check can briefly leave an active deployment behind.
The next eligible serialized deployment then catches up.

The onchain runner still publishes top KPIs before slower issuance work and
publishes the completed secondary output afterward. Those pushes retain their
existing publication order; the workflow discards superseded artifacts.
The isolated workflow regressions are included in `scripts/check_project.sh`
and can be run directly with `python3 -m unittest scripts.test_pages_workflow`.

See [GitHub's concurrency behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)
for queue limits and ordering.

## Site version after merged PRs

The homepage footer starts at `v0.4.0`. `.github/workflows/bump-site-version.yml`
increments only its patch component for each PR merged into `main`: `v0.4.1`,
`v0.4.2`, and so on. Direct pushes and data publications do not increment it.
The workflow runs on merged `pull_request_target: closed` events and checks out
trusted `main`, never an unmerged PR head. The version remains in `index.html`;
`.github/versioned-prs.json` records counted PR numbers. Keep that ledger when
manually changing the major/minor version so old reruns cannot count twice.

`scripts/bump_site_version.py` rechecks that the PR is merged into `main`, reads
both files at one current commit, and creates one atomic version/ledger commit
through the GitHub API. Reference updates are fast-forward only. If another
merge or data publication wins the race, it recomputes against the new head;
it never resets a checkout or force-pushes. The workflow queues merge events
without canceling pending runs and reruns do not increment a counted PR again.
No historical PR backfill runs when the workflow is installed.

The job uses the built-in `GITHUB_TOKEN` with contents-write, PR-read, and
Actions-write permissions; no new secret is needed. GitHub-token commits do not
trigger push workflows, so it explicitly dispatches `deploy-pages.yml` on
`main`. Pages retains all existing checks and stale-commit guards. Rerunning a
failed deployment-dispatch step is safe even if the version commit succeeded.
Branch protections that prohibit bot commits must permit this workflow before
it can write; failures remain visible in Actions and never bypass protection.

Run its offline checks with `python3 -m unittest scripts.test_site_version`.
They also run through `scripts/check_project.sh`. They cover duplicate events,
concurrent publications/merges, malformed input, and rejected writes without
using credentials or contacting GitHub.

## Unattended Git access

Onchain, hourly, and deploy runner Git commands use HTTPS through the GitHub CLI
credential helper and disable commit signing only for generated data commits.
Manual Git keeps the maintainer's YubiKey SSH authentication and signing.

The production account must stay logged in to `gh` with repository write access
in the scheduled user's keychain. The host runs the hourly job using
`~/Library/LaunchAgents/com.wickedsmartbitcoin.hourly.plist` in the logged-in
GUI user session. A same-UID credential probe on 2026-10-04 succeeded there
and failed under cron; the old hourly cron entry was removed. The ten-minute
price logger remains in cron. Do not enable both hourly schedules. Check
`gh auth status` when publication fails.
Never store a token in this repository, script arguments, or logs.

## Development and checks

The runners have no CLI argument parser: even invoking them with `--help`
executes their production behavior. Read their source to inspect configuration.
Use the contributor checks instead:

```bash
bash scripts/check_project.sh
```

The focused tests use disposable local Git repositories and temporary
workspaces. They do not execute production producers or push to GitHub.

The normal frontend can be served from committed data with
`python3 -m http.server`. Production producers additionally require the
maintainer's database/network access and Python environment; dependencies vary
by producer and are not needed for frontend work.

Keep runtime logs outside the repository. The current hourly log remains at
`/Users/wicked/Projects/animations/_Run_All/cron_1h_log.txt`. Historical image
cleanup and its disabled daily runner remain external and are not part of
these entry points.

### Optional Bitcoin Cash disclosure totals

The second onchain stage independently checks the BCH worker's private
`onchain/quantum-bch-history/ready.json` for the target Bitcoin height and hash.
Only the complete aggregate dataset can be staged as `assets/quantum_bch.json`.
A missing, late or invalid file never holds up the Bitcoin publication.
The worker has no Git access or scheduling role in the Bitcoin pipeline.
See the [BCH worker guide](../quantum_bch/README.md) for the coverage,
reconciliation, independent user agent and recovery procedure.

### Optional off-chain disclosure totals

The [reserve worker](../quantum_offchain/README.md) checks Block and OKX every
six hours and computes a local aggregate for each new Bitcoin snapshot.
The second onchain stage separately validates the private
`onchain/quantum-offchain/ready.json` against its target height and block hash.
It stages only the aggregate as `assets/quantum_offchain.json`. A late or invalid
handoff skips that file. Bitcoin and BCH publication can proceed independently.
The worker never changes the checkout, launches a publisher or writes the v3 store.
