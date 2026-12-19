import validator from "amphtml-validator";
import { readFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
const path=(name)=>fileURLToPath(new URL("../../.local/dev/"+name,import.meta.url));
const port=Number(process.argv[2]);
if(![4280,4281].includes(port))throw new Error("Only dev endpoints are permitted");
const buf=await readFile(path("ampvalidator.js"));
const artifact=createHash("sha256").update(buf).digest("hex");
const amp=await validator.getInstance(path("ampvalidator.js"));
const {articles}=JSON.parse(await readFile(path("sample/normalized.json")));
let pass=0,skipped=0;
for(const {id,path:href} of articles){
 const origin="http://127.0.0.1:"+port;
 const url=new URL(href,origin);
 if(url.origin!==origin||url.pathname!==href)throw new Error("Unexpected sample URL");
 const article=await fetch(origin+"/api/articles/"+id,{redirect:"error"}).then(r=>r.json());
 if(article.liveVersion!==1){skipped++;continue;}
 const raw=await fetch(url+"?amp=1",{redirect:"error"});
 if(!raw.ok||!raw.headers.get("X-Robots-Tag")?.includes("noindex"))throw new Error("Not a private sample");
 const result=amp.validateString(await raw.text());
 if(result.status==="PASS"){pass++;continue;}
 if(!process.exitCode){
   for(const {code,line,col,message} of result.errors.slice(0,8))console.error(id,code,line,col,message.slice(0,130));
 }
 process.exitCode=1;
}
console.log("AMP validator",artifact.slice(0,12),"passed",pass,"of",articles.length-skipped,"skipped",skipped);
if(pass===0)process.exitCode=1;
