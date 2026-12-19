import {parse} from "@wordpress/block-serialization-default-parser";
import {transform} from "./transform.mjs";
import {readFile,writeFile,readdir} from "node:fs/promises";
import {join} from "node:path";
import {fileURLToPath} from "node:url";
import {createHash} from "node:crypto";
// Keep every newline between top-level blocks. A protected block must never be reserialized.
export function splitSource(input,id,project=null){
 const {body}=transform(input,id);
 const tree=parse(body);
 if(tree.some(k=>!k.blockName&&k.innerHTML.trim()&&!(project&&id==='80246'&&k.innerHTML.trim()==='<p><!-- news-mcp-infographic --></p>')))throw Error("non-block text requires review");
 const top=tree.filter(k=>k.blockName);
 const pairs=/<!--\s+(\/?)wp:([a-z0-9_-]+(?:\/[a-z0-9_-]+)?)(?=\s|\/)([^]*?)-->/g;
 const starts=[],stack=[];
 for(const m of body.matchAll(pairs)){
  if(m[1]){
    if(stack.pop()!==m[2])throw Error("delimiter mismatch");
  }else{
    if(!stack.length)starts.push(m.index);
    if(!m[3].trim().endsWith("/"))stack.push(m[2]);
  }
 }
 if(stack.length||starts.length!==top.length||!top.length)throw Error("top-level mismatch");
 return top.map((b,index)=>{
   const source=body.slice(index?starts[index]:0,starts[index+1]??body.length);
   const html=b.innerHTML.trim();
   const mapped=project?.(b,source);if(mapped)return {source,...mapped};
   if(b.blockName==="core/image"&&Number.isSafeInteger(b.attrs?.id)){
     const tag=html.match(/<img\s[^>]*>/i)?.[0]||"";
     const attr=key=>tag.match(new RegExp('\\b'+key+'="([^"]*)"','i'))?.[1]||"";
     const url=attr("src");
     if(!url.startsWith('https://econmingle.com/wp-content/uploads/'))throw Error("external media requires review");
     return {source,kind:"image",asset:b.attrs.id,url,alt:attr("alt"),caption:html.match(/<figcaption[^>]*>([^]*?)<\/figcaption>/i)?.[1]?.replace(/<[^>]+>/g,"")||""};
   }
   const p=b.blockName==="core/paragraph"&&html.match(/^<p(?:\s[^>]*)?>([^]*)<\/p>$/i);
   if(p)return {source,kind:"paragraph",html:p[1]};
   const h=b.blockName==="core/heading"&&html.match(/^<h([23456])(?:\s[^>]*)?>([^]*)<\/h\1>$/i);
   if(h)return {source,kind:"heading",level:Number(h[1]),html:h[2]};
   return {source,kind:"legacy",html:source.replace(/<!--[^]*?-->/g,"").replace(/<[^>]+>/g," ").replace(/\s+/g," ").trim()};
 });
}
if(fileURLToPath(import.meta.url)===process.argv[1]){
 const root=process.argv[2];
 const articles={};
 for(const name of (await readdir(join(root,"source"))).filter(k=>/^\d+\.html$/.test(k))){
   const id=name.split('.')[0],raw=await readFile(join(root,"source",name),"utf8");
   const blocks=splitSource(raw,id);
   const cleaned=blocks.map(b=>b.source).join("");
   if(cleaned!==transform(raw,id).body)throw Error("altered source "+id);
   articles[id]={blocks,hash:createHash("sha256").update(cleaned).digest("hex")};
 }
 await writeFile(join(root,"articles.json"),JSON.stringify(articles),{mode:0o600});
 console.log("Verified article source bytes",Object.keys(articles).length)
}
