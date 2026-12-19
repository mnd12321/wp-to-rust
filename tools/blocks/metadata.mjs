import { readFile } from "node:fs/promises";
import { parse } from "parse5";

export function cleanDescription(input = "") {
  const text = input.trim();
  if (/^(?:%excerpt%\s*)+$/u.test(text)) return "";
  if (/%[a-z_]+%/iu.test(text)) throw Error("unrecognized description template");
  return input;
}

function tags(node, values = {}) {
  if (node.tagName === "meta" || node.tagName === "link") {
    const attr = Object.fromEntries(node.attrs.map(a => [a.name, a.value]));
    const key = attr.name || attr.property || attr.rel;
    if (key && !(key in values)) values[key] = attr.content || attr.href;
  }
  for (const child of node.childNodes || []) tags(child, values);
  return values;
}
const norm = s => s.normalize("NFC").toLowerCase().replace(/[^0-9a-z가-힣]+/gu,"");
export function retained(text, paragraphs) {
  return Boolean(text && norm(text).length >= 12 && !/AI로 자동 요약|%excerpt%/iu.test(text) &&
    paragraphs.some(value => norm(value).includes(norm(text))));
}

// Inputs are already downloaded. The current site must not be contacted.
export async function earlierDescriptions(base) {
  const prior = await readFile(base+"analysis/fallback-heads.json","utf8").then(JSON.parse);
  const review = await readFile(base+"analysis/seo-review.csv","utf8");
  const held = new Set(review.split(/\r?\n/).slice(1).filter(Boolean).map(line => line.split(",")[1]));
  if (held.size !== 83 || [...held].some(id => !prior[id])) throw Error("Review ledger is incomplete");
  const byId = new Map(), byPath = new Map();
  for (const [id,row] of Object.entries(prior)) {
    if (held.has(id)) continue;
    if (row.status!==200 || !row.index || !row.canonical || !row.amp ||
        row.description!==row.og || row.description!==row.twitter) throw Error("Unverified snippet");
    byId.set(id,row.description);
  }
  for (const name of ["article","old71219","old80045","old70820","nofeature1","nofeature2",
                       "article-77027","article-81227","article-10268"]) {
    const head=tags(parse(await readFile(base+"http/"+name+".body","utf8")));
    const link=new URL(head.canonical);
    if(link.origin!=="https://econmingle.com"||link.search||!head.description||
      head.description!==head["og:description"]||head.description!==head["twitter:description"]) {
      throw Error("Stored canonical or descriptions disagree");
    }
    byPath.set(link.pathname,head.description);
  }
  return {
    review:held,
    description(id,path,body) {
      if (held.has(id)) return "";
      const text=byId.get(id)||byPath.get(path);
      return text && retained(text,body()) ? text : "";
    }
  };
}
