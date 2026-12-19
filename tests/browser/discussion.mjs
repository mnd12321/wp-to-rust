// Run only after the synthetic discussion fixtures, on port 4281.
import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {studio} from "./studio.mjs";

await studio(async({page,audit,width,json})=>{
  const path="/car/staging-9100021/";
  async function commentSchema(){
    const rows=page.locator("li.response");
    const n=await rows.count();
    assert.ok(n>0);
    for (const selector of [
      'li.response[itemscope][itemtype="https://schema.org/Comment"]',
      '.response-by>[itemprop=author][itemscope][itemtype="https://schema.org/Person"]>[itemprop=name]',
      '.response-by>a>time[itemprop=datePublished][datetime]',
      '.response>p[itemprop=text]',
    ])assert.equal(await page.locator(selector).count(),n);
    assert.equal(await page.locator('#thread-list>li[itemprop]').count(),0);
    assert.equal(await page.locator('li.response ol>li[itemprop=comment]').count(),n-await page.locator('#thread-list>li').count());
  }
  const body="사진 설명이 유익했습니다. "+randomUUID().slice(0,7);
  const by=(name,from=page)=>from.getByRole("button",{name,exact:true});
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,"share",{value:async x=>{window.testShare=x.url}});
  });
  await page.goto(path);
  assert.equal(await page.locator(".discussion").count(),1);
  await by("공유").click();
  assert.equal(await page.evaluate(()=>window.testShare),page.url());
  for(const w of [320,360,390,768,1280]) await width(w);
  await audit("reader discussion");
  await commentSchema();
  await by("최신순으로 보기").click();
  await by("댓글 5개 더 보기").waitFor();
  assert.equal(await page.locator("#thread-list>li").count(),5);
  await by("댓글 5개 더 보기").click();
  await page.waitForFunction(()=>document.querySelectorAll("#thread-list>li").length===10);
  await commentSchema();
  await by("기본순으로 보기").click();
  await commentSchema();
  await page.locator("#comment-13 > .respond").click();
  const input=page.locator("#reader-response");
  await input.fill("가".repeat(101));
  assert.ok(await by("등록").isDisabled());
  await input.fill(body);
  await by("등록").click();
  await page.getByText("댓글을 접수했습니다. 검토 후 공개됩니다.").waitFor();
  assert.equal(await input.inputValue(),"");
  await page.reload();
  assert.equal(await page.getByText(body).count(),0);
  await page.goto("/desk/comments");
  const row=page.locator(".review-row").filter({hasText:body});
  await row.waitFor();
  for(const w of [320,360,390,768,1280])await width(w);
  await audit("moderation");
  await width(360);
  await by("승인",row).click();
  await row.waitFor({state:"detached"});
  await page.goto("/desk/comments?status=approved");
  await row.waitFor();
  const link=await row.locator(".review-title").getAttribute("href");
  assert.match(link,/^\/comments\/[0-9]+$/);
  await page.goto(link);
  assert.ok(page.url().includes("/comment-page-2/#comment-"));
  await page.getByText(body,{exact:true}).waitFor();
  assert.match(await page.locator(".response:target > p").textContent(),/유익했습니다/);
  await page.goto("/desk/comments?status=approved");
  await by("휴지통",row).click();
  await row.waitFor({state:"detached"});
  await page.goto("/desk/comments?status=trash");
  await by("복원",row).click();
  await row.waitFor({state:"detached"});
  const current=await json("/api/reader/comments?article=9100021");
  assert(current.items.some(c=>c.content===body&&c.parent===13));
  console.log("Comment reader and moderator at 5 widths, pending, approval, deep link, trash, restore and share OK");
});
