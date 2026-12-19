import React,{useState,useRef,useEffect,useLayoutEffect} from "react";
import {ArrowLeft,Eye,PanelRight,CloudCheck,CloudOff,LoaderCircle,Check,Clock,Monitor,FileText,AlertTriangle,ArrowUpRight,X} from "lucide-react";
import {blank,requestFor,recover,photoIds,dateTime} from "./model.mjs";
import {api,member,DevLabel,Spinner,ErrorBox,Modal,Icon,useResource} from "./common.jsx";
import {Library} from "./library.jsx";
import {Settings,Preview,Release,HistoryPanel,Compare} from "./panels.jsx";
import Blocks from "./blocks.jsx";
const keyFor=p=>"econ:r1:"+(member.id?member.id+":":"")+(p?.id??"new");
function readDraft(post){
 try{return JSON.parse(sessionStorage.getItem(keyFor(post))||"null")}catch{return null}
}
function keep(post,doc,request){
 try{sessionStorage.setItem(keyFor(post),JSON.stringify({id:post?.id??null,base:post?.version||0,doc,request}))}catch{}
}
function forget(post){try{sessionStorage.removeItem(keyFor(post))}catch{}}
function useSettingsPane(){
 const [compact]=useState(()=>window.matchMedia("(max-width:960px)"));
 const [shown,setShown]=useState(()=>!compact.matches);
 const desktop=useRef(true);
 useLayoutEffect(()=>{
   // Don't obscure the canvas on rotation or split view. Preserve an active
   // field and the desktop preference separately from the temporary overlay.
   const resize=()=>{
     const editing=Boolean(document.activeElement?.closest(".settings-pane"));
     setShown(editing||(!compact.matches&&desktop.current));
   };
   compact.addEventListener("change",resize);
   return ()=>compact.removeEventListener("change",resize);
 },[compact]);
 return [shown,next=>{
   if(!compact.matches)desktop.current=next;
   setShown(next);
 }];
}
export default function EditorPage({id}){
 const {data,error}=useResource(id?"articles/"+id:null);
 if(error)return <main className="frame"><ErrorBox error={error}/><a href="/desk">목록으로 돌아가기</a></main>;
 if(id&&!data)return <Spinner/>;
 if(data?.status==="trash")return <div className="empty">휴지통에서 먼저 복구해 주세요.<a href="/desk?status=trash">휴지통</a></div>;
 return <Editor post={data||null}/>
}
function Editor({post}){
 const [saved,setSaved]=useState(post),[doc,setDoc]=useState(()=>post?.doc||{...blank(),...(member.byline?{author:member.byline}:{})});
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[error,fail]=useState(""),[message,notice]=useState("");
 const [photos,setPhotos]=useState({}),[chooser,openMedia]=useState(null),[popup,open]=useState(null);
 const [panel,toggle]=useSettingsPane(),[epoch,reset]=useState(0),[dragging,setDrag]=useState(false);
 const [recovery,resume]=useState(()=>{const d=readDraft(post);return recover(post,d)?d:null});
 const [collision,conflict]=useState(null);
 const current=useRef(doc),server=useRef(post),version=useRef(0),clean=useRef(0),saving=useRef(false),last=useRef(null),ime=useRef(false),paused=useRef(false);
 const actions=useRef(null),textarea=useRef(null),auto=useRef(null),timeout=useRef(null);
 const setMessage=msg=>{notice(msg);clearTimeout(timeout.current);timeout.current=setTimeout(()=>notice(""),4200)};
 const hydrate=(next,hard=false)=>{
    current.current=next;setDoc(next);
    if(hard)reset(e=>e+1);
 };
 const patch=delta=>{
   const next={...current.current,...delta};
   if(Object.keys(delta).every(k=>current.current[k]===delta[k]))return;
   hydrate(next);version.current++;setDirty(true);keep(server.current,next,last.current);
 };
 const ids=photoIds(doc).filter(k=>!photos[k]).join(",");
 useEffect(()=>{
  if(!ids)return;
  let here=true;api("media?ids="+ids).then(result=>{if(here)setPhotos(prev=>({...prev,...Object.fromEntries(result.items.map(m=>[m.id,m]))}))}).catch(e=>here&&fail(e.message));
  return ()=>{here=false};
 },[ids]);
 const remember=photo=>setPhotos(p=>({...p,[photo.id]:photo}));
 const accept=(result,same)=>{
   const base=server.current;
   server.current=result;setSaved(result);last.current=null;
   if(!base)window.history.replaceState(null,"","/desk/edit/"+result.id);
   forget(base);
   if(same){
     clean.current=version.current;
     hydrate(result.doc);setDirty(false);
   }else{
     if(!current.current.slug&&result.doc.slug)hydrate({...current.current,slug:result.doc.slug});
     keep(result,current.current);setDirty(true);
   }
 };
 const acknowledge=(result,action,silent)=>{
   if(action==="trash"){location.assign("/desk?status=trash");return result}
   if(!silent||action!=="save"){
     setMessage({save:"임시 저장했습니다.",publish:"개발 서버에 발행했습니다.",schedule:result.scheduledAt?dateTime(result.scheduledAt)+" 발행 예약 완료":"예약 처리 결과를 확인했습니다.",cancel:"예약을 취소했습니다.",unpublish:"비공개로 전환했습니다."}[action]);
     if(action!=="save")open(null)
   }
   return result
 };
 const compare=latest=>{paused.current=true;conflict(latest);open(null)};
 // Never replace an uncertain first write with a new create or automatically
 // resend a publication. Resolve the exact old request before saving new input.
 const settle=async (action,silent)=>{
   const pending=last.current;
   const check=await api("articles/settle",{method:"POST",body:pending});
   if(check?.state==="cancelled"&&check.retry){
     last.current=null;
     keep(server.current,current.current);
     if(pending.action!=="save"){
       open(null);
       setMessage("이전 요청은 적용되지 않았습니다. 원고를 확인한 뒤 다시 진행해 주세요.");
       if(action!=="save")return {stop:true}
     }
     return {retry:check.retry}
   }
   const result=check?.article;
   if(check?.state!=="stored"||!result?.id||!check.savedVersion)throw Error("이전 저장 결과를 확인할 수 없습니다. 입력은 그대로 유지됩니다.");
   const stale=result.version!==check.savedVersion;
   const same=!stale&&JSON.stringify(current.current)===JSON.stringify(pending.doc);
   accept(result,same);
   if(stale){compare(result);return {stop:true}}
   if(pending.action!=="save"){
     acknowledge(result,pending.action,false);
     if(action!=="save"||result.status==="trash")return {stop:true,result}
   }
   if(same&&action==="save"){
     if(pending.action==="save")acknowledge(result,"save",silent);
     return {stop:true,result}
   }
   return {}
 };
 const request=async (action="save",when="",silent=false)=>{
   if(saving.current||paused.current||ime.current||recovery||collision)return null;
   if(action==="save"&&server.current&&version.current===clean.current&&!last.current){
     if(!silent)setMessage("모든 변경 사항이 저장됐습니다.");
     return server.current
   }
   if(["unpublish","trash","cancel"].includes(action)&&!confirm({unpublish:"발행을 내리고 예약을 취소할까요?",trash:"이 글을 휴지통으로 이동할까요?",cancel:"발행 예약을 취소할까요?"}[action]))return null;
   saving.current=true;setBusy(true);fail("");
   let command;
   try{
     const resolution=last.current?await settle(action,silent):{};
     if(resolution.stop||ime.current)return resolution.result||null;
     const base=server.current,doc=current.current,n=version.current;
     command=requestFor(base,doc,action,when);
     if(resolution.retry)command.request=resolution.retry;
     last.current=command;
     keep(base,doc,command);
     const result=await api("articles",{method:"POST",body:command});
     if(!result?.id||!result.version)throw Error("응답이 완전하지 않습니다. 다시 저장하면 이전 요청을 먼저 확인합니다.");
     accept(result,n===version.current);
     return acknowledge(result,action,silent)
   }catch(e){
     fail(e.message);
     // A timeout or a broken gateway cannot tell us whether PostgreSQL committed.
     if(command&&e.status>=400&&e.status<500&&e.status!==408){
       last.current=null;
       keep(server.current,current.current);
       if(e.status===409&&server.current){
         try{
           const latest=await api("articles/"+server.current.id);
           if(latest.version!==server.current.version)compare(latest)
         }catch{}
       }
     }
     return null
   }finally{saving.current=false;setBusy(false)}
 };
 auto.current=()=>{
    if((version.current!==clean.current||last.current)&&!saving.current&&!ime.current&&!paused.current&&!collision&&!recovery&&!popup&&!chooser&&navigator.onLine)request("save","",true);
 };
 useEffect(()=>{
   const timer=setInterval(()=>auto.current(),6000);
   const reconnect=()=>auto.current();
   const leave=e=>{if(version.current!==clean.current||saving.current||last.current){e.preventDefault();e.returnValue=""}};
   window.addEventListener("online",reconnect);window.addEventListener("beforeunload",leave);
   return ()=>{clearInterval(timer);clearTimeout(timeout.current);window.removeEventListener("online",reconnect);window.removeEventListener("beforeunload",leave)}
 },[]);
 useEffect(()=>{
  if(!saved?.scheduledAt)return;
  const tick=setInterval(async()=>{
   if(saving.current||document.hidden)return;
   try{
    const next=await api("articles/"+server.current.id);
    if(!saving.current&&next.version===server.current.version&&(!next.scheduledAt||next.permissionHold!==server.current.permissionHold||next.mediaHold!==server.current.mediaHold)){
     server.current=next;setSaved(next);
     if(!next.scheduledAt)setMessage("예약한 기사가 발행됐습니다.")
    }
   }catch{}
  },5000);
  return ()=>clearInterval(tick);
 },[saved?.id,saved?.scheduledAt]);
 useLayoutEffect(()=>{
    const resize=()=>{const t=textarea.current;if(t){t.style.height="0px";t.style.height=t.scrollHeight+"px"}};
    resize();window.addEventListener("resize",resize);return ()=>window.removeEventListener("resize",resize);
 },[doc.title,panel]);
 const preview=async()=>{
   const result=await request("save","",true);
   if(result&&version.current===clean.current)open("preview")
 };
 const restore=async recovered=>{
   open(null);resume(null);hydrate(recovered,true);version.current++;setDirty(true);keep(server.current,recovered,last.current);
   if(!recovery&&!collision)await request("save")
 };
 const choose=(mode,onSelect,files=[])=>openMedia({mode,onSelect,files});
 const paste=files=>{
   if(chooser||popup||!files.length)return false;
   actions.current?.media(Array.from(files));return true
 };
 const image=photos[doc.featured];
 const words=doc.blocks.map(b=>(b.html||"").replace(/<[^>]*>/g,"")).join("").length;
 const resolve=(latest,ours)=>{
   paused.current=false;conflict(null);fail("");resume(null);last.current=null;
   forget(latest);server.current=latest;setSaved(latest);
   if(ours){hydrate(ours,true);version.current++;setDirty(true);keep(latest,ours)}
   else{hydrate(latest.doc,true);clean.current=version.current;setDirty(false)}
 };
 const showing=popup==="release";
 return <div className="editor-page"
    onCompositionStart={()=>{ime.current=true}} onCompositionEnd={()=>{ime.current=false}}
    onKeyDownCapture={e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="s"){e.preventDefault();if(!popup&&!chooser&&!ime.current)request()}}}
    onPasteCapture={e=>{if(e.clipboardData.files.length&&paste(e.clipboardData.files)){e.preventDefault();e.stopPropagation()}}}
    onDragOver={e=>{if(e.dataTransfer.types.includes("Files")&&!chooser){e.preventDefault();setDrag(true)}}}
    onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget))setDrag(false)}}
    onDropCapture={e=>{setDrag(false);if(e.dataTransfer.files.length&&paste(e.dataTransfer.files)){e.preventDefault();e.stopPropagation()}}}>
   <header className="edit-nav">
    <a href="/desk" className="back" aria-label="글 목록" onClick={async ev=>{
     if(!dirty&&!busy&&!last.current)return;ev.preventDefault();if(!busy&&await request("save","",true)&&clean.current===version.current)location.assign("/desk")
    }}><ArrowLeft/><span>글 목록</span></a>
    <span className="bar"/><h1>{saved?"글 편집":"새 글 쓰기"}</h1><DevLabel/><span className="stretch"/>
    <div className="save-tools">
    <span id="save-state" className={"save-status"+(error?" bad":"")} role="status">{busy?<><LoaderCircle className="spin"/>저장 중</>:error?<><CloudOff/>저장 확인 필요</>:dirty?"저장 전":saved?<><CloudCheck/>저장됨</>:null}</span>
    <button className="btn plain" aria-describedby="save-state" onClick={()=>request()} disabled={busy}>임시 저장</button>
    </div>
    <button className="btn light" onClick={preview} disabled={busy}><Eye/>미리보기</button>
    {member.canPublish&&<button className="btn primary" onClick={()=>{fail("");open("release")}} disabled={busy}>{saved?.scheduledAt?"예약 변경":saved?.liveVersion?"업데이트":"발행"}</button>}
    <Icon label="글 설정 열기 또는 닫기" aria-pressed={panel} onClick={()=>toggle(!panel)}><PanelRight/></Icon>
   </header>
   {error&&!showing&&!collision&&<ErrorBox error={error}><button className="link" onClick={()=>request()}>다시 저장</button></ErrorBox>}
   {message&&<button className="toast" role="status" onClick={()=>notice("")}><Check/>{message}<X/></button>}
   <div className="workspace">
     <main className="canvas">
      <div className="paper">
       {saved?.autoDraft&&member.canModerate&&<p className="job-block">자동 초안입니다. 발행 전에 사진 작업을 확인하세요.<a href={"/desk/automation?id="+saved.id} target="_blank" rel="noopener">처리 상태 보기 <ArrowUpRight/></a></p>}
       <textarea className="article-title" rows={1} ref={textarea} value={doc.title} placeholder="제목 추가" aria-label="글 제목"
         maxLength={300} onChange={e=>patch({title:e.target.value.replaceAll("\n"," ")})}
         onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing&&e.keyCode!==229){e.preventDefault();actions.current?.focus()}}}/>
       <Blocks key={epoch} initial={doc.blocks} refActions={actions} ctx={{photos,featured:doc.featured,setFeatured:featured=>patch({featured}),choose,info:setMessage}}
        onChange={blocks=>patch({blocks})}/>
       <div className="counts">본문 {words.toLocaleString("ko-KR")}자<span>이미지 {doc.blocks.filter(b=>b.kind==="image").length}장</span>
        {saved?.liveVersion&&<a target="_blank" rel="noopener" href={saved.livePath}>발행본 보기 <ArrowUpRight/></a>}</div>
      </div>
     </main>
     {panel&&<Settings key={epoch} {...{doc,patch,photo:image,busy}} post={saved} commit={request}
       openMedia={()=>choose("featured",([p])=>patch({featured:p.id}))} history={()=>open("history")} close={()=>toggle(false)}/>}
   </div>
   {chooser&&<Library {...chooser} onSelect={items=>{items.forEach(remember);chooser.onSelect(items);openMedia(null)}} onClose={()=>openMedia(null)} onUpdate={remember}/>}
   {popup==="history"&&<HistoryPanel post={saved} doc={doc} onClose={()=>open(null)} restore={restore}/>}
   {popup==="preview"&&<Preview id={saved.id} onClose={()=>open(null)}/>}
   {showing&&<Release post={saved} photo={image} doc={doc} busy={busy} error={error} commit={request} onClose={()=>open(null)}/>}
   {dragging&&!chooser&&<div className="drop-cover">여기에 이미지를 놓으세요</div>}
   {collision&&<Modal title="다른 곳에서 이 글을 수정했습니다" onClose={null} wide>
     <Compare ours={doc} theirs={collision.doc} label={"서버 "+collision.version+"판"}/>
     <div className="modal-foot"><button className="btn light" onClick={()=>resolve(collision,null)}>서버 원고 열기</button><span className="stretch"/>
     <button className="btn primary" onClick={()=>resolve(collision,doc)}>현재 원고로 새 수정안 만들기</button></div>
   </Modal>}
   {recovery&&<Modal title="이 탭에서 저장하지 못한 원고가 있습니다" onClose={null} wide>
     <Compare ours={recovery.doc} theirs={doc}/>
     <div className="modal-foot"><button className="btn light" onClick={()=>{forget(saved);resume(null)}}>저장된 글 유지</button><span className="stretch"/>
     {recover(saved,recovery)==="conflict"&&<strong>서버에 더 최신 원고가 있습니다.</strong>}
     <button className="btn primary" onClick={()=>{last.current=recovery.request;restore(recovery.doc)}}>이 탭 원고 복구</button></div>
   </Modal>}
 </div>
}
