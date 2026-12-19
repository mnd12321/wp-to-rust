import React,{createContext,useContext,useEffect,useState,useRef,useCallback} from "react";
import {BlockEditorProvider,BlockList,RichText,useBlockProps,WritingFlow,ObserveTyping,store as editor} from "@wordpress/block-editor";
import {SlotFillProvider,Popover} from "@wordpress/components";
import {registerBlockType,createBlock,setDefaultBlockName} from "@wordpress/blocks";
import {useRegistry,useSelect} from "@wordpress/data";
import {registerFormatType,create,slice,applyFormat,removeFormat,toggleFormat,toHTMLString} from "@wordpress/rich-text";
import {Bold,Italic,Link as LinkIcon,ImagePlus,Heading2,TextQuote,List,ListOrdered,Minus,Type,ChevronUp,ChevronDown,Trash2,Plus,Images,Undo2,Redo2,Replace,Image as Pic,LockKeyhole,Check} from "lucide-react";
import {apiBlock,types,blockTitles,blockNames,imageBlock,shortcut,maxCaption} from "./model.mjs";
import {Field,Icon,Modal} from "./common.jsx";
const Context=createContext(null);
const symbols={paragraph:Type,heading:Heading2,quote:TextQuote,list:List,divider:Minus,toc:ListOrdered,image:Pic};
const textual=["paragraph","heading","quote","list"];
export const wpBlock=({kind,...attrs})=>createBlock(blockNames[kind],attrs);
const formats=["core/bold","core/italic","core/link","core/strikethrough"];
for(const [name,title,tagName] of [["core/bold","굵게","strong"],["core/italic","기울임꼴","em"],["core/link","링크","a"],["core/strikethrough","취소선","s"]]){
 registerFormatType(name,{title,tagName,className:null,attributes:tagName==="a"?{url:"href",target:"target",rel:"rel"}:{},edit:()=>null});
}
function html(value){return toHTMLString({value})}
function readCursor(block){
 const container=document.getElementById("block-"+block.clientId);
 const elem=container?.querySelector("[contenteditable=true]");
 const sel=window.getSelection();
 if(elem&&sel?.rangeCount&&elem.contains(sel.anchorNode)&&elem.contains(sel.focusNode)){
   const value=create({element:elem,range:sel.getRangeAt(0)});
   if(value.start!=null&&value.end!=null)return value;
 }
 const value=create({html:block.attributes.html||""});
 return {...value,start:value.text.length,end:value.text.length};
}
function moveCaret(clientId,offset=0){
 requestAnimationFrame(()=>{
  const el=document.getElementById("block-"+clientId)?.querySelector("[contenteditable=true]");
  if(!el)return;
  el.focus({preventScroll:true});
  const range=document.createRange();range.selectNodeContents(el);
  range.collapse(offset!==-1);
  const sel=window.getSelection();sel.removeAllRanges();sel.addRange(range);
  el.scrollIntoView({block:"nearest"});
 })
}
function TextEditor({name,attributes,setAttributes,clientId,isSelected}){
 const ctx=useContext(Context);
 const kind=types[name];
 const registry=useRegistry();
 const actions=registry.dispatch(editor);
 const selector=registry.select(editor);
 const menu=isSelected&&/^\/[^<>\s/]{0,8}$/.test(attributes.html||"");
 const choices=Object.keys(symbols).filter(key=>blockTitles[key].includes(attributes.html?.slice(1)||"")||key.startsWith(attributes.html?.slice(1)||""));
 const [cursor,setCursor]=useState(0);
 const choose=key=>{
   if(key==="toc" && focusOutline(selector,actions,ctx)){
    setAttributes({html:""});return;
   }
   if(key==="image"){
    setAttributes({html:""});
    ctx.choose("insert",items=>actions.replaceBlocks([clientId],items.map(p=>wpBlock(imageBlock(p)))));
   }else{
    const next=wpBlock({kind:key,level:key==="heading"?2:undefined,html:""});
    actions.replaceBlocks([clientId],[next]);moveCaret(next.clientId)
   }
 };
 function keyDown(e){
  if(e.nativeEvent.isComposing||e.keyCode===229)return;
  if(menu&&choices.length&&["ArrowUp","ArrowDown","Enter"].includes(e.key)){
   e.preventDefault();e.stopPropagation();
   if(e.key==="Enter")choose(shortcut(attributes.html)||choices[cursor%choices.length]);
   else setCursor((cursor+choices.length+(e.key==="ArrowDown"?1:-1))%choices.length);
   return;
  }
  if(e.key==="Enter"&&!e.shiftKey&&!e.metaKey&&!e.ctrlKey&&kind!=="list"){
    const current=selector.getBlock(clientId);
    const v=readCursor(current);
    if(!v)return;
    e.stopPropagation();e.preventDefault();
    const left=html(slice(v,0,v.start)),right=html(slice(v,v.end,v.text.length));
    const next=wpBlock({kind:"paragraph",html:right});
    registry.batch(()=>{
      setAttributes({html:left});
      actions.insertBlocks([next],selector.getBlockIndex(clientId)+1);
    });
    moveCaret(next.clientId);
  }
  if(e.key==="Backspace"&&!attributes.html&&selector.getBlockCount()>1){
    e.preventDefault();e.stopPropagation();
    const prev=selector.getPreviousBlockClientId(clientId);
    actions.removeBlocks([clientId]);
    if(prev)moveCaret(prev,-1);
  }
 }
 const props=useBlockProps({className:"writing text-block kind-"+kind,"data-level":kind==="heading"?attributes.level||2:undefined,onKeyDownCapture:keyDown});
 const tagName=kind==="heading"||kind==="quote"?"div":"p";
 return <div {...props}>
  <RichText tagName={tagName} identifier="html" value={attributes.html||""}
   aria-label={blockTitles[kind]} allowedFormats={formats}
   placeholder={kind==="paragraph"?"내용을 입력하거나 / 를 눌러 블록 추가":kind==="list"?"항목을 입력하고 Enter로 줄 바꾸기":blockTitles[kind]+" 입력"}
   onChange={html=>{setCursor(0);setAttributes({html})}}/>
   {menu&&choices.length>0&&<div className="slash" role="listbox" aria-label="블록 종류" contentEditable={false}>
    {choices.map((key,i)=>{const Symbol=symbols[key];return <button type="button" key={key} role="option" aria-selected={i===cursor%choices.length}
       onMouseDown={e=>e.preventDefault()} onClick={()=>choose(key)}><Symbol/>{blockTitles[key]}</button>})}
   </div>}
 </div>
}
function Picture({attributes:a,setAttributes,isSelected}){
 const {photos,featured,setFeatured,choose}=useContext(Context);
 const photo=photos[a.asset];
 return <figure {...useBlockProps({className:"writing picture"})}>
   {photo?<img src={photo.url} alt={a.alt||""} loading="lazy"/>:<div className="image-wait">사진 확인 중</div>}
   {isSelected?<div className="photo-options" contentEditable={false}>
    <div><Field label="캡션" multi rows={2} maxLength={maxCaption} value={a.caption} update={caption=>setAttributes({caption})} placeholder="캡션 입력"/><Field label="사진 출처" value={a.credit} update={credit=>setAttributes({credit})} placeholder="출처"/></div>
    <Field label="대체 텍스트" value={a.alt} update={alt=>setAttributes({alt})}/>
    <div><button className="link" onClick={()=>choose("replace",([item])=>{
     const {kind,...data}=imageBlock(item);setAttributes({...data,variant:undefined})
    })}><Replace/>이미지 교체</button>
    <button className="link" onClick={()=>setFeatured(a.asset)}>{featured===a.asset?<Check/>:<Pic/>}{featured===a.asset?"대표 이미지":"대표 이미지로 설정"}</button></div>
   </div>:<figcaption>{[a.caption,a.credit].filter(Boolean).join(" / ")||"캡션 입력"}</figcaption>}
 </figure>
}
function focusOutline(select,dispatch,ctx){
 const existing=select.getBlocks().find(b=>b.name===blockNames.toc);
 if(!existing)return false;
 dispatch.selectBlock(existing.clientId);
 document.getElementById("block-"+existing.clientId)?.scrollIntoView({block:"nearest"});
 ctx.info("이미 추가한 목차로 이동했습니다.");
 return true;
}
function Contents(){
 const blocks=useSelect(s=>s(editor).getBlocks(),[]);
 const registry=useRegistry();
 const headings=blocks.filter(b=>b.name===blockNames.heading)
   .map(b=>({id:b.clientId,level:b.attributes.level||2,text:create({html:b.attributes.html||""}).text.trim()}))
   .filter(b=>b.text);
 function focus(id){
   registry.dispatch(editor).selectBlock(id);
   moveCaret(id,-1);
 }
 return <div {...useBlockProps({className:"writing writing-toc"})} contentEditable={false}>
   <strong>목차</strong>
   {headings.length?<ol>{headings.map(b=><li key={b.id} className={"level-"+b.level}>
      <button type="button" onClick={()=>focus(b.id)}>{b.text}</button>
   </li>)}</ol>:<p>소제목을 추가하면 자동으로 표시됩니다.</p>}
 </div>
}
function Divider(){return <div {...useBlockProps({className:"writing divider"})}><hr/></div>}
function Legacy({attributes}){return <div {...useBlockProps({className:"writing legacy"})}><b><LockKeyhole/>{attributes.html?"원문 보존":"기존 광고 위치 · 표시 안 함"}</b><p>{(attributes.html||"").replace(/<[^>]*>/g," ")}</p></div>}
for(const [kind,name] of Object.entries(blockNames)){
 registerBlockType(name,{
  apiVersion:3,title:blockTitles[kind],category:kind==="image"?"media":"text",
  attributes:{html:{type:"string",default:""},sourceKey:{type:"string"},level:{type:"number"},asset:{type:"number"},variant:{type:"string"},alt:{type:"string"},caption:{type:"string"},credit:{type:"string"}},
  supports:{html:false,reusable:false,customClassName:false,inserter:kind!=="legacy"&&kind!=="image",className:false},
  edit:kind==="image"?Picture:kind==="legacy"?Legacy:kind==="divider"?Divider:kind==="toc"?Contents:TextEditor,
  save:({attributes:a})=>textual.includes(kind)?<RichText.Content tagName="p" value={a.html||""}/>:null
 })
}
setDefaultBlockName("core/paragraph");
const settings={hasFixedToolbar:true,canUserUseUnfilteredHTML:false,canLockBlocks:false,disableCustomColors:true,allowedBlockTypes:Object.values(blockNames),__experimentalFeatures:{blockVisibility:{allowEditing:false}}};
function Inner({undo,redo,canUndo,canRedo,refActions}){
 const registry=useRegistry(),ctx=useContext(Context);
 const dispatch=registry.dispatch(editor),select=registry.select(editor);
 const selected=useSelect(s=>s(editor).getSelectedBlockClientId(),[]);
 const active=useSelect(s=>selected?s(editor).getBlockName(selected):null,[selected]);
 const kind=types[active];
 const [url,setUrl]=useState(null),[menu,toggleMenu]=useState(false);
 const methods=useRef(null);const last=useRef(null);
 if(selected)last.current=selected;
 const current=()=>select.getBlock(select.getSelectedBlockClientId()||last.current);
 const insert=(items,block=current(),cursor=null)=>{
    if(!items.length)return;
    if(items[0].kind==="toc"&&focusOutline(select,dispatch,ctx))return;
    const next=items.map(wpBlock),at=block?select.getBlockIndex(block.clientId):-1;
    const isText=block&&textual.includes(types[block.name]);
    // Media goes after a selection. Gutenberg's slice defaults to the selection end.
    if(isText&&cursor&&cursor.end>0&&cursor.end<cursor.text.length){
      const left=html(slice(cursor,0,cursor.end));
      const right=html(slice(cursor,cursor.end,cursor.text.length));
      registry.batch(()=>{
        dispatch.updateBlockAttributes(block.clientId,{html:left});
        dispatch.insertBlocks([...next,wpBlock({kind:"paragraph",html:right})],at+1);
      })
    }else if(block?.name==="core/paragraph"&&!block.attributes.html){
      dispatch.replaceBlocks([block.clientId],next)
    }else dispatch.insertBlocks(next,at<0?select.getBlockCount():cursor?.end===0?at:at+1);
    if(items[0].kind!=="image")moveCaret(next[0].clientId);
 };
 const media=(files=[])=>{
    const b=current();const cursor=b&&textual.includes(types[b.name])?readCursor(b):null;
    ctx.choose("insert",items=>insert(items.map(imageBlock),b,cursor),files);
 };
 const format=(type)=>{
   const b=current();
   if(!b||!textual.includes(types[b.name]))return;
   const v=readCursor(b);
   if(v.start===v.end){ctx.info("서식을 적용할 문구를 먼저 선택해 주세요.");return}
   if(type==="link"){
    const link=(v.formats[v.start]||[]).find(f=>f.type==="core/link");
    setUrl({v,b,href:link?.attributes?.url||"",existing:!!link});return;
   }
   const next=toggleFormat(v,{type:"core/"+type});
   dispatch.updateBlockAttributes(b.clientId,{html:html(next)});dispatch.selectionChange(b.clientId,"html",v.start,v.end)
 };
 const commitLink=ev=>{
  ev.preventDefault();
  const {b,v,href}=url; const value=href.trim();
  if(value&&!/^https?:\/\/[^ ]+|^\/(?!\/)[^\s]*$|^mailto:[^ ]+$/i.test(value)){setUrl({...url,error:"https:// 또는 / 로 시작하는 주소를 입력하세요."});return}
  const next=value?applyFormat(v,{type:"core/link",attributes:{url:value}}):removeFormat(v,"core/link");
  dispatch.updateBlockAttributes(b.clientId,{html:html(next)});setUrl(null);
 };
 refActions.current={media,focus:()=>{
  const top=select.getBlocks()[0];
  if(top&&textual.includes(types[top.name])){dispatch.selectBlock(top.clientId);moveCaret(top.clientId);}
  else{const block=wpBlock({kind:"paragraph"});dispatch.insertBlocks([block],0);moveCaret(block.clientId)}
 }};
 const transform=target=>{
  const old=current();
  if(old&&textual.includes(types[old.name])&&textual.includes(target)){
   const next=wpBlock({kind:target,html:old.attributes.html,sourceKey:old.attributes.sourceKey,level:target==="heading"?2:undefined});
   dispatch.replaceBlocks([old.clientId],[next]);moveCaret(next.clientId,-1);
  }else insert([{kind:target}])
 };
 const onKeyboard=e=>{
    if(e.nativeEvent.isComposing||!(e.ctrlKey||e.metaKey)||e.target.closest("input,textarea"))return;
    const key=e.key.toLowerCase();
    if(["b","i","k","z","y"].includes(key)){
      e.stopPropagation();e.preventDefault();
      if(key==="z"||key==="y"){e.shiftKey||key==="y"?redo():undo()}
      else format({b:"bold",i:"italic",k:"link"}[key]);
    }
 };
 return <>
  <div className="format-bar" role="toolbar" aria-label="본문 편집" ref={methods} onMouseDown={e=>{if(!e.target.closest("select"))e.preventDefault()}}>
   <div className="insert-menu">
    <button className="icon blue" title="블록 추가" aria-label="블록 추가" aria-expanded={menu} onClick={()=>toggleMenu(!menu)}><Plus/></button>
    {menu&&<div className="slash tool-menu">{Object.entries(symbols).map(([key,IconType])=><button key={key} onClick={()=>{toggleMenu(false);key==="image"?media():insert([{kind:key}])}}><IconType/>{blockTitles[key]}</button>)}</div>}
   </div>
   <Icon label="실행 취소" disabled={!canUndo} onClick={undo}><Undo2/></Icon>
   <Icon label="다시 실행" disabled={!canRedo} onClick={redo}><Redo2/></Icon>
   <i/>
   <select value={kind||"paragraph"} onChange={e=>transform(e.target.value)} aria-label="블록 형식">
    {textual.map(key=><option key={key} value={key}>{blockTitles[key]}</option>)}
    {kind&&!textual.includes(kind)&&<option value={kind}>{blockTitles[kind]}</option>}
   </select>
   {kind==="heading"&&<select aria-label="제목 단계" value={current()?.attributes.level||2} onChange={e=>dispatch.updateBlockAttributes(selected,{level:Number(e.target.value)})}><option value="2">H2</option><option value="3">H3</option><option value="4">H4</option><option value="5">H5</option><option value="6">H6</option></select>}
   <Icon label="굵게" onClick={()=>format("bold")}><Bold/></Icon>
   <Icon label="기울임꼴" onClick={()=>format("italic")}><Italic/></Icon>
   <Icon label="링크" onClick={()=>format("link")}><LinkIcon/></Icon>
   <i/>
   <button className="photo-tool" onClick={()=>media()}><ImagePlus/>미디어 추가</button>
   <span className="stretch"/>
   <Icon label="블록 위로" disabled={!selected||select.getBlockIndex(selected)<=0} onClick={()=>dispatch.moveBlocksUp([selected])}><ChevronUp/></Icon>
   <Icon label="블록 아래로" disabled={!selected||select.getBlockIndex(selected)>=select.getBlockCount()-1} onClick={()=>dispatch.moveBlocksDown([selected])}><ChevronDown/></Icon>
   <Icon label="블록 삭제" disabled={!selected||kind==="legacy"} onClick={()=>dispatch.removeBlocks([selected])}><Trash2/></Icon>
  </div>
  {url&&<Modal title="링크 편집" onClose={()=>setUrl(null)}><form onSubmit={commitLink} className="dialog-content">
   <Field label="링크 주소" value={url.href} update={href=>setUrl({...url,href})} autoFocus placeholder="https://"/>{url.error&&<p role="alert">{url.error}</p>}
   <button className="btn primary" type="submit">{url.existing&&!url.href?"링크 해제":"적용"}</button>
  </form></Modal>}
  <div className="editor-styles-wrapper block-editor-writing-flow writing-sheet" onKeyDownCapture={onKeyboard} onPointerDown={()=>toggleMenu(false)}>
    <WritingFlow><ObserveTyping><BlockList renderAppender={false}/></ObserveTyping></WritingFlow>
    <button className="tail" onClick={()=>{
       const b=wpBlock({kind:"paragraph"});dispatch.insertBlocks([b],select.getBlockCount());moveCaret(b.clientId)
    }}><Plus/>문단 추가</button>
  </div>
  <Popover.Slot/>
 </>
}
export default function Blocks({initial,onChange,ctx,refActions}){
 const [items,setItems]=useState(()=>initial.length?initial.map(wpBlock):[wpBlock({kind:"paragraph"})]);
 const now=useRef(items),past=useRef([]),future=useRef([]),last=useRef(0);
 const changeRef=useRef(onChange);changeRef.current=onChange;
 const commit=useCallback(next=>{
    let values;
    try{values=next.map(apiBlock)}catch(e){ctx.info(e.message);return}
    now.current=next;setItems(next);changeRef.current(values);
 },[]);
 const update=useCallback(next=>{
   const old=now.current;
   if(JSON.stringify(next.map(apiBlock))===JSON.stringify(old.map(apiBlock))){now.current=next;setItems(next);return;}
   const t=Date.now();
   if(t-last.current>650||next.length!==old.length||!past.current.length){
     past.current=[...past.current.slice(-69),old];
   }
   last.current=t;future.current=[];commit(next);
 },[]);
 const back=(from,to)=>{if(!from.current.length)return;to.current.push(now.current);last.current=0;commit(from.current.pop())};
 return <Context.Provider value={ctx}><SlotFillProvider>
   <BlockEditorProvider value={items} onInput={update} onChange={update} settings={settings}>
    <Inner refActions={refActions} undo={()=>back(past,future)} redo={()=>back(future,past)} canUndo={!!past.current.length} canRedo={!!future.current.length}/>
   </BlockEditorProvider>
 </SlotFillProvider></Context.Provider>
}
