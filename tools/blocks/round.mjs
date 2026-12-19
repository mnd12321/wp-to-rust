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
