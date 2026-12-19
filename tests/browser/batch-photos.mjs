import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {studio} from "./studio.mjs";

// The four corner colours make mirrored or double-rotated JPEGs visible even when
// the width and height are correct. Indices run clockwise from the top left.
const orientation = [
  [0,1,2,3], [1,0,3,2], [2,3,0,1], [3,2,1,0],
  [0,3,2,1], [3,0,1,2], [2,1,0,3], [1,2,3,0]
];
const frames = [
  ...orientation.map((_,i)=>[1200,630,i+1]),
  [4096,2048,1], [4608,2304,6], [480,240,1]
];
const name = "같은 이름의 현장 사진.jpg";

async function pictures(page){
  const encoded = await page.evaluate(frames=>frames.map(([w,h])=>{
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const g = canvas.getContext("2d");
    ["#f00","#0f0","#00f","#fff"].forEach((color,i)=>{
      g.fillStyle=color;
      g.fillRect(i===0||i===3?0:w/2,i>=2?h/2:0,w/2,h/2);
    });
    const data = canvas.toDataURL("image/jpeg",0.93).split(",")[1];
    canvas.width = canvas.height = 1;
    return data;
  }),frames);
  return encoded.map((b64,index)=>{
    const data=Buffer.from(b64,"base64");
    assert.equal(data.readUInt16BE(0),0xffd8);
    // Standard TIFF orientation entry in a minimal JPEG APP1 segment.
    const exif = Buffer.from("ffe1002245786966000049492a0008000000010012010300010000000100000000000000","hex");
    exif.writeUInt16LE(frames[index][2],28);
    return {name,mimeType:"image/jpeg",buffer:Buffer.concat([data.subarray(0,2),exif,data.subarray(2)])};
  });
}

async function checkImage(page,url,w,h,expected){
  const result = await page.evaluate(async url=>{
    const res = await fetch(url);
    if(!res.ok)throw Error("missing photo");
    const blob = await res.blob();
    const bitmap = await createImageBitmap(blob);
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 16;
    const g = canvas.getContext("2d");
    g.drawImage(bitmap,0,0,16,16);
    const corners = [[3,3],[12,3],[12,12],[3,12]].map(([x,y])=>{
      const [r,g0,b] = g.getImageData(x,y,1,1).data;
      if(Math.min(r,g0,b)>200)return 3;
      return [r,g0,b].findIndex(c=>c>200);
    });
    const dims = [bitmap.width,bitmap.height];
    bitmap.close();
    const data = await blob.arrayBuffer();
    const exif = new TextDecoder("latin1").decode(data).includes("Exif\0\0");
    return {dims,corners,exif};
  },url);
  assert.deepEqual(result,{dims:[w,h],corners:expected,exif:false});
}

await studio(async({page,context,json,audit,uploads,failNth,width})=>{
  const dialog=page.getByRole("dialog",{name:"미디어 추가",exact:true});
  const button=(name,scope=page)=>scope.getByRole("button",{name,exact:true});
  const text=name=>page.getByRole("textbox",{name:new RegExp("^"+name+"(?: |$)")});
  await page.goto("/desk/new");
  const slug="photo-"+randomUUID().slice(0,10);
  await text("글 제목").fill("현장 사진 등록 순서 확인");
  await page.getByRole("combobox",{name:"주 카테고리"}).selectOption("car");
  await text("고유주소").fill(slug);
  await text("글 제목").press("Enter");
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="문단");
  await page.keyboard.insertText("같은 현장에서 촬영한 사진입니다.");
  const photos=await pictures(page);
  await button("미디어 추가").click();
  const input=dialog.locator("input[type=file]");
  // Add an invalid file and block the third real upload. Neither should disturb
  // the original order or clear images already accepted by the server.
  const wrong={name:"형식 오류.txt",mimeType:"text/plain",buffer:Buffer.from("unavailable")};
  const start=performance.now();
  failNth(3);
  await input.setInputFiles([...photos.slice(0,2),wrong,...photos.slice(2)]);
  await dialog.getByText("업로드 10 / 12",{exact:true}).waitFor({timeout:60000});
  assert.equal(await dialog.locator(".problem").count(),2);
  assert(await button("본문에 삽입",dialog).isDisabled());
  await width(375);
  await button("실패 항목 제외",dialog.locator(".problem").filter({hasText:wrong.name})).click();
  await button("실패한 사진 다시 시도",dialog).click();
  await dialog.getByText("11장 선택됨",{exact:true}).waitFor({timeout:20000});
  await dialog.locator(".media-grid").waitFor();
  console.log("Eleven same-name JPEGs incl. EXIF and two large inputs in",Math.round(performance.now()-start),"ms incl. rejection and retry");
  assert.equal(uploads(),12);
  assert.equal(await dialog.locator(".media-grid button[aria-pressed=true]").count(),11);
  await width(1440);
  // A repeated file must reuse the same asset without creating a duplicate block.
  const duplicate=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/media"&&r.request().method()==="POST");
  await input.setInputFiles([photos[0]]);
  assert.ok((await duplicate).ok());
  await page.waitForFunction(()=>document.querySelectorAll(".media-grid button[aria-pressed=true]").length===11);
  assert.equal(uploads(),13);
  assert.equal((await json("/api/media?q="+encodeURIComponent(name))).total,11);
  await audit("bulk images");
  await button("본문에 삽입",dialog).click();
  await dialog.waitFor({state:"hidden"});
  const blocks=page.locator(".writing.picture");
  assert.equal(await blocks.count(),11);
  await blocks.first().locator("img").click();
  await button("대표 이미지로 설정").click();
  await page.keyboard.press("Control+s");
  await page.waitForURL(/\/desk\/edit\/\d+$/);
  await page.locator(".save-status").filter({hasText:"저장됨"}).waitFor();
  const api="/api/articles/"+page.url().split("/").at(-1);
  const doc=(await json(api)).doc;
  const ids=doc.blocks.filter(b=>b.kind==="image").map(b=>b.asset);
  assert.equal(doc.featured,ids[0]);
  assert.equal(ids.length,11);
  assert.equal(new Set(ids).size,11);
  const {items}=await json("/api/media?ids="+ids.join(","));
  const files=ids.map(id=>items.find(item=>item.id===id));
  for(const [i,file] of files.entries()){
    const [x,y,tag]=frames[i];
    const [w,h]=tag<5?[x,y]:[y,x];
    const scale=Math.min(1,2048/w,4096/h);
    const [fw,fh]=[Math.round(w*scale),Math.round(h*scale)];
    assert.equal(file.filename,name);
    assert.deepEqual([file.width,file.height],[fw,fh]);
    await checkImage(page,file.url,fw,fh,orientation[tag-1]);
    const thumb=480/Math.max(w,h);
    await checkImage(page,file.thumb,Math.round(w*thumb),Math.round(h*thumb),orientation[tag-1]);
  }
  await button("발행").click();
  await button("지금 발행").click();
  await button("업데이트").waitFor();
  const saved=await json(api);
  assert.equal(saved.livePath,"/car/"+slug+"/");
  const reader=await context.newPage();
  for(const amp of [false,true]){
    const res=await reader.goto(saved.livePath+(amp?"?amp=1":""));
    assert.equal(res.status(),200);
    const live=await reader.locator(".copy figure "+(amp?"amp-img":"img")).evaluateAll(nodes=>nodes.map(img=>[
      new URL(img.getAttribute("src"),location.href).pathname,+img.getAttribute("width"),+img.getAttribute("height"),img.getAttribute("srcset")
    ]));
    assert.equal(live.length,files.length);
    for(const [i,file] of files.entries()){
      assert.deepEqual(live[i].slice(0,3),[file.url,file.width,file.height]);
      const multiple=!amp&&file.width>480&&file.width>=file.height;
      assert.equal(live[i][3],multiple?file.thumb+" 480w, "+file.url+" "+file.width+"w":null);
    }
  }
  console.log("All eight EXIF orientations, full and thumbnail corners, repeat file, reader and AMP order and dimensions OK");
});
