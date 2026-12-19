import test from "node:test";
import assert from "node:assert/strict";
import {splitSource} from "./sample.mjs";
test("removed widgets do not change adjacent source bytes",()=>{
 const front='\n<!-- wp:paragraph -->\n<p>원본 &amp; <b>제목</b></p>\n<!-- /wp:paragraph -->\n\n';
 const back='\n<!-- wp:image {"id":88} -->\n<figure><img src="https://econmingle.com/wp-content/uploads/2026/11/a.png" alt="그림"/><figcaption>사진 설명</figcaption></figure>\n<!-- /wp:image -->\n';
 const removed='<!-- wp:ai-faq-generator/summary-block -->삭제<!-- /wp:ai-faq-generator/summary-block -->';
 const s=splitSource(front+removed+back,"5");
 assert.equal(s.map(k=>k.source).join(""),front+back);
 assert.deepEqual(s.map(k=>k.kind),["paragraph","image"]);assert.equal(s[1].asset,88);
});
test("a nested block remains a single protected source",()=>{
 const s='<!-- wp:group --><div><!-- wp:paragraph --><p>묶음</p><!-- /wp:paragraph --></div><!-- /wp:group -->';
 assert.deepEqual(splitSource(s,"34").map(k=>[k.kind,k.source]),[["legacy",s]]);
});
test("non-block content is never silently discarded",()=>{
 const s='글씨<!-- wp:heading --><h2>경제</h2><!-- /wp:heading -->';
 assert.throws(()=>splitSource(s,"2"));
});
