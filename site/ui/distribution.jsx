import React,{useEffect,useState} from "react";
import {ArrowLeft,ArrowUpRight,Check,ChevronRight,Rss,RefreshCw} from "lucide-react";
import {Header,Modal,SearchBox,Spinner,ErrorBox,Pagination,Icon,api,useResource,Empty} from "./common.jsx";
import {dateTime,sections} from "./model.mjs";

const options={
 default:["기본 송출","원래 피드 기준을 따릅니다. 제휴용 제목만 따로 지정할 수 있습니다."],
 remove:["피드 제외","RSS, Atom, 제휴 기사와 사진 피드에서 뺍니다. 사이트의 기사와 검색 노출은 유지합니다."],
 expire:["만료 표시","제휴 기사 피드에 종료 시각을 표시합니다. 일반 피드와 사이트에서는 계속 볼 수 있습니다."],
};
const filters={"":"전체 기사",changed:"변경한 기사",remove:"피드 제외",expire:"만료 표시",title:"제휴 제목 사용"};

function Form({data:d,close,saved,refresh}){
 const [mode,choose]=useState(d.mode),[headline,type]=useState(d.headline);
 const [working,lock]=useState(false),[problem,fail]=useState(null),[confirm,ask]=useState(false);
 const value=mode==="remove"?"":headline.trim();
 const noChange=mode===d.mode&&value===d.headline;
 async function send(){
    if(working||noChange)return;
    if(!confirm){ask(true);return}
    lock(true);fail(null);
    try{
      const next=await api("distribution/"+d.id,{method:"POST",body:{version:d.version,live:d.live,mode,headline:value}});
      saved(next);
    }catch(e){fail(e);lock(false);ask(false)}
 }
 return <Modal title="피드 설정" extra="job-modal" onClose={working?undefined:close}>
   <div className="job-info feed-form">
    <div className="job-meta">글 {d.id} · 발행 {d.live}판 · {d.author}</div>
    <h3>{d.title}</h3>
    <a href={d.path} className="job-back" target="_blank" rel="noopener">발행본 보기 <ArrowUpRight/></a>
    <fieldset disabled={working||confirm}><legend>송출 방법</legend>
    {Object.entries(options).map(([key,[name,help]])=><label key={key}>
     <input type="radio" name="feedRule" value={key} checked={key===mode} onChange={()=>choose(key)}/>
     <span><strong>{name}</strong><small>{help}</small></span>
    </label>)}</fieldset>
    {mode!=="remove"?<label className="partner-title">제휴 기사 제목<input type="text" placeholder="비워 두면 원래 제목을 사용합니다" disabled={working||confirm} value={headline} maxLength={300} onChange={e=>type(e.target.value)}/></label>:null}
    {d.history.length>0&&<details><summary>변경 이력 · 최근 {d.history.length}건</summary>
    <ol>{d.history.map(h=><li key={h.version}>{dateTime(h.at)} · 발행 {h.live}판 · {options[h.mode][0]}{h.headline&&<small>{h.headline}</small>}</li>)}</ol></details>}
    {confirm&&<div className="feed-summary" role="status"><strong>{options[mode][0]} 설정을 적용할까요?</strong>
       {mode==="remove"&&d.headline?<p>현재 제휴 제목도 해제됩니다. 변경 이력에서 확인할 수 있습니다.</p>:null}
       <p>이 글을 다시 발행해도 설정은 유지됩니다. 실제 제휴사로 알림을 보내지 않습니다.</p></div>}
    <ErrorBox error={problem?.message}/>
   </div>
   <div className="modal-foot">
    {problem?.status===409?<button className="btn light" onClick={refresh}>최신 설정 보기</button>:<button className="btn light" disabled={working} onClick={confirm?()=>ask(false):close}>{confirm?"돌아가기":"취소"}</button>}
    <span className="stretch"/>
    <button className="btn primary" onClick={send} disabled={noChange||working||problem?.status===409}>{working?"저장 중":confirm?"설정 적용":"변경 확인"}</button>
   </div>
 </Modal>
}
function Settings(props){
 const [tick,reload]=useState(0);
 const {data,error}=useResource("distribution/"+props.id,tick,{keepPrevious:false});
 return data?<Form {...props} data={data} refresh={()=>reload(t=>t+1)}/>:<Modal title="피드 설정" onClose={props.close}><div className="job-info">{error?<ErrorBox error={error}/>:<Spinner/>}</div></Modal>
}

export default function Distribution(){
 const [filter,set]=useState(""),[q,search]=useState(""),[page,go]=useState(1);
 const [tick,reload]=useState(0),[id,select]=useState(null),[notice,toast]=useState("");
 const {data,busy,error}=useResource("distribution?"+new URLSearchParams({filter,q,page}),tick,{keepPrevious:false});
 const refresh=()=>{toast("");reload(t=>t+1)};
 useEffect(()=>{if(data?.total!=null&&page>1&&!data.items.length)go(page-1)},[data,page]);
 return <><Header section="posts"/><main className="frame job-list feed-list">
   <a href="/desk" className="job-back"><ArrowLeft/>글 관리</a>
   <div className="page-title"><h1>피드 관리</h1><span className="stretch"/><a href="/desk/delivery" className="link">발행 알림</a><Icon label="목록 새로고침" onClick={refresh}><RefreshCw/></Icon></div>
   <p>발행본을 기준으로 표시합니다. 변경은 비공개 시험 피드에만 적용됩니다.</p>
   <div className="feed-tools">
    <select aria-label="송출 필터" value={filter} onChange={e=>{set(e.target.value);go(1);toast("")}}>
       {Object.entries(filters).map(([key,name])=><option key={key} value={key}>{name}</option>)}
    </select>
    <SearchBox value={q} onChange={v=>{search(v);go(1);toast("")}} placeholder="제목 또는 글 번호 검색"/>
   </div>
   {notice&&<div className="job-note" role="status"><Check/>{notice}</div>}
   <ErrorBox error={error}/>
   {busy?<Spinner/>:data?.items.length?<section aria-label="발행 기사 목록">
     {data.items.map(r=><button type="button" className="job-row" key={r.id} onClick={()=>{toast("");select(r.id)}}>
       <span className={"job-stage "+(r.mode==="remove"?"waiting":r.mode==="expire"?"proposal":"")}>{options[r.mode][0]}</span>
       <span className="job-title">{r.title}<small>{r.headline?"제휴 제목 · "+r.headline:"글 "+r.id+" · "+(sections[r.category]||r.category)}</small></span>
       <span className="job-count">{r.author}</span><time>{dateTime(r.publishedAt)}</time><ChevronRight/>
     </button>)}
   </section>:!error?<Empty><Rss/><strong>조건에 맞는 기사가 없습니다.</strong><span>다른 검색어나 필터를 선택해 주세요.</span></Empty>:null}
   {data&&<div className="foot"><span>총 {data.total}개</span><Pagination page={page} total={data.total} limit={20} change={go}/></div>}
 </main>
 {id&&<Settings id={id} close={()=>select(null)} saved={d=>{select(null);refresh();toast("글 "+d.id+"의 피드 설정을 저장했습니다.")}}/>}
 </>
}
