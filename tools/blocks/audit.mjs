import { createInterface } from 'node:readline';
import { createGunzip } from 'node:zlib';
import { createReadStream } from 'node:fs';
import { transform } from './transform.mjs';

const counts={posts:0,changed:0,unchanged:0,summary:0,quiz:0,both:0,faq:0,faqPosts:0,chatbot:0,calculator:0,removedLinks:0,removedBytes:0,errors:[],blocks:{}};
const ids=new Set();
const file=process.argv[2];
if(!file) throw Error('Pass the gzipped published ID and HEX(body) stream');
for await (const row of createInterface({input:createReadStream(file).pipe(createGunzip())})) {
  const [id,hex,...rest]=row.split('\t');
  if (!/^[1-9][0-9]*$/.test(id) || !/^[A-Fa-f0-9]+$/.test(hex) || hex.length%2 || rest.length || ids.has(id)) throw Error('invalid export');
  ids.add(id);
  const input=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(Buffer.from(hex,'hex'));
  try {
    const {body,summary,quiz,faq,chatbot,calculator,removedLinks,before}=transform(input,id);
    if(transform(body).body!==body) throw Error('not idempotent');
    if(!summary && !quiz && !faq && !chatbot && !calculator && input!==body)throw Error('nontarget changed');
    const links=s=>s.match(/<(?:img|a|video|audio|source|iframe)\b[^>]*>/gi)??[];
    const expected=links(input);
    if(removedLinks) {
      const pos=expected.indexOf('<a href="https://econmingle.com/economy/seouls-apartment-prices-surge-raises-concerns-about-further-rate-cuts/">');
      if (pos<0 || removedLinks!==1)throw Error('unexpected removed links');
      expected.splice(pos,1);
    }
    if(JSON.stringify(expected)!==JSON.stringify(links(body))) throw Error('links or media changed');
    counts.posts++; counts[input===body?'unchanged':'changed']++;
    counts.summary+=summary; counts.quiz+=quiz; counts.both+=Number(Boolean(summary&&quiz));
    counts.faq+=faq; counts.faqPosts+=Number(faq>0); counts.chatbot+=chatbot; counts.removedLinks+=removedLinks;
    counts.calculator+=calculator;
    counts.removedBytes+=Buffer.byteLength(input)-Buffer.byteLength(body);
    for(const key of new Set(before)) counts.blocks[key]=(counts.blocks[key]??0)+1;
  } catch(e) {counts.errors.push([id,e.message.slice(0,85)])}
}
console.log(JSON.stringify(counts,null,2));
if(counts.errors.length || !counts.posts)process.exitCode=1;
