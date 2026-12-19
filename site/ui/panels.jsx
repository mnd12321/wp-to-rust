import {member} from "./common.jsx";
import React,{useEffect,useState} from "react";
import {CalendarDays,ChevronDown,Monitor,Smartphone,ExternalLink,History,ImagePlus,Undo2,Trash2,Check,FileText,Clock,X} from "lucide-react";
import {api,Field,Categories,ErrorBox,Modal,Spinner,Status,useResource,Icon} from "./common.jsx";
import {coverAdvice,dateTime,renderLocalTime,sections,splitTags} from "./model.mjs";
const viewText=doc=>doc.blocks.map(b=>b.kind==="image"?"[사진] "+[b.caption,b.credit].filter(Boolean).join(" / "):b.html?.replace(/<[^>]+>/g,"")).filter(Boolean).join("\n\n");
const actionTitle={save:"임시 저장",publish:"발행",schedule:"예약",cancel:"예약 취소",trash:"휴지통",restore:"복구",unpublish:"비공개 전환",import:"이관"};
export function Preview({id,onClose}){
 const [size,change]=useState("desktop");
 const path="/preview/"+id+(size==="amp"?"?amp=1":"");
 return <Modal wide extra="preview" title="미리보기" onClose={onClose} actions={
   <div className="screen-size">
    {Object.entries({desktop:"데스크톱",mobile:"모바일",amp:"AMP"}).map(([k,v])=><button key={k} aria-pressed={size===k} onClick={()=>change(k)}>{k==="desktop"?<Monitor/>:k==="mobile"?<Smartphone/>:null}{v}</button>)}
    <a href={path} aria-label="새 창에서 보기" target="_blank" rel="noopener"><ExternalLink/></a>
   </div>}>
   <div className={"preview-frame "+size}><iframe title="기사 미리보기" src={path}/></div>
 </Modal>
}
export function Compare({ours,theirs,label="서버 원고"}){
 return <div className="compare" role="region" aria-label="원고 비교" tabIndex={0}>{[["현재 원고",ours],[label,theirs]].map(([t,d])=><section key={t}>
   <h3>{t}</h3><strong>{d.title||"제목 없음"}</strong><small>{d.author} · {sections[d.category]} · {d.slug}</small>
   <p>{viewText(d)}</p><hr/><small>대표 이미지 {d.featured||"없음"} · {d.tags?.join(", ")}</small><p>{d.excerpt}</p><p>{d.seoTitle}<br/>{d.seoDescription}</p>
 </section>)}</div>
}
export function HistoryPanel({doc,post,onClose,restore}){
 const {data,error}=useResource("articles/"+post.id+"/versions");
 const [rev,select]=useState(post.version);
 const {data:version,error:other}=useResource("articles/"+post.id+"/versions/"+rev);
 return <Modal title="수정 이력" onClose={onClose} wide extra="versions">
  <ErrorBox error={error||other}/>
  <div className="history-body"><div className="history-list">
   {data?.map(v=><button key={v.version} aria-pressed={v.version===rev} onClick={()=>select(v.version)}>
    <b>{v.version}판 · {actionTitle[v.action]||v.action}</b><span>{dateTime(v.at)}</span>
    {v.version===post.liveVersion&&<small>발행본</small>}{v.version===post.scheduledVersion&&<small>예약본</small>}
   </button>)}
  </div>{version?.version===rev?<Compare ours={doc} theirs={version.doc} label={rev+"판"}/>:<Spinner/>}</div>
  <div className="modal-foot"><span>복원하면 새 임시글로 저장됩니다. 발행본은 유지됩니다.</span><span className="stretch"/><button className="btn primary" disabled={version?.version!==rev} onClick={()=>restore(version.doc)}><Undo2/>{rev}판 복원</button></div>
 </Modal>
}
export function Release({post,doc,onClose,commit,busy,error,photo}){
 const [scheduled,schedule]=useState(!!post?.scheduledAt);
 const [when,select]=useState(renderLocalTime(post?.scheduledAt||Date.now()+3600000));
 const slugChanged=post?.livePath&&post.livePath!=="/"+doc.category+"/"+doc.slug+"/";
 return <Modal title={post?.liveVersion?"수정한 글 발행":"글 발행"} onClose={busy?null:onClose}>
   <form className="dialog-content" onSubmit={e=>{e.preventDefault();commit(scheduled?"schedule":"publish",when)}}>
    <h3>{doc.title||"제목 없음"}</h3><p>{sections[doc.category]} · {doc.author||"작성자 미지정"}</p>
    <div className="choices">
     <button type="button" aria-pressed={!scheduled} onClick={()=>schedule(false)}><Check/>즉시 발행</button>
     <button type="button" aria-pressed={scheduled} onClick={()=>schedule(true)}><CalendarDays/>예약 발행</button>
    </div>
    {scheduled&&<Field label="예약 일시 (한국 시간)" required type="datetime-local" value={when} update={select} min={renderLocalTime(Date.now()+60000)}/>}
    {!!post?.scheduledAt&&!scheduled&&<p className="notice">기존 예약을 취소하고 지금 발행합니다.</p>}
    {slugChanged&&<p className="notice">기존 주소는 발행 후 새 주소로 301 이동합니다.</p>}
    {!doc.featured?<p className="notice">대표 이미지가 없습니다. 사진을 지정하면 검색 공유에 사용됩니다.</p>:photo?.width<1200?<p className="notice">대표 이미지 너비가 1,200px보다 작습니다.</p>:coverAdvice(photo)?.detailed===false?<p className="notice">큰 이미지 미리보기에는 30만 화소 초과인 사진을 권장합니다.</p>:null}
    <p className="private-hint">비공개 개발 서버에만 발행합니다. 운영 사이트와 제휴사에는 전송되지 않습니다.</p>
    <ErrorBox error={error}/>
    <div className="right"><button type="button" className="btn light" onClick={onClose} disabled={busy}>취소</button><button className="btn primary" disabled={busy}>{scheduled?(post?.scheduledAt?"예약 변경":"예약하기"):post?.liveVersion?"변경 발행":"지금 발행"}</button></div>
   </form>
 </Modal>
}
function DiscoverPicture({photo,selected,openMedia}){
 const [landscape,showLandscape]=useState(true);
 const [unavailable,fail]=useState(false);
 const advice=coverAdvice(photo);
 if(!selected)return <section>
   <h2>Google Discover 대표 이미지</h2>
   <p className="muted">공통 이미지가 사용됩니다. 기사 내용을 보여 주는 가로 사진을 권장합니다.</p>
   <button type="button" className="btn light" onClick={openMedia}><ImagePlus/>대표 이미지 설정</button>
 </section>
 if(!advice)return <section><h2>Google Discover 대표 이미지</h2><p className="muted">사진 정보를 확인하고 있습니다.</p></section>
 const crop=landscape&&!advice.ratio;
 return <section className="discover-preview">
   <h2>Google Discover 대표 이미지</h2>
   <div className="image-size">
     <span>{photo.width} × {photo.height} px</span>
     <button type="button" className="link" onClick={openMedia}>사진 교체</button>
   </div>
   {!advice.ratio&&<div role="group" aria-label="대표 이미지 비율" className="image-ratios">
     <button type="button" aria-pressed={!crop} onClick={()=>showLandscape(false)}>원본 비율</button>
     <button type="button" aria-pressed={crop} onClick={()=>showLandscape(true)}>16:9 미리보기</button>
   </div>}
   {unavailable?<p role="status" className="notice">대표 이미지를 불러오지 못했습니다. 사진을 확인해 주세요.</p>:
      <img className={crop?"landscape":""} loading="lazy" onError={()=>fail(true)} src={photo.url} alt={photo.alt||"기사 대표 사진"}/>}
   <p className="muted" aria-live="polite">{crop?"중앙을 기준으로 자른 예시입니다. 인물과 글자가 잘리지 않는지 확인하세요.":advice.ratio?"16:9 가로 사진입니다. 실제 노출 화면은 달라질 수 있습니다.":"원본 비율입니다. 16:9 가로 화면에서 보이는 범위도 확인해 보세요."}</p>
   {(!advice.wide||!advice.detailed)&&<p className="notice">큰 이미지에는 가로 1,200px 이상, 30만 화소 초과의 사진을 권장합니다.</p>}
 </section>
}
function Tags({doc,update}){
 const [text,set]=useState(doc.tags.join(", "));
 return <Field label="태그" placeholder="쉼표로 구분" value={text} update={str=>{set(str);update({tags:splitTags(str)})}} onBlur={()=>set(doc.tags.join(", "))}/>
}
function SearchPreview({doc}){
 const [rendered,set]=useState(null);
 useEffect(()=>{
   const controller=new AbortController();
   const {signal}=controller;
   const timer=setTimeout(async()=>{
     try{
       const data=await api("search-preview",{method:"POST",body:doc,signal});
       if(!signal.aborted)set({doc,data});
     }catch(error){
       if(!signal.aborted)set({doc,error:error.message});
     }
   },260);
   return ()=>{clearTimeout(timer); controller.abort()};
 },[doc]);
 const current=rendered?.doc===doc?rendered:null;
 if(current?.error)return <ErrorBox error={current.error}/>;
 const data=current?.data;
 return <div className="snippet" aria-busy={!data}>
   <small>econmingle.com › {doc.category}</small>
   <strong>{data?.title||doc.seoTitle.trim()||doc.title.trim()||"글 제목"}</strong>
   <p>{data?(data.description||"검색 설명을 입력하세요."):"미리보기 업데이트 중…"}</p>
 </div>
}
export function Settings({doc,post,patch,photo,openMedia,history,commit,close,busy}){
 const [tab,set]=useState("article");
 const live=post?.liveVersion;
 const setCategory=category=>patch({category,categories:[category,...doc.categories.filter(k=>k!==doc.category&&k!==category)]});
 const other=k=>patch({categories:doc.categories.includes(k)?doc.categories.filter(x=>x!==k):[...doc.categories,k]});
 return <aside className="settings-pane">
   <div className="settings-tabs"><button aria-pressed={tab==="article"} onClick={()=>set("article")}>글 설정</button><button aria-pressed={tab==="seo"} onClick={()=>set("seo")}>검색 최적화</button><span className="stretch"/><Icon label="설정 닫기" onClick={close}><X/></Icon></div>
   {tab==="article"?<>
    <section className="publishing"><div><strong>상태</strong><Status status={post?.status||"draft"}/></div>
     {live&&<div><a href={post.livePath} target="_blank" rel="noopener">발행 기사 보기 <ExternalLink/></a><span>{live}판</span></div>}
     {post?.permissionHold&&<p className="notice" role="alert">예약을 등록한 계정의 권한이 바뀌어 발행을 보류했습니다. 원고를 확인하고 다시 예약해 주세요.</p>}
     {post?.mediaHold&&<p className="notice" role="alert">사진을 읽을 수 없어 예약 발행을 보류했습니다. 복구되면 자동으로 다시 시도합니다.</p>}
     {post?.scheduledAt&&<><p><Clock/> {dateTime(post.scheduledAt)} 예약 · {post.scheduledVersion}판</p><button className="link danger" onClick={()=>commit("cancel")} disabled={busy}>예약 취소</button></>}
     {post?.id&&<button className="link" onClick={history} disabled={busy}><History/>수정 이력 {post.version}개</button>}
    </section>
    <section>
     <h2>대표 이미지</h2>
     {photo?<><button className="cover" onClick={openMedia} title="대표 이미지 교체"><img src={photo.thumb} alt={photo.alt||"대표 이미지"}/></button><div className="inline"><button className="link" onClick={openMedia}>교체</button><button className="link danger" onClick={()=>patch({featured:null})}>제거</button><span className="stretch"/><small>{photo.width} × {photo.height}</small></div></>:<button className="set-cover" onClick={openMedia}><ImagePlus/>대표 이미지 설정</button>}
    </section>
    <section>
     <label className="field"><span>주 카테고리</span><select value={doc.category} onChange={ev=>setCategory(ev.target.value)}><Categories/></select></label>
     <details><summary>추가 카테고리{doc.categories.length>1?" · "+(doc.categories.length-1):""}<ChevronDown/></summary><div className="checks">{Object.entries(sections).filter(([k])=>k!==doc.category).map(([k,v])=><label key={k}><input type="checkbox" checked={doc.categories.includes(k)} onChange={()=>other(k)}/>{v}</label>)}</div></details>
     <Field disabled={member.ownOnly} label="작성자" maxLength={80} value={doc.author} update={author=>patch({author})}/>
     <Tags doc={doc} update={patch}/>
     <Field label="고유주소" value={doc.slug} maxLength={640} update={slug=>patch({slug})} placeholder="저장 시 자동 생성" help={"econmingle.com/"+doc.category+"/"+(doc.slug||"…")+"/"}/>
     <Field label="발췌" multi rows={3} maxLength={2000} value={doc.excerpt} update={excerpt=>patch({excerpt})} placeholder="목록에 표시할 글 소개"/>
    </section>
    {post?.id&&member.canDelete&&<section>{live&&<button className="link" onClick={()=>commit("unpublish")} disabled={busy}>비공개로 전환</button>}<button className="link danger" disabled={busy} onClick={()=>commit("trash")}><Trash2/>휴지통으로 이동</button></section>}
   </>:<><section>
     <h2>검색 결과 미리보기</h2>
     <SearchPreview doc={doc}/>
     <Field label="SEO 제목" multi rows={2} maxLength={300} value={doc.seoTitle} update={seoTitle=>patch({seoTitle})} placeholder="기본값은 글 제목" help={doc.seoTitle.length+"자"}/>
     <Field label="검색 설명" multi rows={5} maxLength={1000} value={doc.seoDescription} update={seoDescription=>patch({seoDescription})} help={doc.seoDescription.length+"자"}/>
     <Field label="핵심 키워드" maxLength={400} value={doc.focus} update={focus=>patch({focus})}/>
     <p className="muted">검색 설명을 비워 두면 발췌를 사용합니다. 발췌가 없으면 첫 핵심 키워드가 나온 문단을 찾고, 일치하는 문단이 없으면 첫 문단을 사용합니다. 검색 서비스에서 보이는 문구는 달라질 수 있습니다.</p>
   </section>
   <DiscoverPicture key={doc.featured||0} photo={photo} selected={doc.featured} openMedia={openMedia}/></>}
 </aside>
}
