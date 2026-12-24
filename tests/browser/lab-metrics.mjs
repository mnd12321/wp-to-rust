// Share calculations between the cold-page browser sample and deterministic tests.
// Keep URLs in memory. No URL, user identifier or element text goes into results.
import assert from "node:assert/strict";

const sections = new Set(("economy car realestate society military news finance " +
  "international entertainment biz headline ai uncategorized").split(" "));

export function chapter(value) {
  assert(typeof value==="string" && value.length<=4096);
  const match = /^\/([a-z]+)\/((?:[a-zA-Z0-9._~-]|%[a-fA-F0-9]{2})+)\/$/.exec(value);
  assert(match && sections.has(match[1]));
  const slug = decodeURIComponent(match[2]);
  assert(!/[\p{C}\s?%#/\\]/u.test(slug) && slug!=="." && slug!=="..");
  return value;
}

export function assemble(data) {
  const shape = {search:2, discover:2, stress:4};
  assert.deepEqual(Object.keys(data).sort(),Object.keys(shape).sort());
  const cases = [["home","/"], ["category","/category/economy/"]];
  const seen = new Set();
  for (const [label,number] of Object.entries(shape)) {
    const paths = data[label];
    assert(Array.isArray(paths) && paths.length===number);
    for (const path of paths) {
      const id = decodeURIComponent(chapter(path)).normalize("NFC");
      assert(!seen.has(id));
      seen.add(id);
      cases.push([label,path]);
    }
  }
  return cases;
}

function valid(value) {
  assert(Number.isFinite(value) && value>=0);
  return value;
}

export function cls(shifts) {
  let last=-1, start=-1, window=0, peak=0;
  for (const shift of shifts) {
    const t=valid(shift.startTime);
    assert(t>=last);
    if (shift.hadRecentInput) continue;
    if (start<0 || t-last>=1000 || t-start>=5000) {
      window=0;
      start=t;
    }
    last=t;
    window+=valid(shift.value);
    peak=Math.max(peak,window);
  }
  return peak;
}

export function p75(values) {
  assert(values.length>0);
  return values.map(valid).sort((a,b)=>a-b)[Math.ceil(values.length*.75)-1];
}

export function outcome(group) {
  assert(group.length && group.every(row=>row.lcp>0 && row.ttfb>0 && row.bytes>0));
  const keys=["ttfb","lcp","cls","input","bytes","images"];
  const stats=Object.fromEntries(keys.map(k=>[k,p75(group.map(row=>row[k]))]));
  const passed=stats.lcp<=2500 && stats.cls<=.1 && stats.input<=200;
  return {n:group.length,...stats,passed};
}
