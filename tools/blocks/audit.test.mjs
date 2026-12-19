import test from 'node:test';
import assert from 'node:assert/strict';
import { transform } from './transform.mjs';

const intro = '<!-- wp:paragraph {"className":"중요"} -->\n<p>오늘의 퀴즈는? <a href="/a/">본문</a>  📷</p>\n<!-- /wp:paragraph -->';
const image = '<!-- wp:image {"id":32} --><figure><img src="/한글.png" alt="사진"><figcaption>출처</figcaption></figure><!-- /wp:image -->';
const summary = '<!-- wp:ai-faq-generator/summary-block {"defaultView":"normal"} --><div>요약</div><!-- /wp:ai-faq-generator/summary-block -->';
const quiz = '<!-- wp:ai-faq-generator/quiz-block --><div>문제</div><!-- /wp:ai-faq-generator/quiz-block -->';
const faq = '<!-- wp:group {"className":"manual-faq"} --><div><!-- wp:heading --><h4>본문 질문</h4><!-- /wp:heading --></div><!-- /wp:group -->';

test('removes both named blocks, including repeats, without changing any other bytes', () => {
  const r = transform(summary+'\r\n'+intro+quiz+image+quiz+'\n'+faq);
  assert.equal(r.body, '\r\n'+intro+image+'\n'+faq);
  assert.deepEqual([r.summary,r.quiz],[1,2]);
  assert.equal(transform(r.body).body,r.body);
});
test('preserves unregistered blocks, ordinary prose and ordinary FAQ',()=>{
  const content=intro+faq+'<!-- wp:third-party/quiz-block /-->'+image;
  assert.equal(transform(content).body,content);
});
test('handles one nested target without serializing its surrounding group',()=>{
  const a='<!-- wp:group --><div>', b='</div><!-- /wp:group -->';
  assert.equal(transform(a+intro+summary+image+b).body,a+intro+image+b);
});
test('unclosed, crossed or ambiguous delimiters stop a destructive conversion',()=>{
  for(const s of [summary.slice(0,80)+intro, quiz.replace('/quiz-block -->','/summary-block -->'),summary.replace('요약',image)]) {
    assert.throws(()=>transform(s));
  }
});
test('does not silently remove a referenced media asset or hyperlink',()=>{
  for(const x of ['<img src="x">','<a href="/news/">뉴스</a>','<iframe src="/"></iframe>'])
    assert.throws(()=>transform(quiz.replace('문제',x)));
});
const autoFaq=faq.replace('manual-faq','ai-faq-box');
const prompt=faq.replace('manual-faq','ai-chatbot-box');
const calc='<!-- wp:shortcode -->\n[aifaq_calculator slug="car-purchase-calculator"]\n<!-- /wp:shortcode -->';
test('removes the complete nested FAQ subtree, question widget and exact calculator shortcode',()=>{
  const r=transform(intro+autoFaq+prompt+image+calc+faq);
  assert.equal(r.body,intro+image+faq);
  assert.deepEqual([r.faq,r.chatbot,r.calculator],[1,1,1]);
});
test('a mixed or unknown calculator never silently discards adjacent text',()=>{
  assert.throws(()=>transform(calc.replace(']\n','] 본문\n')));
  assert.throws(()=>transform(calc.replace('car-purchase-calculator','other')));
  const text='<!-- wp:paragraph --><p>일반 계산기와 FAQ</p><!-- /wp:paragraph -->';
  assert.equal(transform(text).body,text);
});
test('unreviewed links in removable FAQ require review and cannot hide image loss',()=>{
  assert.throws(()=>transform(autoFaq.replace('본문 질문','<a href="/car/x/">기사</a>')));
  assert.throws(()=>transform(autoFaq.replace('본문 질문',image)));
});
test('the single reviewed FAQ link is allowed only for its actual article',()=>{
  const linked=autoFaq.replace('본문 질문','<a href="https://econmingle.com/economy/seouls-apartment-prices-surge-raises-concerns-about-further-rate-cuts/">링크</a>');
  assert.throws(()=>transform(linked,'100'));
  assert.equal(transform(linked,'70820').body,'');
});
test('preserves the editorial link even when an FAQ repeats the same destination',()=>{
  const url='https://econmingle.com/economy/seouls-apartment-prices-surge-raises-concerns-about-further-rate-cuts/';
  const copy=intro.replace('href="/a/"','href="'+url+'" data-type="link"');
  const faqCopy=autoFaq.replace('본문 질문','<a href="'+url+'">FAQ</a>');
  const r=transform(copy+image+faqCopy,'70820');
  assert.equal(r.body,copy+image);
  assert.equal(r.removedLinks,1);
  assert.throws(()=>transform(faqCopy.replace('">FAQ','" data-type="link">FAQ'),'70820'));
});
