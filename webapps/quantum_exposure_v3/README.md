# Quantum Exposure v3 public pilot

The direct dashboard.html page tests publication of a small number of snapshots. It has no homepage card, weekly report, identity attribution or scheduled publisher. The older Quantum Exposure URL and block 961,000 snapshot remain frozen. The pilot does not establish a service level or a current chain tip.

The browser reads published_generation.json and checks object lengths and SHA-256 hashes. A search loads the latest detail CSV from a gzip stream with the .csv.bin suffix. Retain the prior generation's objects for readers switching during a release. Only the current snapshot advertises full detail. Older snapshots supply compact history.

A block is eligible after the local node and read-only ingestion snapshot agree, inputs are settled, and the updater reconciles counts and satoshis. The manifest records the latest matching genesis-rooted audit separately. Records after that height have block checks only. This experimental measure uses observed script behavior and pseudonymous groups. It cannot identify owners or predict losses.

Keep the per-block store, group mapping material and producer state off the site. Publish only the dashboard, validated immutable payloads and their final marker. For a failed release, restore the previous verified marker and retain both sets of objects while clients refresh. For a fork outside the retained 144-block window, stop and reconcile offline.
