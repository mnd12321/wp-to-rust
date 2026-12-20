import validator from "amphtml-validator";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { lstat, readFile, realpath, writeFile } from "node:fs/promises";
const path=(name)=>fileURLToPath(new URL("../../.local/dev/"+name,import.meta.url));
const release=process.argv.includes("--release");
const combined=process.argv.includes("--combined");
const live=process.argv.includes("--private-http");
const server=process.argv.includes("--server");
if(server && (!release||!combined||live))throw Error("Expected a combined server release");
const cursor=process.argv.indexOf("--increment");
let directory="archive", additional=new Set();
if(cursor!==-1){
  const [capture,proof]=process.argv.slice(cursor+1,cursor+3);
  const utc=/^[0-9]{8}T[0-9]{6}Z$/;
  if(!combined||!(live||server)||!utc.test(capture)||!utc.test(proof)||proof<capture||
     process.argv.lastIndexOf("--increment")!==cursor)throw Error("Invalid proof directory");
  const base="archive/increments/"+capture;
  directory=base+"/"+proof;
  if(await realpath(path(directory))!==path(directory))throw Error("Linked evidence directory");
  const ledger=path(base+"/changes.json");
  if(!(await lstat(ledger)).isFile())throw Error("Missing incremental list");
  const threads=JSON.parse(await readFile(ledger,"utf8"));
  if(!Array.isArray(threads)||!threads.length||threads.length>500)throw Error("Bad increment size");
  for(const {article} of threads){
    if(!Number.isSafeInteger(article)||article<=0||additional.has(article))throw Error("Bad incremental identity");
    additional.add(article);
  }
}
const output=directory+"/amp"+(server?"-server":live?"-http":release?"-release":"")+(combined?"-combined":"")+".json";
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
if([...additional].some(id=>!ids.has(id)))throw Error("Missing increment from AMP output");
if((await lstat(path(output)).catch(e=>{if(e.code!=="ENOENT")throw e;}))?.isSymbolicLink())
  throw Error("Linked AMP destination");
await writeFile(path(output),JSON.stringify(report,null,2)+"\n",{mode:0o600});
console.log("AMP results",JSON.stringify(report).slice(0,530));
if(failed||passed!==(combined?10389:10388)+additional.size)process.exitCode=1;
