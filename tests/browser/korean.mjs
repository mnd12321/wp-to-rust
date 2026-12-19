import assert from "node:assert/strict";
import { studio, fixtures } from "./studio.mjs";

await studio(async({page,context,json,uploads})=>{
  const input = name=>page.getByRole("textbox",{name,exact:true}).first();
  const title = input("글 제목");
  const writes=[];
  const session=await context.newCDPSession(page);
  const ime=async text=>{
    await session.send("Input.imeSetComposition",{text,selectionStart:text.length,selectionEnd:text.length});
  };
  const commit=text=>session.send("Input.insertText",{text});
  const reconnect=()=>page.evaluate(()=>window.dispatchEvent(new Event("online")));
  const composingEnter=()=>page.evaluate(()=>{
    const target=document.activeElement;
    target.dispatchEvent(new KeyboardEvent("keydown",{bubbles:true,cancelable:true,key:"Enter",keyCode:229,isComposing:true}));
    return target===document.activeElement;
  });
  const stored=()=>page.locator(".save-status").filter({hasText:"저장됨"}).waitFor();
  page.on("request",r=>{
    if(r.method()==="POST"&&new URL(r.url()).pathname==="/api/articles")writes.push(r.postDataJSON());
  });
  await page.goto("/desk/new");
  await title.click();
  await ime("ㅎ");await ime("한");await ime("한글");
  assert(await composingEnter());
  await reconnect();
  await commit("한글 원고");
  assert.equal(await title.inputValue(),"한글 원고");
  await title.press("Enter");
  const first=input("문단");
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="문단");
  await ime("ㅅ");await ime("서");await ime("서울");
  assert(await composingEnter());
  await reconnect();
  await commit("서울 취재");
  await page.waitForFunction(()=>document.activeElement?.innerText==="서울 취재");
  assert.equal(writes.length,0);
  await page.waitForURL(/\/desk\/edit\/\d+$/,{timeout:10000});
  await stored();
  const api="/api/articles/"+page.url().split("/").at(-1);
  const initial=await json(api);
  assert.equal(initial.doc.title,"한글 원고");
  assert.deepEqual(initial.doc.blocks.map(b=>b.html),["서울 취재"]);
  assert.equal(writes.length,1);
  console.log("Chromium IME composition, Enter, reconnect and autosave with no partial Korean writes OK");

  await context.setOffline(true);
  await page.waitForFunction(()=>!navigator.onLine);
  await title.fill("한글 원고 재접속");
  await first.click();await page.keyboard.press("End");await commit(" 기록");
  await context.setOffline(false);
  await stored();
  const after=await json(api);
  assert.equal(after.version,initial.version+1);
  assert.equal(after.doc.title,"한글 원고 재접속");
  assert.deepEqual(after.doc.blocks.map(b=>b.html),["서울 취재 기록"]);
  console.log("Offline edits resume on the same stored draft OK");

  // Use an in-page DataTransfer, leaving the machine's real clipboard untouched.
  const pics=await fixtures(page,3);
  const transfer=async(type,items)=>{
    await first.evaluate((el,{type,files})=>{
      const basket=new DataTransfer();
      for(const {data,name,mimeType} of files)basket.items.add(new File(
        [Uint8Array.from(atob(data),c=>c.charCodeAt(0))],name,{type:mimeType}
      ));
      const opts={bubbles:true,cancelable:true};
      const ev=type==="paste"?new ClipboardEvent(type,{...opts,clipboardData:basket}):new DragEvent(type,{...opts,dataTransfer:basket});
      if(el.dispatchEvent(ev))throw Error("The native file action must be cancelled");
    },{type,files:items.map(({name,mimeType,buffer})=>({name,mimeType,data:buffer.toString("base64")}))});
    const media=page.getByRole("dialog",{name:"미디어 추가"});
    await media.getByText(items.length+"장 선택됨",{exact:true}).waitFor();
    await media.getByRole("button",{name:"본문에 삽입"}).click();
    await media.waitFor({state:"hidden"});
  };
  await first.click();
  await page.keyboard.press("End");
  await transfer("paste",pics.slice(0,1));
  await first.click();await page.keyboard.press("End");
  await transfer("drop",pics.slice(1));
  assert.equal(uploads(),3);
  assert.equal(await page.locator(".writing.picture").count(),3);
  await page.keyboard.press("Control+s");await stored();
  const doc=(await json(api)).doc;
  assert.equal(doc.blocks.filter(b=>b.kind==="image").length,3);
  assert.deepEqual(doc.blocks.filter(b=>b.html).map(b=>b.html),["서울 취재 기록"]);
  await page.reload();
  await title.waitFor();
  await page.locator(".writing.picture").nth(2).waitFor();
  assert.equal(await first.innerText(),"서울 취재 기록");
  assert.equal(await title.inputValue(),"한글 원고 재접속");
  console.log("Clipboard image and two dragged photos, reload with Korean text preserved OK");
});
