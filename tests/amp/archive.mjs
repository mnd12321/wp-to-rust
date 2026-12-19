import validator from "amphtml-validator";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { writeFile } from "node:fs/promises";
const path=(name)=>fileURLToPath(new URL("../../.local/dev/"+name,import.meta.url));
const release=process.argv.includes("--release");
const combined=process.argv.includes("--combined");
const live=process.argv.includes("--private-http");
const server=process.argv.includes("--server");
if(server && (!release||!combined||live))throw Error("Expected a combined server release");
const output="archive/amp"+(server?"-server":live?"-http":release?"-release":"")+(combined?"-combined":"")+".json";
const checker=await validator.getInstance(path("ampvalidator.js"));
let passed=0,failed=0;
const reasons=new Map(),unknown=new Set(),ids=new Set();
for await(const line of createInterface({input:process.stdin})){
  const {id,html}=JSON.parse(line);
  if(!Number.isSafeInteger(id)||ids.has(id))throw Error("Bad identifier");
  ids.add(id);
  const result=checker.validateString(html);
  if(result.status==="PASS"){
    passed++;
  }else{
    failed++;
    for(const err of result.errors){
      const code=err.code;
      if(!reasons.has(code))reasons.set(code,{ids:[],count:0});
      const group=reasons.get(code);
      if(group.ids.length<5&&!group.ids.includes(id))group.ids.push(id);
      group.count++;
      if(!unknown.has(code)&&unknown.size<12)console.error(code,id);
      unknown.add(code);
    }
  }
  if(ids.size%2000===0)console.log("Validated",ids.size,"failed",failed);
}
const report={passed,failed,reasons:Object.fromEntries(reasons)};
await writeFile(path(output),JSON.stringify(report,null,2)+"\n",{mode:0o600});
console.log("AMP results",JSON.stringify(report).slice(0,530));
if(failed||passed!==(combined?10389:10388))process.exitCode=1;
