import assert from "node:assert/strict";
import {studio} from "./studio.mjs";

await studio(async({page,json,width,audit})=>{
 const widths=[320,375,420,460,600,625,768,840,1024,1440];
 await page.goto("/desk");
 const jump=page.getByRole("link",{name:"운영 상태",exact:true});
 await jump.waitFor();
 for(const w of widths)await width(w);
 await jump.click();
 const button=(name)=>page.getByRole("button",{name,exact:true});
 const ready=()=>button("비우기").waitFor();
 await ready();
 await page.locator(".ops-recent li").first().waitFor();
 await audit("operations summary");
 const maps=page.locator("#sitemaps");
 const report=button("뉴스 목록 확인");
 await report.waitFor();
 assert.equal(await maps.locator('a[href="/news-sitemap.xml"]').count(),1);
 assert.equal(await maps.locator('a[href="/sitemap_index.xml"]').count(),1);
 const xml=await page.evaluate(async()=>{
   const fetchTree=async path=>new DOMParser().parseFromString(await (await fetch(path)).text(),"application/xml");
   const index=await fetchTree("/sitemap_index.xml");
   const news=await fetchTree("/news-sitemap.xml");
   return {files:index.documentElement.children.length,paths:[...news.documentElement.children].slice(0,20)
    .map(row=>new URL(row.firstElementChild.textContent).pathname)};
 });
 await report.click();
 await maps.locator("summary").waitFor();
 assert.ok(xml.paths.length);
 assert.deepEqual(await maps.locator("ol a").evaluateAll(as=>as.map(a=>a.getAttribute("href"))),xml.paths);
 await maps.locator("summary").click();
 assert.equal(await maps.locator("details a").count(),xml.files);
 assert(await maps.locator("a").evaluateAll(as=>as.every(a=>a.origin===location.origin)));
 await audit("news sitemap");
 for(const w of widths)await width(w);
 await maps.locator("summary").click();
 // Ignore a broken or foreign article target, offer a new read, never follow it.
 await page.route("**/news-sitemap.xml",route=>route.fulfill({contentType:"application/xml",
   body:'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://example.org/other/</loc></url></urlset>'}),{times:1});
 await button("뉴스 목록 새로고침").click();
 await maps.getByText("사이트맵을 읽지 못했습니다. 잠시 후 다시 시도해 주세요.").waitFor();
 assert.equal(await maps.locator("ol a").count(),0);
 await page.route("**/news-sitemap.xml",route=>route.fulfill({contentType:"application/xml",
   body:'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>'}),{times:1});
 await report.click();
 await maps.getByText("최근 48시간 동안 발행된 기사가 없습니다.").waitFor();
 await button("뉴스 목록 새로고침").click();
 await maps.locator("ol a").first().waitFor();
 console.log("Sitemap XML links, titles, no outside paths, error retry and an empty news window OK");
 for(const w of widths){
   await width(w);
   assert(await page.locator(".ops").evaluate(d=>d.scrollWidth<=d.clientWidth+1),"overflow in summary at "+w);
 }
 const info=async()=>(await json("/api/operations")).cache;
 const initial=await info();
 await button("중지").click();
 const dialog=page.getByRole("dialog");
 await dialog.getByText(/이후 요청은 매번/).waitFor();
 await audit("bypass prompt");
 for(const w of widths){
   await width(w);
   assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1));
 }
 await button("취소").click();
 assert.equal((await info()).version,initial.version);
 const act=async(name)=>{
   await button(name).click();
   await button(name+" 확인").click();
   await page.getByText("페이지 캐시 "+name+" 작업이 끝났습니다.").waitFor();
   await ready();
 };
 await act("중지");
 assert.equal((await info()).enabled,false);
 await act("시작");
 await act("비우기");
 const final=await info();
 assert.equal(final.version,initial.version+3);assert(final.enabled);
 await page.getByRole("link",{name:/발행 알림/}).click();
 await page.getByRole("heading",{name:"발행 알림"}).waitFor();
 await jump.click();
 await page.getByRole("link",{name:/예약 /}).click();
 await page.locator(".tabs button[aria-current=page]").filter({hasText:"예약됨"}).waitFor();
 console.log("Operator summary, cache controls, scheduled/delivery navigation, privacy and 10 widths OK");
});
