import React,{useState,useEffect} from "react";
import {ArrowRight,Check,Download,RefreshCw,ShieldAlert,Undo2,Mail,Inbox} from "lucide-react";
import {api,Header,Spinner,Pagination,Icon,Empty,Modal,ErrorBox,useResource} from "./common.jsx";
import {dateTime} from "./model.mjs";

const filters={pending:"미처리",resolved:"처리 완료",spam:"스팸"};
const delivery={queued:"알림 대기",captured:"모의 수신 완료",retry:"재시도 예정",failed:"알림 실패",held:"알림 보류"};
const eventNames={receive:"접수",captured:"모의 수신",delayed:"알림 지연",failed:"알림 실패",spam:"스팸 분류",restore:"스팸 해제",reopen:"다시 열기",resolve:"처리 완료",retry:"재시도 요청"};
const risk={links:"본문에 여러 외부 주소가 들어 있습니다.",trap:"자동 입력 확인란이 채워졌습니다."};

function csvCell(value){
  let text=String(value??"");
  if(/^[\s\u0000-\u001f]*[=+@\-＝＋＠－]/u.test(text)||/^[\r\n\t]/.test(text))text="'"+text;
  return '"'+text.replaceAll('"','""')+'"';
}
function download(rows,page){
  const values=[["접수 번호","접수 시각 (한국)","상태","이름","이메일","문의 내용","모의 알림"],
    ...rows.map(r=>[r.id,dateTime(r.received),filters[r.state],r.name,r.email,r.message,delivery[r.delivery]])];
  const csv="\ufeff"+values.map(row=>row.map(csvCell).join(",")).join("\r\n")+"\r\n";
  const link=document.createElement("a");
  link.href=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
  link.download="문의함-"+page+".csv";
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),1000);
}

function Inquiry({id,close,updated}){
  const [revision,reload]=useState(0);
  const [saving,save]=useState(false),[error,fail]=useState("");
  const {data,busy,error:readError}=useResource("inquiries/"+id,revision);
  const refresh=()=>{fail("");reload(n=>n+1)};
  useEffect(()=>{
    if(!saving&&!readError&&data?.delivery==="queued"){
      const timer=setTimeout(()=>reload(n=>n+1),3500);
      return ()=>clearTimeout(timer);
    }
  },[data,saving,readError]);
  async function change(action){
    if(saving||!data)return;
    save(true);fail("");
    try{
      const result=await api("inquiries/"+id,{method:"POST",body:{action,version:data.version}});
      updated("문의 "+id+"번을 "+(action==="retry"?"다시 알림 대기열에 넣었습니다.":"‘"+filters[result.state]+"’로 변경했습니다."));
    }catch(e){
      fail(e.status===409?"상태가 변경됐습니다. 새로고침 후 확인해 주세요.":e.message);
    }finally{save(false)}
  }
  const action=(key,label,Symbol,cls="light")=>
    <button className={"btn "+cls} disabled={busy||saving} onClick={()=>change(key)}><Symbol/>{label}</button>;
  return <Modal title={"문의 "+id+"번"} extra="inquiry" onClose={saving?null:close} actions={
    <Icon label="문의 새로고침" disabled={busy||saving} onClick={refresh}><RefreshCw/></Icon>}>
    <div className="dialog-content">
      <ErrorBox error={error||readError}/>
      {busy&&!data&&<Spinner/>}
      {data&&<>
        <div className="mail-meta"><span className="badge">{filters[data.state]}</span><time>{dateTime(data.received)}</time></div>
        <div className="mail-person"><strong>{data.name}</strong><span>{data.email}</span></div>
        {data.state==="spam"&&risk[data.risk]&&<p className="mail-warning">{risk[data.risk]}</p>}
        <p className="mail-body">{data.message}</p>
        <div className="mail-note">
          <strong><Mail/> {delivery[data.delivery]}</strong>
          {data.due&&<p>다음 처리 {dateTime(data.due)}</p>}
          {data.subject&&<p>{data.subject}<br/>{data.notice}</p>}
          <p>안내문 동의 확인 · 모의 수신함만 사용합니다.</p>
          {["retry","failed"].includes(data.delivery)&&action("retry","알림 재시도",RefreshCw)}
        </div>
        <details><summary>처리 이력</summary><ol>{data.history.map((h,i)=>
          <li key={i}><time>{dateTime(h.time)}</time> {eventNames[h.action]}</li>)}</ol>
        </details>
        <div className="right">
          {data.state==="spam"?action("restore","스팸 해제",Undo2,"primary"):<>
            {action("spam","스팸으로 이동",ShieldAlert)}
            {data.state==="resolved"?action("reopen","다시 열기",Undo2):action("resolve","처리 완료",Check,"primary")}
          </>}
        </div>
      </>}
    </div>
  </Modal>
}

export default function Inquiries(){
 const [state,setState]=useState("pending"),[page,setPage]=useState(1);
 const [selected,select]=useState(null),[revision,reload]=useState(0);
 const [message,notify]=useState(""),[error,fail]=useState(""),[writing,write]=useState(false);
 const {data,busy,error:readError}=useResource("inquiries?state="+state+"&page="+page,revision,{keepPrevious:false});
 const refresh=()=>{reload(n=>n+1);fail("")};
 function update(text){
   notify(text);select(null);refresh();
 }
 useEffect(()=>{
   if(data&&page>1&&data.items.length===0)setPage(Math.max(1,Math.ceil(data.total/20)));
 },[data,page]);
 async function exportPage(){
    if(!data||!data.items.length||writing)return;
    write(true);fail("");
    try{
      const out=await api("inquiries/export",{method:"POST",body:{state,page}});
      if(out.items.length!==data.items.length||out.items.some((row,i)=>row.id!==data.items[i].id))
        throw Error("문의 목록이 변경됐습니다. 새로고침 후 다시 시도해 주세요.");
      download(out.items,page);
    }catch(e){fail(e.message)}finally{write(false)}
 }
 return <><Header section="inquiries"/><main className="frame posts inquiries">
   <div className="page-title"><h1>문의함</h1><button className="btn light" disabled={busy||writing||!data?.items.length} onClick={exportPage}><Download/>이 페이지 CSV</button></div>
   <div className="tabs">{Object.entries(filters).map(([key,label])=>
      <button key={key} onClick={()=>{setPage(1);setState(key);notify("");fail("")}} aria-current={key===state?"page":undefined}>{label}<b>{data?.counts[key]??0}</b></button>)}
   </div>
   <div className="mail-help"><Inbox/><p>예시 문의만 표시합니다. 알림은 외부로 발송되지 않습니다.</p>
      <Icon label="목록 새로고침" onClick={refresh} disabled={busy}><RefreshCw/></Icon>
   </div>
   {message&&<p className="mail-update" role="status">{message}</p>}
   <ErrorBox error={error||readError}/>
   {busy&&<Spinner/>}
   {data&&(data.items.length?<div className="mail-table">
     {data.items.map(row=><button key={row.id} onClick={()=>select(row.id)} aria-label={"문의 "+row.id+"번 열기"}>
       <strong>문의 {row.id}번</strong><time>{dateTime(row.received)}</time>
       <span className={"mail-state "+row.delivery}>{delivery[row.delivery]}</span><ArrowRight/>
     </button>)}
   </div>:<Empty>{filters[state]} 문의가 없습니다.</Empty>)}
   {data&&<div className="foot"><span>문의 {data.total.toLocaleString("ko-KR")}건</span><Pagination total={data.total} limit={20} page={page} change={setPage}/></div>}
   {selected&&<Inquiry key={selected} id={selected} updated={update} close={()=>{select(null);refresh()}}/>}
 </main></>
}
