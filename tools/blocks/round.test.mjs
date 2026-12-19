import test from "node:test";
import assert from "node:assert/strict";
import {runMode, addPublished} from "./round.mjs";

test("an additional insert-only rehearsal uses its own timestamped folder",()=>{
    const root="/tmp/example/";
    assert.equal(runMode(root,[]).dir,root);
    assert.equal(runMode(root,["--delta"]).dir,root+"delta/");
    assert.deepEqual(runMode(root,["--increment","20260131T132450Z"]),{
      dir:root+"increments/20260131T132450Z/",delta:true,additional:true,
      input:root+"increments/20260131T132450Z/published-delta.json"
    });
    for(const bad of ["","../files","20260131T132460Z","20260229T010101Z","20261131T020304Z","20260131T132450Z/.."]){
       assert.throws(()=>runMode(root,["--increment",bad]));
    }
    assert.throws(()=>runMode(root,["--delta","20260131T132450Z"]));
});

test("include the previous incremental IDs and paths in the collision check",()=>{
   const existing=new Map([["1","/car/first/"]]);
   const record={id:2,slug:"second",meta:{rank_math_primary_category:"3"},terms:[{kind:"category",id:3,slug:"car"}]};
   addPublished(existing,[record]);
   assert.equal(existing.get("2"),"/car/second/");
   for(const changed of [{slug:"new"},{id:3},{id:4,slug:"../x"},{id:4,slug:"%2e%2e"},{id:5,slug:"new",meta:{}}]){
      assert.throws(()=>addPublished(existing,[{...record,...changed}]));
   }
});
