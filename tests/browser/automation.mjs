import assert from "node:assert/strict";
import {studio} from "./studio.mjs";

await studio(async ({page,json,width,audit})=>{
 const button=(name,scope=page)=>scope.getByRole("button",{name,exact:true});
 await page.goto("/desk");
 await page.getByRole("link",{name:"자동 초안",exact:true}).click();
 await page.getByRole("heading",{name:"자동 초안",exact:true}).waitFor();
 const jobs=await json("/api/automation?state=proposal");
 const waiting=await json("/api/automation?state=waiting");
 assert(jobs.items.length>=2&&waiting.items.length>=1);
 const rows=page.locator(".job-row");
 await rows.first().waitFor();
 await audit("automation queue");
 for(const w of [320,375,420,640,760,840,1024,1440])await width(w);
 const dialog=page.getByRole("dialog",{name:"자동 초안 확인"});
 const open=async row=>{
   await rows.filter({hasText:row.title}).first().click();
   await dialog.locator("h3").waitFor();
   assert.equal(await dialog.locator("h3").textContent(),row.title);
 };
 const submit=async name=>{
   await button(name,dialog).click();
   await button("확인",dialog).click();
   await dialog.waitFor({state:"hidden"});
 };
 const first=jobs.items[0];
 const original=await json("/api/articles/"+first.id);
 await open(first);
 await dialog.getByText("자동 수정안 본문 보기").click();
 await dialog.getByText("작업 완료",{exact:true}).waitFor();
 await button("사진만 반영",dialog).click();
 await button("취소",dialog).click();
 await audit("photo proposal");
 for(const w of [320,375,420,640,760,840,1024,1440]){
   await width(w);
   assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1));
 }
 await submit("사진만 반영");
 const changed=await json("/api/articles/"+first.id);
 assert.deepEqual(changed.doc.blocks.slice(0,-1),original.doc.blocks);
 assert.equal(changed.doc.blocks.at(-1).kind,"image");
 assert.equal(changed.version,original.version+1);
 await open(jobs.items[1]);
 await submit("현재 원고 유지");
 assert.equal((await json("/api/automation/"+jobs.items[1].id)).state,"kept");
 await page.goto("/desk/automation?id="+waiting.items[0].id);
 await button("직접 마무리",dialog).waitFor();
 await width(320);
 await submit("직접 마무리");
 assert.equal((await json("/api/automation/"+waiting.items[0].id)).state,"manual");
 await page.getByRole("button",{name:/처리 완료/}).click();
 await rows.first().waitFor();
 assert((await rows.count())>1);
 await width(1440);
 await page.goto("/desk/edit/"+first.id);
 await page.getByRole("link",{name:/처리 상태 보기/}).waitFor();
 console.log("Automatic draft queue, eight widths, guarded photo merge, manual handoff, history and editor OK");
});
