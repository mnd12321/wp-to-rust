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
