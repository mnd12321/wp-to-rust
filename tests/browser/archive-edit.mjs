// Seed only via archive-edit.sh. studio() rejects non-disposable sessions.
import assert from "node:assert/strict";
import {isDeepStrictEqual} from "node:util";
import {studio} from "./studio.mjs";
await studio(async({page,json,context,width})=>{
  await page.goto("/desk");
  const index=await json("/api/articles");
  assert.equal(index.total,10);
  assert.deepEqual(index.counts,{published:10});
  const reader=await context.newPage();
  const marker="본문변경검증";
  const btn=(name,box=page)=>box.getByRole("button",{name,exact:true});
  let seen=0;
  for(const [pos,{id}] of index.items.entries()){
    const api="/api/articles/"+id;
    const source=await json(api);
    const path=source.livePath;
    assert.equal(source.version,1);
    assert.equal(source.liveVersion,1);
    assert(path.startsWith("/")&&!path.startsWith("//"));
    const verify=async published=>{
      for(const suffix of ["","?amp=1"]){
        let content;
        if(suffix){
          // Parse AMP without executing external runtimes. The mandatory AMP
          // boilerplate hides text until the runtime loads or times out.
          const url=new URL(path+suffix,"http://127.0.0.1:4281");
          assert.equal(url.origin,"http://127.0.0.1:4281");
          const response=await reader.request.get(url.href,{maxRedirects:0});
          assert.equal(response.status(),200);
          content=await response.text();
          assert(content.includes("<html amp"));
          const count=await reader.evaluate(({content,marker})=>{
            const t=document.createElement("template");
            t.innerHTML=content;
            return t.content.querySelector("article").textContent.split(marker).length-1;
          },{content,marker});
          assert.equal(count,Number(published),"AMP article content");
        }else{
          const result=await reader.goto(path);
          assert(result.status()===200 && !result.request().redirectedFrom());
          const text=await reader.locator("article").innerText();
          assert.equal(text.split(marker).length-1,Number(published),"Visible article content");
          content=await reader.content();
        }
        assert(content.includes('rel="canonical" href="https://econmingle.com'+path+'"'));
        for(const b of source.doc.blocks)
          if(b.kind==="image"&&b.variant)assert(content.includes(b.variant),"Changed image URL");
      }
    };
    await page.goto("/desk/edit/"+id);
    await btn("업데이트").waitFor();
    const paragraphs=source.doc.blocks.filter(b=>b.kind==="paragraph");
    const which=paragraphs.findIndex(b=>b.html.length>8&&!/[&<>]/.test(b.html));
    assert(which>=0);
    const fields=page.locator(".kind-paragraph [contenteditable=true]");
    await fields.nth(which).waitFor();
    assert.equal(await fields.count(),paragraphs.length);
    await page.locator("figure.writing.picture img").first().waitFor();
    assert.equal(await page.locator("figure.writing.picture img").count(),
      source.doc.blocks.filter(b=>b.kind==="image").length);
    if(pos%2===0){
      await fields.nth(which).focus();
      await width([960,390,320,375,720][pos/2]);
      await page.locator(".settings-pane").waitFor({state:"hidden"});
    }
    const field=fields.nth(which);
    await field.click();
    await field.evaluate(el=>{
      const r=document.createRange();
      r.selectNodeContents(el);r.collapse(false);
      const s=window.getSelection();
      s.removeAllRanges();s.addRange(r);
    });
    await page.keyboard.insertText(marker);
    await page.locator(".save-status").filter({hasText:"저장 전"}).waitFor();
    assert(await page.locator(".edit-nav").evaluate(el=>el.scrollWidth<=el.clientWidth));
    if(pos===4&&process.env.ECON_DRY_PICTURE==="1"){
      await page.locator(".edit-nav").screenshot({path:".local/dev/logs/mobile-editor-nav.png"});
    }
    if(pos%2===0)await btn("임시 저장").click();
    else await page.keyboard.press("Control+s");
    const done=()=>page.locator(".save-status").filter({hasText:"저장됨"}).waitFor();
    await done();
    const wanted=structuredClone(source.doc);
    wanted.blocks[source.doc.blocks.indexOf(paragraphs[which])].html+=marker;
    const saved=await json(api);
    assert.equal(saved.version,2);
    assert.equal(saved.liveVersion,1);
    // Never hand document values to assertion formatting.
    assert(isDeepStrictEqual(saved.doc,wanted),"Unexpected edit or omitted metadata");
    await verify(false);
    await width(1366);
    await btn("업데이트").click();
    await btn("변경 발행").click();
    await page.getByRole("dialog").waitFor({state:"hidden"});
    await done();
    const published=await json(api);
    assert.equal(published.liveVersion,published.version);
    assert.equal(published.livePath,path);
    assert(isDeepStrictEqual(published.doc,wanted),"Publish changed document");
    await verify(true);
    await page.getByRole("button",{name:/^수정 이력/}).click();
    const history=page.getByRole("dialog",{name:"수정 이력"});
    await history.getByRole("button",{name:/^1판 · 이관/}).click();
    await btn("1판 복원",history).click();
    await history.waitFor({state:"hidden"});
    await done();
    const restored=await json(api);
    assert.equal(restored.liveVersion,published.liveVersion);
    assert.equal(restored.version,published.version+1);
    assert(isDeepStrictEqual(restored.doc,source.doc),"Restoring original revision changed content");
    assert(isDeepStrictEqual((await json(api+"/versions/1")).doc,source.doc),"Original changed");
    await verify(true);
    seen+=source.doc.blocks.length;
  }
  await reader.close();
  assert.equal(seen,163);
  console.log("10 real imports, 163 blocks, desktop and mobile edits, draft isolation, publication, stable URLs, AMP and original revision restore OK");
});
