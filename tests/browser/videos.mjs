import assert from "node:assert/strict";
import {chromium} from "playwright-core";

const port=Number(process.argv[2]);
assert([4280,4281].includes(port));
const origin="http://127.0.0.1:"+port;
const buffers=[];
for await (const b of process.stdin) buffers.push(b);
const paths=JSON.parse(Buffer.concat(buffers).toString());
const browser=await chromium.launch({channel:"chrome",headless:true});
try {
 const context=await browser.newContext({locale:"ko-KR",serviceWorkers:"block"});
 let blocked=0,rendered=0,played=0;
 await context.route("**/*",route=>{
   const u=new URL(route.request().url());
   if(u.origin===origin || ["data:","blob:"].includes(u.protocol))return route.continue();
   blocked++;
   return route.abort();
 });
 const tab=await context.newPage();
 tab.setDefaultTimeout(12000);
 for(const width of [360,1280]){
   await tab.setViewportSize({width,height:820});
   for(const path of paths){
     const href=new URL(path,origin);
     assert.equal(href.origin,origin);
     const response=await tab.goto(href.href,{waitUntil:"domcontentloaded"});
     assert.equal(response.status(),200);
     assert.match(response.headers()["x-robots-tag"],/noindex/);
     const clip=tab.locator("figure.clip");
     await clip.scrollIntoViewIfNeeded();
     const box=await clip.boundingBox();
     assert(box&&box.x>=0&&box.width+box.x<=width+1);
     if(await clip.locator("video").count()){
       const result=await clip.locator("video").evaluate(async video=>{
         video.muted=true;
         await video.play();
         video.currentTime=1.5;
         await new Promise((resolve,reject)=>{
           const timer=setTimeout(()=>reject(Error("No decoded frame")),6000);
           video.requestVideoFrameCallback(()=>{clearTimeout(timer);resolve();});
         });
         video.pause();
         return video.videoWidth===1920&&video.videoHeight===1920&&video.currentTime>=1.4&&video.duration>5;
       });
       assert(result);
       played++;
     }else{
       await clip.locator("img").evaluate(img=>img.decode());
       assert.equal(await clip.locator("iframe").count(),0);
     }
     rendered++;
   }
 }
 assert.equal(rendered,6);
 assert.equal(blocked,0);
 assert.equal(played,2);
 console.log("Desktop and mobile video rendering, decoded MP4 frames and no outbound player requests OK");
} finally {await browser.close();}
