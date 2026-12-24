import { strict as assert } from "node:assert";
import { lifetime, restoredDocument } from "./tag_counts.mjs";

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
const sequence=[
  ["pageshow",true,false],["pagehide",true,true],["pageshow",true,true],
];
const proven=(events,after=500,requests=1)=>restoredDocument(500,after,requests,events);
assert.equal(proven(sequence),true);
assert.equal(proven(sequence,501),false);
assert.equal(proven(sequence,500,2),false);
assert.equal(proven(sequence.slice(0,2)),false);
assert.equal(proven([...sequence,sequence[0]]),false);
for(const index of [0,1,2]){
  for(const field of [1,2]){
    const changed=structuredClone(sequence);
    changed[index][field]=!changed[index][field];
    assert.equal(proven(changed),false);
  }
}


// Capture only aggregate provenance, never tag identifiers, stack traces or event payloads.
const { loaderAudit }=await import("./tag_probe.mjs");
const tags={ga:"X-ANALYTICS",gtm:"X-CONTAINER"};
const host="https://www.googletagmanager.com";
const ga=host+"/gtag/js?id="+tags.ga;
const gtm=host+"/gtm.js?id="+tags.gtm;
function scenario(){
  const s=loaderAudit(tags);
  const send=(url,source=null,postData="")=>s.record({request:{url,postData},
    initiator:source===null?{type:"parser"}:{type:"script",stack:{callFrames:[{url:source}]}}});
  send(gtm);send(ga);
  return {s,send};
}
const hit="https://www.google-analytics.com/g/collect?tid="+tags.ga;
const one=[1,1,1];
{
  const {s,send}=scenario();
  send(ga+"&l=x",gtm);
  send(hit,ga,"en=page_view\nen=view_post");
  s.leave();
  s.back();
  send(hit+"&en=page_view",ga);
  const trace=s.result(one,2,1,2,1);
  assert.ok(trace.pass);
  assert.deepEqual(trace.managers,[1,0,0,0]);
  assert.deepEqual(trace.returnViews,[0,0,1,0]);
  assert.equal(trace.managersAfterReturn,0);
  assert.equal(trace.tagsFromManager,1);
  assert.doesNotMatch(JSON.stringify(trace),/ANALYTICS|CONTAINER|https:|view_post|page_view/);
  for(const fields of [[2,1,1],[1,2,1],[1,1,2],[0,1,1]])assert.ok(!s.result(fields,2,1,2,1).pass);
  assert.ok(!s.result(one,2,1,1,1).pass);
  assert.ok(!s.result(one,2,1,2,0).pass);
}
{
  const {s,send}=scenario();
  send(hit+"&en=page_view",ga);
  s.leave();
  send(hit+"&en=page_view",ga);
  s.back();
  send(gtm+"&cx=x",ga);
  const result=s.result(one,1,2,2,0);
  assert.equal(result.pass,false);
  assert.deepEqual(result.managers,[1,0,1,0]);
  assert.equal(result.managersAfterReturn,1);
  assert.deepEqual(result.returnViews,[0,0,0,0]);
}
{
  const {s,send}=scenario();
  send(hit.replace(tags.ga,"unexpected")+"&en=page_view",ga);
  send(hit+"&en=page_view",ga);
  assert.ok(!s.result(one,1,1,1,0).pass);
}
{
  const {s,send}=scenario();
  send(hit+"&en=page_view",ga);
  s.leave();s.back();
  send(hit+"&en=page_view","https://example.test/?next="+ga);
  assert.deepEqual(s.result(one,1,1,2,0).returnViews,[0,0,0,1]);
  assert.ok(!s.result(one,1,1,2,0).pass);
}
console.log("First visit, simulated and actual restoration, tag attribution and loader checks OK");
