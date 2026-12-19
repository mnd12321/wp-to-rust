import {parseFragment,serialize} from "parse5";
import {createHash} from "node:crypto";
import {splitSource} from "./sample.mjs";

export const hash=value=>createHash("sha256").update(value).digest("hex");
export const mediaKey=relative=>hash(relative.normalize("NFC"));
export const makeIndex=()=>({files:new Map(),refs:new Map(),dimensions:new Map(),used:new Set()});
const ad=/^\s*(?:\[econ_ad\s+(?:type|tpye)="[123]"?\]\s*)+$/;
const safeText=str=>str.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const find=(node,name)=>[...(node.nodeName===name?[node]:[]),...(node.childNodes||[]).flatMap(c=>find(c,name))];
const text=node=>node?.nodeName==="#text"?node.value:(node?.childNodes||[]).map(text).join("");
const attr=(node,name)=>node?.attrs.find(a=>a.name===name)?.value||"";
const missing=new Map([["77027","2025/10/panoramic-sunroof.png"],["81227","2025/11/Nissan-Navara-Warrior-Concept-by-Premcar-1.png"]]);

// Both HTML blocks are an indivisible pair. The exact input digests were reviewed
// once. No inline script, event attribute, CSS, or CDN code becomes executable.
function chart(id,html){
 if(id!=="80246")throw Error("unknown custom HTML article");
 const fingerprint=hash(html.trim());
 if(fingerprint==="c538ad1143ea688267211fc066ac0946da4ef59a6a0b41a5dffa392c2d57080a"){
  return "<p><strong>개인투자자 손실 현황</strong></p><p>손실 투자자 54.6% (131만 명) · 평균 손실액 931만원 · 총 손실액 12.2조원</p>";
 }
 if(fingerprint!=="9a8fb27df966c6f829f7911804f8e44633f49944257736c39c4dfefeb8e4a5a6")throw Error("unreviewed chart source");
 const series=[...html.matchAll(/\bdata:\s*\[([0-9.,\s]+)\]/g)].map(m=>m[1].split(",").map(v=>v.trim()));
 const labels=html.match(/\blabels:\s*\[([^\]]+)\]/)?.[1].split(",").map(v=>v.trim().replaceAll("'",""));
 if(series.length!==2||labels?.length!==6||series.some(row=>row.length!==labels.length))throw Error("unexpected chart shape");
 return '<table><caption>연령별 투자 손실 현황</caption><thead><tr><th>연령</th><th>손실 비율 (%)</th><th>평균 손실액 (만원)</th></tr></thead><tbody>'+
   labels.map((label,i)=>'<tr><th>'+safeText(label)+'</th><td>'+series[0][i]+'</td><td>'+series[1][i]+'</td></tr>').join("")+
   '</tbody></table><p>자료 제공 · NH투자증권</p>';
}

export function projectArticle(id,input,index){
 const warnings=[],references=[];
 function note(reason,url,stated,actual){warnings.push({reason,url,stated,actual})}
 function photo(node,stated,caption){
   const src=attr(node,"src"),alt=attr(node,"alt");
   const url=new URL(src);
   if(url.protocol!=="https:"||url.username||url.password||url.port||url.search||url.hash)
     throw Error("unrecognized media URL attributes");
   references.push(src);
   const hold=reason=>{
     note(reason,src,stated,null);
     return {kind:"legacy",html:'<a href="'+safeText(src)+'">'+safeText(alt||caption||"사진 원문")+'</a>'};
   };
   if(url.hostname==="car.withnews.kr")return hold("external");
   const base="/wp-content/uploads/";
   if(url.hostname!=="econmingle.com"||!url.pathname.startsWith(base))throw Error("unreviewed origin");
   const path=decodeURIComponent(url.pathname.slice(base.length));
   if(!/^20\d{2}\/(?:0[1-9]|1[012])\/[^/\\\0]+$/.test(path))throw Error("unsafe historical path");
   const key=mediaKey(path),matches=index.refs.get(key)||[];
   if(!index.files.get(key)){
     if(missing.get(id)!==path)throw Error("unexpected missing image");
     return hold("known-404")
   }
   index.used.add(key);
   const actual=matches.includes(stated)?stated:matches.length===1?matches[0]:null;
   if(!actual)return hold("unmapped");
   if(stated&&stated!==actual)note("id-conflict",src,stated,actual);
   return {kind:"image",asset:actual,variant:url.pathname,caption,alt};
 }
 const blocks=splitSource(input,id,(b,source)=>{
   const name=b.blockName,html=b.innerHTML.trim();
   if(name==="core/paragraph"&&!html.includes("[econ_ad"))return null;
   if(name==="core/html")return {kind:"legacy",html:chart(id,html)};
   if(name==="core/heading"&&/^<h[23456](?:\s[^>]*)?>/i.test(html))return null;
   const fragment=parseFragment(html);
   if(name==="core/shortcode"||name==="core/paragraph"){
     if(!ad.test(text(fragment)))throw Error("unreviewed shortcode");
     return {kind:"legacy",html:""};
   }
   if(name==="core/image"){
     const images=find(fragment,"img");
     if(images.length!==1)throw Error("unreviewed image layout");
     const declared=Number(b.attrs?.id)||Number(attr(images[0],"class").match(/\bwp-image-([0-9]+)/)?.[1])||null;
     return photo(images[0],declared,text(find(fragment,"figcaption")[0]).trim());
   }
   if(name==="core/table")return {kind:"legacy",html:serialize(fragment)};
   if(name==="core/list"){
     const items=b.innerBlocks.map(i=>i.innerHTML.trim());
     const list=find(fragment,"ol").length?"ol":"ul";
     return {kind:"legacy",html:"<"+list+">"+items.join("")+"</"+list+">"};
   }
   if(name==="core/pullquote")return {kind:"legacy",html:serialize(fragment)};
   if(name==="core/heading")return {kind:"legacy",html:serialize(fragment)};
   // Complex layouts retain a locked source. Record every URL without automatically
   // accepting this projection as a production-ready layout.
   const full=parseFragment(source);
   if(name==="generateblocks/container"&&ad.test(text(full))&&!find(full,"img").length)return {kind:"legacy",html:""};
   let content=safeText(text(full).replace(/\s+/g," ").trim());
   for(const img of find(full,"img")){
     const declared=Number(attr(img,"class").match(/\bwp-image-([0-9]+)/)?.[1])||null;
     photo(img,declared,"");
     content+='<p><a href="'+safeText(attr(img,"src"))+'">'+safeText(attr(img,"alt")||"사진 원문")+'</a></p>';
   }
   if(!["core/gallery","core/video","core/embed","generateblocks/container","generateblocks/image"].includes(name))throw Error("unrecognized block");
   note("layout",name,null,null);
   return {kind:"legacy",html:content};
 });
 return {blocks,references,warnings};
}
