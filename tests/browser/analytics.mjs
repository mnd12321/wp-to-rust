// Run exclusively under verify_analytics.py. Throwaway profiles, loopback
// only, synthetic content or an in-memory public reader response. Never persist raw data.
import assert from "node:assert/strict";
import { lifetime, restoredDocument } from "./tag_counts.mjs";
import { loaderAudit, observeManagers } from "./tag_probe.mjs";
import { chromium } from "playwright-core";
import { networkInterfaces } from "node:os";
import { existsSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";

assert.ok(existsSync("/.dockerenv") && process.getuid() !== 0);
assert.ok(Object.values(networkInterfaces()).flat().every(x=>x.internal));
const chunks=[];
for await (const data of process.stdin) chunks.push(data);
const input=JSON.parse(Buffer.concat(chunks));
const realHistory=Number.isInteger(input.historyRounds)&&input.historyRounds>0;
if(realHistory)assert.ok(input.full&&input.interaction&&!input.conditions&&input.historyRounds<=24);
const launch=()=>chromium.launch({headless:true,
  ...(realHistory ? {channel:"chromium",ignoreDefaultArgs:["--disable-back-forward-cache"]} : {}),
  args:[
  "--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND",
]});
function onlyManager(html){
  return html.replace(/<script[^>]*src="https:\/\/www\.googletagmanager\.com\/gtag\/js[^>]*><\/script>/g,"")
    .replace(/gtag\('js',new Date\(\)\);gtag\('config','[^']+'\);/g,"");
}
const conditions=["no-gtm","no-google","denied","granted","pending","slow","restored"];
async function inspect(browser,name,order,mode){
  const context=await browser.newContext({serviceWorkers:"block",locale:"ko-KR"});
  try{
    const interactions=["mobile","wide"].includes(mode);
    const events=Array(7).fill(0);
    const page=await context.newPage();
    if(interactions)await page.setViewportSize({width:mode==="mobile"?390:1440,height:860});
    const numbers=[0,0,0,0,0,0,0];
    page.on("pageerror",()=>numbers[6]++);
    const full=input.full;
    const origin="https://econmingle.com"+(name==="home"?"/":(full?.path||"/economy/synthetic-feed-check/"));
    const loaded={ads:0,taboola:0,push:0,js:0,author:0,location:0};
    let tags=input[name];
    if(mode==="legacy")tags=tags.replace("'send_to':'"+input.ga+"',","");
    if(mode==="single")tags=onlyManager(tags);
    const condition=conditions.includes(order);
    const silent=order==="no-google"||(mode==="single"&&order==="no-gtm");
    const denied=order==="denied"||order==="pending";
    if(denied||order==="granted"){
      // A separate simulated consent signal in a fresh, networkless context.
      // Never assume that the publisher or a real visitor made this choice.
      await context.addInitScript(({denied,pending})=>{
        const value=denied?"denied":"granted";
        window.dataLayer=[];
        function signal(){window.dataLayer.push(arguments)}
        signal("consent","default",{
          ad_storage:value,analytics_storage:value,ad_user_data:value,ad_personalization:value,
          ...(pending?{wait_for_update:15000}:{}),
        });
      },{denied,pending:order==="pending"});
    }
    // The article event runs at the end of the document, after the related links.
    const point=tags.lastIndexOf("<script>window._taboola.push({flush:true})");
    if(name==="article")assert(point>0);
    const end=point>=0?tags.slice(point):"";
    if(end)tags=tags.slice(0,point);
    const historyCheck=order==="history";
    const audit=(historyCheck||order==="restored")?loaderAudit(input):null;
    let markers;
    if(audit){
      const cdp=await context.newCDPSession(page);
      await cdp.send("Network.enable");
      cdp.on("Network.requestWillBeSent",audit.record);
      await context.addInitScript(observeManagers);
    }
    const away=new URL("/proof-navigation-only/",origin).href;
    let arrivals=0;
    if(historyCheck){
      assert.ok(full && origin!==away);
      await context.addInitScript(()=>{
        window.__proofHistory=[];
        for(const name of ["pagehide","pageshow"]){
          addEventListener(name,e=>window.__proofHistory.push([name,e.isTrusted,e.persisted]));
        }
      });
    }
    let navigated=false;
    await context.route("**/*",async route=>{
      const req=route.request();
      const u=new URL(req.url());
      if(historyCheck && req.isNavigationRequest() && req.url()===away){
        return route.fulfill({contentType:"text/html",body:"<!doctype html><title>Temporary destination</title>"});
      }
      if(req.isNavigationRequest()&&req.url()===origin)arrivals++;
      if(req.isNavigationRequest()&&req.url()===origin&&!navigated){
        navigated=true;
        if(full)return route.fulfill({headers:full.policies[name],body:mode==="single"?onlyManager(full[name]):full[name]});
        return route.fulfill({contentType:"text/html",body:
          '<!doctype html><meta charset="utf-8"><title>가상 방문</title><script>window._taboola=[]</script>'+tags+
          (interactions? `<style>${input.interaction.css}</style><script defer src="/static/reader.js"></script>
          <main style="padding-top:2400px"><section style="height:210px" id="comments"><button id="ssb-share-btn"><svg width="18" height="18"><rect width="18" height="18"/></svg>공유</button></section>
          <aside data-related="true" class="bottom-rel-content-wrap" style="height:210px"><a class="card rail" href="/economy/next-fixture/"><span>추천 기사</span></a></aside></main>`:"<main>시험 페이지</main>")+end});
      }
      if(full && req.resourceType()==="script"){
        const ads="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client="+full.client;
        const taboola="https://cdn.taboola.com/libtrc/"+full.publisher+"/loader.js";
        const push="https://cdn.taboola.com/webpush/publishers/"+full.push+"/taboola-push-sdk.js";
        if(u.href===ads)loaded.ads++;
        if(u.href===taboola)loaded.taboola++;
        if(u.href===push)loaded.push++;
        if([ads,taboola,push].includes(u.href))
          return route.fulfill({contentType:"application/javascript",body:"",headers:{"access-control-allow-origin":"*"}});
      }
      if((interactions||full) && u.href==="https://econmingle.com/static/reader.js"){
        loaded.js++;
        if(order==="late-reader")await delay(800);
        return route.fulfill({contentType:"application/javascript",body:input.interaction.js});
      }
      if(u.hostname==="www.googletagmanager.com" && req.resourceType()==="script"){
        if(u.pathname==="/gtm.js"&&u.searchParams.get("id")===input.gtm){
          numbers[1]++;
          if(order==="no-gtm"||order==="no-google")return route.abort("failed");
          if(order==="slow")await delay(1100);
          if(order==="ga-first")await delay(220);
          return route.fulfill({contentType:"application/javascript",body:input.bootstrap});
        }
        if(u.pathname==="/gtag/js"&&u.searchParams.get("id")===input.ga){
          numbers[0]++;
          if(order==="no-google")return route.abort("failed");
          if(order==="slow")await delay(950);
          if(order==="manager-first")await delay(220);
          return route.fulfill({contentType:"application/javascript",body:input.analytics});
        }
        numbers[2]++;
      }
      if(/\/collect$/.test(u.pathname)){
        const lines=(req.postData()||"").split("\n");
        for(const line of lines){
          const p=new URLSearchParams(line);
          const get=k=>p.get(k)||u.searchParams.get(k);
          if(get("tid")!==input.ga||!get("en"))continue;
          const event=get("en");
          if(full&&event==="view_post"&&get("ep.author_name")===full.author) loaded.author++;
          if(full&&event==="page_view"&&get("dl")===origin) loaded.location++;
          if(interactions){
            const i=input.interaction.events.indexOf(event);
            if(i>=0)events[i]++;
          }
          numbers[event==="page_view"?3:event==="view_post"?4:5]++;
        }
      }
      return route.fulfill({status:204,headers:{"access-control-allow-origin":new URL(origin).origin}});
    });
    await page.goto(origin,{waitUntil:"load",timeout:8000});
    if(interactions){
      await page.locator("#comments").scrollIntoViewIfNeeded();
      await delay(600);
      if(full){
        await page.locator("#ssb-share-btn").click({timeout:3000});
        const rail=page.locator("aside[data-related] a.card.rail").first();
        // Read through the rail before returning to the first link. The
        // visibility rule observes the whole set of recommendations.
        await page.locator("aside[data-related]").evaluate(el=>el.scrollIntoView({block:"center",behavior:"instant"}));
        await delay(600);
        await rail.evaluate(el=>el.addEventListener("click",ev=>ev.preventDefault(),{once:true}));
        await rail.click({timeout:3000});
      }else{
        await page.locator("#ssb-share-btn svg").click({timeout:3000});
        await page.locator("aside a span").click({timeout:3000,noWaitAfter:true});
      }
    }
    // Allow GA's batching timer to flush, then simulate leaving the page.
    await delay(2600);
    if(full){
      const tagsOK=await page.evaluate(({article,client,slot})=>{
        const ad=document.querySelectorAll("ins.adsbygoogle");
        const queue=window._taboola;
        if(!Array.isArray(queue)||queue[0]?.article!=="auto"||queue.at(-1)?.flush!==true)return false;
        if(!article)return !ad.length&&queue.length===2;
        return ad.length===1 && ad[0].dataset.adClient===client && ad[0].dataset.adSlot===slot &&
          window.adsbygoogle?.length===1 && queue.length===3 && queue[1].container==="taboola-below-article-thumbnails" &&
          queue[1].placement==="Below Article Thumbnails" && queue[1].target_type==="mix" &&
          queue[1].mode==="alternating-thumbnails-a" && document.querySelectorAll("#"+queue[1].container).length===1;
      },{article:name==="article",client:full.client,slot:full.slot});
      if(!tagsOK)numbers[6]++;
    }
    const counts=()=>({
      views:numbers[3],articles:numbers[4],
      locations:full?loaded.location:numbers[3],authors:full?loaded.author:numbers[4],
    });
    let beforeShow=null;
    audit?.leave();
    if(order==="restored"){
      await page.evaluate(()=>window.dispatchEvent(new PageTransitionEvent("pagehide",{persisted:true})));
      await delay(400);
      beforeShow=counts();
      audit.back();
      await page.evaluate(()=>window.dispatchEvent(new PageTransitionEvent("pageshow",{persisted:true})));
      await delay(800);
    }
    let genuine=false;
    if(historyCheck){
      const start=await page.evaluate(()=>performance.timeOrigin);
      await page.goto(away,{waitUntil:"load",timeout:8000});
      await delay(800);
      beforeShow=counts();
      audit.back();
      await page.evaluate(()=>{setTimeout(()=>history.back(),0)});
      await page.waitForURL(origin,{waitUntil:"commit",timeout:8000});
      await delay(2800);
      const [end,eventsSeen]=await page.evaluate(()=>[performance.timeOrigin,window.__proofHistory]);
      genuine=restoredDocument(start,end,arrivals,eventsSeen);
      markers=await page.evaluate(()=>window.__proofManagers());
      await page.goto(away,{waitUntil:"load",timeout:8000});
      await delay(800);
    }else{
      await page.evaluate(()=>window.dispatchEvent(new Event("pagehide")));
      await delay(400);
    }
    const attributed=!silent && order!=="pending";
    const returned=lifetime(name==="article",attributed,counts(),beforeShow);
    if(audit){
      markers ??= await page.evaluate(()=>window.__proofManagers());
      const proof=audit.result(markers,numbers[0],numbers[1],numbers[3],numbers[4]);
      console.error("probe",name,...proof.markers,...proof.managers,proof.tagsFromManager,
        proof.managersAfterReturn,...proof.returnViews,proof.other);
      if(!proof.pass||proof.returnViews.reduce((a,b)=>a+b,0)!==returned)numbers[6]++;
    }
    if(returned<0||full&&["ads","taboola","push","js"].some(key=>loaded[key]!==1))numbers[6]++;
    if(historyCheck){
      console.log(name,order,mode,...numbers,Number(genuine),Number(returned===1));
      return genuine && numbers[1]===1 && numbers[2]===0 && numbers[6]===0;
    }
    if(interactions){
      console.log(mode,order,...events,numbers[3],numbers[4],numbers[6]);
      return events[0]>0&&events[1]===0&&events[2]===0&&events[3]===Number(mode==="mobile")&&events[4]===Number(mode==="mobile")&&events[5]===1&&events[6]===1&&numbers[3]===1&&numbers[4]===1&&numbers[6]===0;
    }
    if(condition){
      const stored=(await context.cookies(origin)).some(c=>/^_ga(_|$)/.test(c.name));
      console.log(name,order,mode,...numbers,Number(stored),Number(returned===1));
      return numbers[1]===1&&numbers[2]===0&&numbers[3]===Number(attributed)+Number(returned===1)&&
        numbers[4]===Number(attributed&&name==="article")&&numbers[6]===0&&
        (!denied&&!silent||!stored)&&(!silent||numbers[5]===0)&&
        (order!=="granted"||stored);
    }
    console.log(name,order,mode,...numbers);
    return numbers[1]===1&&numbers[2]===0&&numbers[3]===1&&numbers[4]===Number(name==="article")&&numbers[6]===0;
  }finally{
    // Returning to a frozen page can block per-context teardown. A history
    // pair lives in its own browser, which is closed with both contexts.
    if(!realHistory)await context.close();
  }
}
let ok=true;
let browser;
try{
  const tasks=[];
  if(realHistory){
    for(let i=0;i<input.historyRounds;i++){
      for(const name of ["article","home"])tasks.push([name,"history","candidate"]);
    }
  }else for(const name of ["article","home"]){
    for(const mode of input.compare?["candidate","legacy","single"]:["candidate"]){
      for(const order of ["normal","ga-first","manager-first"])tasks.push([name,order,mode]);
    }
  }
  if(input.interaction&&!realHistory){
    for(const size of ["mobile","wide"]){
      for(const order of ["normal","ga-first","manager-first","late-reader"]) tasks.push(["article",order,size]);
    }
  }
  if(input.conditions){
    for(const name of ["article","home"]){
      for(const order of conditions)tasks.push([name,order,"candidate"]);
      tasks.push([name,"no-gtm","single"]);
      for(let i=0;i<input.additionalReturns;i++)tasks.push([name,"restored","candidate"]);
    }
  }
  for(let i=0;i<tasks.length;i+=2){
    browser ??= await launch();
    const passing=await Promise.all(tasks.slice(i,i+2).map(t=>inspect(browser,...t)));
    if(realHistory){
      await browser.close();
      browser=null;
    }
    if(passing.some((pass,j)=>!pass && (input.conditions||["candidate","mobile","wide"].includes(tasks[i+j][2]))))ok=false;
  }
}finally{await browser?.close()}
if(!ok)process.exitCode=1;
