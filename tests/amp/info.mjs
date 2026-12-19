import validator from "amphtml-validator";
import { fileURLToPath } from "node:url";
const path=fileURLToPath(new URL("../../.local/dev/ampvalidator.js",import.meta.url));
const amp=await validator.getInstance(path);
const buffers=[];
for await (const chunk of process.stdin) buffers.push(chunk);
const documents=JSON.parse(Buffer.concat(buffers).toString("utf8"));
if (!documents.length) throw Error("No documents to verify");
let passed=0;
for (const doc of documents){
 const result=amp.validateString(doc);
 if(result.status==="PASS"){passed++; continue;}
 for(const {code,line,col} of result.errors.slice(0,4)) console.error(code,line,col);
 process.exitCode=1;
}
console.log("AMP documents passed",passed,"of",documents.length);
