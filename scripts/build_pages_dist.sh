#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST="$ROOT/dist"

# Portable packaging fixtures deliberately omit a browser and complete previews.
# Real builds (including Pages CI) capture once per UTC day and reuse that set.
CAPTURE_CARD_FALLBACKS=1
if [[ "${1:-}" == "--skip-card-fallbacks" && "$#" == 1 ]]; then
  CAPTURE_CARD_FALLBACKS=0
elif [[ "$#" != 0 ]]; then
  echo "Usage: $0 [--skip-card-fallbacks]" >&2
  exit 2
fi

copy_path() {
  local rel_path="$1"
  local src="$ROOT/$rel_path"
  local dest="$DIST/$rel_path"

  if [[ ! -e "$src" ]]; then
    return 0
  fi

  mkdir -p "$(dirname "$dest")"
  cp -R "$src" "$dest"
}

rm -rf "$DIST"
mkdir -p "$DIST"

# Root files served directly by GitHub Pages.
for html_file in "$ROOT"/*.html; do
  [[ -f "$html_file" ]] || continue
  copy_path "$(basename "$html_file")"
done
copy_path "manifest.json"
copy_path "CNAME"
copy_path ".nojekyll"

# Homepage runtime.
copy_path "assets"
copy_path "js"

# Shared dashboard runtime.
copy_path "webapps/shared"

# Per-dashboard runtime. Pipeline/script directories are stripped below.
for app_dir in "$ROOT"/webapps/*; do
  [[ -d "$app_dir" ]] || continue
  app_name="$(basename "$app_dir")"
  [[ "$app_name" == "shared" ]] && continue

  copy_path "webapps/$app_name/dashboard.html"
  copy_path "webapps/$app_name/dashboard_manifest.js"
  copy_path "webapps/$app_name/dashboard_app.js"
  copy_path "webapps/$app_name/v3_transport.js"
  copy_path "webapps/$app_name/explorer_model.js"
  copy_path "webapps/$app_name/explorer_worker.js"
  copy_path "webapps/$app_name/market_units.js"
  copy_path "webapps/$app_name/node_live.js"
  copy_path "webapps/$app_name/rank_live.js"
  copy_path "webapps/$app_name/mined_supply_price_chart.js"
  copy_path "webapps/$app_name/mined_supply_live.js"
  copy_path "webapps/$app_name/price_distribution_chart.js"
  copy_path "webapps/$app_name/target_hashes_model.js"
  copy_path "webapps/$app_name/target_hashes_chart.js"
  copy_path "webapps/$app_name/moving_average_model.js"
  copy_path "webapps/$app_name/moving_average_charts.js"
  copy_path "webapps/$app_name/moving_average_export.js"
  copy_path "webapps/$app_name/eoe_growth_model.js"
  copy_path "webapps/$app_name/eoe_growth_live.js"
  copy_path "webapps/$app_name/issuance_live.js"
  copy_path "webapps/$app_name/eoe_growth_charts.js"
  copy_path "webapps/$app_name/eoe_growth_export.js"
  copy_path "webapps/$app_name/dca_cost_basis_export.js"
  copy_path "webapps/$app_name/dashboard.css"
  copy_path "webapps/$app_name/preview.html"
  copy_path "webapps/$app_name/preview_app.js"
  copy_path "webapps/$app_name/standalone_bootstrap.js"
  copy_path "webapps/$app_name/standalone_app.js"
  copy_path "webapps/$app_name/casascius_explorer.js"
  copy_path "webapps/$app_name/casascius_explorer.css"
  copy_path "webapps/$app_name/METHODOLOGY.pdf"
  copy_path "webapps/$app_name/assets"
  copy_path "webapps/$app_name/coins_and_bars"
  copy_path "webapps/$app_name/data"
  copy_path "webapps/$app_name/icons"
  copy_path "webapps/$app_name/preview_assets"
  copy_path "webapps/$app_name/webapp_data"
done

# Each derived dataset has a separate output directory. Wait for every
# builder before pruning files, capturing previews or allowing publication.
builders=()
# The derived explorer index is bound to the verified latest CSV. It never
# enters the Git publication, and a failed build cannot replace the live site.
if [[ -f "$DIST/webapps/quantum_exposure_v3/explorer_model.js" ]]; then
  node "$ROOT/scripts/build_quantum_explorer.mjs" "$DIST/webapps/quantum_exposure_v3" &
  builders+=("$!")
fi

# Build compact, exact-height EOE references before omitting the raw histories.
# This reads local files only and never invokes the production data producers.
if [[ -f "$ROOT/webapps/eoe_growth/eoe_growth_live.js" ]]; then
  rm -rf "$DIST/webapps/eoe_growth/webapp_data/reference"
  python3 "$ROOT/scripts/build_eoe_live_reference.py" --source-root "$ROOT" \
    --output-dir "$DIST/webapps/eoe_growth/webapp_data/reference" &
  builders+=("$!")
fi

# Package the complete block/hash history from hourly history and the per-block tail.
if [[ -f "$ROOT/webapps/target_and_block_hashes/target_hashes_model.js" ]]; then
  rm -rf "$DIST/webapps/target_and_block_hashes/webapp_data"
  python3 "$ROOT/scripts/build_target_hashes.py" --source-root "$ROOT" \
    --output-dir "$DIST/webapps/target_and_block_hashes/webapp_data" &
  builders+=("$!")
fi

status=0
# Bash 3 treats an empty array as unset under nounset in minimal fixtures.
for pid in "${builders[@]+"${builders[@]}"}"; do
  wait "$pid" || status=$?
done
if (( status != 0 )); then exit "$status"; fi

# First-pass deploy pruning: remove files that are either pipeline-only or raw
# inputs that should not be served by the browser.
rm -f "$DIST"/assets/block_data_*.csv "$DIST/assets/target_hashes_tail.json"
rm -f "$DIST"/assets/btcusd_10m_prices.csv
rm -rf "$DIST"/webapps/*/pipeline
rm -rf "$DIST"/webapps/*/scripts
rm -rf "$DIST"/webapps/*/gradings
# Casascius item scripts are legacy base64 copies of manifest-referenced images.
rm -rf "$DIST"/webapps/casascius_explorer/assets/items
QUANTUM_DATA="$DIST/webapps/quantum_exposure/webapp_data"
rm -rf "$QUANTUM_DATA/archived"
rm -rf "$QUANTUM_DATA/archive_summary_sources"
rm -f "$QUANTUM_DATA/historical_archive_summaries.csv" "$QUANTUM_DATA/.archive_summary_provenance.json"
# Only snapshot heights and immutable generations can contain public payloads.
for dir in "$QUANTUM_DATA"/*/ "$QUANTUM_DATA"/.[!.]*/; do
  [[ -d "$dir" ]] || continue
  name="$(basename "$dir")"
  if [[ "$name" != generations && ! "$name" =~ ^[0-9]+$ ]]; then
    rm -rf "${dir%/}"
  fi
done

# Pages intentionally omits the large Quantum archive payloads. Do not leave
# catalogs in the deployed bundle that advertise directories which were just
# pruned; the dashboard treats these two header-only files as a coherent bundle
# with archived browsing disabled while retaining all active snapshot data.
if [[ -d "$QUANTUM_DATA" ]]; then
  printf '%s\n' 'snapshot_blockheight,snapshot_time' > "$QUANTUM_DATA/archived_index.csv"
  printf '%s\n' 'snapshot,balance_filter,script_type_filter,spend_activity_filter,pubkey_count,utxo_count,supply_sats,exposed_pubkey_count,exposed_utxo_count,exposed_supply_sats,estimated_migration_blocks' > "$QUANTUM_DATA/historical_archived.csv"
  if [[ -d "$QUANTUM_DATA/archived" \
      || "$(wc -l < "$QUANTUM_DATA/archived_index.csv")" -ne 1 \
      || "$(wc -l < "$QUANTUM_DATA/historical_archived.csv")" -ne 1 ]]; then
    echo "Quantum Pages archive pruning produced an incoherent bundle" >&2
    exit 1
  fi
fi

# Quantum Pages ships compact aggregates/top-100 rows for historical snapshots.
# Keep the full >=1 BTC table only for the current snapshot, where explicit
# address search or table expansion can request it on demand.
QUANTUM_INDEX="$QUANTUM_DATA/snapshots_index.csv"
if [[ -f "$QUANTUM_INDEX" ]]; then
  QUANTUM_CURRENT_SNAPSHOT="$(awk -F, 'NR == 2 { gsub(/\r/, "", $1); print $1; exit }' "$QUANTUM_INDEX")"
  if [[ ! "$QUANTUM_CURRENT_SNAPSHOT" =~ ^[0-9]+$ ]]; then
    echo "Could not determine current Quantum snapshot from $QUANTUM_INDEX" >&2
    exit 1
  fi
  find "$QUANTUM_DATA" -mindepth 2 -maxdepth 2 -name "dashboard_pubkeys_ge_1btc.csv" \
    ! -path "$QUANTUM_DATA/$QUANTUM_CURRENT_SNAPSHOT/dashboard_pubkeys_ge_1btc.csv" -delete
  if [[ ! -f "$QUANTUM_DATA/$QUANTUM_CURRENT_SNAPSHOT/dashboard_pubkeys_ge_1btc.csv" ]]; then
    echo "Missing current Quantum full-row snapshot: $QUANTUM_CURRENT_SNAPSHOT" >&2
    exit 1
  fi
fi

# Immutable Quantum manifests describe their actual destination capabilities.
# Prune copied objects as well as legacy root paths; never mutate source data.
if [[ -f "$QUANTUM_DATA/published_generation.json" || -d "$QUANTUM_DATA/generations" ]]; then
  PYTHONPATH="$ROOT/webapps/quantum_exposure/pipeline" python3 -c \
    'import sys; from pathlib import Path; from immutable_generation import prepare_public_bundle; prepare_public_bundle(Path(sys.argv[1]))' \
    "$QUANTUM_DATA"
fi

rm -f "$DIST"/webapps/bip110_signaling/webapp_data/bip110_miners.json
rm -f "$DIST"/webapps/bip110_signaling/webapp_data/bip110_signal_miners.json
rm -f "$DIST"/webapps/bip110_signaling/webapp_data/bip110_node_miners.json
rm -f "$DIST"/webapps/bip110_signaling/webapp_data/bip110_node_signal_miners.json
rm -f "$DIST"/webapps/bip110_signaling/webapp_data/segwit_miners.json

BIP110_ATTRIBUTIONS="$DIST/webapps/bip110_signaling/webapp_data/miner_attributions.json"
if [[ -d "$DIST/webapps/bip110_signaling/webapp_data" && ! -f "$BIP110_ATTRIBUTIONS" ]]; then
  echo "Missing required BIP-110 runtime file: $BIP110_ATTRIBUTIONS" >&2
  exit 1
fi

find "$DIST" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$DIST" -name "*.py" -type f -delete
find "$DIST" -name "*.pyc" -type f -delete
find "$DIST" -name ".DS_Store" -type f -delete

if [[ "$CAPTURE_CARD_FALLBACKS" == 1 ]]; then
  CARD_CAPTURE_ARGS=(--dist "$DIST" --cache-dir "${WSB_CARD_FALLBACK_CACHE_DIR:-$ROOT/.cache/card-fallbacks}")
  if [[ -n "${WSB_CARD_FALLBACK_UTC_DATE:-}" ]]; then
    CARD_CAPTURE_ARGS+=(--utc-date "$WSB_CARD_FALLBACK_UTC_DATE")
  fi
  python3 "$ROOT/scripts/capture_card_fallbacks.py" "${CARD_CAPTURE_ARGS[@]}"
fi

echo "Built $DIST"
du -sh "$DIST"
