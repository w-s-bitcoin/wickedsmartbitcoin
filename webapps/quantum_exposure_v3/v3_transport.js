/* Verify immutable objects. A detail update reads one full checkpoint and one patch. */
(function (root) {
  "use strict";
  const maxDetail = 48000000;
  const maxPatch = 5000000;
  const maxHistory = 4000000;
  const detail = "/dashboard_pubkeys_ge_1btc.csv";
  let checkpoint = null;
  let historyPrefix = null;

  function requireValid(ok, message) {
    if (!ok) throw new Error("Quantum data: " + message);
  }
  function path(hash, suffix) {
    requireValid(/^[a-f0-9]{64}$/.test(hash), "invalid digest");
    return "generations/objects/" + hash.slice(0, 2) + "/" + hash + suffix;
  }
  function hex(bytes) {
    return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  }
  async function verified(bytes, sha, size) {
    requireValid(bytes.length === size, "length mismatch");
    const computed = await root.crypto.subtle.digest("SHA-256", bytes);
    requireValid(hex(new Uint8Array(computed)) === sha, "digest mismatch");
    return bytes;
  }
  async function readStream(stream, limit) {
    const reader = stream.getReader();
    const chunks = [];
    let size = 0;
    try {
      while (true) {
        const {value, done} = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > limit) {
          await reader.cancel();
          throw new Error("Oversized Quantum object");
        }
        chunks.push(value);
      }
    } finally {
      reader.releaseLock();
    }
    const output = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      output.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return output;
  }
  // The mutable marker is never cached here. Every hit is verified again.
  // Failed writes (private browsing, quota) leave the network path usable.
  const store = "wsb-quantum-objects-1";
  let writes = Promise.resolve();
  async function cachedObject(url, read, check) {
    let cache;
    if (root.caches && root.location) {
      try {
        cache = await caches.open(store);
        const hit = await cache.match(url);
        if (hit) {
          try { return await check(new Uint8Array(await hit.arrayBuffer())); }
          catch (_) { await cache.delete(url); }
        }
      } catch (_) { cache = null; }
    }
    const bytes = await read();
    const value = await check(bytes);
    if (cache) {
      writes = writes.then(async () => {
        const keys = await cache.keys();
        for (const key of keys.slice(0,Math.max(0,keys.length-47))) await cache.delete(key);
        await cache.put(url,new Response(bytes));
      }).catch(()=>{});
    }
    return value;
  }
  async function loadPacked(spec, signal, binary = false) {
    const [hash,size,raw] = spec;
    requireValid(/^[a-f0-9]{64}$/.test(hash) && Number.isSafeInteger(size) && size > 0 && size <= 8000000
      && Number.isSafeInteger(raw) && raw > 0 && raw <= 32000000, "invalid explorer object");
    const url = "explore/"+hash+".bin";
    const packed = await cachedObject(url,async()=>{
      const response=await fetch(url,{signal,cache:"no-store"});
      requireValid(response.ok, "explorer object unavailable");
      return readStream(response.body,size);
    }, bytes=>verified(bytes,hash,size));
    const json=await inflate(packed,raw);
    requireValid(json.length===raw, "incomplete explorer data");
    return binary ? json : JSON.parse(new TextDecoder().decode(json));
  }
  async function download(fetcher, key, limit) {
    const response = await fetcher("webapp_data/" + key);
    requireValid(response.ok && response.body, "file unavailable");
    return readStream(response.body, limit);
  }
  const inflate = (bytes, limit) => readStream(
    new Response(bytes).body.pipeThrough(new DecompressionStream("gzip")), limit
  );
  async function loadBase(fetcher, base) {
    const name = path(base.sha256, ".csv.bin");
    requireValid(Number.isSafeInteger(base.bytes) && base.bytes > 0 && base.bytes <= maxDetail, "invalid checkpoint size");
    if (checkpoint?.name === name && checkpoint.bytes.length === base.bytes) return checkpoint.bytes;
    const bytes = await cachedObject("webapp_data/"+name, () => download(fetcher,name,12000000),
      async packed => verified(await inflate(packed,base.bytes),base.sha256,base.bytes));
    checkpoint = {name, bytes};
    return bytes;
  }
  function restore(previous, patch, spec) {
    requireValid(patch.length >= 69 && new TextDecoder().decode(patch.subarray(0, 5)) === "rows1"
      && hex(patch.subarray(5, 37)) === spec.checkpoint.sha256
      && hex(patch.subarray(37, 69)) === spec.sha256, "wrong patch boundary");
    const view = new DataView(patch.buffer, patch.byteOffset, patch.byteLength);
    const rows = [0];
    for (let i = 0; i < previous.length; i++) {
      if (previous[i] === 10) rows.push(i + 1);
    }
    if (rows[rows.length - 1] !== previous.length) rows.push(previous.length);
    const result = new Uint8Array(spec.bytes);
    let i = 69, written = 0;
    while (i < patch.length) {
      requireValid(i + 5 <= patch.length, "short operation");
      const code = patch[i++];
      const pos = view.getUint32(i);
      i += 4;
      let slice;
      if (code === 99) {
        requireValid(i + 4 <= patch.length, "short copy");
        const count = view.getUint32(i);
        i += 4;
        requireValid(count > 0 && pos + count < rows.length, "bad copy range");
        slice = previous.subarray(rows[pos], rows[pos + count]);
      } else {
        requireValid(code === 108 && pos > 0 && i + pos <= patch.length, "bad literal");
        slice = patch.subarray(i, i + pos);
        i += pos;
      }
      requireValid(written + slice.length <= result.length, "output overflow");
      result.set(slice, written);
      written += slice.length;
    }
    requireValid(written === spec.bytes, "incomplete patch");
    return result;
  }
  async function fetchArtifact(logical, spec, fetcher) {
    const isDetail = logical.endsWith(detail);
    requireValid(spec && Number.isSafeInteger(spec.bytes) && spec.bytes >= 0
      && spec.bytes <= (isDetail ? maxDetail : maxHistory), "invalid size");
    const suffix = logical.slice(logical.lastIndexOf("."));
    const canonical = path(spec.sha256, suffix);
    let bytes;
    if (spec.encoding) {
      const delta = spec.encoding === "rows1";
      requireValid(delta ? isDetail : spec.encoding === "gzip" && logical === "historical_eco.csv", "wrong encoding");
      const packed = path(spec.wire_sha256, delta ? ".rows.bin" : ".history.bin");
      requireValid(packed === spec.path, "invalid object path");
      const split = !delta && spec.latest_grid !== undefined;
      const encoded = split && historyPrefix?.path === packed
        ? historyPrefix.data : await cachedObject("webapp_data/"+packed,
          () => download(fetcher, packed, delta ? 12000000 : 1000000),
          data => verified(data,spec.wire_sha256,data.length));
      if (delta) {
        const gap = Number(logical.split("/")[0]) - spec.checkpoint?.height;
        requireValid(Number.isSafeInteger(spec.checkpoint?.height) && spec.checkpoint.height > 0
          && Number.isSafeInteger(gap) && gap > 0 && gap < 24, "expired checkpoint");
        const [prior, patch] = await Promise.all([loadBase(fetcher, spec.checkpoint), inflate(encoded, maxPatch)]);
        bytes = restore(prior, patch, spec);
      } else {
        const prefix = await inflate(encoded, spec.bytes);
        if (split) {
          requireValid(typeof spec.latest_grid === "string" && spec.latest_grid.length <= 90000, "invalid latest grid");
          const packedTail = Uint8Array.from(atob(spec.latest_grid), c => c.charCodeAt(0));
          const tail = await inflate(packedTail, Math.min(spec.bytes - prefix.length, 64000));
          bytes = new Uint8Array(prefix.length + tail.length);
          bytes.set(prefix);
          bytes.set(tail, prefix.length);
          historyPrefix = {path: packed, data: encoded};
        } else {
          bytes = prefix;
        }
      }
    } else {
      requireValid(spec.path === canonical, "invalid object path");
      if (isDetail && spec.bytes > 24000000) {
        bytes = await loadBase(fetcher, spec);
      } else {
        bytes = await download(fetcher, canonical, spec.bytes);
      }
    }
    await verified(bytes, spec.sha256, spec.bytes);
    return new Response(bytes, {headers: {"Content-Type": suffix === ".json" ? "application/json" : "text/csv;charset=utf-8"}});
  }
  // The label revision is independent of block publications. Verify it before
  // exposing any associations, just as we do for each snapshot object.
  const labelDigest = "7b7a228238e30e689f2750ad8998370d28945452909e12d0562b9c5b5d3d68d6";
  async function fetchEntityLabels(fetcher = fetch) {
    const sha = labelDigest;
    const size = 869295;
    const url = "assets/entity-labels-" + sha + ".json";
    const bytes = await cachedObject(url,async()=>{
      const response=await fetcher(url,{signal:AbortSignal.timeout(30000)});
      requireValid(response.ok && response.body, "entity labels unavailable");
      return readStream(response.body,size);
    },data=>verified(data,sha,size));
    const payload = JSON.parse(new TextDecoder().decode(bytes));
    requireValid(payload.grouping_version === "v3-group-key-v1", "incompatible group identifiers");
    const byGroup = new Map();
    const categories = Object.create(null);
    for (const [category, labels] of Object.entries(payload.groups)) {
      for (const label of labels) {
        requireValid(label && !categories[label], "invalid label category");
        categories[label] = [category];
        // Each entry is a concatenation of the existing 16-byte display IDs.
        const tokens = Uint8Array.from(atob(payload.members[label]), c => c.charCodeAt(0));
        requireValid(tokens.length > 0 && tokens.length % 16 === 0, "invalid label members");
        for (let i = 0; i < tokens.length; i += 16) {
          const id = "group-" + hex(tokens.subarray(i, i + 16));
          requireValid(!byGroup.has(id), "conflicting group labels");
          byGroup.set(id, label);
        }
      }
    }
    return {byGroup, categories, groups: payload.groups, version: payload.grouping_version};
  }
  // The small catalog covers every historical top 100. Load the disjoint
  // remainder only when the full rows are requested for search or expansion.
  const destinations = {
    summary: { sha: "7c1388abd2aceeb54dc22317f27f91f72d1af98bf690ecf5b4c42dd111a52b87", bytes: 130878, decoded: 214613 },
    detail: { sha: "b24db6a861308f58acd1ab13c833fcfb16f843dd4e045a3238a0f9cdae50b13d", bytes: 10381642, decoded: 17518702 },
  };

  async function fetchDestinations(tier, fetcher = fetch) {
    const { sha, bytes, decoded } = destinations[tier];
    const url = "assets/destinations-" + sha + ".json.bin";
    const packed = await cachedObject(url,async()=>{
      const response=await fetcher(url,{signal:AbortSignal.timeout(tier==="summary"?30000:150000)});
      requireValid(response.ok && response.body, "explorer destinations unavailable");
      return readStream(response.body,bytes);
    },data=>verified(data,sha,bytes));
    const data = await inflate(packed, decoded);
    requireValid(data.length === decoded, "incomplete explorer destinations");
    const catalog = JSON.parse(new TextDecoder().decode(data));
    requireValid(catalog.grouping_version === "v3-group-key-v1" && catalog.entries,
      "incompatible explorer destinations");
    return catalog;
  }

  const catalogVersion = [labelDigest,destinations.summary.sha,destinations.detail.sha].join(".");
  root.QuantumV3Transport = Object.freeze({fetchArtifact, fetchEntityLabels, fetchDestinations, loadPacked, catalogVersion});
})(globalThis);
