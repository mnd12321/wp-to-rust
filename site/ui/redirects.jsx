import React,{useRef,useState} from "react";
import {ArrowLeft,ArrowRight,Check,RefreshCw} from "lucide-react";
import {Header,Modal,Spinner,ErrorBox,Pagination,Icon,api,useResource,Empty,SearchBox} from "./common.jsx";
import {dateTime} from "./model.mjs";

const names={active:"이동 중",withdrawn:"공개 중단",occupied:"원래 기사 우선",disabled:"중지"};
const fmt=n=>n.toLocaleString("ko-KR");
const change=body=>api("redirects",{method:"POST",body});

function Visits({data:v}){
  return <span className="alias-visits">이동 {fmt(v.moved)}회 · 404 {fmt(v.missing)}회
    {v.last&&<small>최근 {dateTime(v.last)}</small>}</span>
}
function Target({article}){
  if(!article)return <strong>현재 공개된 기사가 없습니다.</strong>
  return <><strong>{article.title}</strong><code>{article.path}</code></>
}
function Confirm({entry,choice,close,saved}){
  const [busy,lock]=useState(false),[err,fail]=useState("");
  const stop=!choice;
  const verb=stop?"중지":"설정";
  async function submit(){
    if(busy)return;
    lock(true);fail("");
    try{
      await change({action:stop?"disable":"save",source:entry.source,version:entry.rule?.version||0,article:choice?.id});
      saved(stop?"주소 이동을 중지했습니다.":"주소 이동을 설정했습니다.");
    }catch(e){lock(false);fail(e.message)}
  }
  return <Modal title={"주소 이동 "+verb} extra="job-modal alias-modal" onClose={busy?undefined:close}>
    <div className="job-info">
      <strong>이전 주소</strong><code>{entry.source}</code>
      {!stop&&<><strong>연결할 공개 기사</strong><div><Target article={choice}/></div></>}
      <p>{stop?"이 주소의 수동 이동을 중지합니다. 기사와 편집 이력은 유지됩니다.":
         "이전 주소와 AMP를 열면 해당 기사의 최신 공개 주소로 301 이동합니다."}</p>
      <p>브라우저에 저장된 영구 이동은 변경 후에도 남을 수 있습니다.</p>
      <ErrorBox error={err}/>
    </div>
    <div className="modal-foot"><button className="btn light" disabled={busy} onClick={close}>취소</button>
      <button className="btn primary" disabled={busy} onClick={submit}>{verb} 확인</button></div>
  </Modal>
}

function Manage({entry,current,saved}){
  const [q,search]=useState(""),[choice,select]=useState(null),[confirm,open]=useState(null);
  const {data,busy,error}=useResource(q?"redirects?q="+encodeURIComponent(q):null,0,{keepPrevious:false});
  const {occupied,rule,history}=entry;
  const canStop=rule&&rule.state!=="disabled";
  const items=q?data?.targets:current;
  return <div className="alias-edit">
    <div className="alias-issue">
      <div><strong>{rule?names[rule.state]:occupied?"기사에서 사용 중":"등록된 규칙 없음"}</strong>
      <code>{entry.source}</code></div><Visits data={entry.visits}/>
    </div>
    {rule?.target&&<div className="alias-existing">현재 연결 대상 <Target article={rule.target}/></div>}
    {occupied?<p>기존 기사나 예약에 사용 중인 주소입니다. 이 주소에는 새 이동 규칙을 적용할 수 없습니다.</p>:
    <>
      <h3>연결할 기사</h3>
      <SearchBox value={q} onChange={term=>{search(term.trim());select(null)}} placeholder="공개 기사 제목 또는 번호"/>
      <ErrorBox error={error}/>
      {busy?<Spinner/>:items?.length?<div className="alias-choices">
        {items.map(a=><button key={a.id} aria-label={"연결할 기사 "+a.id} aria-pressed={choice?.id===a.id}
          onClick={()=>select(a)}><span>{a.id}</span><div><Target article={a}/></div>{a.id===choice?.id&&<Check/>}</button>)}
      </div>:!error&&<Empty>일치하는 공개 기사가 없습니다.</Empty>}
    </>}
    <div className="alias-actions">
      {canStop&&<button className="btn light danger" onClick={()=>open({target:null})}>이동 중지</button>}
      {!occupied&&<button className="btn primary" disabled={!choice||(canStop&&choice.id===rule.target?.id)}
         onClick={()=>open({target:choice})}>이동 설정</button>}
    </div>
    {!!history.length&&<>
      <h3>변경 이력</h3>
      <ol className="alias-history">{history.map(h=><li key={h.version}>
        <time>{dateTime(h.changed)}</time><span>{h.version}판 · {h.enabled?"연결":"중지"} · 기사 {h.article}</span>
        <span>{h.member?"관리자":"개발 터널"}</span></li>)}</ol>
    </>}
    {confirm&&<Confirm entry={entry} choice={confirm.target} close={()=>open(null)} saved={saved}/>}
  </div>
}

export default function Redirects(){
  const [page,jump]=useState(1),[rev,bump]=useState(0),[text,write]=useState("");
  const [entry,set]=useState(null),[notice,say]=useState(""),[err,fail]=useState(""),[checking,lock]=useState(false);
  const field=useRef(null);
  const {data,error,busy}=useResource("redirects?page="+page,rev,{keepPrevious:false});
  const refresh=(msg="")=>{set(null);say(msg);fail("");bump(x=>x+1)};
  const saved=msg=>{jump(1);refresh(msg);write("")};
  async function inspect(value,focus=false){
    if(checking)return;
    write(value);set(null);fail("");say("");lock(true);
    try{set(await change({action:"inspect",source:value.trim()}))}
    catch(e){fail(e.message)}
    finally{lock(false);if(focus)field.current?.scrollIntoView({block:"center"})}
  }
  return <><Header section="posts"/><main className="frame job-list ops aliases">
    <a href="/desk/operations" className="job-back"><ArrowLeft/>운영 상태</a>
    <div className="page-title"><h1>주소 관리</h1><span className="stretch"/>
      <Icon label="주소 새로고침" disabled={checking} onClick={()=>refresh()}><RefreshCw/></Icon></div>
    <p>이전 기사 주소의 404 횟수를 확인하고, 같은 내용을 담은 공개 기사에 연결합니다.</p>
    {notice&&<div className="job-note" role="status"><Check/>{notice}</div>}
    <ErrorBox error={error}/>
    <section>
      <h2>이전 기사 경로</h2>
      <form className="alias-form" onSubmit={e=>{e.preventDefault();inspect(text)}}>
        <input ref={field} value={text} onChange={e=>{write(e.target.value);set(null);fail("");say("")}}
          disabled={checking} aria-label="이전 기사 경로" aria-describedby="alias-hint"
          autoComplete="off" spellCheck={false} maxLength={640} placeholder="/economy/old-article/" required/>
        <button className="btn primary" disabled={checking||!text.trim()}>주소 확인</button>
      </form>
      <p id="alias-hint">도메인과 물음표 뒤의 값을 빼고 입력하세요. 사진·관리 화면·삭제된 기사에는 설정할 수 없습니다.</p>
      <ErrorBox error={err}/>{checking&&<Spinner/>}
      {entry&&<Manage key={entry.source} entry={entry} current={data?.targets} saved={saved}/>}
    </section>
    {busy?<Spinner/>:data&&<>
      <section>
        <h2>직접 등록한 규칙 <span>{fmt(data.total)}</span></h2>
        {data.items.length?<ul className="alias-list">
          {data.items.map(x=><li key={x.source} className="alias-rule">
            <span className={"job-stage "+(x.state==="active"?"":"waiting")}>{names[x.state]}</span>
            <div><code>{x.source}</code><Target article={x.target}/></div>
            <Visits data={x.visits}/>
            <button className="btn light" disabled={checking} onClick={()=>inspect(x.source,true)}>관리</button>
          </li>)}
        </ul>:<Empty>등록한 규칙이 없습니다.</Empty>}
        <Pagination total={data.total} page={page} change={jump} limit={15}/>
      </section>
      <section>
        <h2>기존 이동 규칙</h2>
        <p>아래 경로로 시작하는 요청을 연결합니다. 삭제된 글 {data.gone}건은 계속 410으로 응답합니다.</p>
        <ul className="alias-list">
          {data.fixed.map(x=><li key={x.prefix} className="alias-rule">
            <strong>{x.target?"301":"중단"}</strong><div><code>{x.prefix}*</code>
              <code><ArrowRight/> {x.target||"비공개 또는 삭제된 기사"}</code>
              {x.original!==x.target&&<code>기존 목적지 {x.original}</code>}</div>
            <Visits data={x.visits}/></li>)}
        </ul>
      </section>
      <section>
        <h2>기사 404 현황</h2>
        <p>서버를 시작한 뒤 집계한 수치입니다. 조회용 경로는 원문을 남기지 않고 최대 {fmt(data.summary.limit)}개만 구분합니다. 이 중 {fmt(data.summary.evicted)}개가 한도를 넘어 교체됐습니다.</p>
        {Object.keys(data.summary.missingBySection).length?<ul className="alias-groups">
          {Object.entries(data.summary.missingBySection).map(([label,n])=><li key={label}>{label} <strong>{fmt(n)}회</strong></li>)}
        </ul>:<Empty>집계된 기사 오류가 없습니다.</Empty>}
      </section>
    </>}
  </main></>
}
