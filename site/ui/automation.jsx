import React,{useEffect,useState} from "react";
import {ArrowLeft,ArrowUpRight,Check,Images,RefreshCw,ChevronRight,Workflow} from "lucide-react";
import {api,Header,Status,Spinner,ErrorBox,Pagination,Icon,Modal,useResource,Empty} from "./common.jsx";
import {dateTime} from "./model.mjs";

const labels={waiting:"사진 대기",proposal:"수정안 도착",ready:"자동 반영 완료",manual:"직접 처리",kept:"기존 원고 유지",merged:"사진 반영 완료"};
const actions={draft:"초안 생성",photo:"사진 도착",complete:"사진과 본문 반영",proposed:"별도 수정안 도착",manual:"직접 처리로 변경",keep:"현재 원고 유지",append:"사진만 반영"};
const decisions={
 manual:["직접 마무리","발행 전 사진 확인을 직접 맡습니다. 뒤늦게 도착한 수정안은 따로 보관합니다."],
 keep:["현재 원고 유지","수정안을 이력에만 남깁니다. 원고와 대표 사진은 그대로 유지됩니다."],
 append:["사진만 반영","현재 본문 끝에 새 사진을 추가합니다. 대표 사진이 없을 때만 제안한 사진을 지정합니다. 기존 발행본과 예약본은 유지됩니다."],
};
const filters={waiting:"사진 대기",proposal:"수정안",done:"처리 완료"};
function Stage({state}){return <span className={"job-stage "+state}>{labels[state]}</span>}
function Detail({id,close,onChange}){
 const [revision,reload]=useState(0),[busy,setBusy]=useState(false),[error,fail]=useState(""),[confirm,choose]=useState("");
 const {data:d,error:problem,busy:loading}=useResource("automation/"+id,revision,{keepPrevious:false});
 const refresh=()=>{fail("");choose("");reload(x=>x+1)};
 async function save(){
    if(!d||!confirm||busy)return;
    setBusy(true);fail("");
    try{
      const result=await api("automation/"+id,{method:"POST",body:{action:confirm,serial:d.serial,base:d.version}});
      onChange(result.state);
    }catch(e){fail(e.status===409?"글이나 사진이 변경되었습니다. 최신 상태를 확인해 주세요.":e.message);choose("")}
    finally{setBusy(false)}
 }
 const options=d?.state==="proposal"?["keep","append"]:d?.state==="waiting"?["manual"]:[];
 return <Modal title="자동 초안 확인" onClose={busy?null:close} extra="job-modal" actions={<Icon label="최신 상태 확인" onClick={refresh} disabled={busy||loading}><RefreshCw/></Icon>}>
  {loading&&<Spinner/>}<ErrorBox error={problem}/>
  {d&&<><div className="job-info">
   <div className="job-meta"><Stage state={d.state}/><span>{d.version}판</span><Status status={d.status}/></div>
   <h3>{d.title}</h3>
   <p>{d.author} · {dateTime(d.changed)} <a className="link" href={"/desk/edit/"+id} target="_blank" rel="noopener">현재 원고 보기 <ArrowUpRight/></a></p>
   <h4><Images/>사진 {d.uploaded} / {d.expected}장</h4>
   {d.state==="waiting"&&<p>{d.uploaded<d.expected?"사진을 모두 받은 뒤 본문에 반영합니다.":"본문 반영 요청을 기다리고 있습니다."} 이 상태에서는 발행·예약할 수 없습니다.</p>}
   {d.state==="proposal"&&<p>먼저 수정한 원고를 보호하기 위해 자동 수정안을 따로 보관했습니다. 사진을 확인한 다음 반영 여부를 선택하세요.</p>}
   {!!d.photos.length&&<div className="job-photos">{d.photos.map(p=><figure key={p.position}><img alt={p.alt||"사진 "+p.position} src={p.thumb}/><figcaption>{p.position}. {p.caption||p.alt||"설명 없음"}{p.id===d.proposal?.featured&&<strong>추천 대표 사진</strong>}</figcaption></figure>)}</div>}
   {d.proposal&&<details><summary>자동 수정안 본문 보기</summary>
      <div className="job-text">{d.proposal.blocks.map((b,i)=>b.kind==="image"?<span key={i}>[사진] {b.caption||b.alt}</span>:<p key={i}>{b.html.replace(/<[^>]*>/g," ")}</p>)}</div>
   </details>}
   <details><summary>처리 기록 {d.history.length}건</summary>
      <ol>{d.history.map((e,i)=><li key={i}><span>{actions[e.action]} · {e.version}판</span><time>{dateTime(e.at)}</time></li>)}</ol>
   </details>
  </div>
  <ErrorBox error={error}><button className="link" onClick={refresh}>새로고침</button></ErrorBox>
  {options.length>0&&<div className="modal-foot job-actions">
    {confirm?<><p>{decisions[confirm][1]}</p><button className="btn light" disabled={busy} onClick={()=>choose("")}>취소</button><button className="btn primary" disabled={busy} onClick={save}><Check/>확인</button></>:options.map((v,i)=><button key={v} className={"btn "+(i===options.length-1?"primary":"light")} disabled={!!error} onClick={()=>choose(v)}>{decisions[v][0]}</button>)}
  </div>}</>}
 </Modal>
}
export default function Automation(){
 const param=new URLSearchParams(location.search);
 const [tab,switchTab]=useState("open"),[page,go]=useState(1),[revision,reload]=useState(0);
 const [current,select]=useState(()=>/^[1-9]\d*$/.test(param.get("id"))?Number(param.get("id")):null);
 const [notice,toast]=useState("");
 const {data,error,busy}=useResource("automation?state="+tab+"&page="+page,revision,{keepPrevious:false});
 const refresh=()=>{toast("");reload(v=>v+1)};
 function close(){select(null);history.replaceState(null,"","/desk/automation")}
 function open(id){select(id);toast("");history.replaceState(null,"","/desk/automation?id="+id)}
 useEffect(()=>{if(data?.total!=null&&page>1&&!data.items.length)go(page-1)},[data,page]);
 return <><Header section="posts"/><main className="frame job-list">
   <a className="job-back" href="/desk"><ArrowLeft/>글 관리</a>
   <div className="page-title"><h1>자동 초안</h1><span className="stretch"/><Icon label="목록 새로고침" onClick={refresh}><RefreshCw className={busy?"spin":""}/></Icon></div>
   <div className="tabs">{Object.entries({open:"확인 필요",...filters}).map(([key,label])=><button key={key} aria-current={tab===key?"page":undefined} onClick={()=>{switchTab(key);go(1);toast("")}}>{label}<b>{data?key==="open"?data.proposal+data.waiting:data[key]:"–"}</b></button>)}</div>
   {notice&&<div className="job-note" role="status"><Check/>{notice}</div>}
   <ErrorBox error={error}/>
   {busy?<Spinner/>:data?.items.length?<section aria-label="자동 초안 목록">
    {data.items.map(row=><button type="button" key={row.id} onClick={()=>open(row.id)} className="job-row">
       <Stage state={row.state}/><span className="job-title">{row.title}<small>{row.author} · {row.version}판</small></span>
       <span className="job-count"><Images/>{row.uploaded} / {row.expected}장</span><time>{dateTime(row.changed)}</time><ChevronRight/>
    </button>)}
   </section>:!error?<Empty><Workflow/><strong>{tab==="open"?"확인이 필요한 자동 초안이 없습니다.":"이 상태에 해당하는 원고가 없습니다."}</strong><span>외부 자동화 연결은 개발 서버에서 꺼져 있습니다.</span></Empty>:null}
   {data&&<div className="foot"><span>총 {data.total}개</span><Pagination total={data.total} page={page} limit={20} change={go}/></div>}
  </main>{current&&<Detail id={current} close={close} onChange={state=>{close();refresh();toast(labels[state]+" · 발행본과 예약은 그대로입니다.")}}/>}</>
}
