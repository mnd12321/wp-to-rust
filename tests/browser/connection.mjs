// Only the isolated Docker project on 4281 accepts synthetic editor writes.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { studio } from "./studio.mjs";

await studio(async({page,json})=>{
  const path="http://127.0.0.1:4281/api/articles";
  const title=page.getByRole("textbox",{name:"글 제목",exact:true});
  const save=()=>page.keyboard.press("Control+s");
  const saved=()=>page.locator(".save-status").filter({hasText:"저장됨"}).waitFor();
  const uncertain=()=>page.locator(".save-status").filter({hasText:"저장 확인 필요"}).waitFor();
  const uid="원고 "+randomUUID().slice(0,12);
  await page.goto("/desk/new");
  await title.waitFor();
  const writes=[];
  let lost;
  page.on("request",r=>{
    if(r.url()===path&&r.method()==="POST")writes.push(r.postDataJSON());
  });
  // A gateway can lose the reply after the server committed the first draft.
  await page.route(path,async route=>{
    const response=await route.fetch();
    assert(response.ok());
    lost=await response.json();
    await route.fulfill({status:502,json:{error:"연결 중단 시험"}});
  },{times:1});
  await title.fill(uid);
  await save();
  await uncertain();
  assert(lost?.id>0);
  const next=uid+" 수정";
  await title.fill(next);
  await save();
  await page.waitForURL(/\/desk\/edit\/\d+$/);
  await saved();
  assert.equal(Number(page.url().split("/").at(-1)),lost.id,"A second draft was created after a lost reply");
  const record=await json("/api/articles/"+lost.id);
  assert.equal(record.version,lost.version+1);
  assert.equal(record.doc.title,next);
  assert.equal(record.status,"draft");
  assert.equal(writes.at(-1).id,lost.id);
  assert.equal(writes.at(-1).base,lost.version);
  console.log("Lost first write reply, second edit kept under one article ID OK");

  const click=name=>page.getByRole("button",{name,exact:true}).click();
  const attempt=async request=>page.evaluate(async payload=>{
    const res=await fetch("/api/articles",{method:"POST",headers:{"Content-Type":"application/json","X-Econ-Editor":"1"},body:JSON.stringify(payload)});
    return res.status;
  },request);
  // Recovering a closed document after a gateway failure must not execute
  // the old command. Lose the first settlement reply as well.
  await page.goto("/desk/new");
  await title.fill(uid+" 새 초안");
  await title.press("Enter");
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="문단");
  await page.keyboard.insertText("전송 확인 전 본문");
  await page.route(path,route=>route.fulfill({status:503,json:{error:"도착 전 중단"}}),{times:1});
  await save();await uncertain();
  const late=writes.at(-1);
  assert.equal(late.id,null);
  const changed=uid+" 다시 연 초안";
  await title.fill(changed);
  page.once("dialog",dialog=>dialog.accept());
  await page.reload();
  await click("이 탭 원고 복구");
  assert.equal(await title.inputValue(),changed);
  let fence;
  await page.route(path+"/settle",async route=>{
    const result=await route.fetch();
    assert(result.ok());
    fence=await result.json();
    await route.fulfill({status:502,json:{error:"복구 응답 시험"}});
  },{times:1});
  await click("임시 저장");
  await page.getByRole("alert").filter({hasText:"복구 응답 시험"}).waitFor();
  assert.equal(fence.state,"cancelled");
  await click("다시 저장");await saved();
  assert.equal(writes.at(-1).request,fence.retry);
  assert.equal(await attempt(late),409);
  const key="/api/articles/"+page.url().split("/").at(-1);
  const again=await json(key);
  assert.equal(again.version,1);
  assert.equal(again.doc.title,changed);
  assert.equal(again.doc.blocks[0].html,"전송 확인 전 본문");
  console.log("Tab recovery after lost request and lost settlement, late delivery rejected OK");

  // A committed publication must never run for a second time if the
  // connection breaks at the last step and the editor clicks again.
  const release=async action=>{
    let applied;
    await click(action==="schedule"?"업데이트":"발행");
    if(action==="schedule")await click("예약 발행");
    const confirm=action==="schedule"?"예약하기":"지금 발행";
    const n=writes.length;
    await page.route(path,async route=>{
      const result=await route.fetch();
      assert(result.ok());
      applied=await result.json();
      await route.fulfill({status:200,contentType:"application/json",body:"{"});
    },{times:1});
    await click(confirm);await uncertain();
    await click(confirm);await saved();
    assert.equal(writes.length,n+1);
    assert.equal(writes.at(-1).action,action);
    assert.deepEqual(await json(key),applied);
    return applied;
  };
  const published=await release("publish");
  assert.equal(published.version,2);
  assert.equal(published.liveVersion,2);
  const scheduled=await release("schedule");
  assert.equal(scheduled.version,3);
  assert.equal(scheduled.scheduledVersion,3);
  assert.equal(scheduled.liveVersion,2);
  console.log("Broken JSON after publish and schedule, confirmed once and no duplicate writes OK");
});
