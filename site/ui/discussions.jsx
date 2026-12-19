import React,{useState,useEffect} from "react";
import {Check,Undo2,RefreshCw,Trash2,MessageCircle,ShieldAlert,Clock,ArrowUpRight} from "lucide-react";
import {api,Header,Spinner,ErrorBox,Pagination,SearchBox,Icon,Empty,useResource} from "./common.jsx";
import {dateTime} from "./model.mjs";

const tabs={pending:"대기 중",approved:"승인됨",spam:"스팸",trash:"휴지통"};
const actions={
 approve:["승인",Check,"primary"],pending:["승인 취소",Clock,"light"],
 spam:["스팸",ShieldAlert,"light"],trash:["휴지통",Trash2,"light"],restore:["복원",Undo2,"light"]
};

export default function Discussions(){
 const qs=new URLSearchParams(location.search);
 const [filters,set]=useState({status:Object.hasOwn(tabs,qs.get("status"))?qs.get("status"):"pending",q:"",page:1});
 const [rev,reload]=useState(0),[error,fail]=useState(""),[message,notice]=useState(""),[saving,busyId]=useState(0);
 const {status,page,q}=filters;
 const {data,busy,error:loadError}=useResource("comments?"+new URLSearchParams(filters),rev,{keepPrevious:false});
 const change=(key,v)=>{set(f=>({...f,page:1,[key]:v}));notice("");fail("")};
 useEffect(()=>{if(data&&page>1&&!data.items.length)set(f=>({...f,page:Math.max(1,Math.ceil(data.total/24))}))},[data,page]);
 useEffect(()=>{history.replaceState(null,"","/desk/comments?status="+status)},[status]);
 async function moderate(row,action){
   if(saving)return;
   busyId(row.id);fail("");notice("");
   try{
    const saved=await api("comments/"+row.id,{method:"POST",body:{version:row.version,action}});
    notice("댓글 "+row.id+"번을 처리했습니다. 현재 상태는 ‘"+tabs[saved.status]+"’입니다.");
    reload(n=>n+1);
   }catch(e){fail(e.status===409?"다른 편집자가 먼저 처리했습니다. 새로고침 후 확인해 주세요.":e.message)}
   finally{busyId(0)}
 }
 return <><Header section="comments"/><main className="frame posts review">
  <div className="page-title"><h1>댓글 관리</h1></div>
  <div className="tabs">{Object.entries(tabs).map(([key,label])=>
    <button key={key} aria-current={key===status?"page":undefined} onClick={()=>change("status",key)}>{label}<b>{data?.counts[key]??0}</b></button>)}</div>
  <div className="filters">
   <span className="stretch"/>
   <SearchBox value={q} placeholder="댓글, 작성자 검색" onChange={v=>change("q",v)}/>
   <Icon label="댓글 새로고침" onClick={()=>reload(n=>n+1)}><RefreshCw/></Icon>
  </div>
  <ErrorBox error={loadError||error}/>
  <div role="status" className="review-notice">{message}</div>
  {busy&&<Spinner/>}
  {data&&(!data.total?<Empty>{q?"일치하는 댓글이 없습니다.":status==="pending"?"검토할 댓글이 없습니다.":tabs[status]+" 댓글이 없습니다."}</Empty>:
  <><div className="review-list" aria-busy={!!saving}>
    {data.items.map(item=><article className="review-row" key={item.id}>
       <div className="review-meta"><b>{item.author||"익명"}</b><time dateTime={item.posted}>{dateTime(item.posted)}</time>
        {item.parent&&<span>답글</span>}{item.suspect&&<b className="bad">링크 포함</b>}{status==="approved"&&!item.visible&&<span>상위 글 또는 댓글 비공개</span>}</div>
       <p>{item.content}</p>
       <a href={item.visible?"/comments/"+item.id:"/desk/edit/"+item.article} target="_blank" rel="noopener" className="review-title">
         <MessageCircle/>{item.title||"제목 없음"}<ArrowUpRight/></a>
       <div className="review-actions">
         {(status==="pending"?["approve","spam","trash"]:status==="approved"?["pending","spam","trash"]:["restore"]).map(action=>{
           const [label,Mark,style]=actions[action];
           return <button key={action} className={"btn "+style} disabled={!!saving} onClick={()=>moderate(item,action)}><Mark/>{label}</button>
         })}
       </div>
    </article>)}
  </div><Pagination total={data.total} page={page} change={n=>change("page",n)}/></>)}
 </main></>
}
