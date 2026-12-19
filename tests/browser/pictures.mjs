import assert from "node:assert/strict";
import {studio} from "./studio.mjs";

const original="/wp-content/uploads/2025/01/Paired-78001.png";
await studio(async({page,width})=>{
  const fetched=new Set();
  page.on("request",r=>fetched.add(new URL(r.url()).pathname));
  for(const size of [360,768,1440]){
    await width(size);
    fetched.clear();
    await page.goto("/car/paired-images/");
    const photo=page.locator('.copy figure picture img[src="'+original+'"]').first();
    await photo.scrollIntoViewIfNeeded();
    const details=()=>photo.evaluate(async n=>{
      await n.decode();
      return [new URL(n.currentSrc).pathname,n.naturalWidth,n.naturalHeight,n.getAttribute("src"),n.getAttribute("alt")];
    });
    assert.deepEqual(await details(),[original+".webp",2,1,original,"이전 주소"]);
    assert(fetched.has(original+".webp"));
    assert(!fetched.has(original),"Original fetched as well as optimized sibling");
    assert(await photo.evaluate(n=>n.clientWidth>0&&n.clientWidth<=document.documentElement.clientWidth&&Math.abs(n.clientWidth/n.clientHeight-2)<0.05));
    await photo.evaluate(n=>n.parentNode.querySelector("source").type="image/unsupported");
    await page.waitForFunction(src=>[...document.querySelectorAll("picture img")].some(n=>n.currentSrc===location.origin+src&&n.complete),original);
    assert.deepEqual(await details(),[original,2,1,original,"이전 주소"]);
    assert(fetched.has(original));
    await page.goto("/");
    const card=page.locator('.pic picture img[src="'+original+'"]').first();
    await card.scrollIntoViewIfNeeded();
    assert(await card.evaluate(async n=>{
      await n.decode();
      const p=n.closest(".pic");
      return n.currentSrc.endsWith(".png.webp")&&n.clientWidth>0&&n.clientWidth===p.clientWidth&&n.clientHeight===p.clientHeight;
    }));
  }
  await page.route("**/Paired-78001.png.webp",route=>route.fulfill({status:503,body:""}));
  for(const [path,selector] of [["/car/paired-images/",".copy figure"],["/",".pic"]]){
    fetched.clear();
    await page.goto(path);
    const fallback=page.locator(selector+' picture img[src="'+original+'"]').first();
    await fallback.scrollIntoViewIfNeeded();
    await page.waitForFunction(src=>[...document.querySelectorAll("picture img")].some(n=>n.currentSrc===location.origin+src&&n.complete),original);
    assert(await fallback.evaluate(async n=>{await n.decode();return n.naturalWidth===2&&!n.previousElementSibling;}));
    assert(fetched.has(original)&&fetched.has(original+".webp"));
  }
  console.log("WebP selection, no duplicate request, unsupported type, broken WebP recovery and card dimensions at 3 widths OK");
});
