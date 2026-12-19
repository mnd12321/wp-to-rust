// The test receives HTML through a pipe. There are no real requests to the publisher,
// measurement endpoints, ad networks, push service, AMP CDN or search engines.
import { chromium } from "playwright-core";
import { policy, observe, interactions } from "./policy.mjs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { readFile } from "node:fs/promises";
import {iconRequest} from "./publisher-icon.mjs";
import assert from "node:assert/strict";
const require = createRequire(new URL("../amp/package.json", import.meta.url));
const validator = require("amphtml-validator");
const amp = await validator.getInstance(fileURLToPath(new URL("../../.local/dev/ampvalidator.js", import.meta.url)));
const reader=(await Promise.all(["reader","replies"].map(i=>readFile(new URL("../../site/src/"+i+".js",import.meta.url),"utf8")))).join("\n");
const chunks=[];
for await (const block of process.stdin) chunks.push(block);
const proof=JSON.parse(Buffer.concat(chunks).toString());
for (const type of ["amp","ampHome","ampAuthor","ampTag"]) {
const result=amp.validateString(proof[type]);
if(result.status!=="PASS"){
  console.error(type,result.errors.slice(0,8).map(({code,line,col})=>({code,line,col})));
  process.exit(1);
}
}
console.log("Article, home, author and tag AMP validated offline");
const browser=await chromium.launch({channel:"chrome",headless:true,args:[
  "--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND",
]});
try {
  let checks=0;
  for (const width of [320,390,1360]) {
    for (const name of ["article","home","category","tag","search","author"]) {
      const article=name==="article";
      const site="https://proof.invalid";
      const context=await browser.newContext({viewport:{width,height:910},serviceWorkers:"block",locale:"ko-KR"});
      const calls=[],errors=[],reports=[];
      const headers={"Content-Security-Policy-Report-Only":policy(proof[name],article)};
      await context.addInitScript(observe);
      await context.route("**/*",async route=>{
        const request=route.request();
        const url=new URL(request.url());
        if(url.origin===site&&url.pathname==="/__local-csp-reports"){
          reports.push("policy violation");
          return route.fulfill({status:204,body:""});
        }
        if (url.origin===site&&request.isNavigationRequest()&&url.pathname==="/") {
          return route.fulfill({status:200,contentType:"text/html; charset=utf-8",headers,body:proof[name]});
        }
        if (url.origin===site&&url.pathname==="/static/reader.js")
          return route.fulfill({status:200,contentType:"application/javascript",body:reader});
        if(iconRequest(request))return route.fulfill({status:204});
        if(request.resourceType()==="image")
          return route.fulfill({contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'});
        const key=url.hostname+url.pathname;
        const id=key==="www.googletagmanager.com/gtm.js"?"gtm":
          key==="www.googletagmanager.com/gtag/js"?"ga":
          key==="pagead2.googlesyndication.com/pagead/js/adsbygoogle.js"?"ads":
          /^cdn\.taboola\.com\/libtrc\/[\w-]+\/loader\.js$/.test(key)?"taboola":
          /^cdn\.taboola\.com\/webpush\/publishers\/\d+\/taboola-push-sdk\.js$/.test(key)?"push":null;
        if(id && request.resourceType()==="script"){
          calls.push(id);
          return route.fulfill({status:200,contentType:"application/javascript",body:"/* local inert replacement */"});
        }
        errors.push("unexpected resource");
        return route.abort();
      });
      const page=await context.newPage();
      page.on("pageerror",()=>errors.push("script error"));
      await page.goto(site+"/",{waitUntil:"load",timeout:5000});
      assert.deepEqual(errors,[]);
      assert.deepEqual(calls.sort(),["ads","ga","gtm","push","taboola"]);
      const counts=await page.evaluate(()=>{
        const data=window.dataLayer;
        const taboola=window._taboola;
        const views=data.filter(e=>e[0]==="event"&&e[1]==="view_post");
        const tab=taboola.find(e=>e.container);
        const first=[...document.querySelectorAll(".copy>p")].find(p=>p.textContent.trim());
        return {
          config:data.filter(e=>e[0]==="config"&&e[2]?.send_page_view!==false).length,
          page:data.filter(e=>e[1]==="page_view").length,
          gtm:data.filter(e=>e.event==="gtm.js").length,
          author:views.length===1 && views[0][2].send_to===data.find(item=>item[0]==="config")[1] && views[0][2].author_name===document.querySelector(".by b").textContent,
          views:views.length,ads:window.adsbygoogle?.length||0,
          placement:first?.nextElementSibling?.matches(".ad-slot")||false,
          tab:taboola.filter(e=>e.container).length,
          linked:Boolean(tab&&document.getElementById(tab.container)&&tab.placement==="Below Article Thumbnails"&&tab.mode==="alternating-thumbnails-a"&&tab.target_type==="mix"),
          flush:taboola.filter(e=>e.flush).length,
          last:taboola.at(-1).flush===true,
          fits:document.documentElement.scrollWidth<=window.innerWidth+1,
          privateNav:document.querySelectorAll('a[href^="/desk"],.private').length,
        };
      });
      assert.deepEqual(counts,{
        config:1,page:0,gtm:1,author:article,views:Number(article),ads:Number(article),
        placement:article,tab:Number(article),linked:article,flush:1,last:true,fits:true,privateNav:0,
      },name+" "+width);
      await interactions(page,article,width);
      assert.deepEqual(reports,[]);
      assert.deepEqual(errors,[]);
      assert.deepEqual(await page.evaluate(()=>window.localAudit.warnings),[]);
      if(width===320&&name==="home") {
        // Positive control. An unlisted harmless assignment runs in report-only mode
        // and must produce a local violation.
        await page.addScriptTag({content:"window.localReportProbe = true"});
        await page.waitForFunction(()=>window.localReportProbe&&window.localAudit.warnings.includes("script-src-elem"),null,{timeout:4000});
      }
      checks++;
      await context.close();
    }
  }
  console.log(checks,"Chrome page and width cases, mobile events, sharing and CSP reports OK. All external scripts stubbed. No outbound activity.");
} finally {
  await browser.close();
}
