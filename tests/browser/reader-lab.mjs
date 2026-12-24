// Isolated cold-page lab. These timings describe one browser and the private
// tunnel. A single menu interaction measures first input, not field INP.
import assert from "node:assert/strict";
import {chromium} from "playwright-core";
import {assemble,cls,outcome} from "./lab-metrics.mjs";

const site="http://127.0.0.1:4280";
const viewports=[[360,800,2],[390,844,2],[768,1024,1],[1440,900,1]];
const smoke=process.argv[2]==="--sample";
assert(process.argv.length===(smoke?3:2) && !process.stdin.isTTY);
const rounds=smoke?1:3;

async function measure(browser,path,[width,height,dpr]) {
  const ctx=await browser.newContext({
    viewport:{width,height},deviceScaleFactor:dpr,serviceWorkers:"block",acceptDownloads:false,
    locale:"ko-KR",timezoneId:"Asia/Seoul"
  });
  try {
    let failures=0;
    const target=site+path;
    await ctx.route("**/*",route=>{
      const req=route.request(),u=new URL(req.url());
      if(u.protocol==="data:")return route.continue();
      if(u.origin===site && !u.username && !u.password && req.method()==="GET" &&
         (u.href===target || u.pathname.startsWith("/wp-content/uploads/") ||
          u.pathname==="/static/reader.js" || u.pathname==="/favicon.ico"))return route.continue();
      failures++;
      return route.abort();
    });
    const page=await ctx.newPage();
    page.on("pageerror",()=>failures++);
    page.on("response",res=>{if(res.status()>=400)failures++});
    page.setDefaultTimeout(16000);
    await page.addInitScript(()=>{
      const m=window.lab={shifts:[],inputs:[],lcp:0};
      const watch=(type,fn,extra={})=>{
        if(!PerformanceObserver.supportedEntryTypes.includes(type))throw Error("Missing observer");
        new PerformanceObserver(list=>list.getEntries().forEach(fn)).observe({type,buffered:true,...extra});
      };
      watch("layout-shift",e=>m.shifts.push({startTime:e.startTime,value:e.value,hadRecentInput:e.hadRecentInput}));
      watch("largest-contentful-paint",e=>{m.lcp=e.startTime});
      watch("first-input",e=>{m.first=e.duration});
      watch("event",e=>{if(e.interactionId)m.inputs.push(e.duration)},{durationThreshold:16});
    });
    const res=await page.goto(target,{waitUntil:"load"});
    assert(res.status()===200 && res.url()===target && !res.request().redirectedFrom());
    assert.match(res.headers()["x-robots-tag"],/noindex/);
    assert.match(res.headers()["cache-control"],/no-store/);
    await page.waitForFunction(()=>window.lab.lcp>0);
    await page.evaluate(async()=>{
      await document.fonts.ready;
      const visible=[...document.images].filter(node=>{
        const box=node.getBoundingClientRect();
        return box.width>0 && box.bottom>0 && box.top<innerHeight;
      });
      await Promise.all(visible.map(node=>node.decode()));
      await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
    });
    // Keep each pre-interaction observation window open consistently once painted.
    await page.waitForTimeout(400);
    const observed=await page.evaluate(()=>{
      const nav=performance.getEntriesByType("navigation")[0];
      const resources=performance.getEntriesByType("resource");
      return {
        ttfb:nav.responseStart,lcp:window.lab.lcp,shifts:window.lab.shifts,
        overflow:document.documentElement.scrollWidth-innerWidth,
        bytes:nav.transferSize+resources.reduce((n,item)=>n+item.transferSize,0),
        images:resources.filter(item=>item.initiatorType==="img").length
      };
    });
    assert.equal(observed.overflow,0);
    assert(observed.images>0);
    // Use a genuine Playwright click so Event Timing can associate an input ID.
    await page.locator("details.browse summary").click();
    await page.locator("details.browse[open] .topics").waitFor({state:"visible"});
    await page.waitForFunction(()=>Number.isFinite(window.lab.first));
    await page.waitForTimeout(200);
    const input=await page.evaluate(()=>Math.max(window.lab.first,...window.lab.inputs));
    assert.equal(failures,0);
    return {...observed,input,cls:cls(observed.shifts)};
  } finally {
    await ctx.close();
  }
}

async function main() {
  let raw="";
  for await(const chunk of process.stdin) {
    raw+=chunk;
    assert(raw.length<40000);
  }
  const cases=assemble(JSON.parse(raw));
  const browser=await chromium.launch({channel:"chrome",headless:true});
  let passed=true;
  try {
    const panels=smoke?[viewports[0],viewports[3]]:viewports;
    const runs=smoke?[cases[0],cases[2],cases.at(-1)]:cases;
    for(const pane of panels) {
      const rows=[];
      for(let round=0;round<rounds;round++) {
        for(const [index,[kind,path]] of runs.entries()) {
          try {
            const row=await measure(browser,path,pane);
            rows.push(row);
            if(!outcome([row]).passed)console.log("Outlier",pane[0],kind,index,round,JSON.stringify(outcome([row])));
          } catch {
            throw Error("Browser sample stopped at "+[pane[0],kind,index,round].join(" "));
          }
        }
      }
      assert.equal(rows.length,rounds*runs.length);
      const group=outcome(rows);
      console.log("Cold page p75",pane[0],JSON.stringify(group));
      passed=passed&&group.passed;
    }
  }finally {
    await browser.close();
  }
  if(!passed)throw Error("Local lab latency or shift threshold exceeded");
}

main().catch(err=>{
  console.error(/^Browser sample stopped at |^Local lab latency/.test(err.message)?err.message:"Invalid fixture or local browser configuration");
  process.exitCode=1;
});
