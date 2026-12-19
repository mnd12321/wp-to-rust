import assert from "node:assert/strict";
import test from "node:test";
import {coverAdvice} from "../model.mjs";

test("Discover suggestions distinguish width, pixel area, crop and no selection",()=>{
  assert.equal(coverAdvice(null),null);
  assert.equal(coverAdvice({width:0,height:500}),null);
  assert.deepEqual(coverAdvice({width:1199,height:720}),{wide:false,detailed:true,ratio:false});
  assert.deepEqual(coverAdvice({width:1200,height:250}),{wide:true,detailed:false,ratio:false});
  assert.deepEqual(coverAdvice({width:1200,height:251}),{wide:true,detailed:true,ratio:false});
  assert.deepEqual(coverAdvice({width:1280,height:720}),{wide:true,detailed:true,ratio:true});
  assert.deepEqual(coverAdvice({width:720,height:1280}),{wide:false,detailed:true,ratio:false});
  assert.deepEqual(coverAdvice({width:1200,height:1200}),{wide:true,detailed:true,ratio:false});
});
