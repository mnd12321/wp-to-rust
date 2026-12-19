// Browser regression test for a populated, loopback-only development instance.
import assert from "node:assert/strict";
import { chromium } from "playwright-core";
import { createRequire } from "node:module";

const port = Number(process.argv[2]);
if (![4280,4281].includes(port)) throw Error("Choose an isolated loopback site");
const origin = "http://127.0.0.1:" + port;
const browser = await chromium.launch({channel:"chrome",headless:true});
const axe = createRequire(import.meta.url).resolve("axe-core/axe.min.js");
let audited=0, checks=0, worstShift=0;
const errors=[];
try {
  const context = await browser.newContext({locale:"ko-KR",timezoneId:"Asia/Seoul",serviceWorkers:"block"});
  await context.route("**/*", route => {
    const u=new URL(route.request().url());
    if (u.origin===origin || ["data:","blob:"].includes(u.protocol)) return route.continue();
    errors.push("Unexpected nonlocal request");
    return route.abort();
  });
  const page=await context.newPage();
  page.setDefaultTimeout(8000);
  await page.addInitScript({path:axe});
  await page.addInitScript(()=>{
    window.shift=0;
    new PerformanceObserver(list => {
      for(const item of list.getEntries())if(!item.hadRecentInput)window.shift+=item.value;
    }).observe({type:'layout-shift',buffered:true});
    Object.defineProperty(navigator,"clipboard",{value:{async writeText(text){window.testCopy=text}}});
    window.print=()=>{window.testPrint=true};
  });
  page.on("pageerror", err=>errors.push(err.name));
  page.on("response", r=>{if(r.status()>=400&&r.request().resourceType()!=="document")errors.push("HTTP "+r.status())});
  const visit=async (path,expected=200) => {
    const url=new URL(path,origin);
    assert.equal(url.origin,origin);
    const res=await page.goto(url.href,{waitUntil:"load"});
    assert.equal(res.status(),expected);
    assert.match(res.headers()["x-robots-tag"],/noindex/);
    await page.evaluate(async()=>{
      await document.fonts.ready;
      const pics=Array.from(document.images);
      for(const img of pics) img.loading="eager";
      await Promise.all(pics.map(i=>i.decode()));
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    });
    const info=await page.evaluate(()=>({
      overflow:document.documentElement.scrollWidth-window.innerWidth,
      bad:[...document.images].filter(img=>!img.naturalWidth||!img.hasAttribute("alt")||!img.width||!img.height).length,
      headings:document.querySelectorAll("h1").length,shift:window.shift,
    }));
    assert.equal(info.overflow,0);
    assert.equal(info.bad,0);
    assert.equal(info.headings,1);
    assert(info.shift<=0.1);
    worstShift=Math.max(worstShift,info.shift);
    checks++;
  };
  const audit=async()=>{
    const issues=await page.evaluate(async()=>{
      const report=await window.axe.run(document,{runOnly:["wcag2a","wcag2aa","wcag21a","wcag21aa","best-practice"]});
      return report.violations.map(v=>({id:v.id,impact:v.impact,count:v.nodes.length,target:v.nodes[0].target[0]}));
    });
    for(const issue of issues)console.log("axe",issue.id,issue.impact,issue.count,issue.target);
    errors.push(...issues.map(x=>x.id));
    audited++;
  };
  for(const width of [360,1440,320,390,768,864,1024,1280]) {
    await page.setViewportSize({width,height:900});
    await visit("/");
    const menu=page.locator("details.browse");
    if(port===4280||await menu.count()){
      const summary=menu.locator("summary");
      assert.equal(await page.locator("footer #sections a").count(),13);
      assert.equal(await page.locator("footer a[rel~=me]").count(),2);
      await summary.click();
      const topics=menu.locator(".topics");
      await topics.waitFor();
      assert.equal(await topics.locator("a").count(),13);
      const {x,width:menuWidth}=await topics.boundingBox();
      assert(x>=0&&x+menuWidth<=width+1);
      if(width===360)await audit();
      await page.keyboard.press("Escape");await topics.waitFor({state:"hidden"});
      assert(await summary.evaluate(e=>document.activeElement===e));
      await page.keyboard.press("Enter");await topics.waitFor();
      await page.locator("header#top").click({position:{x:1,y:1}});
      await topics.waitFor({state:"hidden"});
    }
    const first=page.locator("main [data-story]").first();
    const story=await first.getAttribute("href");
    assert.equal(await page.locator("[data-story]").count(),10);
    assert.equal(await page.locator("main img").first().getAttribute("fetchpriority"),"high");
    if(await menu.count()){
      const mark=await page.locator("picture.wordmark img").evaluate(img=>[decodeURI(new URL(img.currentSrc).pathname),img.naturalWidth,img.naturalHeight,img.alt]);
      assert.deepEqual(mark,[width<=660?"/wp-content/uploads/2023/10/이콘밍글_모바일.png":"/wp-content/uploads/2026/01/cropped-econmingle-300x60-004.png",width<=660?300:268,60,"이콘밍글"]);
    }
    if([360,1440].includes(width))await audit();
    await visit(story);
    assert.equal(await page.locator("article .favorite").getAttribute("href"),"https://www.google.com/preferences/favorites?q=econmingle.com");
    assert.equal(await page.locator("article .rights").count(),1);
    if([360,1440].includes(width)) {
      await audit();
      const size=()=>page.locator(".copy").evaluate(el=>parseFloat(getComputedStyle(el).fontSize));
      const before=await size();
      await page.locator("#font-size").click();
      assert((await size())>before);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth),0);
      await page.locator("#font-size").click();
      assert.equal(await size(),before);
      await page.locator("#copy-link").click();
      assert.equal(await page.evaluate(()=>window.testCopy),origin+story);
      if(width===1440) {
        await page.locator("#print-story").click();
        assert(await page.evaluate(()=>window.testPrint));
      }
      await page.getByRole('searchbox').fill("자동차");
      await page.getByRole('searchbox').press("Enter");
      await page.waitForURL(url=>url.searchParams.get("s")==="자동차");
      assert((await page.locator("main [data-story]").count())>0);
      await audit();
      await visit("/?s=none-9876-no-such-news",404);
      await audit();
      await visit("/category/economy/");
      await audit();
    }
  }
  const paths=await page.locator("main [data-story]").evaluateAll(links=>links.map(a=>a.pathname));
  await page.setViewportSize({width:360,height:800});
  for(const path of paths)await visit(path);
  if (await page.locator("footer .legal").count()) {
    const pages = await page.locator("footer .legal a").evaluateAll(anchors => anchors.map(a=>a.pathname));
    assert.equal(new Set(pages).size,6);
    for (const width of [320,768,1440]) {
      await page.setViewportSize({width,height:860});
      for (const path of pages) {
        await visit(path);
        if (width!==768) await audit();
        if (path!=="/contact/" || port!==4281) continue;
        const form=page.locator("#contact-form");
        await form.locator('[name=name]').fill("모의 작성자");
        await form.locator('[name=email]').fill(["sample","example.invalid"].join("@"));
        await form.locator('[name=message]').fill("테스트 메시지");
        assert(!await form.evaluate(el=>el.checkValidity()));
        await form.locator('[name=consent]').check();
        assert(await form.evaluate(el=>el.checkValidity()));
        await form.locator("button").click();
        await form.getByRole("status").filter({hasText:"입력 확인을 마쳤습니다"}).waitFor();
        assert.equal(await form.locator('[name=message]').inputValue(),"테스트 메시지");
      }
    }
  }
  assert.deepEqual(errors,[]);
  console.log("Layout and interaction OK",checks,"pages,",audited,"axe checks, largest local layout shift",worstShift);
} finally {
  await browser.close();
}
