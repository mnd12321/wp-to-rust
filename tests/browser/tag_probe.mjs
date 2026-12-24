// Networkless browser probe. Only counts cross the process boundary.
const managerOrigin="https://www.googletagmanager.com";
const counters=()=>[0,0,0,0]; // document parser, Tag Manager, Google tag, unknown

function source(initiator){
  if(initiator?.type==="parser")return 0;
  const frame=initiator?.stack?.callFrames?.find(f=>/^https?:/.test(f.url));
  if(!frame || !URL.canParse(frame.url))return 3;
  const u=new URL(frame.url);
  if(u.origin!==managerOrigin)return 3;
  return u.pathname==="/gtm.js"?1:u.pathname==="/gtag/js"?2:3;
}

export function loaderAudit({ga,gtm}){
  const managers=counters(),returnViews=counters();
  let phase=0,other=0,tags=0,tagsFromManager=0,managersAfterReturn=0,views=0,articles=0;
  function record({request,initiator}){
    const u=new URL(request.url);
    if(u.origin===managerOrigin&&["/gtm.js","/gtag/js"].includes(u.pathname)){
      const container=u.pathname==="/gtm.js";
      if(u.searchParams.get("id")!==(container?gtm:ga)){other++;return}
      const caller=source(initiator);
      if(container){
        managers[caller]++;
        if(phase===2)managersAfterReturn++;
      }else{
        tags++;
        if(caller===1)tagsFromManager++;
      }
      return;
    }
    if(!u.pathname.endsWith("/collect"))return;
    for(const line of (request.postData||"").split("\n")){
      const body=new URLSearchParams(line);
      const field=k=>body.get(k)||u.searchParams.get(k);
      const name=field("en");
      if(name!=="page_view"&&name!=="view_post")continue;
      if(field("tid")!==ga){other++;continue}
      if(name==="view_post"){articles++;continue}
      views++;
      if(phase===2)returnViews[source(initiator)]++;
    }
  }
  function result(markers,tagRequests,managerRequests,viewRequests,articleRequests){
    const pass=other===0&&markers.length===3&&markers.every(n=>n===1)&&
      managerRequests===1&&managers[0]===1&&managers.reduce((a,b)=>a+b,0)===1&&
      managersAfterReturn===0&&tags===tagRequests&&views===viewRequests&&articles===articleRequests&&
      !returnViews[0]&&!returnViews[3];
    return {pass,markers,managers,tagsFromManager,managersAfterReturn,returnViews,other};
  }
  return {record,leave(){phase=1},back(){phase=2},result};
}

// Runs before the parser in each document. Do not wrap dataLayer.push,
// event listeners or the loader. Removed script nodes still count.
export function observeManagers(){
  const seen=new WeakMap();
  let nodes=0;
  function inspect(el){
    if(el.tagName!=="SCRIPT"||!el.src||seen.get(el)===el.src)return;
    seen.set(el,el.src);
    if(!URL.canParse(el.src))return;
    const u=new URL(el.src);
    if(u.origin==="https://www.googletagmanager.com"&&u.pathname==="/gtm.js")nodes++;
  }
  new MutationObserver(changes=>{
    for(const change of changes){
      if(change.type==="attributes")inspect(change.target);
      for(const el of change.addedNodes)if(el.nodeType===1){
        inspect(el);
        for(const script of el.querySelectorAll("script[src]"))inspect(script);
      }
    }
  }).observe(document,{childList:true,subtree:true,attributes:true,attributeFilter:["src"]});
  window.__proofManagers=()=>{
    const count=event=>window.dataLayer?.filter(m=>m?.event===event).length??0;
    return [nodes,count("gtm.js"),count("gtm.load")];
  };
}
