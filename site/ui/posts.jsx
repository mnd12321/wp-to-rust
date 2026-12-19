import {member} from "./common.jsx";
import React,{useState,useEffect} from "react";
import {Rss,Workflow,Plus,ExternalLink,ChevronRight,FileText,RefreshCw,Undo2,PenLine,Clock,Trash2,ArrowUpRight,ImageOff} from "lucide-react";
import {api,Header,Status,Spinner,ErrorBox,SearchBox,Pagination,Categories,Empty,Icon} from "./common.jsx";
import {statuses,sections,dateTime,requestFor} from "./model.mjs";
import {useResource} from "./common.jsx";
export default function Posts(){
 const params=new URLSearchParams(location.search);
 const [filters,setFilters]=useState({q:params.get("q")||"",status:params.get("status")||"all",page:Math.max(1,Number(params.get("page"))||1),month:params.get("month")||"",author:params.get("author")||"",category:params.get("category")||""});
 const [rev,reload]=useState(0),[error,fail]=useState("");
 const change=(k,v)=>setFilters(f=>({...f,page:1,[k]:v}));
 const qs=new URLSearchParams(Object.entries(filters).filter(([k,v])=>v&&v!=="all"&&!(k==="page"&&v===1))).toString();
 const {data,busy,error:loadError}=useResource("articles?"+qs,rev);
 useEffect(()=>{window.history.replaceState(null,"","/desk"+(qs?"?"+qs:""))},[qs]);
 useEffect(()=>{
   const update=()=>{if(!document.hidden)reload(n=>n+1)};
   const tick=setInterval(update,20000);window.addEventListener("focus",update);
   return ()=>{clearInterval(tick);window.removeEventListener("focus",update)}
 },[]);
 const counts=data?.counts||{};
 const all=(counts.draft||0)+(counts.published||0)+(counts.scheduled||0);
 const action=async(row,name)=>{
   if(name==="trash"&&!confirm("‘"+(row.title||"제목 없음")+"’ 글을 휴지통으로 이동할까요? 예약과 발행이 중지됩니다."))return;
   try{
    const article=await api("articles/"+row.id);
    if(article.version!==row.version)throw Error("다른 편집자가 수정했습니다. 목록을 새로고침해 주세요.");
    await api("articles",{method:"POST",body:requestFor(article,article.doc,name)});fail("");reload(n=>n+1)
   }catch(e){fail(e.message)}
 };
 const filtered=filters.q||filters.author||filters.category||filters.month;
 return <><Header section="posts"/><main className="frame posts">
  <div className="page-title"><h1>글 관리</h1>{member.admin&&<a className="link operations-link" href="/desk/operations">운영 상태</a>}<span className="stretch"/>{member.canModerate&&<a className="btn light job-jump" href="/desk/distribution"><Rss/>피드 관리</a>}{member.canModerate&&<a className="btn light job-jump" href="/desk/automation"><Workflow/>자동 초안</a>}<a className="btn primary" href="/desk/new"><Plus/>새 글 쓰기</a></div>
  <div className="tabs">{Object.entries(statuses).map(([k,v])=><button key={k} aria-current={k===filters.status?"page":undefined} onClick={()=>change("status",k)}>{v}<b>{k==="all"?all:counts[k]||0}</b></button>)}</div>
  <div className="filters">
    <select aria-label="카테고리 필터" value={filters.category} onChange={e=>change("category",e.target.value)}><option value="">모든 카테고리</option><Categories/></select>
    <select aria-label="작성자 필터" value={filters.author} onChange={e=>change("author",e.target.value)}><option value="">모든 작성자</option>{data?.authors.map(name=><option key={name}>{name}</option>)}</select>
    <input aria-label="수정 월" type="month" value={filters.month} onChange={e=>change("month",e.target.value)}/>
    {filtered&&<button className="link" onClick={()=>setFilters({...filters,page:1,category:"",author:"",month:"",q:""})}>초기화</button>}
    <span className="stretch"/>
    <SearchBox placeholder="제목, 작성자, 태그 검색" value={filters.q} onChange={v=>change("q",v)}/>
    <Icon label="목록 새로고침" onClick={()=>{fail("");reload(n=>n+1)}}><RefreshCw className={busy?"spin":""}/></Icon>
  </div>
  <ErrorBox error={error||loadError}/>
  {!data&&busy?<Spinner/>:data?.items.length?<section className="articles" aria-label="글 목록">
   <div className="row headings"><span>제목</span><span>카테고리</span><span>작성자</span><span>상태</span><span>{filters.status==="scheduled"?"예약 일시":"최근 수정"}</span><span/></div>
   {data.items.map(row=>{
    const trash=row.status==="trash",href="/desk/edit/"+row.id;
    const draft=row.liveVersion&&row.liveVersion!==row.version&&row.status==="published";
    return <div key={row.id} className="row">
     <div className="story-title">{row.thumbnail?<img src={row.thumbnail} alt=""/>:<span className="img-placeholder"><ImageOff/></span>}
      <div>{trash?<strong>{row.title||"제목 없음"}</strong>:<a href={href}>{row.title||"제목 없음"}</a>}
       <div className="row-links">{trash?!member.canDelete?null:<button onClick={()=>action(row,"restore")}><Undo2/>복구</button>:<><a href={href}>편집</a><a href={"/preview/"+row.id} target="_blank" rel="noopener">미리보기</a>{row.liveVersion&&<a href={row.livePath} target="_blank" rel="noopener">보기 <ArrowUpRight/></a>}{member.canDelete&&<button className="danger" onClick={()=>action(row,"trash")}>휴지통</button>}</>}</div>
      </div>
     </div>
     <span className="category">{sections[row.category]}</span><span className="author">{row.author||"—"}</span>
     <div><Status status={row.status}/>{member.canModerate&&!trash&&["waiting","proposal"].includes(row.automation)&&<small><a className="link" href={"/desk/automation?id="+row.id}>{row.automation==="waiting"?"사진 대기":"사진 수정안"}</a></small>}{row.permissionHold&&<small className="bad">예약 권한 확인 필요</small>}{row.mediaHold?<small className="bad">사진 복구 대기</small>:null}{draft?<small className="revised">수정안 있음</small>:null}</div>
     <time>{dateTime(row.scheduledAt||row.modified)}</time>
     {trash?!member.canDelete?null:<Icon label="휴지통에서 복구" onClick={()=>action(row,"restore")}><Undo2/></Icon>:<a className="chevron" href={href} aria-label={(row.title||"제목 없음")+" 편집"}><ChevronRight/></a>}
    </div>
   })}
  </section>:<Empty><FileText/><strong>{filtered?"일치하는 글이 없습니다.":filters.status==="all"?"작성한 글이 없습니다.":statuses[filters.status]+"에 해당하는 글이 없습니다."}</strong>
    {!filtered&&filters.status==="all"&&<a className="link" href="/desk/new">첫 글 작성하기</a>}</Empty>}
  <div className="foot"><span>총 {data?.total||0}개</span><Pagination total={data?.total||0} page={filters.page} change={v=>change("page",v)}/></div>
 </main></>
}
