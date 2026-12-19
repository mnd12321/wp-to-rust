// Progressive enhancement. Pagination and published replies work without this file.
(() => {
  const area = document.getElementById("comments");
  if (!area) return;
  const form = document.getElementById("response-form");
  const notice = document.getElementById("response-status") || document.getElementById("feedback");
  const article = Number(area.dataset.article);
  const list = document.getElementById("thread-list");
  const order = document.getElementById("thread-order");
  const more = document.getElementById("thread-more");
  const pages = area.querySelector(".thread-pages");
  const address = new URL(location.pathname.replace(/comment-page-\d+\/$/, ""), location.origin).href;
  document.getElementById("ssb-share-btn").addEventListener("click", async () => {
    try {
      if (navigator.share) await navigator.share({title:document.querySelector("h1").textContent, url:address});
      else {
        await navigator.clipboard.writeText(address);
        notice.textContent="기사 링크를 복사했습니다.";
      }
    } catch (e) { if (e.name!=="AbortError") notice.textContent="주소창의 링크를 복사해 주세요."; }
  });
  function append(parent,tag,text,className) {
    const child=document.createElement(tag);
    if(text!=null)child.textContent=text;
    if(className)child.className=className;
    parent.append(child);
    return child;
  }
  if (order) {
    const original=Array.from(list.childNodes);
    let offset=0;
    async function latest(reset) {
      if (order.disabled) return;
      more.disabled=order.disabled=true;
      try {
        const result=await fetch("/api/reader/comments?article="+article+"&offset="+(reset?0:offset),{cache:"no-store"});
        if (!result.ok) throw Error();
        const data=await result.json();
        if(reset){list.replaceChildren();offset=0;}
        order.setAttribute("aria-pressed","true");
        order.textContent="기본순으로 보기";
        if(pages)pages.hidden=true;
        function children(node,parent) {
          for(const row of data.items.filter(r=>r.parent===parent)) {
            if(!parent)offset++;
            if(document.getElementById("comment-"+row.id)) continue;
            const li=append(node,"li",null,"response");
            li.id="comment-"+row.id;
            li.setAttribute("itemscope","");
            li.setAttribute("itemtype","https://schema.org/Comment");
            if(parent)li.setAttribute("itemprop","comment");
            const header=append(li,"div",null,"response-by");
            const identity=append(header,"span");
            identity.setAttribute("itemprop","author");
            identity.setAttribute("itemscope","");
            identity.setAttribute("itemtype","https://schema.org/Person");
            append(identity,"strong",row.author).setAttribute("itemprop","name");
            const a=append(header,"a");
            a.href="#"+li.id;
            const time=append(a,"time",row.date);
            time.setAttribute("itemprop","datePublished");
            time.dateTime=row.posted;
            append(li,"p",row.content).setAttribute("itemprop","text");
            if(form&&row.depth<3){
              const reply=append(li,"button","답글","respond");
              reply.type="button";
              reply.dataset.parent=row.id;
            }
            if(data.items.some(r=>r.parent===row.id))children(append(li,"ol"),row.id);
          }
        }
        children(list,0);
        more.hidden=!data.more;
      } catch {notice.textContent="댓글을 불러오지 못했습니다. 다시 시도해 주세요.";}
      finally{more.disabled=order.disabled=false;}
    }
    order.addEventListener("click",()=>{
      if(order.getAttribute("aria-pressed")==="false") return latest(true);
      order.setAttribute("aria-pressed","false");
      order.textContent="최신순으로 보기";
      list.replaceChildren(...original);
      if(pages)pages.hidden=false;
      more.hidden=true;
    });
    more.addEventListener("click",()=>latest(false));
  }
  if(!form)return;
  const input=document.getElementById("reader-response");
  const label=form.querySelector(".reply-to");
  const button=form.querySelector("button[type=submit]");
  const meter=document.getElementById("byte-meter");
  let parent=0, flight=false, prior, receipt;
  const measure=()=>{
    const size=new TextEncoder().encode(input.value.trim()).length;
    meter.textContent=size+" / 300B";
    input.setCustomValidity(size>300?"300바이트 이하로 줄여 주세요.":"");
    button.disabled=flight||size>300||!size;
  };
  function respond(id,by) {
    if(flight)return;
    parent=id;
    label.hidden=!id;
    label.querySelector("span").textContent=id?by+" 님에게 답글":"";
    input.focus();
  }
  label.querySelector("button").addEventListener("click",()=>respond(0,""));
  list?.addEventListener("click", ev=>{
    const control=ev.target.closest("button[data-parent]");
    if(control)respond(Number(control.dataset.parent),control.closest("li").querySelector("strong").textContent);
  });
  input.addEventListener("input",measure);
  measure();
  form.addEventListener("submit",async ev=>{
    ev.preventDefault();
    if(flight || !input.reportValidity())return;
    flight=true;input.readOnly=true;measure();
    const payload={article,parent,content:input.value,website:form.elements.website.value};
    const signature=JSON.stringify(payload);
    try {
      if(signature!==prior){receipt=crypto.randomUUID();prior=signature;}
      const response=await fetch("/api/reader/comments",{method:"POST",mode:"same-origin",redirect:"error",headers:{"Content-Type":"application/json","X-Econ-Reader":"1"},
        body:JSON.stringify({...payload,request:receipt})});
      const result=await response.json();
      if(!response.ok||!result.accepted){
        notice.textContent=result.error||"등록하지 못했습니다. 내용을 확인해 주세요.";
        return;
      }
      input.value="";parent=0;label.hidden=true;prior=null;
      notice.textContent="댓글을 접수했습니다. 검토 후 공개됩니다.";
    } catch { notice.textContent="접수 결과를 확인할 수 없습니다. 같은 내용으로 다시 시도해 주세요."; }
    finally { flight=false;input.readOnly=false;measure(); }
  });
})();
