import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {studio} from "./studio.mjs";

await studio(async({page,json,width,audit})=>{
  const widths=[320,360,390,475,620,768,1024,1440];
  const source="/news/previous-"+randomUUID()+"/";
  await page.goto("/desk/operations");
  await page.getByRole("link",{name:/주소 관리/}).click();
  await page.getByRole("heading",{name:"주소 관리",exact:true}).waitFor();
  const input=page.getByLabel("이전 기사 경로",{exact:true});
  const button=(name)=>page.getByRole("button",{name,exact:true});
  const inspect=async p=>{
    await input.fill(p);
    await button("주소 확인").click();
  };
  const measure=async(label,selector)=>{
    await audit(label);
    for(const w of widths){
      await width(w);
      assert(await page.locator(selector).first().evaluate(d=>d.scrollWidth<=d.clientWidth+1),
          label+" horizontal scroll "+w);
    }
  };
  await page.getByRole("heading",{name:"기존 이동 규칙"}).waitFor();
  await measure("redirect manager",".aliases");
  await inspect("/api/session");
  await page.getByRole("alert").first().waitFor();
  await inspect(source);
  const query=page.getByRole("searchbox",{name:"공개 기사 제목 또는 번호"});
  await query.waitFor();
  const item=(await json("/api/redirects")).targets[0];
  await query.fill(String(item.id));
  const result=page.getByRole("button",{name:"연결할 기사 "+item.id});
  await result.click();
  const submit=button("이동 설정");
  await submit.click();
  const modal=page.getByRole("dialog");
  await modal.getByText(source,{exact:true}).waitFor();
  await measure("redirect confirmation","dialog");
  await modal.getByRole("button",{name:"취소"}).click();
  assert(!(await json("/api/redirects")).items.some(x=>x.source===source));
  await submit.click();
  await button("설정 확인").click();
  await page.getByText("주소 이동을 설정했습니다.",{exact:true}).waitFor();
  const rule=page.locator(".alias-rule").filter({hasText:source});
  await rule.waitFor();
  await measure("active alias",".aliases");
  assert.equal((await json("/api/redirects")).items.find(x=>x.source===source).target.id,item.id);
  await rule.getByRole("button",{name:"관리"}).click();
  await page.getByRole("heading",{name:"변경 이력"}).waitFor();
  await button("이동 중지").click();
  await button("중지 확인").click();
  await page.getByText("주소 이동을 중지했습니다.",{exact:true}).waitFor();
  await rule.getByText("중지",{exact:true}).waitFor();
  await measure("paused alias",".aliases");
  const output=await page.request.get(source,{maxRedirects:0});
  assert.equal(output.status(),404);
  assert.equal(output.headers().location,undefined);
  console.log("Redirect manager, 8 widths, validation, cancellation, publication choice, history and pause OK");
});
