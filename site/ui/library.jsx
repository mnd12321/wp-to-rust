import React,{useState,useRef,useEffect,useImperativeHandle} from "react";
import {Upload, ImagePlus, Check, RefreshCw, Images, X, LoaderCircle, SearchX, CloudUpload} from "lucide-react";
import {api,Modal,Field,SearchBox,ErrorBox,Spinner,Pagination,Icon,Header} from "./common.jsx";
import {queueFiles,dateTime,saveBeforeInsert,maxCaption} from "./model.mjs";
export async function uploadFile(file){
 if(!["image/png","image/jpeg","image/webp"].includes(file.type)||file.size>12*1024*1024)throw Error("JPG·PNG·WebP, 최대 12MB");
 const form=new FormData();form.append("file",file);
 return api("media",{method:"POST",body:form});
}
function Metadata({photo,updated,busy,control,saving}){
 const locked=useRef(false);
 const [values,set]=useState(photo),[working,work]=useState(false),[error,fail]=useState(""),[done,success]=useState(false);

 const fields=[["alt","대체 텍스트"],["caption","캡션"],["credit","사진 출처"],["description","설명"]];
 const dirty=fields.some(([k])=>photo[k]!==values[k]);
 const save=async ()=>{
   if(locked.current)return null;
   if(!dirty)return photo;
   locked.current=true;work(true);saving(true);fail("");
   try{
     const body=Object.fromEntries(fields.map(([key])=>[key,values[key]]));
     const item=await api("media/"+photo.id,{method:"PUT",body:{...body,version:photo.version}});
     updated(item);success(true);set(item);return item;
   }catch(e){fail(e.message);return null}finally{work(false);saving(false);locked.current=false}
 };
 useImperativeHandle(control,()=>({save,dirty}));
 useEffect(()=>{
   if(!dirty&&!working)return;
   const warn=e=>{e.preventDefault();e.returnValue=""};
   window.addEventListener("beforeunload",warn);
   return ()=>window.removeEventListener("beforeunload",warn);
 },[dirty,working]);
 return <form className="metadata" onSubmit={e=>{e.preventDefault();if(!busy)save()}}>
  <h3>첨부 상세 정보</h3>
  <div className="media-detail"><img src={photo.thumb} alt={photo.alt}/><div><strong>{photo.filename}</strong><small>{photo.width} × {photo.height}px</small><small>{dateTime(photo.createdAt).slice(0,10)}</small></div></div>
  {fields.map(([k,title])=><Field label={title} disabled={photo.readOnly||working||busy} key={k} value={values[k]} update={v=>{set(prev=>({...prev,[k]:v}));success(false)}} maxLength={k==="caption"?maxCaption:2000} multi={k==="description"||k==="caption"} rows={k==="description"?4:k==="caption"?2:undefined} help={k==="description"?"제휴용 설명 · "+(values[k]||"").length+"자":undefined}/>)}
  <ErrorBox error={error}/>
  {photo.readOnly?<p className="notice">다른 사용자의 사진은 원본 정보를 유지합니다. 본문에서 설명을 바꿀 수 있습니다.</p>:<button type="submit" className="btn light" disabled={!dirty||working||busy}>{working?"저장 중":done?"정보 저장됨":"정보 저장"}</button>}
  {dirty&&<p className="notice">사진을 바꾸거나 삽입할 때 수정한 정보가 저장됩니다.</p>}
 </form>
}
export function Library({mode="library",onSelect,onClose,files=[],onUpdate}){
 const stand=mode==="library",many=mode==="insert";
 const [list,setList]=useState([]),[focus,setFocus]=useState(null),[q,query]=useState(""),[month,period]=useState(""),[page,change]=useState(1);
 const [refresh,reload]=useState(0),[jobs,track]=useState([]),[busy,setBusy]=useState(false),[uploadTab,showUpload]=useState(files.length>0),[drag,dragging]=useState(false);
 const input=useRef(null),container=useRef(null),started=useRef(false),guard=useRef(false);
 const [committing,saving]=useState(false),detail=useRef(null),inserting=useRef(false);
 const flush=async()=>!detail.current||!!(await detail.current.save());
 const insert=async()=>{
   if(inserting.current||busy||committing)return;
   inserting.current=true;
   try{
     const chosen=await saveBeforeInsert(list,detail.current?.save);
     if(chosen?.length)onSelect(chosen);
   }finally{inserting.current=false}
 };
 const close=()=>{if(!detail.current?.dirty||confirm("저장하지 않은 사진 정보를 버리고 닫을까요?"))onClose()};
 const req=new URLSearchParams({q,month,page});
 const {data,error,busy:loading}=useResourceSafe("media?"+req,refresh,{keepPrevious:false});
 const items=data?.items||[];
 const select=async item=>{
   if(committing||busy||!(await flush()))return;
   if(item.id!==focus?.id)setFocus(item);
   if(!many&&item.id===focus?.id)return;
   setList(prev=>!many?[item]:prev.some(k=>k.id===item.id)?prev.filter(k=>k.id!==item.id):[...prev,item]);
 };
 const replace=item=>{
   setFocus(item);setList(prev=>prev.map(k=>k.id===item.id?item:k));reload(n=>n+1);
   track(prev=>prev.map(j=>j.item?.id===item.id?{...j,item}:j));onUpdate?.(item);
 };
 const upload=async (newFiles,prior=[])=>{
   if(!newFiles.length||guard.current)return;
   guard.current=true;
   try{
    if(committing||!(await flush()))return;
    setBusy(true);showUpload(true);
    const result=await queueFiles(newFiles,uploadFile,prior,track);
    const success=result.filter(x=>x.item).map(x=>x.item);
    setList(previous=>{
      const keep=prior.length?previous.filter(p=>!prior.some(j=>j.item?.id===p.id)):previous;
      return many?Array.from(new Map([...keep,...success].map(p=>[p.id,p])).values()):success.slice(0,1)
    });
    setFocus(success[0]||null);query("");period("");change(1);reload(n=>n+1);
    success.forEach(item=>onUpdate?.(item));
    if(!result.some(j=>j.error))showUpload(false);
   }finally{guard.current=false;setBusy(false)}
 };
 useEffect(()=>{if(files.length&&!started.current){started.current=true;upload(files)}},[]);
 const failed=jobs.filter(j=>j.error);
 const content=<div className={"media-browser "+(stand?"standalone":"")} ref={container}
   onDragOver={ev=>{ev.preventDefault();if(ev.dataTransfer.types.includes("Files"))dragging(true)}}
   onDragLeave={ev=>{if(!ev.currentTarget.contains(ev.relatedTarget))dragging(false)}}
   onDrop={ev=>{ev.preventDefault();ev.stopPropagation();dragging(false);upload(Array.from(ev.dataTransfer.files))}}
   onPaste={ev=>{const fs=Array.from(ev.clipboardData.files);if(fs.length){ev.stopPropagation();ev.preventDefault();upload(fs)}}}>
   <input type="file" hidden multiple={many||stand} ref={input} accept="image/jpeg,image/png,image/webp" onChange={ev=>{upload(Array.from(ev.target.files));ev.target.value=""}}/>
   <div className="library-body">
    <div className="library-main">
     <div className="library-tabs">
      <button className={!uploadTab?"active":""} onClick={()=>showUpload(false)} disabled={busy}>미디어 라이브러리</button>
      <button className={uploadTab?"active":""} onClick={()=>showUpload(true)}>파일 업로드{failed.length>0?" ("+failed.length+")":""}</button>
      <span className="stretch"/><button className="btn light upload-now" onClick={()=>input.current.click()} disabled={busy}><Upload/>파일 선택</button>
     </div>
     {uploadTab?<div className="upload-area">
        <button className="dropzone" onClick={()=>input.current.click()} disabled={busy}>
         <CloudUpload size={42}/><strong>{busy?"파일을 올리고 있습니다":"이미지를 여기에 놓거나 파일을 선택하세요"}</strong>
         <span>클립보드 붙여넣기 가능 · JPG, PNG, WebP · 장당 12MB</span>
        </button>
        {jobs.length>0&&<div className="queue"><div><strong>업로드 {jobs.filter(j=>j.item).length} / {jobs.length}</strong>
         {failed.length>0&&!busy&&<button className="btn light" onClick={()=>upload(jobs.map(j=>j.file),jobs)}><RefreshCw/>실패한 사진 다시 시도</button>}</div>
          {jobs.map((job,i)=><div key={i} className={job.error?"problem":""}><span>{job.file.name}</span><span>{job.error||(job.item?<Check/>:job.pending?<LoaderCircle className="spin"/>:"대기 중")}</span>
           {job.error&&!busy&&<Icon label="실패 항목 제외" onClick={()=>track(jobs.filter((_,n)=>n!==i))}><X/></Icon>}</div>)}</div>}
      </div>:<>
       <div className="filters">
         <input aria-label="업로드 월" type="month" value={month} onChange={ev=>{period(ev.target.value);change(1)}}/>
         {(month||q)&&<button className="link" onClick={()=>{period("");query("");change(1)}}>초기화</button>}
         <span className="stretch"/><SearchBox placeholder="미디어 검색" value={q} onChange={t=>{query(t);change(1)}}/>
       </div>
       <ErrorBox error={error}/>
       {!data&&loading?<Spinner/>:items.length?<div className="media-grid">
          {items.map(photo=>{
           const order=list.findIndex(x=>x.id===photo.id);
           return <button key={photo.id} title={photo.filename} aria-label={photo.filename} aria-pressed={order>=0} className={order>=0?"chosen":""} onClick={()=>select(photo)}>
             <img loading="lazy" alt={photo.alt} src={photo.thumb}/>{order>=0&&<b>{many?order+1:<Check size={14}/>}</b>}
           </button>
          })}
        </div>:<div className="empty">{(q||month)?<><SearchX/>검색 결과가 없습니다.</>:<><Images/>등록된 미디어가 없습니다.<button className="link" onClick={()=>input.current.click()}>첫 사진 올리기</button></>}</div>}
       <Pagination total={data?.total||0} page={page} change={change} limit={36}/>
      </>}
     {drag&&<div className="drop-cover">여기에 사진을 놓으세요</div>}
    </div>
    {(focus||stand)&&<aside className="media-side">{focus?<Metadata control={detail} saving={saving} photo={focus} key={focus.id} updated={replace} busy={busy}/>:<div className="empty"><ImagePlus/>사진을 선택하면 대체 텍스트와<br/>설명을 편집할 수 있습니다.</div>}</aside>}
   </div>
   {!stand&&<div className="modal-foot">
     <span className="selection">{list.length?list.length+"장 선택됨":"사진을 선택해 주세요"}</span>
     {list.length>0&&<button className="link" disabled={committing||busy} onClick={async()=>{if(await flush()){setList([]);setFocus(null)}}}>선택 해제</button>}
     <span className="stretch"/>
     {failed.length>0&&<button className="link danger" onClick={()=>showUpload(true)}>실패한 업로드 확인</button>}
     <button className="btn primary" disabled={busy||committing||!list.length||failed.length>0} onClick={insert}>{mode==="featured"?"대표 이미지 설정":mode==="replace"?"이미지 교체":"본문에 삽입"}</button>
   </div>}
 </div>;
 if(stand)return <><Header section="media"/><main className="frame media-page"><div className="page-title"><h1>미디어</h1><span>{data?.total??0}개</span></div>{content}</main></>;
 return <Modal wide extra="media-modal" title={mode==="featured"?"대표 이미지":mode==="replace"?"이미지 교체":"미디어 추가"} onClose={busy||committing?null:close}>{content}</Modal>
}
import {useResource as useResourceSafe} from "./common.jsx";
