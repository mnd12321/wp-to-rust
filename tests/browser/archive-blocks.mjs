// Feed only the prepared Rust document projections through stdin. This module
// has no URL or output path argument. It never prints story or image contents.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { chromium } from "playwright-core";

const restored=process.argv.length===3 && process.argv[2]==="--restored";
assert(!process.stdin.isTTY && (process.argv.length===2 || restored));
const root=fileURLToPath(new URL("../../site/ui/",import.meta.url));
const {build}=createRequire(resolve(root,"package.json"))("esbuild");
const {outputFiles}=await build({
  absWorkingDir:root,write:false,bundle:true,platform:"browser",target:["es2022"],jsx:"automatic",minify:true,
  alias:{"@wordpress/upload-media":resolve(root,"server-media.mjs")},
  loader:{".woff2":"dataurl",".svg":"dataurl",".png":"dataurl",".gif":"dataurl"},
  define:{"process.env.NODE_ENV":'"production"',global:"globalThis"},
  stdin:{resolveDir:root,contents:`
    import {wpBlock} from "./blocks.jsx";
    import {apiBlock} from "./model.mjs";
    globalThis.exercise=(stories)=>{
      const totals={};
      const matches=(before,after)=>{
        // Rust's serde(default) fills only omitted defaults. Reject extra
        // keys and every other difference, including image variants/tokens.
        for(const key of Object.keys(after))
          if(!Object.hasOwn(before,key)||before[key]!==after[key])return false;
        for(const [key,val] of Object.entries(before))
          if(val!==null && val!=="" && val!==0 && after[key]!==val)return false;
        return true;
      };
      let edited=0, photos=0;
      for(const blocks of stories){
        const converted=blocks.map(wpBlock);
        if(new Set(converted.map(b=>b.clientId)).size!==blocks.length)
          throw Error("Gutenberg client ID collision");
        for(let i=0;i<blocks.length;i++){
          const b=blocks[i];
          if(!matches(b,apiBlock(converted[i])))throw Error("Gutenberg round trip");
          totals[b.kind]=(totals[b.kind]||0)+1;
        }
        const image=blocks.findIndex(b=>b.kind==="image");
        if(image>=0){
          const old=converted[image];
          const alt=(blocks[image].alt||"")+" 대체 문구 시험";
          converted[image]={...old,attributes:{...old.attributes,alt}};
          for(let i=0;i<blocks.length;i++){
            const expected=i===image ? {...blocks[i],alt} : blocks[i];
            if(!matches(expected,apiBlock(converted[i])))throw Error("Photo edit changed another field");
          }
          converted[image]=old;
          photos++;
        }
        const pos=blocks.findIndex(b=>b.kind==="paragraph");
        if(pos<0)continue;
        edited++;
        const changed={...blocks[pos],html:blocks[pos].html+" 문단 편집 시험"};
        const item=converted[pos];
        converted[pos]={...item,attributes:{...item.attributes,html:changed.html}};
        const output=converted.map(apiBlock);
        for(let i=0;i<blocks.length;i++)
          if(!matches(i===pos ? changed : blocks[i],output[i]))throw Error("Unexpected sibling change");
      }
      return {totals,edited,photos};
    };
  `},
});
const browser=await chromium.launch({channel:"chrome",headless:true,args:[
  "--disable-background-networking","--host-resolver-rules=MAP * ~NOTFOUND",
]});
try{
  const context=await browser.newContext({offline:true,serviceWorkers:"block"});
  let requests=0,errors=0;
  await context.route("**/*",route=>{requests++;return route.abort()});
  const page=await context.newPage();
  page.on("pageerror",()=>errors++);
  await page.addScriptTag({content:outputFiles[0].text});
  const ids=new Set(),totals={};
  let edited=0,photos=0,withPhotos=0,manifest;
  const order=createHash("sha256");
  const batch=[];
  async function check(){
    const result=await page.evaluate(items=>globalThis.exercise(items),batch);
    for(const [kind,n] of Object.entries(result.totals))totals[kind]=(totals[kind]||0)+n;
    edited+=result.edited;
    photos+=result.photos;
    batch.length=0;
  }
  for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
    let row;
    try{row=JSON.parse(line)}catch{throw Error("Invalid projection input")}
    if(restored && !manifest){
      assert.deepEqual(Object.keys(row).sort(),["blocks","order","stories"]);
      assert(Number.isSafeInteger(row.stories) && row.stories>10389);
      assert(/^[a-f0-9]{64}$/.test(row.order));
      assert.deepEqual(Object.keys(row.blocks).sort(),["heading","image","legacy","paragraph"]);
      assert(Object.values(row.blocks).every(n=>Number.isSafeInteger(n)&&n>0));
      manifest=row;
      continue;
    }
    const {id,blocks}=row;
    assert(Number.isSafeInteger(id) && id>0 && !ids.has(id));
    assert(blocks.length>0 && blocks.every(b=>/^[a-f0-9]{64}$/.test(b.sourceKey)));
    order.update(String(id)+"\n");
    if(blocks.some(b=>b.kind==="image"))withPhotos++;
    ids.add(id);
    batch.push(blocks);
    if(batch.length===40)await check();
    if(ids.size%2000===0)console.log(ids.size,"editor round trips");
  }
  if(batch.length)await check();
  if(restored){
    assert(manifest);
    assert.equal(ids.size,manifest.stories);
    assert.deepEqual(totals,manifest.blocks);
    assert.equal(order.digest("hex"),manifest.order);
  }else{
    assert.equal(ids.size,10389);
    assert.deepEqual(totals,{paragraph:153626,heading:33718,image:45056,legacy:7318});
  }
  assert(photos>0 && photos===withPhotos);
  assert.equal(edited,ids.size);
  assert.equal(requests,0);
  assert.equal(errors,0);
  console.log(ids.size,"stories,",Object.values(totals).reduce((a,b)=>a+b,0),"blocks,",edited,
    "paragraph edits,",photos,"photo alt edits, no sibling changes or network requests. OK");
}finally{await browser.close();}
