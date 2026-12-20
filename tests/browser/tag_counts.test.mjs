import { strict as assert } from "node:assert";
import { lifetime } from "./tag_counts.mjs";

const a={views:1,articles:1,locations:1,authors:1};
const h={...a,articles:0,authors:0};
const z={views:0,articles:0,locations:0,authors:0};
for(const [article,first] of [[true,a],[false,h]]){
  const next={...first,views:2,locations:2};
  const check=(end,prior=null)=>lifetime(article,true,end,prior);
  assert.equal(check(first),0);
  assert.equal(check(first,first),0);
  assert.equal(check(next,first),1);
  assert.equal(check(next),-1);
  assert.equal(check(first,z),-1);
  assert.equal(check(next,next),-1);
  assert.equal(check({...next,locations:1},first),-1);
  assert.equal(check({...next,views:3,locations:3},first),-1);
  assert.equal(check({...next,articles:first.articles+1,authors:first.authors+1},first),-1);
  assert.equal(check(next,{...first,locations:0}),-1);
  assert.equal(lifetime(article,false,z),0);
  assert.equal(lifetime(article,false,first),-1);
  assert.equal(lifetime(article,false,first,z),-1);
}
assert.equal(lifetime(true,true,{...a,authors:0}),-1);
console.log("Initial, interrupted and simulated restore counts OK");
