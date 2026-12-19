// Helpers for the write-enabled browser suite. All writes target a disposable project.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
const axe = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
const origin = "http://127.0.0.1:4281";
export async function studio(test) {
  assert.equal(process.env.ECON_INTEGRATION_TEST, "disposable");
  assert.match(process.env.ECON_TEST_RUN || "", /^[0-9]+$/);
  assert.equal(process.env.ECON_LOOP_PORT, "4281");
  const compose = fileURLToPath(new URL("../../site/ops/compose.sh", import.meta.url));
  assert.equal(execFileSync(compose, ["port","gateway","4280"], { encoding:"utf8" }).trim(),"127.0.0.1:4281");
  const browser = await chromium.launch({channel:"chrome", headless:true});
  const issues = new Set();
  try {
    const context = await browser.newContext({
      baseURL:origin, locale:"ko-KR", timezoneId:"Asia/Seoul", serviceWorkers:"block",
      viewport:{width:1366,height:930}
    });
    let writes=0;
    let fail=0,mediaRefresh;
    const holdLibrary=()=>{
      let release;
      mediaRefresh=new Promise(resolve=>{release=resolve});
      return ()=>{mediaRefresh=null;release()};
    };
    await context.route("**/*", async route=>{
      const request=route.request();
      const url=new URL(request.url());
      if(["data:","blob:"].includes(url.protocol))return route.continue();
      if(url.origin!==origin){
        issues.add("External request");
        return route.abort();
      }
      if(url.pathname==="/api/media"&&request.method()==="GET"&&mediaRefresh)await mediaRefresh;
      if(url.pathname==="/api/media"&&request.method()==="POST"){
        writes++;
        if(fail===writes) return route.fulfill({status:503,json:{error:"일시적인 저장 오류"}});
      }
      return route.continue();
    });
    await context.addInitScript({path:axe});
    context.on("page",page=>{
      page.on("pageerror",e=>issues.add(e.name+" "+e.message.slice(0,90)));
      page.setDefaultTimeout(7000);
    });
    const page=await context.newPage();
    const audit=async (where)=>{
      const findings=await page.evaluate(async()=>{
        const report=await window.axe.run(document,{runOnly:["wcag2a","wcag2aa","wcag21a","wcag21aa","best-practice"]});
        return report.violations.map(rule=>({
          id:rule.id,count:rule.nodes.length,
          target:rule.nodes[0].target[0],
          help:rule.nodes[0].failureSummary.split("\n").at(-1).trim().slice(0,128)
        }));
      });
      for(const f of findings){
        console.log(where, f.id, f.count, f.target, f.help);
        issues.add(f.id);
      }
    };
    const width=async (width)=>{
      await page.setViewportSize({width,height:870});
      const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth);
      assert.equal(overflow,0,"overflow at "+width);
    };
    const json=async path=>page.evaluate(async path=>{
      if(!path.startsWith("/api/"))throw Error("API only");
      const res=await fetch(path,{redirect:"error"});
      if(!res.ok)throw Error("API read failed");
      return res.json();
    },path);
    await test({page,context,json,audit,width,issues,holdLibrary,uploads:()=>writes,failNth:n=>{fail=writes+n}});
    assert.deepEqual([...issues],[]);
  }finally{await browser.close()}
}
export async function fixtures(page,total=6){
  const data=await page.evaluate(n=>{
    const canvas=document.createElement("canvas");
    canvas.width=1200;
    canvas.height=630;
    const g=canvas.getContext("2d");
    return Array.from({length:n},(_,i)=>{
      g.fillStyle="hsl("+i*42+",45%,40%)";
      g.fillRect(0,0,1200,630);
      g.fillStyle="#fff";
      g.font="bold 86px sans-serif";
      g.fillText("테스트 "+(i+1),75,500);
      return canvas.toDataURL("image/png").split(",")[1];
    });
  },total);
  return data.map((value,i)=>({name:"서울 사진 "+(i+1)+".png",mimeType:"image/png",buffer:Buffer.from(value,"base64")}));
}
