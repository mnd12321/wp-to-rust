import test from "node:test";
import assert from "node:assert/strict";
import {saveBeforeInsert,imageBlock,splitTags,apiBlock,blank,renderLocalTime,recover,queueFiles,requestFor,shortcut} from "../model.mjs";
test("insert uses the committed captions, preserves order, and stops when details cannot be saved",async()=>{
 const photos=[{id:1,caption:"이전"},{id:3,caption:"그대로"}];
 const focus={id:1,alt:"한강 풍경",caption:"오전의 한강",credit:"취재팀"};
 const result=await saveBeforeInsert(photos,async()=>focus);
 assert.deepEqual(result.map(x=>x.id),[1,3]);
 assert.deepEqual(imageBlock(result[0]),{kind:"image",asset:1,alt:focus.alt,caption:focus.caption,credit:focus.credit});
 assert.equal(result[1],photos[1]);
 assert.equal(photos[0].caption,"이전");
 assert.equal(await saveBeforeInsert(photos,async()=>null),null);
 assert.deepEqual(await saveBeforeInsert(photos,undefined),photos);
});
test("editor attributes and hidden source identifiers survive conversion",()=>{
 const sourceKey="a".repeat(64);
 const attrs={metadata:{x:1},html:"기존 원고",sourceKey,lock:{move:false},align:"wide"};
 assert.deepEqual(apiBlock({name:"core/paragraph",attributes:attrs}),{kind:"paragraph",html:"기존 원고",sourceKey});
 const b=apiBlock({name:"econ/image",attributes:{asset:7,alt:"새 차",caption:"사진 속 차량",credit:"편집국"}});
 assert.equal(b.asset,7);assert.equal(b.credit,"편집국");assert.equal(b.kind,"image");
 assert.throws(()=>apiBlock({name:"unknown/block",attributes:{}}));
});
test("Korean time and tags",()=>{
 assert.equal(renderLocalTime("2026-12-19T15:15:00Z"),"2026-12-20T00:15");
 assert.deepEqual(splitTags("  경제,기술,경제， 신차 "),["경제","기술","신차"]);
 assert.equal(shortcut("/소제목"),"heading");assert.equal(shortcut("링크 /"),null);
});
test("requests preserve article identity and can be retried without issuing an extra write",()=>{
 const doc=blank();const post={id:3,version:5};
 const a=requestFor(post,doc,"save");const b=requestFor(post,doc,"save",undefined,a);
 assert.equal(a.request,b.request);assert.equal(a.id,3);assert.equal(a.base,5);
 assert.notEqual(requestFor(post,{...doc,title:"한글"},"save","",a).request,a.request);
});
test("recovery never silently overwrites newer edits",()=>{
 const doc=blank(),post={id:5,version:3,doc};
 assert.equal(recover(post,{id:5,base:3,doc}),null);
 assert.equal(recover(post,{id:5,base:3,doc,request:requestFor(post,doc,"publish")}),"resume");
 assert.equal(recover(post,{id:2,base:3,doc:{title:"오래된 글"}}),null);
 assert.equal(recover(post,{id:5,base:2,doc:{title:"이전 편집"}}),"conflict");
 assert.equal(recover(post,{id:5,base:3,doc:{...doc,title:"이어서"}}),"resume");
});
test("six photos keep order even on a single failure and retry",async()=>{
 const calls=[];
 const files=Array.from({length:6},(_,n)=>({name:"사진"+n}));
 let fail=true;
 const upload=async f=>{ calls.push(f.name); if(f.name==="사진3"&&fail)throw Error("일시 중단");return {id:Number(f.name.at(-1))+1}; };
 const items=await queueFiles(files,upload);
 assert.equal(items.filter(i=>i.error).length,1);
 fail=false;
 const retried=await queueFiles(files,upload,items);
 assert.deepEqual(retried.map(i=>i.item.id),[1,2,3,4,5,6]);
 assert.deepEqual(calls.slice(6),["사진3"]);
});
test("retain the URL of a legacy photo variant",()=>{
 const variant="/wp-content/uploads/2025/12/seoul-1024x640.png";
 const block=apiBlock({name:"econ/image",attributes:{asset:4,variant}});
 assert.equal(block.variant,variant);
});
test("a heading outline is its own Gutenberg block",()=>{
 assert.equal(shortcut("/목차"),"toc");
 assert.equal(shortcut("/toc"),"toc");
 assert.deepEqual(apiBlock({name:"econ/toc",attributes:{html:""}}),{kind:"toc"});
});
