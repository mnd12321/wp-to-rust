import React,{useEffect,useState} from "react";
import {ArrowLeft,Check,RefreshCw} from "lucide-react";
import {Header,Modal,Spinner,ErrorBox,Pagination,Icon,api,useResource,member,Empty} from "./common.jsx";
import {dateTime} from "./model.mjs";

const stages={queued:"대기",retry:"재시도 예정",failed:"실패",captured:"시험 완료"};
const endpoints={purge:"캐시 갱신",indexnow:"IndexNow"};
const origins={redirect:"주소 변경",published:"기사 발행",withdrawn:"공개 중단",media:"사진 정보",comment:"댓글 관리",feed:"피드 설정"};
const number=n=>n.toLocaleString("ko-KR");

function Retry({row,close,done}){
 const [busy,lock]=useState(false),[problem,fail]=useState(null);
 async function retry(){
   if(busy)return;
   lock(true);fail(null);
   const {attempts,generation}=row;
   try{
     await api("delivery/"+row.id,{method:"POST",body:{attempts,generation}});
     done("다시 시도하도록 등록했습니다. 새로고침하면 최신 상태를 볼 수 있습니다.");
   }catch(e){fail(e);lock(false)}
 }
 return <Modal title="알림을 다시 시험할까요?" extra="job-modal" onClose={busy?undefined:close}>
   <div className="job-info">
    <strong>{endpoints[row.endpoint]} · {row.attempts}회 시도</strong>
    <p className="delivery-path">{row.path}</p>
    <p>이 주소 한 건만 다시 처리합니다. 외부 서비스에는 보내지 않습니다.</p>
    <ErrorBox error={problem?.status===409?"그동안 작업 상태가 바뀌었습니다. 최신 목록에서 확인해 주세요.":problem?.message}/>
   </div>
   <div className="modal-foot">
    <button className="btn light" onClick={close} disabled={busy}>취소</button>
    <span className="stretch"/>
    {problem?.status===409?<button className="btn primary" onClick={()=>done("")}>최신 목록 보기</button>:
     <button className="btn primary" onClick={retry} disabled={busy}>{busy?"등록 중":"재시도 등록"}</button>}
   </div>
 </Modal>
}
export default function Delivery(){
 const [state,choose]=useState(""),[endpoint,target]=useState(""),[page,go]=useState(1);
 const [tick,reload]=useState(0),[notice,say]=useState(""),[row,select]=useState(null);
 const {data,busy,error}=useResource("delivery?"+new URLSearchParams({state,endpoint,page}),tick,{keepPrevious:false});
 const refresh=(msg="")=>{say(msg);select(null);reload(t=>t+1)};
 const counts=data?.counts||{};
 const waiting=(counts.queued||0)+(counts.retry||0);
 const filters=[["","전체",waiting+(counts.failed||0)+(counts.captured||0)],["pending","미완료",waiting+(counts.failed||0)],["failed","실패",counts.failed||0],["captured","시험 완료",counts.captured||0]];
 useEffect(()=>{if(data&&page>1&&!data.items.length)go(Math.max(1,Math.ceil(data.total/30)))},[data,page]);
 return <><Header section="posts"/><main className="frame job-list feed-list delivery">
   <a href="/desk/distribution" className="job-back"><ArrowLeft/>피드 관리</a>
   <div className="page-title"><h1>발행 알림</h1><span className="stretch"/>{member.admin&&<a className="link" href="/desk/operations">운영 상태</a>}<Icon label="목록 새로고침" onClick={()=>refresh()}><RefreshCw/></Icon></div>
   <p>비공개 시험용입니다. 같은 주소는 최근 변경만 표시합니다. 실제 캐시와 검색 색인에는 영향이 없습니다.</p>
   <div className="delivery-tools">
    <div className="delivery-filters" role="group" aria-label="작업 상태">{filters.map(([key,name,n])=>
      <button type="button" key={key} aria-pressed={state===key} onClick={()=>{choose(key);go(1);say("")}}>{name} <strong>{data?number(n):"·"}</strong></button>)}</div>
    <select aria-label="알림 종류" value={endpoint} onChange={e=>{target(e.target.value);go(1);say("")}}>
     <option value="">모든 알림</option>{Object.entries(endpoints).map(([key,name])=><option key={key} value={key}>{name}</option>)}
    </select>
   </div>
   {notice&&<div className="job-note" role="status"><Check/>{notice}</div>}
   <ErrorBox error={error}/>
   {busy?<Spinner/>:data?.items.length?<ul className="delivery-rows" aria-label="최근 발행 알림">
    {data.items.map(r=><li key={r.id}>
     <span className={"job-stage "+r.state}>{stages[r.state]}</span>
     <div><strong>{endpoints[r.endpoint]}</strong><div className="delivery-path">{r.path}</div></div>
     <div className="delivery-origin">{origins[r.cause]} {r.subject}<small>{dateTime(r.updated)} · {r.attempts}회 시도</small></div>
     {r.state==="failed"&&member.admin?<button className="btn light" onClick={()=>select(r)}>다시 시도</button>:r.state==="retry"?<span>다음 시도<br/>{dateTime(r.due)}</span>:null}
    </li>)}
   </ul>:data?<Empty>{state==="failed"?"실패한 알림이 없습니다.":"조건에 맞는 알림이 없습니다."}</Empty>:null}
   {data&&<Pagination total={data.total} change={go} page={page} limit={30}/>}
   {row&&<Retry row={row} close={()=>select(null)} done={refresh}/>}
 </main></>
}
