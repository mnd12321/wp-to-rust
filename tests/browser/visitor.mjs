// Replay synthetic responses only. Nothing leaves the intercepted browser.
import {iconRequest} from "./publisher-icon.mjs";
import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const input=[];
for await(const block of process.stdin)input.push(block);
const {path,resources}=JSON.parse(Buffer.concat(input).toString());
const origin="https://forms.invalid";
const browser=await chromium.launch({channel:"chrome",headless:true,args:[
  "--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND",
]});
try {
  for(const width of [360,1360]){
    const context=await browser.newContext({serviceWorkers:"block",viewport:{width,height:840}});
    const submissions={comments:[],contact:[]},errors=[];
    await context.route("**/*", async route=>{
      const req=route.request(),url=new URL(req.url());
      if(req.method()==="GET"&&[origin,"https://outside.invalid"].includes(url.origin)&&url.pathname==="/embed"){
        return route.fulfill({contentType:"text/html",body:'<iframe src="'+origin+'/contact/"></iframe>'});
      }
      if(req.method()==="GET"&&url.href==="https://slot.invalid/preview")
        return route.fulfill({contentType:"text/html",body:'<p id="slot">offline example</p>'});
      if(url.origin===origin&&req.method()==="GET"&&Object.hasOwn(resources,url.pathname)){
        const row=resources[url.pathname];
        return route.fulfill({status:row.status,headers:row.headers,body:row.text});
      }
      if(req.method()==="POST"&&url.origin===origin&&!url.search&&/^\/api\/reader\/(comments|contact)$/.test(url.pathname)){
        const kind=url.pathname.split("/").at(-1),records=submissions[kind];
        records.push({data:req.postDataJSON(),headers:await req.allHeaders()});
        if(records.length===1)return route.fulfill({status:307,headers:{location:"/must-not-replay"}});
        return route.fulfill({status:202,json:kind==="comments"?{accepted:true}:{accepted:true,rehearsal:true,sent:false}});
      }
      if(req.method()==="GET"&&url.origin!==origin&&req.resourceType()==="script")
        return route.fulfill({contentType:"text/javascript",body:""});
      if(iconRequest(req))return route.fulfill({status:204});
      if(req.method()==="GET"&&req.resourceType()==="image")
        return route.fulfill({contentType:"image/svg+xml",body:'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>'});
      errors.push("unexpected request: "+req.method()+" "+req.resourceType());
      return route.abort();
    });
    const page=await context.newPage();
    page.setDefaultTimeout(5000);
    page.on("pageerror",()=>errors.push("script failure"));
    await page.goto(origin+"/embed");
    await page.frameLocator("iframe").locator("#contact-form").waitFor();
    const blocked=page.waitForEvent("requestfailed",req=>req.url()===origin+"/contact/");
    await page.goto("https://outside.invalid/embed");
    assert.equal((await blocked).failure()?.errorText,"net::ERR_BLOCKED_BY_RESPONSE");
    const child=page.frames().find(frame=>frame.parentFrame()===page.mainFrame());
    assert.ok(child);
    assert.equal(await child.locator("#contact-form").count(),0);
    await page.goto(origin+"/contact/");
    await page.evaluate(()=>{
      const ad=document.createElement("iframe");
      ad.id="slot-preview";
      ad.src="https://slot.invalid/preview";
      document.body.append(ad);
    });
    await page.frameLocator("#slot-preview").locator("#slot").waitFor();
    const form=page.locator("#contact-form"),message=page.locator("#question");
    const note="기사 통계의 기간을 알려 주세요.";
    await page.fill("#writer","시험 독자");
    await page.fill("#reply",["visitor","example.test"].join("@"));
    await message.fill(note);
    await page.click("#contact-save");
    assert.equal(submissions.contact.length,0);
    await form.locator("[name=consent]").check();
    await page.click("#contact-save");
    await form.getByText(/응답을 확인하지 못했습니다/).waitFor();
    assert.equal(await message.inputValue(),note);
    await page.click("#contact-save");
    await form.getByText(/모의 접수.*발송되지 않았습니다/).waitFor();
    assert.equal(await message.inputValue(),"");
    assert.equal(await form.locator("[name=consent]").isChecked(),false);
    await page.goto(origin+path);
    const remark=page.locator("#reader-response"),button=page.locator("#response-form button[type=submit]");
    await remark.fill(note);
    await button.click();
    await page.getByText(/접수 결과를 확인할 수 없습니다/).waitFor();
    assert.equal(await remark.inputValue(),note);
    await button.click();
    await page.getByText(/댓글을 접수했습니다. 검토 후 공개됩니다/).waitFor();
    assert.equal(await remark.inputValue(),"");
    assert.deepEqual(errors,[]);
    for(const records of Object.values(submissions)){
      assert.equal(records.length,2);
      assert.deepEqual(records[0].data,records[1].data);
      for(const {headers,data} of records){
        assert.equal(headers.origin,origin);
        assert.equal(headers["content-type"],"application/json");
        assert.equal(headers["x-econ-reader"],"1");
        assert.equal(headers["x-econ-editor"],undefined);
        assert.equal(data.website,"");
        assert.match(data.request,/^[0-9a-f-]{36}$/);
      }
    }
    const inquiry=submissions.contact[0].data;
    assert.equal(inquiry.form,3);
    assert.match(inquiry.policy,/^[a-f0-9]{64}$/);
    assert.equal(inquiry.consent,true);
    assert.equal(inquiry.message,note);
    assert.equal(submissions.comments[0].data.content,note);
    assert.ok(submissions.comments[0].data.article>0);
    await context.close();
  }
  console.log("Reader responses replayed in Chrome at two widths. Framing policy, child slots, consent, redirect refusal, retry ID and rehearsal notices OK");
} finally {await browser.close();}
