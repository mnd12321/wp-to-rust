import React,{useState} from "react";
import {ArrowLeft,ArrowRight,RefreshCw,Check} from "lucide-react";
import {Header,Modal,Spinner,ErrorBox,Icon,api,useResource,Empty} from "./common.jsx";
import Sitemaps from "./sitemaps.jsx";
import {dateTime} from "./model.mjs";

const kinds={navigation:"목록·안내",article:"기사",desk:"편집실",maps:"사이트맵",files:"파일",feeds:"피드",automation:"자동 초안",interaction:"독자 참여",legacyProperty:"구 부동산 주소",legacyRecall:"구 리콜 기사 주소"};
const choices={
 clear:["비우기","다음 방문부터 필요한 화면을 다시 만듭니다."],
 disable:["중지","이후 요청은 매번 화면을 새로 만듭니다. 응답 시간이 길어질 수 있습니다."],
 enable:["시작","익명 독자가 읽는 기사와 목록만 최대 30초 동안 재사용합니다."]
};
const fmt=n=>n.toLocaleString("ko-KR");
const mib=n=>(n/1048576).toLocaleString("ko-KR",{maximumFractionDigits:1});
function Action({command,version,close,done}){
 const [busy,lock]=useState(false),[error,fail]=useState(null);
 const [name,help]=choices[command];
 async function submit(){
  if(busy)return;
  fail(null);lock(true);
  try{
    await api("operations",{method:"POST",body:{action:command,version}});
    done("페이지 캐시 "+name+" 작업이 끝났습니다.");
  }catch(e){fail(e);lock(false)}
 }
 return <Modal title={"페이지 캐시 "+name} extra="job-modal" onClose={busy?undefined:close}>
   <div className="job-info"><p>{help}</p><p>저장된 글과 사진, 외부 캐시에는 영향이 없습니다.</p>
   <ErrorBox error={error?.status===409?"다른 관리자가 설정을 바꿨습니다. 최신 상태를 확인해 주세요.":error?.message}/></div>
   <div className="modal-foot"><button className="btn light" disabled={busy} onClick={close}>취소</button>
    <span className="stretch"/>
    {error?.status===409?<button className="btn primary" onClick={()=>done("")}>최신 상태 보기</button>:
      <button className="btn primary" disabled={busy} onClick={submit}>{busy?"처리 중":name+" 확인"}</button>}</div>
 </Modal>
}
function Facts({rows}){
 return <dl className="ops-facts">{rows.map(([name,value])=><div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
}
function Details({data,change}){
 const {responses:r,cache:c,database:db,scheduled:plan,failedJobs,recent,groups}=data;
 const total=c.hits+c.misses;
 const ratio=total?(c.hits/total*100).toFixed(1)+"%":"집계 전";
 return <>
  <Facts rows={[["전체 요청",fmt(r.total)],["리디렉션",fmt(r.moved)],["찾을 수 없음 · 404",fmt(r.notFound)],["삭제됨 · 410",fmt(r.gone)],["접근 제한",fmt(r.denied)],["서버 오류",fmt(r.errors)]]}/>
  <section><div className="ops-title"><h2>페이지 캐시</h2><span className={"job-stage "+(c.enabled?"":"waiting")}>{c.enabled?"사용 중":"중지됨"}</span>
   <span className="stretch"/><button className="btn light" onClick={()=>change("clear")}>비우기</button>
   <button className="btn light" onClick={()=>change(c.enabled?"disable":"enable")}>{c.enabled?"중지":"시작"}</button></div>
   <p>익명 독자의 기사와 목록을 최대 {c.ttl}초간 재사용합니다. 검색, 미리보기, 피드, 사이트맵은 제외합니다.</p>
   <Facts rows={[["적중률",ratio],["재사용",fmt(c.hits)],["새로 생성",fmt(c.misses)],["제외",fmt(c.bypass)],["동시 요청 대기",fmt(c.waits)],["저장량",mib(c.bytes)+" / "+mib(c.limit)+" MiB"]]}/>
   <p>현재 {fmt(c.entries)}개 저장 · 만료 및 용량 초과 {fmt(c.evictions)}건 · 변경 감지 {fmt(c.changes)}회 · 연속 발행 중 재확인 {fmt(c.fenced)}회</p>
  </section>
  <section><h2>발행 일정</h2>
   <div className="ops-links">
    <a href="/desk?status=scheduled"><strong>예약 {fmt(plan.planned)}건 <ArrowRight/></strong>
     <span>시각 경과 {fmt(plan.late)}건 · 보류 {fmt(plan.held)}건</span>
     {plan.next&&<span>가장 이른 예약 {dateTime(plan.next)}</span>}</a>
    <a href="/desk/delivery"><strong>발행 알림 <ArrowRight/></strong><span>모의 처리 실패 {fmt(failedJobs)}건</span></a>
    <a href="/desk/redirects"><strong>주소 관리 <ArrowRight/></strong><span>이전 기사 연결 · 404 확인</span></a>
   </div>
  </section>
  <Sitemaps/>
  <section><h2>응답 시간</h2>
   <p>요청 100건 중 95건이 끝난 시간 구간을 표시합니다. 파일 전송 시간은 제외합니다.</p>
   <p>DB 상태 조회 {fmt(db.ms)}ms · 연결 {fmt(db.size)} / {fmt(db.capacity)}개 · 대기 {fmt(db.waiting)}건</p>
   <table><caption>서버 시작 이후 요청 종류별 처리 결과</caption>
    <thead><tr><th scope="col">종류</th><th scope="col">요청</th><th scope="col">서버 오류</th><th scope="col">95% 처리</th></tr></thead>
    <tbody>{Object.entries(groups).sort((a,b)=>b[1].count-a[1].count).map(([key,g])=>
     <tr key={key}><th scope="row">{kinds[key]}</th><td>{fmt(g.count)}</td><td>{fmt(g.errors)}</td>
      <td>{g.p95UpperMs?fmt(g.p95UpperMs)+"ms 이내":"1초 초과"}</td></tr>)}</tbody>
   </table>
  </section>
  <section><h2>최근 확인할 요청</h2>
    <p>404, 서버 오류, 300ms를 넘긴 응답 중 최근 40건입니다. 요청 번호로 구분합니다.</p>
    {recent.length?<ul className="ops-recent">{recent.map(i=><li key={i.id}>
      <time>{dateTime(i.at)}</time><strong>{kinds[i.group]}</strong><span>HTTP {i.status} · {fmt(i.ms)}ms</span>
      <code>{i.id}</code></li>)}</ul>:<Empty>확인할 요청이 없습니다.</Empty>}
  </section>
 </>
}
export default function Operations(){
 const [tick,reload]=useState(0),[command,change]=useState(""),[notice,say]=useState("");
 const {data,busy,error}=useResource("operations",tick,{keepPrevious:false});
 const refresh=(msg="")=>{change("");say(msg);reload(t=>t+1)};
 return <><Header section="posts"/><main className="frame job-list ops">
  <a href="/desk" className="job-back"><ArrowLeft/>글 관리</a>
  <div className="page-title"><h1>운영 상태</h1><span className="stretch"/><Icon label="상태 새로고침" onClick={()=>refresh()}><RefreshCw/></Icon></div>
  <p>비공개 서버의 시험 요청이 포함됩니다. {data&&"재시작 후 "+fmt(Math.floor(data.uptime/60))+"분 경과"}</p>
  {notice&&<div role="status" className="job-note"><Check/>{notice}</div>}
  <ErrorBox error={error}/>
  {busy?<Spinner/>:data&&<Details data={data} change={change}/>}
  {command&&data&&<Action command={command} version={data.cache.version} close={()=>change("")} done={refresh}/>}
 </main></>
}
