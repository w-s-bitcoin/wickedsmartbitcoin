# Quantum Exposure v3 public pilot

The direct dashboard.html page tests publication of a small number of snapshots. It has no homepage card, weekly report, identity attribution or scheduled publisher. The older Quantum Exposure URL and block 961,000 snapshot remain frozen. The pilot does not establish a service level or a current chain tip.

The selector lists published snapshots. The historical chart plots an individual stacked column for each measured block. Gaps indicate unpublished heights. The pilot can retain 144 previous summaries plus the latest. Each summary includes the aggregate grid, corrections, metadata, versions and top 100. Only the latest offers full search. The frozen archive uses a different series and stays separate.

The browser reads `published_generation.json` and checks object sizes and SHA-256 hashes. The compressed history ends in `.history.bin`. A latest-detail request loads a full gzip checkpoint (`.csv.bin`) or one checkpoint plus a cumulative compressed patch (`.rows.bin`). The browser caches one verified checkpoint in memory. It verifies the reconstructed CSV before handing it to the existing refresh logic. Legacy full snapshots and uncompressed history remain readable. The publisher protects all dependencies of the latest and 24 previous generations while readers switch snapshots. Older objects can expire after they leave every protected generation.

Group IDs are opaque. Explorer links use the selected block and recorded first disclosure and last spend heights. The public export has no verified address mapping. Never include group IDs in explorer URLs.

A block is eligible after the local node and read-only ingestion snapshot agree, inputs are settled, and the updater reconciles counts and satoshis. The manifest records the latest matching genesis-rooted audit separately. Records after that height have block checks only. This experimental measure uses observed script behavior and pseudonymous groups. It cannot identify owners or predict losses.

Keep the per-block store, group mapping material and producer state off the site. Publish only the dashboard, validated immutable payloads and their final marker. For a failed release, restore the previous verified marker and retain both sets of objects while clients refresh. For a fork outside the retained 144-block window, stop and reconcile offline.
