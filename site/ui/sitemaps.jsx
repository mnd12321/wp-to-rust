import React,{useEffect,useRef,useState} from "react";
import {ArrowRight} from "lucide-react";
import {dateTime} from "./model.mjs";

const INDEX="/sitemap_index.xml", NEWS="/news-sitemap.xml";
const MAP="http://www.sitemaps.org/schemas/sitemap/0.9";
const ARTICLE="http://www.google.com/schemas/sitemap-news/0.9";
const ORIGIN="https://econmingle.com";
const LIMIT=20;
function requireValue(value){
 if(!value)throw new Error("invalid sitemap");
 return value;
}
function field(parent,ns,name){
 const items=parent.getElementsByTagNameNS(ns,name);
 requireValue(items.length===1);
 return requireValue(items[0].textContent.trim());
}
function localPath(parent){
 const url=new URL(field(parent,MAP,"loc"));
 requireValue(url.origin===ORIGIN&&!url.username&&!url.password&&!url.search&&!url.hash);
 return url.pathname;
}
async function listing(path,root,item,signal){
 const response=await fetch(path,{signal,cache:"no-store",mode:"same-origin",redirect:"error"});
 requireValue(response.ok&&response.headers.get("content-type")?.split(";")[0]==="application/xml");
 const tree=new DOMParser().parseFromString(await response.text(),"application/xml");
 const node=tree.documentElement;
 requireValue(node.localName===root&&node.namespaceURI===MAP&&!tree.doctype);
 const rows=[...node.children];
 requireValue(rows.every(el=>el.localName===item&&el.namespaceURI===MAP));
 return rows;
}
async function readMaps(signal){
 const [index,news]=await Promise.all([
  listing(INDEX,"sitemapindex","sitemap",signal),listing(NEWS,"urlset","url",signal)
 ]);
 const files=index.map(localPath);
 requireValue(files.includes(NEWS)&&files.length===new Set(files).size&&
  files.every(path=>/^\/(?:post-sitemap[1-9]\d*|news-sitemap\d*|(?:author|page|video|local)-sitemap)\.xml$/.test(path)));
 requireValue(news.length<=1000);
 const posts=news.map(row=>{
  const path=localPath(row),time=field(row,ARTICLE,"publication_date");
  requireValue(/^\/[a-z0-9-]+\/[^/]+\/?$/.test(path)&&Number.isFinite(Date.parse(time)));
  return {path,time,title:field(row,ARTICLE,"title")};
 });
 requireValue(posts.length===new Set(posts.map(p=>p.path)).size);
 return {files,posts,multiple:files.some(p=>p.startsWith("/news-sitemap")&&p!==NEWS)};
}

export default function Sitemaps(){
 const section=useRef(null);
 const [attempt,update]=useState(()=>location.hash==="#sitemaps"?1:0);
 const [state,set]=useState({});
 useEffect(()=>{
  if(!attempt)return;
  const request=new AbortController();
  const timeout=setTimeout(()=>request.abort(),12000);
  let current=true;
  if(location.hash==="#sitemaps"&&attempt===1)section.current?.scrollIntoView({block:"start"});
  readMaps(request.signal).then(data=>{if(current)set({data})})
   .catch(()=>{if(current)set({failed:true})}).finally(()=>clearTimeout(timeout));
  return ()=>{current=false;clearTimeout(timeout);request.abort()};
 },[attempt]);
 const {data,failed}=state;
 const busy=attempt>0&&!data&&!failed;
 return <section id="sitemaps" ref={section} aria-labelledby="map-title">
  <div className="ops-title"><h2 id="map-title">사이트맵</h2><span className="stretch"/>
   <button className="btn light" disabled={busy} onClick={()=>{set({});update(n=>n+1)}}>
    {busy?"확인 중…":data?"뉴스 목록 새로고침":"뉴스 목록 확인"}</button></div>
  <div className="ops-links">
   <a href={NEWS}><strong>뉴스 사이트맵 <ArrowRight/></strong><span>원 발행 시각 기준 최근 48시간 · XML</span></a>
   <a href={INDEX}><strong>전체 사이트맵 색인 <ArrowRight/></strong><span>기사·뉴스·기자·안내·영상·위치 · XML</span></a>
  </div>
  {failed&&<p role="alert">사이트맵을 읽지 못했습니다. 잠시 후 다시 시도해 주세요.</p>}
  {data&&<>
   <p role="status">{data.posts.length
    ?(data.multiple?"첫 번째 뉴스 파일 ":"뉴스 사이트맵 ")+data.posts.length.toLocaleString("ko-KR")+"건 · "+(data.posts.length>LIMIT?"최근 20건 표시 · ":"")+"한국 시각"
    :"최근 48시간 동안 발행된 기사가 없습니다."}</p>
   {data.posts.length>0&&<ol className="ops-news">{data.posts.slice(0,LIMIT).map(post=>
    <li key={post.path}><time dateTime={post.time}>{dateTime(post.time)}</time><a href={post.path}>{post.title}</a></li>)}</ol>}
   <details><summary>사이트맵 파일 {data.files.length.toLocaleString("ko-KR")}개 보기</summary>
    <ul>{data.files.map(file=><li key={file}><a href={file}>{file.slice(1)}</a></li>)}</ul>
   </details>
   <p>이 서버의 XML을 읽은 결과입니다. 검색엔진 수집 여부는 서치콘솔에서 확인하세요.</p>
  </>}
 </section>
}
