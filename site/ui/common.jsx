import React,{useState,useEffect,useRef} from "react";
import {X, ChevronLeft, ChevronRight, LoaderCircle, Search, Image as Photo, Newspaper, MessageSquare, ClipboardCheck, Inbox, ArrowUpRight} from "lucide-react";
import {statuses,sections} from "./model.mjs";
export const member={};
export function clearDrafts(){
 try{for(const key of Object.keys(sessionStorage))if(key.startsWith("econ:r1:"))sessionStorage.removeItem(key)}catch{}
}
async function signOut(){
 try{
   await api("session",{method:"DELETE"});
   member.signingOut=true;clearDrafts();
   if("BroadcastChannel" in window){const c=new BroadcastChannel("econ-desk");c.postMessage("signed-out");c.close()}
   location.replace("/desk/sign-in");
 }catch{alert("로그아웃을 확인하지 못했습니다. 다시 시도해 주세요.")}
}
export async function api(path,{method="GET",body,signal}={}){
 const headers={};
 if(member.id)headers['X-Econ-Actor']=member.id;
 if(method!=="GET")headers["X-Econ-Editor"]="1";
 if(body&&!(body instanceof FormData)){headers["Content-Type"]="application/json";body=JSON.stringify(body)}
 let response;
 try{response=await fetch("/api/"+path,{method,body,headers,signal,cache:"no-store"})}
 catch(error){if(error.name==="AbortError")throw error;throw Error("서버에 연결할 수 없습니다. 연결을 확인한 뒤 다시 시도해 주세요.")}
 const data=await response.json().catch(()=>null);
 if(!response.ok){
   if(response.status===401&&member.id)window.dispatchEvent(new Event("desk-expired"));
   const e=Error(data?.error||(response.status===413?"파일 크기를 확인해 주세요.":"요청을 처리할 수 없습니다. 입력 항목을 확인해 주세요."));
   e.status=response.status;throw e;
 }
 return data;
}
export function useResource(path,revision=0,{keepPrevious=true}={}){
 const [state,set]=useState({busy:true});
 useEffect(()=>{
   if(!path){set({});return;}
   let live=true;
   const ctrl=new AbortController();
   set(prev=>({path,revision,data:keepPrevious?prev.data:undefined,busy:true}));
   api(path,{signal:ctrl.signal}).then(data=>live&&set({path,revision,data})).catch(e=>live&&set({path,revision,error:e.message}));
   return ()=>{live=false;ctrl.abort()};
 },[path,revision,keepPrevious]);
 // The first render after an upload precedes the effect that refreshes the results.
 if(!keepPrevious&&(path!==state.path||revision!==state.revision))return {busy:true};
 return state;
}
export function Brand(){
 return <a href="/desk" className="identity" aria-label="이콘밍글 편집실">
   <svg viewBox="0 0 34 34" width="32" height="32" fill="none" aria-hidden="true"><rect width="34" height="34" rx="8" fill="currentColor"/><path d="M8 9H26L22 13H8ZM8 15H22L18 19H8ZM8 21H26L22 25H8Z" fill="white"/></svg>
   <strong>이콘밍글</strong><span>편집실</span>
 </a>
}
export function Header({section}){
 return <header className="nav"><div className="frame"><Brand/><nav>
  <a href="/desk" aria-current={section==="posts"?"page":undefined}><Newspaper/>글</a>
  <a href="/desk/media" aria-current={section==="media"?"page":undefined}><Photo/>미디어</a>
  {member.canModerate&&<a href="/desk/comments" aria-current={section==="comments"?"page":undefined}><MessageSquare/>댓글</a>}
  {member.canModerate&&<a href="/desk/review" aria-current={section==="review"?"page":undefined}><ClipboardCheck/>검수</a>}
  {member.admin&&<a href="/desk/inquiries" aria-current={section==="inquiries"?"page":undefined}><Inbox/>문의</a>}
 </nav><span className="stretch"/>{member.id?<button className="account-out" onClick={signOut}><span>{member.byline} · </span>로그아웃</button>:<DevLabel/>}<a href="/" className="site-link" target="_blank" rel="noopener">사이트 보기<ArrowUpRight/></a></div></header>
}
export function DevLabel(){return <span className="dev"><i/>비공개 개발 서버</span>}
export function Status({status}){return <span className={"status "+status}><i/>{statuses[status]}</span>}
export function Spinner({text="불러오는 중"}){return <div className="loading" role="status"><LoaderCircle className="spin"/>{text}</div>}
export function ErrorBox({error,children}){
 if(!error)return null;
 return <div className="error" role="alert">{error}{children}</div>
}
export function Modal({title,onClose,children,wide=false,extra="",actions}){
 const ref=useRef(null),fn=useRef(onClose);fn.current=onClose;
 useEffect(()=>{
   const elem=ref.current;elem.showModal();
   const cancel=e=>{e.preventDefault();fn.current?.()};
   elem.addEventListener("cancel",cancel);
   const old=document.body.style.overflow;document.body.style.overflow="hidden";
   return ()=>{elem.removeEventListener("cancel",cancel);elem.close();document.body.style.overflow=old};
 },[]);
 return <dialog className={"modal "+(wide?"wide ":"")+extra} ref={ref} aria-label={title}>
  <div className="modal-head"><h2>{title}</h2><span className="stretch"/>{actions}<button onClick={onClose} disabled={!onClose} className="icon" aria-label="닫기"><X/></button></div>
  {children}
 </dialog>
}
export function SearchBox({value,onChange,placeholder,onSubmit}){
 const [input,set]=useState(value||"");
 useEffect(()=>set(value||""),[value]);
 useEffect(()=>{const id=setTimeout(()=>{if(input!==(value||""))onChange(input)},330);return()=>clearTimeout(id)},[input,value]);
 return <form className="search" onSubmit={ev=>{ev.preventDefault();onChange(input);onSubmit?.()}}><Search/><input aria-label={placeholder} type="search" placeholder={placeholder} value={input} onChange={e=>set(e.target.value)}/></form>
}
export function Pagination({total,page,change,limit=24}){
 const n=Math.ceil(total/limit);
 if(n<=1)return null;
 return <div className="pager"><button aria-label="이전 페이지" onClick={()=>change(page-1)} disabled={page===1}><ChevronLeft/></button><span>{page} / {n}</span><button aria-label="다음 페이지" onClick={()=>change(page+1)} disabled={page>=n}><ChevronRight/></button></div>
}
export function Categories(){return Object.entries(sections).map(([k,v])=><option key={k} value={k}>{v}</option>)}
export function Empty({children}){return <div className="empty">{children}</div>}
export function Field({label,multi=false,help,value,update,...props}){
 const Tag=multi?"textarea":"input";
 return <label className="field"><span>{label}</span><Tag value={value??""} onChange={ev=>update(ev.target.value)} {...props}/>{help&&<small>{help}</small>}</label>
}
export function Icon({label,children,onClick,...props}){
 return <button type="button" className="icon" title={label} aria-label={label} onClick={onClick} {...props}>{children}</button>
}
