import {createReadStream,createWriteStream} from "node:fs";
import {mkdir,readFile,realpath,lstat,writeFile,rename} from "node:fs/promises";
import {runMode,addPublished,addMedia} from "./round.mjs";
import {createInterface} from "node:readline";
import {once} from "node:events";
import {createGunzip,createGzip} from "node:zlib";
import {parseFragment} from "parse5";
import {fileURLToPath} from "node:url";
import {projectArticle,hash,makeIndex,mediaKey} from "./archive.mjs";
import {transform} from "./transform.mjs";
import {cleanDescription,earlierDescriptions} from "./metadata.mjs";
process.umask(0o077);
const base=fileURLToPath(new URL("../../.local/",import.meta.url));
const snapshot=base+"dev/archive/";
const {dir,delta,additional,input}=runMode(snapshot,process.argv.slice(2));
if(additional){
 if(await realpath(input)!==input)throw Error("Linked increment input");
 for(const output of ["review.json","result.json","posts.tmp","posts.jsonl.gz"]){
    const stats=await lstat(dir+output).catch(err=>{if(err.code!=="ENOENT")throw err});
    if(stats)throw Error("Use a new UTC capture. Archived increments are immutable.");
 }
}else if(delta)await mkdir(dir,{mode:0o700,recursive:true});
const previous=delta?{review:new Set(),description:()=>""}:await earlierDescriptions(base);
const src=base+"analysis/";
const lines=path=>createInterface({input:createReadStream(path).pipe(createGunzip()),crlfDelay:Infinity});
const plain=node=>node.nodeName==="#text"?node.value:(node.childNodes||[]).map(plain).join("");
const decode=value=>value?.includes("&")?plain(parseFragment(value.replaceAll("<","&lt;"))):value||"";
const index=makeIndex(),meta=new Map(),urls=new Map();
for await(const line of createInterface({input:createReadStream(src+"files.tsv")})){
 const [key,len]=line.split("\t");index.files.set(key,Number(len));
}
for await(const line of createInterface({input:createReadStream(src+"refs.tsv")})){
 const [id,key,kind,width,height]=line.split("\t");index.dimensions.set(key,[Number(width),Number(height)]);const ids=index.refs.get(key)||[];
 if(!ids.includes(Number(id)))ids.push(Number(id));index.refs.set(key,ids);
}
if (additional) {
 const ledger=dir+"upload-ledger.json";
 const stats=await lstat(ledger).catch(err=>{if(err.code!=="ENOENT")throw err});
 if(stats){
   if(!stats.isFile() || await realpath(ledger)!==ledger)throw Error("Linked upload ledger");
   addMedia(index,JSON.parse(await readFile(ledger,"utf8")));
 }
}
for await(const line of lines(snapshot+"metadata.jsonl.gz")){
 const row=JSON.parse(line);meta.set(String(row.id),row);
}
for(const row of (await readFile(src+"published.tsv","utf8")).trim().split("\n")){
 const [id,path]=row.split("\t");urls.set(id,path);
}
let source;
if(delta){
 if(additional) addPublished(urls,JSON.parse(await readFile(snapshot+"published-delta.json","utf8")));
 const rows=JSON.parse(await readFile(input,"utf8"));
 if(!Array.isArray(rows)||!rows.length)throw Error("A published increment is required");
 const existing=new Set(urls.values());
 if(additional) addPublished(new Map(urls),rows);
 urls.clear();
 source=[];
 for(const {body,...row} of rows){
   const id=String(row.id);
   if(!Number.isSafeInteger(row.id)||row.id<1||row.id>=200000000||meta.has(id))throw Error("Increment is not insert-only");
   const category=row.terms.find(t=>t.kind==="category"&&Number(t.id)===Number(row.meta.rank_math_primary_category))?.slug;
   const path="/"+category+"/"+row.slug+"/";
   if(!category||!row.slug||existing.has(path)||row.guid!=="https://econmingle.com/?p="+id)throw Error("Increment URL needs review");
   existing.add(path);
   urls.set(id,path);
   meta.set(id,row);
   source.push(id+"\t"+Buffer.from(body,"utf8").toString("hex"));
 }
}else{
 source=lines(src+"public-blocks.tsv.gz");
}
const log={articles:0,reviewSnippets:0,preservedSnippets:0,blocks:0,images:0,emptyAds:0,protected:0,changed:0,missingFeature:0,hold:0,reviews:{},failures:{}};
const archive=createWriteStream(dir+"posts.tmp",{flags:additional?"wx":"w"});
const compressed=createGzip({level:3});compressed.pipe(archive);
const review=[];
for await(const line of source){
 const [id,hex]=line.split("\t");
 try{
   const raw=Buffer.from(hex,"hex").toString("utf8"),item=meta.get(id),path=urls.get(id);
   if(!item||item.sha!==hash(raw))throw Error("changed original");
   const cleaned=transform(raw,id).body;
   const {blocks,references,warnings}=projectArticle(id,raw,index);
   if(blocks.map(b=>b.source).join("")!==cleaned)throw Error("preservation failure");
   if((cleaned.match(/<img\s/gi)||[]).length!==references.length)throw Error("missing image reference");
   const {meta:m,terms,slug}=item;
   const categories=terms.filter(t=>t.kind==="category");
   const category=categories.find(t=>Number(t.id)===Number(m.rank_math_primary_category))?.slug;
   if(path!=="/"+category+"/"+slug+"/")throw Error("path mismatch");
   const doc={
     title:decode(item.title),category,categories:categories.map(t=>t.slug),author:item.author,
     slug,excerpt:decode(item.excerpt),tags:terms.filter(t=>t.kind==="post_tag").map(t=>decode(t.name)),
     featured:Number(m._thumbnail_id)||null,focus:decode(m.rank_math_focus_keyword),
     seoDescription:cleanDescription(decode(m.rank_math_description)),
     seoTitle:m.rank_math_title?.trim()==="%title% %page% %sep% %sitename%"?"":decode(m.rank_math_title),
     blocks:blocks.map(({source,...b},i)=>({...b,sourceKey:hash(id+"/"+i+"/"+source)}))
   };
   const searchReview=previous.review.has(id);
   if(searchReview){
     if(doc.seoDescription||doc.excerpt)throw Error("unexpected override on held description");
     log.reviewSnippets++;
   }else if(!doc.seoDescription&&!doc.excerpt){
     doc.seoDescription=previous.description(id,path,()=>doc.blocks.filter(b=>b.kind==="paragraph").map(b=>plain(parseFragment(b.html||""))));
     if(doc.seoDescription)log.preservedSnippets++;
   }
   log.articles++;log.blocks+=blocks.length;log.images+=references.length;log.changed+=Number(raw!==cleaned);
   log.emptyAds+=blocks.filter(b=>b.kind==="legacy"&&b.html==="").length;
   log.protected+=blocks.filter(b=>b.kind==="legacy"&&b.html!=="").length;
   if(!doc.featured)log.missingFeature++;
   if(warnings.length)log.hold++;
   for(const w of warnings){
     log.reviews[w.reason]=(log.reviews[w.reason]||0)+1;
     review.push({id,...w})
   }
   const dimensions={};
   for(const b of doc.blocks.filter(b=>b.kind==="image")){
      const key=mediaKey(decodeURIComponent(b.variant.slice("/wp-content/uploads/".length)));
      dimensions[b.variant]=index.dimensions.get(key);
   }
   const record={id:Number(id),path,doc,searchReview,dimensions,source:blocks.map(b=>b.source),hash:hash(cleaned),hold:warnings.length>0,
     guid:item.guid,published:item.published,modified:item.modified};
   if(!compressed.write(JSON.stringify(record)+"\n"))await once(compressed,'drain');
 }catch(e){
    const msg=e.message.slice(0,75);
    if(!log.failures[msg])log.failures[msg]=[];
    log.failures[msg].push(id)
 }
}
compressed.end();await once(archive,'close');
log.originalBytes=Array.from(index.used).reduce((n,key)=>n+index.files.get(key),0);
log.uniqueLocal=index.used.size;
await writeFile(dir+"review.json",JSON.stringify(review));
await writeFile(dir+"result.json",JSON.stringify(log,null,2));
console.log(JSON.stringify(log,(k,v)=>Array.isArray(v)?[v.length,...v.slice(0,4)]:v).slice(0,1300));
if(Object.keys(log.failures).length||log.reviewSnippets!==previous.review.size||log.articles!==urls.size||(!delta&&log.images!==45173))process.exitCode=1;
else await rename(dir+"posts.tmp",dir+"posts.jsonl.gz");
