import { parse } from '@wordpress/block-serialization-default-parser';

const faqLink = 'https://econmingle.com/economy/seouls-apartment-prices-surge-raises-concerns-about-further-rate-cuts/';
const marker = /ai-faq-generator\/|ai-(?:faq|summary|quiz|chatbot)-box|\[aifaq_calculator\b|summary-modal-panel/;

function kind(block) {
  if (block.blockName === 'ai-faq-generator/summary-block') return 'summary';
  if (block.blockName === 'ai-faq-generator/quiz-block') return 'quiz';
  if (block.blockName === 'core/group') {
    const classes = String(block.attrs?.className ?? '').split(/\s+/);
    if (classes.includes('ai-faq-box')) return 'faq';
    if (classes.includes('ai-chatbot-box')) return 'chatbot';
  }
  if (block.blockName === 'core/shortcode' &&
      /^\[aifaq_calculator\s+slug="car-(purchase|cost)-calculator"\]$/.test(block.innerHTML.trim()))
    return 'calculator';
  return null;
}

function flatten(blocks, output = [], parentRemoved = false) {
  for (const b of blocks) {
    const target = kind(b);
    if (b.blockName) output.push({name:b.blockName, target, removed:parentRemoved || Boolean(target)});
    flatten(b.innerBlocks, output, parentRemoved || Boolean(target));
  }
  return output;
}

// Only the reviewed FAQ link is removed. Unexpected embedded content stops the audit.
function verifySpan(text, target, id) {
  if (/<(?:img|figure|video|audio|iframe|source|script|object|embed|picture)\b/i.test(text))
    throw Error('media or code inside selected block');
  if (!['faq','chatbot'].includes(target) && /<!--\s+\/?wp:/i.test(text))
    throw Error('nested content inside standalone block');
  const anchors = text.match(/<a\b[^>]*>/gi) ?? [];
  if (!anchors.length) return 0;
  if (id !== '70820' || target !== 'faq' || anchors.length !== 1 ||
      anchors[0]!=='<a href="'+faqLink+'">') throw Error('unexpected link in selected block');
  return 1;
}

// WordPress determines the tree. Delimiter offsets retain non-target bytes,
// including whitespace, attributes, embeds and unregistered block comments.
export function transform(body, id = '') {
  const tree=flatten(parse(body));
  const before=tree.map(b=>b.name);
  const result={body, before, summary:0, quiz:0, faq:0, chatbot:0, calculator:0, removedLinks:0};
  if (!marker.test(body)) return result;
  const delimiter=/<!--\s+(\/?)wp:([a-z0-9_-]+(?:\/[a-z0-9_-]+)?)(?=\s|\/)([^]*?)-->/g;
  const stack=[], retained=[];
  let offset=0, index=0;
  function remove(start,end,inner,target) {
    if (start<offset) throw Error('overlapping selections');
    result.removedLinks+=verifySpan(inner,target,id);
    retained.push(body.slice(offset,start));
    offset=end;
    result[target]++;
  }
  for (const m of body.matchAll(delimiter)) {
    const [,closing,rawName,attrs]=m;
    const name=rawName.includes('/')?rawName:'core/'+rawName;
    const start=m.index, end=start+m[0].length;
    if (closing) {
      const opening=stack.pop();
      if (!opening || name!==opening.name || attrs.trim()) throw Error('unbalanced block');
      if (opening.target) remove(opening.start,end,body.slice(opening.end,start),opening.target);
    } else {
      const item=tree[index++];
      if (item?.name !== name) throw Error('block tree mismatch');
      if (attrs.trim().endsWith('/')) {
        if (item.target) remove(start,end,'',item.target);
      } else stack.push({...item,start,end});
    }
  }
  if (stack.length || index!==tree.length) throw Error('incomplete block tree');
  retained.push(body.slice(offset));
  result.body=retained.join('');
  const after=flatten(parse(result.body)).map(b=>b.name);
  const expected=tree.filter(b=>!b.removed).map(b=>b.name);
  if (JSON.stringify(expected)!==JSON.stringify(after) || marker.test(result.body))
    throw Error('unresolved widget or changed block order');
  return result;
}
