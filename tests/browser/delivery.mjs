import assert from "node:assert/strict";
import {studio} from "./studio.mjs";

await studio(async ({page,json,width,audit})=>{
  const widths=[320,375,420,640,760,840,1024,1440];
  await page.goto("/desk/distribution");
  await page.getByRole("link",{name:"발행 알림"}).click();
  const cards=page.locator(".delivery-rows li");
  await cards.first().waitFor();
  const {total,rehearsal}=await json("/api/delivery");
  assert(rehearsal&&total>30);
  await audit("recent notifications");
  for(const w of widths)await width(w);
  await page.getByRole("button",{name:"다음 페이지"}).click();
  await page.locator(".pager span").filter({hasText:/^2 \//}).waitFor();
  await page.getByLabel("알림 종류").selectOption("indexnow");
  await cards.first().getByText("IndexNow").waitFor();
  for(const item of await cards.allTextContents())assert(!item.includes("캐시 갱신"));
  const filter=page.getByRole("button",{name:/^실패 /});
  await filter.click();
  await page.getByText("실패한 알림이 없습니다.").waitFor();

  // The API suite injects real DB failures. Here also keep stale and retry
  // dialogs deterministic while the worker continues processing other jobs.
  const row={id:67,path:"/economy/"+"a".repeat(164)+"/",attempts:3,generation:6,
    updated:"2026-08-04T12:34:00+00:00",endpoint:"indexnow",cause:"published",subject:96,state:"failed"};
  let sent=0;
  await page.route("**/api/delivery**",async route=>{
    const req=route.request();
    if(req.method()==="POST"){
      assert.equal(new URL(req.url()).pathname,"/api/delivery/67");
      assert.deepEqual(req.postDataJSON(),{attempts:3,generation:6});
      sent++;
      return sent===1?route.fulfill({status:409,json:{error:"변경"}}):route.fulfill({json:{rehearsal:true,queued:true}});
    }
    const rows=sent===2?[]:[row];
    return route.fulfill({json:{total:rows.length,items:rows,counts:{failed:rows.length},rehearsal:true}});
  });
  await page.getByLabel("목록 새로고침").click();
  const retry=()=>page.getByRole("button",{name:"다시 시도",exact:true}).click();
  const dialog=page.getByRole("dialog");
  const submit=()=>dialog.getByRole("button",{name:"재시도 등록"}).click();
  await retry();
  await audit("retry confirmation");
  for(const w of widths){
    await width(w);
    assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1));
  }
  await dialog.getByRole("button",{name:"취소"}).click();
  assert.equal(sent,0);
  await retry();
  await submit();
  await dialog.getByRole("button",{name:"최신 목록 보기"}).click();
  await retry();
  await submit();
  await page.getByText("실패한 알림이 없습니다.").waitFor();
  assert.equal(sent,2);
  console.log("Private delivery UI, pagination, two endpoints, eight widths, cancellation, conflict and retry OK");
});
