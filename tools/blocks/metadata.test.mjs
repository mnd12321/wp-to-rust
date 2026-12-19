import {strict as assert} from "node:assert";
import test from "node:test";
import {cleanDescription} from "./metadata.mjs";
test("a Rank Math excerpt template is removed only when it occupies the entire field",()=>{
 for(const v of [undefined,""," %excerpt%","%excerpt% %excerpt%"," %excerpt% \n"])assert.equal(cleanDescription(v),"");
 assert.equal(cleanDescription("수동으로 쓴 100% 현장 설명"),"수동으로 쓴 100% 현장 설명");
 assert.throws(()=>cleanDescription("접두사 %excerpt%"),/template/);
});
import {retained} from "./metadata.mjs";
test("do not reintroduce snippets from a removed block",()=>{
  assert.equal(retained("이 문장은 보존된 취재 문단에 남아 있습니다.",["앞 문단입니다.", "이 문장은 보존된 취재 문단에 남아 있습니다."]),true);
  assert.equal(retained("삭제되었던 내용을 다시 노출하지 마세요.",["본래 남아 있는 기사의 서문입니다."]),false);
  assert.equal(retained("AI로 자동 요약한 문구는 걸러야 합니다.",["AI로 자동 요약한 문구는 걸러야 합니다."]),false);
});
