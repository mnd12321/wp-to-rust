import {mediaKey} from "./archive.mjs";

// Select a replay input without ever changing the frozen release evidence.
export function runMode(root, args) {
  if (!args.length) return {dir:root, additional:false, delta:false};
  if (args.length===1 && args[0]==="--delta")
    return {dir:root+"delta/", input:root+"published-delta.json", additional:false, delta:true};
  const [flag,stamp]=args;
  if (args.length!==2 || flag!=="--increment" || !/^20\d{6}T\d{6}Z$/.test(stamp))
    throw Error("Expected a UTC increment name");
  const iso=stamp.replace(/(....)(..)(..)T(..)(..)(..)Z/,"$1-$2-$3T$4:$5:$6.000Z");
  if(new Date(iso).toISOString()!==iso) throw Error("Invalid calendar value");
  const dir=root+"increments/"+stamp+"/";
  return {dir, input:dir+"published-delta.json", delta:true, additional:true};
}

export function addPublished(urls, prior) {
  const reserved=new Set(urls.values());
  for(const {id,slug,terms,meta} of prior) {
    const category=terms.find(t=>t.kind==="category" && t.id===Number(meta.rank_math_primary_category))?.slug;
    if (!category || !/^[a-z]+$/.test(category) || !Number.isSafeInteger(id) || id<1 ||
        id>=200000000 || typeof slug!=="string" || !/^(?:[A-Za-z0-9._~-]|%[A-Fa-f0-9]{2})+$/.test(slug) ||
        /^(?:\.|\.\.)$|[\\/?#\0]/.test(decodeURIComponent(slug)))
      throw Error("Invalid published identity");
    const path="/"+category+"/"+slug+"/";
    if(urls.has(String(id)) || reserved.has(path)) throw Error("Increment conflicts with prior publications");
    urls.set(String(id),path);
    reserved.add(path);
  }
}

// Check the complete set before merging. A sibling may have a different size
// after WordPress scaled the main image. It retains its URL, never its parent's dimensions.
export function addMedia(index, rows) {
  const pending = new Map();
  const positive = value => Number.isSafeInteger(value) && value > 0;
  if (!Array.isArray(rows) || !rows.length) throw Error("Missing upload ledger");
  for (const row of rows) {
    const {name, key, width, height, size, owners} = row;
    if (typeof name !== "string" ||
        !/^20\d\d\/(?:0[1-9]|1[0-2])\/(?!\.)[^/\\?#\x00-\x1f]+\.(?:jpe?g|png|webp|gif)$/i.test(name) ||
        key !== mediaKey(name) || ![size, width, height].every(positive) ||
        width * height > 100_000_000 || size > 32 * 1024 * 1024 ||
        index.files.has(key) || index.refs.has(key) || index.dimensions.has(key) || pending.has(key) ||
        !Array.isArray(owners)) throw Error("Unexpected upload");
    const ids = new Set();
    for (const entry of owners) {
      const [id, role, w, h] = entry;
      if (entry.length !== 4 || !positive(id) || id >= 200_000_000 ||
          !/^[A-Za-z0-9_-]{1,64}$/.test(role) ||
          !(w === width && h === height || role === "original" && w === 0 && h === 0))
        throw Error("Unexpected upload owner or dimensions");
      ids.add(id);
    }
    pending.set(key, {row, ids:[...ids]});
  }
  for (const {row, ids} of pending.values()) {
    if (!ids.length && (!row.name.endsWith(".webp") ||
        !pending.get(mediaKey(row.name.slice(0, -5)))?.ids.length))
      throw Error("Detached upload variant");
  }
  for (const [key, {row, ids}] of pending) {
    index.files.set(key, row.size);
    if (ids.length) index.refs.set(key, ids);
    index.dimensions.set(key, [row.width, row.height]);
  }
}
