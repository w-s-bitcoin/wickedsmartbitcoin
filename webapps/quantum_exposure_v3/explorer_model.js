// Shared by the static packager and the background query worker.
(function (root) {
"use strict";
const SCRIPT_TYPES_ORDER = ["P2PK", "P2PKH", "P2SH", "P2WPKH", "P2WSH", "P2TR", "Other"];
const order = [0, 1, 3, 4, 5, 2, 6];
const thresholds = [1, 10, 100, 1000].flatMap(k => Array.from({length: 9}, (_, i) => (i + 1) * k)).concat(10000);
const ALL = 127;
const PAGE = 512;
const BUCKETS = 256;
const bit = family => 1 << SCRIPT_TYPES_ORDER.indexOf(family);
const selected = types => types.includes("All") ? ALL : types.reduce((mask, k) => mask | bit(k), 0);
function activity(age, years) {
  return age < 0 ? "never_spent" : age >= years ? "inactive" : "active";
}
function cutoffs(time) {
  return Array.from({length: 10}, (_, i) => {
    const date = new Date(time * 1000);
    const month = date.getUTCMonth();
    date.setUTCFullYear(date.getUTCFullYear() - i - 1);
    if (date.getUTCMonth() !== month) date.setUTCDate(0);
    return date.getTime() / 1000;
  });
}
// Routing hint only. Always compare the complete address in the candidate pages.

// Index one minimum hash per overlapping 11-character window. A fragment
// contains at least one identical window in every address that contains it.
// Duplicate minima are stored just once per page. Hashes only route requests.
const WINDOW = 11;
function routes(value) {
  const text = value.toLowerCase();
  const keys = new Set();
  if (text.length < WINDOW) return keys;
  const hashes = [];
  for (let i = 0; i + 6 <= text.length; i++) {
    let h = 0;
    for (let j = i; j < i + 6; j++) h = Math.imul(h, 31) + text.charCodeAt(j);
    hashes.push(Math.imul(h, 2654435761) >>> 0);
  }
  for (let i = 0; i + WINDOW <= text.length; i++) {
    let min = hashes[i];
    for (let j = i + 1; j <= i + WINDOW - 6; j++) min = Math.min(min, hashes[j]);
    keys.add(min);
  }
  return keys;
}
// Matching positions are UTF-16 offsets, just like JavaScript's includes().
// Each ranked row has its own interval. Gaps keep separate fields from
// matching across a boundary. Even repeated pairs retain their positions.
function searchFields(row, info, entities, tokens) {
  // New funded groups have no ordinal in the fixed destination catalog.
  const token = row[4] === -1 ? info[5] : tokens[row[4]];
  return [
    token ? "group-" + token : "",
    ...info[0].map(value => value.replace(/^sha256:/, "")),
    entities[row[3]]
  ].map(value => value.toLowerCase());
}

function decodePositions(bytes, bound) {
  const positions = new Uint32Array(bytes.length);
  let n = 0, position = 0, factor = 1;
  for (const byte of bytes) {
    position += (byte & 127) * factor;
    if (position >= bound || factor > 2 ** 28) throw new Error("Invalid search position");
    if (byte & 128) {
      factor *= 128;
    } else {
      if (n && position <= positions[n - 1]) throw new Error("Unordered search positions");
      positions[n++] = position;
      factor = 1;
    }
  }
  if (factor !== 1 || !n) throw new Error("Incomplete search positions");
  return positions.subarray(0, n);
}

// Cover the query with pairs. When its length is odd, the last two
// characters overlap the previous pair. Use the cheapest cover in bytes.
function pairPlan(query, pairs) {
  const plan = [0], cost = [0];
  for (let end = 1; end < query.length; end++) {
    const key = query.slice(end - 1, end + 1);
    const spec = pairs[key];
    if (!spec) return null;
    const previous = end >= 3 && cost[end - 2] <= cost[end - 1] ? end - 2 : end - 1;
    cost[end] = cost[previous] + spec[1];
    plan[end] = previous;
  }
  const parts = [];
  for (let end = query.length - 1; end > 0; end = plan[end]) {
    parts.push({offset: end - 1, spec: pairs[query.slice(end - 1, end + 1)]});
  }
  return parts;
}

async function searchRanks(query, count, directory, load, check) {
  const {stride, bitmaps, pairs} = directory;
  const ranks = [];
  if (Object.hasOwn(bitmaps, query)) {
    const bits = await load(bitmaps[query]);
    check();
    if (bits.length !== Math.ceil(count / 8)) throw new Error("Invalid search bitmap");
    for (let rank = 0; rank < count; rank++) {
      if (bits[rank >> 3] & (1 << (rank & 7))) ranks.push(rank);
    }
    return ranks;
  }
  if (query.length < 2 || query.length > stride) return ranks;
  const plan = pairPlan(query, pairs);
  if (!plan) return ranks;
  // Start with the smallest list. Intersect sorted offsets in order without
  // allocating a set per row or re-reading a repeated pair.
  plan.sort((a, b) => a.spec[1] - b.spec[1]);
  let candidates;
  const lists = new Map();
  for (let start = 0; start < plan.length; start += 5) {
    const batch = plan.slice(start, start + 5);
    await Promise.all(batch.map(async ({spec}) => {
      if (!lists.has(spec)) lists.set(spec, load(spec).then(bytes => decodePositions(bytes, count * stride)));
      await lists.get(spec);
    }));
    check();
    for (const {spec, offset} of batch) {
      const positions = await lists.get(spec);
      if (!candidates) {
        candidates = new Uint32Array(positions.length);
        let n = 0;
        for (const position of positions) {
          if (position % stride >= offset) candidates[n++] = position - offset;
        }
        candidates = candidates.subarray(0, n);
      } else {
        let i = 0, n = 0;
        for (const candidate of candidates) {
          const target = candidate + offset;
          while (i < positions.length && positions[i] < target) i++;
          if (positions[i] === target) candidates[n++] = candidate;
        }
        candidates = candidates.subarray(0, n);
      }
      if (!candidates.length) return ranks;
    }
  }
  for (const candidate of candidates) {
    const rank = Math.floor(candidate / stride);
    if (ranks[ranks.length - 1] !== rank) ranks.push(rank);
  }
  return ranks;
}

function parseCsvLine(line) {
  const values = [];
  let current = "";
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (inQuotes) {
      if (ch === '"' && line[i + 1] === '"') {
        current += '"';
        i++;
      } else if (ch === '"') {
        inQuotes = false;
      } else {
        current += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ',') {
      values.push(current);
      current = "";
    } else {
      current += ch;
    }
  }
  values.push(current);
  return values;
}

function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  if (lines.length < 2) return [];

  const headers = parseCsvLine(lines[0]).map((h) => h.trim());
  return lines.slice(1).map((line) => {
    const values = parseCsvLine(line);
    const row = {};
    headers.forEach((h, i) => {
      row[h] = values[i] ?? "";
    });
    return row;
  });
}
function weight(counts, mask) {
  const weights = { P2PK: 460, P2PKH: 596, P2SH: 1680, P2WPKH: 273, P2WSH: 920, P2TR: 231, Other: 1532 };
  const compactLength = value => value < 253 ? 1 : value <= 65535 ? 3 : 5;
  let total = 0, filled = 0, witness = false, inputs = 0, legacyInputs = 0;
  for (const family of SCRIPT_TYPES_ORDER) {
    if (!(mask & (1 << SCRIPT_TYPES_ORDER.indexOf(family)))) continue;
    let count = counts[family] || 0;
    const weight = weights[family];
    const familyWitness = ["P2WPKH", "P2WSH", "P2TR"].includes(family);
    while (count > 0) {
      const overhead = 184 + (witness || familyWitness ? 2 : 0);
      const witnessTransition = familyWitness && !witness ? legacyInputs : 0;
      const inputWeight = weight + (witness && !familyWitness ? 1 : 0);
      const fit = Math.floor((400000 - overhead - filled - witnessTransition) / inputWeight);
      if (fit <= 0) {
        total += filled + 176 + 4 * (compactLength(inputs) - 1) + (witness ? 2 : 0);
        filled = 0; witness = false; inputs = 0; legacyInputs = 0;
        continue;
      }
      if (!inputs && count >= fit) {
        const batches = Math.floor(count / fit);
        total += batches * (fit * weight + 176 + 4 * (compactLength(fit) - 1) + (familyWitness ? 2 : 0));
        count %= fit;
        continue;
      }
      const take = Math.min(count, fit);
      filled += take * inputWeight + witnessTransition;
      inputs += take;
      if (!familyWitness) legacyInputs += take;
      witness ||= familyWitness;
      count -= take;
    }
  }
  if (inputs) total += filled + 176 + 4 * (compactLength(inputs) - 1) + (witness ? 2 : 0);
  return total;
}

function names(label) {
  if (!label || /^\d+$|^unidentified$/i.test(label)) return "";
  return label.replace(/\s*\([^)]*\)/g, "").replace(/\bManagement\b/gi, "Mgmt").trim();
}
function directory(summary, detail) {
  const entries = {...summary.entries, ...detail.entries};
  const tokens = Object.keys(entries).sort();
  return {tokens, entries};
}
function ids(destinations, mask) {
  const result = [];
  for (const i of order) if (mask & (1 << i)) {
    const address = destinations?.[SCRIPT_TYPES_ORDER[i]];
    if (!address) return [];
    result.push(address);
  }
  return result;
}
function components(row, mask) {
  let sats = 0, count = 0;
  for (let j = 5; j < row.length; j += 3) {
    if (row[j] & mask) { sats += row[j + 1]; count += row[j + 2]; }
  }
  return {sats, count};
}
// Numeric rows contain threshold, completed years (-1 for never), script mask,
// label index, destination ordinal, then (script bit, satoshis, UTXOs) triples.
function rowWeights(row, mask) {
  const counts = {};
  for (let j = 5; j < row.length; j += 3) {
    counts[SCRIPT_TYPES_ORDER[Math.log2(row[j])]] = row[j + 2];
  }
  return weight(counts, mask);
}
function compile(raw, timestamp, addressBook, labels) {
  const years = cutoffs(timestamp);
  const index = new Map(addressBook.tokens.map((key, i) => [key, i]));
  const entities = [""], entityIds = new Map([["", 0]]);
  const grid = new Map(), records = [];
  for (const item of raw) {
    const token = item.display_group_ids.slice(6);
    const label = labels.byGroup.get(item.display_group_ids) || "";
    if (!entityIds.has(label)) entityIds.set(label, entities.push(label) - 1);
    const funds = JSON.parse(item.exposed_supply_sats_by_script_type);
    const counts = JSON.parse(item.exposed_utxo_count_by_script_type);
    const min = thresholds.findLast(t => t * 1e8 <= Number(item.current_supply_sats));
    const age = item.spend_activity === "never_spent" ? -1 :
      years.filter(t => Number(item.last_spend_unix_time) <= t).length;
    const families = SCRIPT_TYPES_ORDER.filter(k => funds[k] > 0);
    const mask = selected(families);
    const row = [min, age, mask, entityIds.get(label), index.get(token) ?? -1];
    for (const k of families) row.push(bit(k), funds[k], counts[k]);
    const {sats, count} = components(row, ALL);
    if (!min || !mask || !Number.isSafeInteger(sats) || sats !== Number(item.exposed_supply_sats)
        || count !== Number(item.exposed_utxo_count) || activity(age, 1) !== item.spend_activity) {
      throw new Error("Inconsistent exposure row");
    }
    let entries = addressBook.entries[token];
    if (item.explorer_destinations) {
      const extra = JSON.parse(item.explorer_destinations);
      for (const [type, value] of Object.entries(extra)) {
        if (!families.includes(type) || !/^(?:[a-zA-Z0-9]{14,130}|sha256:[a-f0-9]{64})$/.test(value)
            || (entries?.[type] && entries[type] !== value)) throw new Error("Invalid destination supplement");
      }
      entries = {...entries, ...extra};
    }
    const info = [ids(entries, mask), Number(item.first_exposed_blockheight || -1),
      Number(item.first_exposed_unix_time), Number(item.last_spend_blockheight), Number(item.last_spend_unix_time)];
    if (row[4] === -1) info.push(token);
    records.push({sats, row, info});
    const key = [min, age, mask].join(",");
    if (!grid.has(key)) grid.set(key, [min, age, mask, 0, {}, ...families.flatMap(k => [bit(k), 0, 0])]);
    const cell = grid.get(key);
    cell[3]++;
    for (let j = 5; j < row.length; j += 3) {
      cell[j + 1] += row[j + 1];
      cell[j + 2] += row[j + 2];
    }
    // Per-mask weights retain the producer's transaction packing, even for mixed scripts.
    for (let sub = mask; sub; sub = (sub - 1) & mask) {
      cell[4][sub] = (cell[4][sub] || 0) + rowWeights(row, sub);
    }
  }
  records.sort((a, b) => b.sats - a.sats);
  return {records, entities, grid: [...grid.values()]};
}
function accumulator(filters) {
  const mask = selected(filters.scriptTypes);
  const spend = filters.spendActivities;
  const minimum = filters.balanceThresholdBtc;
  const kpi = {exposed_pubkey_count:0, exposed_supply_sats:0, exposed_utxo_count:0, estimated_migration_blocks:0};
  const byScript = SCRIPT_TYPES_ORDER.map(() => ({never_spent:0, inactive:0, active:0}));
  const sums = {never_spent:0, inactive:0, active:0};
  let wu = 0;
  function add(row, isCell = false) {
    if (row[0] < minimum) return 0;
    const status = activity(row[1], filters.inactiveThresholdYears);
    const take = (row[2] & mask) && (spend.includes("all") || spend.includes(status));
    let sats = 0;
    for (let j = 5; j < row.length; j += 3) {
      byScript[Math.log2(row[j])][status] += row[j + 1];
      if (take && (row[j] & mask)) {
        sats += row[j + 1];
        kpi.exposed_utxo_count += row[j + 2];
      }
    }
    if (take) {
      sums[status] += sats;
      kpi.exposed_supply_sats += sats;
      kpi.exposed_pubkey_count += isCell ? row[3] : 1;
      wu += isCell ? row[4][mask & row[2]] : rowWeights(row, mask);
    }
    return sats;
  }
  function finish() {
    kpi.estimated_migration_blocks = wu / 4000000;
    return {kpi, sums, byScript};
  }
  return {add, finish};
}
function display(row, info, entities, filters) {
  const mask = selected(filters.scriptTypes);
  const {sats, count} = components(row, mask);
  return {displayGroupIds:info[0], exposedSupplySats:components(row, ALL).sats, filteredExposedSupplySats:sats,
    exposedUtxoCount:count, firstExposedBlockheight:info[1], firstExposedUnixTime:info[2],
    lastSpendBlockheight:info[3], lastSpendUnixTime:info[4], versionedDates:true,
    scriptTypes:SCRIPT_TYPES_ORDER.filter(k=>row[2] & bit(k)), identity:entities[row[3]],
    spendActivity:activity(row[1], filters.inactiveThresholdYears)};
}
root.QuantumExplorer = {searchFields, searchRanks, decodePositions, parseCsv, directory, ids, compile, routes, WINDOW, accumulator, display, components,
  activity, names, selected, thresholds, ALL, PAGE, BUCKETS, families:SCRIPT_TYPES_ORDER};
})(globalThis);
