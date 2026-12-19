import assert from "node:assert/strict";
import {studio} from "./studio.mjs";

await studio(async ({page,json,width,audit})=>{
  const widths=[320,375,420,640,760,840,1024,1440];
  await page.goto("/desk");
  const link=page.getByRole("link",{name:"피드 관리",exact:true});
  await link.waitFor();
  for(const w of widths)await width(w);
  const first=await page.evaluate(async()=>{
    const doc={title:"제휴 시험 "+crypto.randomUUID(),slug:"partner-"+crypto.randomUUID(),author:"편집팀",category:"car",tags:[],blocks:[{kind:"paragraph",html:"제휴사 시험"}]};
    const r=await fetch("/api/articles",{method:"POST",headers:{"content-type":"application/json","x-econ-editor":"1"},body:JSON.stringify({id:null,doc,action:"publish",base:0,when:"",request:crypto.randomUUID()})});
    if(!r.ok)throw Error("Disposable setup failed");
    return r.json();
  });
  await link.click();
  const id=first.id;
  const row=page.locator(".job-row").filter({hasText:first.doc.title});
  await row.waitFor();
  await page.getByRole("searchbox").fill(String(id));
  await page.getByRole("searchbox").press("Enter");
  await page.getByText("총 1개",{exact:true}).waitFor();
  await audit("feed rules");
  for(const w of widths)await width(w);
  const dialog=page.getByRole("dialog",{name:"피드 설정"});
  const button=name=>dialog.getByRole("button",{name,exact:true});
  const open=async()=>{
    await row.click();
    await dialog.locator("h3").waitFor();
  };
  const commit=async()=>{
    await button("변경 확인").click();
    await button("설정 적용").click();
    await dialog.waitFor({state:"hidden"});
  };
  await open();
  const heading=dialog.getByLabel("제휴 기사 제목");
  await heading.fill("제휴 제목만 별도 지정");
  await dialog.getByRole("radio",{name:/만료 표시/}).check();
  await button("변경 확인").click();
  await button("돌아가기").click();
  await audit("feed choice");
  for(const w of widths){
    await width(w);
    assert(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth+1));
  }
  await commit();
  await row.getByText("만료 표시",{exact:true}).waitFor();
  await page.getByLabel("송출 필터").selectOption("changed");
  await open();
  assert.equal(await heading.inputValue(),"제휴 제목만 별도 지정");
  await dialog.locator("summary").click();
  await dialog.getByRole("radio",{name:/피드 제외/}).check();
  assert.equal(await heading.count(),0);
  await commit();
  await row.getByText("피드 제외",{exact:true}).waitFor();
  assert.equal((await json("/api/distribution/"+id)).mode,"remove");
  await open();
  await dialog.getByRole("radio",{name:/기본 송출/}).check();
  await commit();
  await page.getByText("조건에 맞는 기사가 없습니다.").waitFor();
  const info=await json("/api/distribution/"+id);
  assert.equal(info.history.length,3);
  assert.equal((await json("/api/articles/"+id)).version,first.version);
  console.log("Feed controls, eight widths, article search, exclusion, restore, history and unchanged revision OK");
});
