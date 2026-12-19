import React,{useEffect,useState} from "react";
import {ArrowUpRight,Check,ClipboardCheck,RefreshCw,RotateCcw} from "lucide-react";
import {api,Empty,ErrorBox,Header,Icon,Modal,Pagination,SearchBox,Spinner,useResource} from "./common.jsx";

const names={
 "known-404":"원본도 404인 사진",unmapped:"첨부 연결 미확인",external:"외부 사진",
 "id-conflict":"사진 번호 불일치",gallery:"갤러리",container:"본문 배치",video:"영상",
 embed:"외부 영상","layout-image":"이미지 배치"
};
const options={keep:"기존 표시 유지",replace:"다른 내용으로 교체함",remove:"본문에서 제거함"};

function Links({row}){
 return <div className="proof-links">
  {row.path&&<><a target="_blank" rel="noopener" href={row.path}>일반판<ArrowUpRight/></a>
  <a target="_blank" rel="noopener" href={row.path+"?amp=1"}>AMP<ArrowUpRight/></a></>}
  <a href={"/desk/edit/"+row.id} target="_blank" rel="noopener">편집<ArrowUpRight/></a>
 </div>
}
function Detail({row,close,refresh}){
 const [choices,set]=useState(row.checked?row.choices:row.issues.map(()=>""));
 const [read,ack]=useState(false);
 const [busy,wait]=useState(false),[error,fail]=useState(""),[conflict,stale]=useState(false);
 const canSubmit=row.checked||(row.ready&&read&&choices.every(Boolean));
 const save=async()=>{
   wait(true);
   try{
     const {live,evidence,serial}=row;
     await api("review/"+row.id,{method:"POST",body:{live,evidence,serial,action:row.checked?"reopen":"verify",choices:row.checked?[]:choices}});
     refresh(row.checked?"검토 대기로 돌렸습니다.":"현재 발행판의 검수 기록을 저장했습니다.");
   }catch(e){
     if(e.status===409){stale(true);fail("발행판이나 검수 정보가 바뀌었습니다. 새로고침 후 다시 확인해 주세요.")}
     else fail(e.message);
   }finally{wait(false)}
 };
 const leave=()=>conflict?refresh(""):close();
 return <Modal title={row.checked?"완료 내역":"발행판 검수"} onClose={busy?undefined:leave} extra="proof-modal" actions={
   conflict?<button className="btn primary" onClick={leave}>목록 새로고침</button>:
    <button className="btn primary" onClick={save} disabled={busy||!canSubmit}>
     {row.checked?<RotateCcw/>:<Check/>}{row.checked?"다시 검토":"검수 완료"}
    </button>}>
   <div className="proof-detail">
    <p className="proof-meta">{row.author} · {row.live?"발행판 "+row.live:"현재 비공개"}{row.live&&row.head!==row.live?" · 편집 중인 새 판 있음":""}</p>
    <h3>{row.title}</h3>
    <Links row={row}/>
    {!row.ready&&<ErrorBox error={row.live?"검수 근거를 아직 가져오지 못했습니다.":"다시 발행한 뒤에 검수할 수 있습니다."}/>}
    {row.search&&<><h4>현재 검색 설명</h4><p className="proof-copy">{row.description||"설명 없음"}</p>
     <p>삭제한 문구가 남아 있지 않은지, 설명이 기사 내용과 일치하는지 확인해 주세요.</p></>}
    {row.issues.map((issue,i)=><fieldset key={issue.number}>
      <legend>원본 {issue.number}번째 블록 · {names[issue.reason]}</legend>
      {issue.reason==="external"&&<p>외부 서버를 불러오지 않습니다. 원래 주소와 본문 표시를 확인하세요.</p>}
      {issue.reason==="known-404"&&<p>기존 사이트에서는 열리지 않았던 이미지입니다.</p>}
      {(row.photos?.[issue.number]||[]).map((photo,j)=><p key={j} className="proof-size">
       {photo.observed?new Date(photo.observed).toLocaleDateString("ko-KR",{timeZone:"Asia/Seoul"})+" 외부 응답 확인":photo.recovered?"같은 첨부의 축소본으로 주소 복구":"파일 확인"} · {photo.width} × {photo.height}px
      </p>)}
      {issue.actual&&<p>기존 사진 번호 {issue.stated} · 주소와 일치하는 사진 번호 {issue.actual}</p>}
      {issue.url&&<p className="proof-address" dir="ltr">{issue.url}</p>}
      {row.checked?<strong>{options[choices[i]]}</strong>:issue.retained?
      <label><input type="checkbox" checked={choices[i]==="keep"} onChange={e=>set(choices.map((v,n)=>i===n?(e.target.checked?"keep":""):v))}/>기존 표시를 유지합니다</label>:
      <label>현재 처리 <select aria-label={"원본 "+issue.number+"번째 블록 처리"} value={choices[i]} onChange={e=>set(choices.map((v,n)=>i===n?e.target.value:v))}>
        <option value="">선택</option><option value="replace">{options.replace}</option><option value="remove">{options.remove}</option></select></label>}
    </fieldset>)}
    {!row.checked&&row.ready&&<label className="proof-attest"><input type="checkbox" checked={read} onChange={e=>ack(e.target.checked)}/>일반판과 AMP의 내용을 확인했습니다</label>}
    <ErrorBox error={error}/>
   </div>
 </Modal>;
}

export default function Inspection(){
 const [page,turn]=useState(1),[kind,select]=useState(""),[q,search]=useState(""),[status,choose]=useState("pending");
 const [active,open]=useState(null),[epoch,reload]=useState(0),[message,note]=useState("");
 const {data,busy,error}=useResource("review?"+new URLSearchParams({page,kind,q,status}),epoch,{keepPrevious:false});
 useEffect(()=>{if(data&&data.total<=(page-1)*24&&page>1)turn(page-1)},[data,page]);
 const filter=(apply,v)=>{apply(v);turn(1);note("")};
 const refresh=(info)=>{open(null);note(info);reload(v=>v+1)};
 return <><Header section="review"/><main className="frame posts proof">
  <div className="page-title"><h1>이관 검수</h1><span className="stretch"/><span className="proof-tag">개발판</span></div>
  <p className="proof-explain">검수 기록은 이 개발판에만 남습니다. 원고와 발행 상태에는 영향을 주지 않습니다.</p>
  <div className="tabs">{[["pending","검토 대기"],["checked","완료"]].map(([s,label])=>
    <button key={s} aria-current={status===s?"page":undefined} onClick={()=>filter(choose,s)}>{label}<b>{data?.[s]??"…"}</b></button>)}</div>
  <div className="filters">
   <select aria-label="검수 항목" value={kind} onChange={e=>filter(select,e.target.value)}>
    <option value="">모든 항목</option><option value="content">사진·레이아웃</option><option value="search">검색 설명</option>
   </select><span className="stretch"/>
   <SearchBox placeholder="제목, 작성자, 글 번호 검색" value={q} onChange={v=>filter(search,v)}/>
   <Icon label="검수 목록 새로고침" onClick={()=>refresh("")}><RefreshCw className={busy?"spin":""}/></Icon>
  </div>
  <ErrorBox error={error}/>
  {message&&<p role="status" className="proof-info">{message}</p>}
  {busy?<Spinner/>:data?.items.length?<ul className="proof-list">
   {data.items.map(row=><li key={row.id}>
     <div><p className="proof-meta">{row.author} · 글 {row.id}{row.stale?" · 변경 후 재검수":!row.live?" · 비공개":""}</p>
      <button className="proof-title" onClick={()=>open(row)}>{row.title}</button>
      <div className="proof-tags">{row.search&&<span>검색 설명</span>}
       {[...new Set(row.issues.map(issue=>issue.reason))].map(key=><span key={key}>{names[key]} {row.issues.filter(x=>x.reason===key).length}</span>)}
       {row.content&&!row.issues.length&&<span>근거 자료 대기</span>}
      </div></div>
     <Links row={row}/>
     <button className="btn" onClick={()=>open(row)}>{row.checked?"완료 내역":"검토하기"}</button>
   </li>)}</ul>:data?<Empty><ClipboardCheck/><strong>해당하는 글이 없습니다.</strong></Empty>:null}
  <div className="foot"><span>총 {data?.total||0}개</span><Pagination total={data?.total||0} page={page} change={p=>{turn(p);window.scrollTo(0,0)}}/></div>
 </main>{active&&<Detail row={active} close={()=>open(null)} refresh={refresh}/>}</>
}
