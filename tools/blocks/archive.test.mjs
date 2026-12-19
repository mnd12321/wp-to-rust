import test from "node:test";
import assert from "node:assert/strict";
import {projectArticle,mediaKey,makeIndex} from "./archive.mjs";
const image=(attr,src)=>'<!-- wp:image '+attr+' --><figure><img src="'+src+'" alt="사과 &amp; 배"/><figcaption>사진 <b>설명</b></figcaption></figure><!-- /wp:image -->';
const url="https://econmingle.com/wp-content/uploads/2026/01/%EC%84%9C%EC%9A%B8.png";
const index=makeIndex();
const key=mediaKey("2026/01/서울.png");
index.files.set(key,100);index.refs.set(key,[5]);
test("missing numeric attachment is resolved by the exact stored path",()=>{
 const raw=image('{}',url);
 const a=projectArticle("50",raw,index);
 assert.deepEqual(a.warnings,[]);
 assert.equal(a.blocks[0].kind,"image");
 assert.equal(a.blocks[0].asset,5);
 assert.equal(a.blocks[0].variant,new URL(url).pathname);
 assert.equal(a.blocks[0].alt,"사과 & 배");
 assert.equal(a.blocks[0].caption,"사진 설명");
 assert.equal(a.blocks.map(b=>b.source).join(""),raw);
});
test("never reassign the stored URL to a stale attachment id without a review",()=>{
 const a=projectArticle("50",image('{"id":12}',url),index);
 assert.equal(a.blocks[0].asset,5);
 assert.equal(a.warnings[0].reason,"id-conflict");
});
test("foreign files are held for review, unknown origins are denied",()=>{
 const a=projectArticle("50",image('{}',"https://car.withnews.kr/2024/z.png"),index);
 assert.equal(a.blocks[0].kind,"legacy");
 assert.equal(a.warnings[0].reason,"external");
 assert.throws(()=>projectArticle("50",image('{}',"https://bad.example/path.png"),index));
});
test("legacy adverts occupy zero published space but keep the original text",()=>{
 for(const name of ["paragraph","shortcode"]){
  const raw='<!-- wp:'+name+' --><p>[econ_ad type="2"]</p><!-- /wp:'+name+' -->';
  const a=projectArticle("50",raw,index);
  assert.equal(a.blocks[0].html,"");assert.equal(a.blocks[0].source,raw);
 }
});
test("adjacent ad slots in one paragraph remain inactive",()=>{
 const raw='<!-- wp:paragraph --><p>[econ_ad type="1"][econ_ad type="1"]</p><!-- /wp:paragraph -->';
 assert.equal(projectArticle("49261",raw,index).blocks[0].html,"");
});
test("never turn arbitrary HTML into a trusted graph",()=>{
 assert.throws(()=>projectArticle("80246","<!-- wp:html --><script>y</script><!-- /wp:html -->",index));
 assert.throws(()=>projectArticle("80246","<p>unexpected</p><!-- wp:paragraph --><p>text</p><!-- /wp:paragraph -->",index));
});
test("nested GenerateBlocks ad slot also remains hidden",()=>{
 const raw='<!-- wp:generateblocks/container --><!-- wp:paragraph --><p>[econ_ad type="2"]</p><!-- /wp:paragraph --><!-- /wp:generateblocks/container -->';
 const a=projectArticle("30508",raw,index);
 assert.equal(a.blocks[0].html,"");
 assert.equal(a.blocks[0].source,raw);
});
