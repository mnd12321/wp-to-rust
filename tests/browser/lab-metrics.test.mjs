import assert from "node:assert/strict";
import test from "node:test";
import {chapter, cls, p75, outcome, assemble} from "./lab-metrics.mjs";

test("Only public two-part archive paths may be used by the loopback sample",()=>{
  for(const ok of ["/car/sample-2/","/economy/%EA%B8%88%EB%A6%AC/"])assert.equal(chapter(ok),ok);
  for(const bad of ["//host/car/", "/desk/new/", "/api/articles/", "/car/%2E%2E/", "/car/%2f/",
    "/car/%00/", "/car/a?x=1/", "/car/#a/", "/car/a b/","/car/x%5Cy/","/car/%FF/","/car//","/car/x%252Fp/","https://example.org/"])assert.throws(()=>chapter(bad));
});

test("Peak CLS window ignores recent input and ends at a gap of 1s or age of 5s",()=>{
  const r=(startTime,value,hadRecentInput=false)=>({startTime,value,hadRecentInput});
  assert.equal(cls([]),0);
  assert.equal(cls([r(1,.15),r(1001,.02),r(1033,.07),r(1080,.7,true)]),.15);
  assert.equal(cls([0,800,1600,2400,3200,4100,4800,5000].map(t=>r(t,1))),7);
  assert.equal(cls([r(10,.2),r(910,.2,true),r(1230,.2)]),.2);
  assert.throws(()=>cls([r(3,.01),r(1,.01)]));
  assert.throws(()=>cls([r(1,NaN)]));
});

test("No substitution of missing or invalid observations at p75",()=>{
  assert.equal(p75([1,9,3,2]),3);
  for(const bad of [[],[Infinity,3],[1,NaN],[-5,2]])assert.throws(()=>p75(bad));
  const item={ttfb:220,lcp:1200,cls:0,input:24,bytes:1000,images:4};
  assert.throws(()=>outcome([{...item,input:null}]));
  assert.throws(()=>outcome([{...item,lcp:0}]));
  assert.equal(outcome([item]).passed,true);
  for(const bad of [{input:208},{lcp:2501},{cls:.101}])assert.equal(outcome([{...item,...bad}]).passed,false);
});

test("Frozen archive sample must cover both acquisition sources and distinct article types",()=>{
  const paths=Array.from({length:8},(_,i)=>"/car/story-"+i+"/");
  const data={search:paths.slice(0,2),discover:paths.slice(2,4),stress:paths.slice(4)};
  assert.equal(assemble(data).length,10);
  assert.throws(()=>assemble({...data,search:data.discover}));
  assert.throws(()=>assemble({...data,stress:data.stress.slice(0,3)}));
  assert.throws(()=>assemble({...data,news:["/api/me/"]}));
});
