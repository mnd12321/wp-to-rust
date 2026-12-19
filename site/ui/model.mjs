export const maxCaption=12000;
export const sections={economy:"경제",car:"자동차",realestate:"부동산",society:"사회",military:"밀리터리",news:"뉴스",finance:"금융",international:"국제",entertainment:"연예",biz:"비즈",headline:"헤드라인",ai:"AI",uncategorized:"Uncategorized"};
export const statuses={all:"전체",published:"발행됨",draft:"임시글",scheduled:"예약됨",trash:"휴지통"};
export const blockTitles={paragraph:"문단",heading:"소제목",quote:"인용",list:"목록",divider:"구분선",toc:"목차",image:"이미지",legacy:"원문 보존"};
export const blockNames={paragraph:"core/paragraph",heading:"econ/heading",quote:"econ/quote",list:"econ/list",divider:"econ/divider",toc:"econ/toc",image:"econ/image",legacy:"econ/legacy"};
export const types=Object.fromEntries(Object.entries(blockNames).map(([k,v])=>[v,k]));
export function apiBlock({name,attributes}){
 const kind=types[name];
 if(!kind)throw Error("저장할 수 없는 블록입니다.");
 const result={kind};
 for(const field of ["sourceKey","variant","html","level","asset","alt","caption","credit"]){
  const data=attributes[field];
  if(data!=null && data!=="" && data!==0)result[field]=field==="html"?String(data):data;
 }
 return result;
}
export function coverAdvice(photo){
 if(!Number.isSafeInteger(photo?.width)||!Number.isSafeInteger(photo?.height)||photo.width<1||photo.height<1)return null;
 const {width,height}=photo;
 return {wide:width>=1200,detailed:width*height>300000,ratio:width*9===height*16};
}
export function blank(){
 return {title:"",slug:"",author:"편집국",category:"economy",categories:["economy"],tags:[],excerpt:"",seoTitle:"",seoDescription:"",focus:"",featured:null,blocks:[{kind:"paragraph",html:""}]};
}
export function splitTags(text){return Array.from(new Set(text.split(/[,，\n]/).map(v=>v.trim()).filter(Boolean)))}
export function renderLocalTime(s){return s?new Date(new Date(s).getTime()+9*3600000).toISOString().slice(0,16):""}
export function dateTime(s){
 const v=renderLocalTime(s);
 return v?v.replaceAll("-",".").replace("T"," "):"";
}
export function requestFor(post,doc,action,when="",previous){
 const req={id:post?.id??null,base:post?.version??0,doc,action,when};
 const {request,...last}=previous||{};
 return {...req,request:request&&JSON.stringify(last)===JSON.stringify(req)?request:crypto.randomUUID()};
}
export function recover(post,draft){
 if(!draft?.doc||draft.id!==(post?.id??null)||(!draft.request&&JSON.stringify(post?.doc)===JSON.stringify(draft.doc)))return null;
 return (post?.version??0)===draft.base?"resume":"conflict";
}
export function shortcut(s){
 if(!s.startsWith("/"))return null;
 const key=s.slice(1).toLowerCase();
 return Object.keys(blockTitles).find(k=>k!=="legacy"&&(k===key||blockTitles[k]===key))||null;
}
export async function queueFiles(files,upload,old=[],changed=()=>{}){
 const items=files.map((file,i)=>old[i]?.item?old[i]:{file});
 changed([...items]);
 for(let i=0;i<files.length;i++){
  if(items[i].item)continue;
  const file=files[i];items[i]={file,pending:true};changed([...items]);
  try{items[i]={file,item:await upload(file)}}
  catch(e){items[i]={file,error:e.message||"업로드를 완료하지 못했습니다."}}
  changed([...items]);
 }
 return items;
}
export async function saveBeforeInsert(list,flush){
 if(!flush)return list;
 const item=await flush();
 return item?list.map(k=>k.id===item.id?item:k):null;
}
export function imageBlock(item){
 return {kind:"image",asset:item.id,caption:item.caption||"",credit:item.credit||"",alt:item.alt||""};
}
export function photoIds(doc){
 return [...new Set([doc.featured,...doc.blocks.map(b=>b.asset)].filter(Boolean))];
}
