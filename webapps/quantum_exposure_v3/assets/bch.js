// Aggregate BCH and reserve disclosures. No address or group identifier crosses this boundary.
const QuantumBch = (() => {
  const presets = [0, 1, 10, 100, 1000];
  const slider = [0, 1, ...presets.slice(1).flatMap(t => Array.from({length: 9}, (_, i) => t * (i + 2)))];
  const zero = Object.freeze([0, 0, 0, 0]);
  const hash = /^0{8}[a-f0-9]{56}$/;
  function check(value) {
    if (!value) throw new Error("Invalid disclosure aggregates");
  }

  async function validate({version, rows, sha256}, offchain = false) {
    const start = offchain ? 700000 : 480000;
    check(version === (offchain ? 2 : 1) && Array.isArray(rows) && rows.length >= (offchain ? 29 : 51));
    const data = new TextEncoder().encode(JSON.stringify(rows));
    check(data.length < 2000000);
    const digest = await crypto.subtle.digest("SHA-256", data);
    check([...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, "0")).join("") === sha256);
    const result = new Map();
    let milestone = start, previous = 0, count = 0, cutoff = 0;
    for (const item of rows) {
      check(Array.isArray(item) && item.length === 9);
      const [height, block, supply, exposed, time, cut, anchor, when, grid] = item;
      check([height, supply, exposed, time, cut, when].every(Number.isSafeInteger)
        && height >= start && height > previous && height <= milestone && typeof block === "string" && hash.test(block)
        && supply <= 2100000000000000 && supply >= exposed && exposed > 0
        && Array.isArray(grid));
      if (offchain) {
        check(Number.isSafeInteger(anchor) && anchor >= 695636 && anchor <= height && anchor >= cutoff
          && cut >= count && cut > 0 && cut < 2**31 && when >= 1628899200 && when <= time + 7200 && when % 86400 === 0
          && (height % 10000 === 0 || height > rows.at(-1)[0] - 6));
        count = cut;
        cutoff = anchor;
      } else {
        check(when <= time && when > 1501500000 && hash.test(anchor) && cut >= 478559);
      }
      if (height === milestone) milestone += 10000;
      const levels = grid.length === presets.length ? presets : slider;
      check(grid.length === levels.length);
      const cells = new Map();
      grid.forEach((row, i) => {
        // Each threshold has separate legacy and native cells and a deduplicated union.
        check(row.length === 13 && row[0] === levels[i]
          && row.every(v => Number.isSafeInteger(v) && v >= 0)
          && row[1] + row[5] === row[9] && row[2] + row[6] === row[10]
          && row[9] <= supply - exposed && row[11] <= row[10]
          && Math.max(row[3], row[7]) <= row[11] && row[11] <= row[3] + row[7]
          && (!i || row.slice(1).every((v, j) => v <= grid[i - 1][j + 1])));
        if (offchain) {
          check(row[3] + row[7] === row[11] && row[4] + row[8] === row[12]
            && [1, 5, 9].every(j => row[j + 2] <= row[j + 1]
              && !!row[j + 2] === !!row[j + 1] && !!row[j + 3] === !!row[j + 1]
              && (!row[j] || row[j + 1])));
        }
        cells.set(row[0], [zero, row.slice(1, 5), row.slice(5, 9), row.slice(9)]);
      });
      result.set(height, {block, supply, exposed, cut, anchor, when, cells, offchain});
      previous = height;
    }
    check(milestone >= 990000);
    return result;
  }

  function match(index, snapshot, block, totals) {
    const row = index.get(Number(snapshot));
    return row && row.block === block && row.supply === Number(totals?.supply_sats)
      && row.exposed === Number(totals?.exposed_supply_sats) ? row : null;
  }

  function select(row, scripts, level = 0) {
    if (!row) return zero;
    const [legacy, witness] = row.offchain ? ["P2SH", "P2WSH"] : ["P2PKH", "P2WPKH"];
    const mask = scripts.includes("All") ? 3
      : Number(scripts.includes(legacy)) + 2 * Number(scripts.includes(witness));
    return row.cells.get(level)?.[mask] || zero;
  }

  function add(kpi, [sats, outputs, groups, weight]) {
    return {...kpi,
      exposed_supply_sats: kpi.exposed_supply_sats + sats,
      exposed_utxo_count: kpi.exposed_utxo_count + outputs,
      exposed_pubkey_count: kpi.exposed_pubkey_count + groups,
      estimated_migration_blocks: kpi.estimated_migration_blocks + weight / 4000000,
    };
  }
  return {validate, match, select, add, zero};
})();
