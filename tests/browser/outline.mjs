import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {execFileSync} from "node:child_process";
import {studio} from "./studio.mjs";

await studio(async ({page,context,json,audit,width})=>{
  const button=name=>page.getByRole("button",{name,exact:true});
  const field=name=>page.getByRole("textbox",{name:new RegExp("^"+name+"(?: |$)")});
  const target="toc-"+randomUUID().slice(0,9);
  const headings=["예산 & 지표","지역별 현황","예산 & 지표"];
  await page.goto("/desk/new");
  await field("글 제목").fill("목차 연습");
  await field("고유주소").fill(target);
  await field("글 제목").press("Enter");
  await field("문단").first().click();
  await page.keyboard.insertText("/목차");
  await page.keyboard.press("Enter");
  const outline=page.locator(".writing-toc");
  await outline.getByText("소제목을 추가하면 자동으로 표시됩니다.").waitFor();
  for(const [index,title] of headings.entries()){
    await button("문단 추가").click();
    await field("문단").last().click();
    await page.keyboard.insertText("/소제목");
    await page.keyboard.press("Enter");
    await field("소제목").nth(index).click();
    await page.keyboard.insertText(title);
    if(index===1)await page.getByRole("combobox",{name:"제목 단계"}).selectOption("3");
  }
  const items=outline.getByRole("button");
  await items.nth(2).waitFor();
  assert.deepEqual(await items.allInnerTexts(),headings);
  await items.nth(1).click();
  await page.waitForFunction(()=>document.activeElement?.parentElement?.dataset.level==="3");
  await button("블록 추가").click();
  await button("목차").click();
  assert.equal(await outline.count(),1);
  await button("임시 저장").click();
  await page.waitForURL(/\/desk\/edit\/\d+$/);
  await page.locator(".save-status").filter({hasText:"저장됨"}).waitFor();
  const api="/api/articles/"+page.url().split("/").at(-1);
  const post=await json(api);
  assert.equal(post.doc.blocks.filter(b=>b.kind==="toc").length,1);
  await page.reload();
  await items.nth(2).waitFor();
  assert.deepEqual(await items.allInnerTexts(),headings);
  for(const size of [320,390,768,1280])await width(size);
  await audit("toc-editor");
  await button("발행").click();
  await button("지금 발행").click();
  await button("업데이트").waitFor();
  const live=await json(api);
  const reader=await context.newPage();
  assert.match(live.livePath,/^\/economy\/toc-[0-9a-f-]+\/$/);
  for(const suffix of ["","?amp=1"]){
    const response=suffix ? await context.request.get(live.livePath+suffix,{maxRedirects:0}):await reader.goto(live.livePath);
    assert.equal(response.status(),200);
    if(suffix){
      const source=await response.text();
      execFileSync("node",["tests/amp/info.mjs"],{input:JSON.stringify([source])});
      const nav=source.match(/<nav class="article-toc"[^>]*>.*?<\/nav>/s)?.[0];
      assert.ok(nav);
      assert.equal(nav,await reader.locator(".article-toc").evaluate(node=>node.outerHTML));
      for(const target of await reader.locator(".article-toc a").evaluateAll(list=>list.map(a=>a.hash.slice(1)))){
        assert.equal(source.split(`id="${target}"`).length,2);
      }
      continue;
    }
    const links=reader.locator(".article-toc a");
    assert.deepEqual(await links.allInnerTexts(),headings);
    const ids=await links.evaluateAll(nodes=>nodes.map(n=>n.hash));
    assert.equal(new Set(ids).size,3);
    for(const [i,href] of ids.entries()){
      assert.equal(await reader.locator(href).innerText(),headings[i]);
      assert.equal(await reader.locator(href).evaluate(el=>el.tagName),i===1?"H3":"H2");
    }
    await links.nth(1).click();
    assert.equal(new URL(reader.url()).hash,ids[1]);
  }
  console.log("Gutenberg outline, slash picker, duplicate prevention, selection, save, four widths, anchors and AMP OK");
});
