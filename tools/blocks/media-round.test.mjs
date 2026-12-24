import test from 'node:test';
import assert from 'node:assert/strict';
import {makeIndex,mediaKey} from './archive.mjs';
import {addMedia} from './round.mjs';

const name="2026/11/그림.jpg";
const row={name,key:mediaKey(name),size:28,width:48,height:32,owners:[[1,'full',48,32]]};
test('new images can supplement, never redefine, a verified library',()=>{
 const idx=makeIndex();
 addMedia(idx,[row]);
 assert.equal(idx.files.get(row.key),28);
 assert.deepEqual(idx.refs.get(row.key),[1]);
 assert.deepEqual(idx.dimensions.get(row.key),[48,32]);
 assert.throws(()=>addMedia(idx,[row]));
 for(const overrides of [{key:'0'.repeat(64)},{owners:[[1,'full',64,32]]},{width:0},
  {name:'../x.jpg',key:mediaKey('../x.jpg')},{owners:[]},{size:0}]){
   assert.throws(()=>addMedia(makeIndex(),[{...row,...overrides}]));
 }
 const alt=name+'.webp',sibling={...row,name:alt,key:mediaKey(alt),owners:[]};
 assert.throws(()=>addMedia(makeIndex(),[sibling]));
 addMedia(makeIndex(),[sibling,row]);
});
