// Sample responsive image selection and recovery against the private archive.
// No user-provided URL, production origin, third-party request or editor operation.
import assert from "node:assert/strict";
import {chromium} from "playwright-core";
assert.deepEqual(process.argv.slice(2), ["4280"]);
const site="http://127.0.0.1:4280";
const sizes=[[360,1],[390,2],[768,1],[1440,1]];
const sibling=/\.(?:png|jpe?g)\.webp$/i;
const upload="/wp-content/uploads/";
const browser=await chromium.launch({channel:"chrome",headless:true});
const trouble=new Set();
async function visit(context,path){
  const page=await context.newPage();
  const src=new URL(path,site);
  assert(src.origin===site && !src.search && !src.hash && !src.username && !src.password);
  page.on("pageerror",e=>trouble.add(e.name));
  page.setDefaultTimeout(15000);
  const result=await page.goto(src.href);
  assert(result.status()===200 && result.url()===src.href);
  assert.match(result.headers()["x-robots-tag"],/noindex/);
  assert.match(result.headers()["cache-control"],/no-store/);
  return page;
}
async function start(width,dpr,fail=false){
  const ctx=await browser.newContext({viewport:{width,height:900}, deviceScaleFactor:dpr,
    serviceWorkers:"block",locale:"ko-KR",timezoneId:"Asia/Seoul",acceptDownloads:false});
  await ctx.route("**/*",async route=>{
    const req=route.request(), u=new URL(req.url());
    if(["data:","blob:"].includes(u.protocol))return route.continue();
    if(u.origin!==site || req.method()!=="GET" ||
      !(u.pathname.startsWith(upload)||u.pathname==="/static/reader.js"||
        req.resourceType()==="document")){
        trouble.add("unexpected "+req.resourceType());
        return route.abort();
    }
    if(fail&&sibling.test(u.pathname))return route.fulfill({status:503,body:""});
    return route.continue();
  });
  return ctx;
}
async function pick(){
  const ctx=await start(390,1);
  const pages=[];
  for(const base of ["/","/page/100/","/page/450/","/page/800/","/page/1000/"]){
    const index=await visit(ctx,base);
    const stories=await index.locator("main [data-story]").evaluateAll(links=>links.map(a=>a.getAttribute("href")));
    await index.close();
    for(const href of stories.slice(0,6)){
      assert(/^\/[a-z0-9-]+\/[a-zA-Z0-9_.%-]+\/$/.test(href));
      const page=await visit(ctx,href);
      const usable=await page.locator(".copy picture > img[srcset]").count();
      await page.close();
      if(usable){
        pages.push(href);
        break;
      }
    }
    if(pages.length>=3)break;
  }
  await ctx.close();
  assert(pages.length>=2,"Too few distinct responsive examples");
  return pages;
}
async function inspect(ctx,path,fail){
  const seen=new Map(), fetched=new Set();
  const capture=req=>{
    const u=new URL(req.url()); if(u.pathname.startsWith(upload))fetched.add(u.pathname);
  };
  const status=res=>{
    const u=new URL(res.url()); if(u.pathname.startsWith(upload))seen.set(u.pathname,res);
  };
  ctx.on("request",capture);ctx.on("response",status);
  try{
    const page=await visit(ctx,path);
    const nodes=page.locator(".copy picture > img[srcset]");
    const n=await nodes.count();
    assert(n>0);
    const results=[];
    for(const node of await nodes.all()){
      await node.scrollIntoViewIfNeeded();
      const el=await node.elementHandle();
      await page.waitForFunction(({img,bad})=>img.complete && img.naturalWidth>0 &&
        Boolean(img.previousElementSibling)===!bad,{img:el,bad:fail});
      const record=await node.evaluate(async img=>{
        await img.decode();
        return {src:img.getAttribute("src"),choice:new URL(img.currentSrc).pathname,
          alt:img.getAttribute("alt"),width:img.clientWidth,height:img.clientHeight,
          naturalWidth:img.naturalWidth,naturalHeight:img.naturalHeight};
      });
      assert(record.src.startsWith(upload)&&record.choice.startsWith(upload));
      assert(record.width>0&&record.height>0&&record.alt!==null);
      assert(sibling.test(record.choice)===!fail);
      const response=seen.get(record.choice);
      assert(response?.status()===200);
      const headers=response.headers();
      assert(/^image\/(png|jpeg|webp)$/.test(headers["content-type"]));
      const bytes=Number(headers["content-length"]);
      assert(bytes>0);
      if(fail)assert(seen.get(record.choice+".webp")?.status()===503);
      else assert(!fetched.has(record.choice.slice(0,-5)),"Two versions downloaded together");
      results.push({record,bytes});
    }
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.close();
    return results;
  }finally{
    ctx.off("request",capture);ctx.off("response",status);
  }
}
try{
  const paths=await pick();
  let all=0,base=0,reduced=0;
  for(const [width,dpr] of sizes){
    const normal=await start(width,dpr), error=await start(width,dpr,true);
    for(const path of paths){
      const preferred=await inspect(normal,path,false);
      const fallback=await inspect(error,path,true);
      assert(preferred.length===fallback.length);
      for(const [i,a] of preferred.entries()){
        const b=fallback[i];
        assert(a.bytes<b.bytes);
        // Keep article contents and URL spellings out of logs.
        assert(JSON.stringify(a.record)===JSON.stringify({...b.record,choice:b.record.choice+".webp"}),"Responsive choice, size or text changed");
        base+=b.bytes;
        reduced+=a.bytes;
        all++;
      }
    }
    await normal.close(); await error.close();
  }
  assert.deepEqual([...trouble],[]);
  console.log("Articles",paths.length,"viewports",sizes.length,"comparisons",all,"baseline bytes",base,"WebP bytes",reduced,"reduction %",((base-reduced)*100/base).toFixed(1));
  console.log("No double downloads, matching responsive choices, original URLs and 503 recovery OK");
}finally{await browser.close()}
