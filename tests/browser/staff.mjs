// Isolated, ephemeral WebAuthn authenticator. Never exercise a user's credentials.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {randomUUID} from "node:crypto";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright-core";
import {blank} from "../../site/ui/model.mjs";

assert.equal(process.env.ECON_INTEGRATION_TEST,"disposable");
assert.equal(process.env.ECON_LOOP_PORT,"4281");
assert.match(process.env.ECON_TEST_RUN||"",/^\d+$/);
const ops=fileURLToPath(new URL("../../site/ops/",import.meta.url));
assert.equal(execFileSync(ops+"compose.sh",["port","gateway","4280"],{encoding:"utf8"}).trim(),"127.0.0.1:4281");
const sql=input=>execFileSync(ops+"psql.sh",["-qAt"],{encoding:"utf8",input,stdio:["pipe","pipe","pipe"]}).trim();
const origin="http://localhost:4281";
assert.equal(sql("SELECT origin FROM staff_control"),origin);
const group="s"+randomUUID().replaceAll("-","").slice(0,9);
const browser=await chromium.launch({channel:"chrome",headless:true});
const errors=[];
const button=(p,name)=>p.getByRole("button",{name,exact:true});
const box=async (p,w)=>{
  await p.setViewportSize({width:w,height:860});
  assert.ok(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),"layout "+w);
};
async function user(name,role,own=false,deleteOK=false){
  const login=group+name;
  const byline="시험 "+name;
  sql(`INSERT INTO staff_accounts(login,byline,role,own_only,may_delete) VALUES('${login}','${byline}','${role}',${own},${deleteOK})`);
  const issue=()=>sql(`SELECT staff_new_invite('${login}')`);
  const code=issue();
  const context=await browser.newContext({baseURL:origin,serviceWorkers:"block",locale:"ko-KR",timezoneId:"Asia/Seoul"});
  await context.route("**/*",route=>{
    if(new URL(route.request().url()).origin!==origin){errors.push("unexpected remote request");return route.abort()}
    return route.continue();
  });
  const page=await context.newPage();
  page.setDefaultTimeout(8000);
  page.on("pageerror",e=>errors.push(e.name));
  const dev=await context.newCDPSession(page);
  await dev.send("WebAuthn.enable");
  await dev.send("WebAuthn.addVirtualAuthenticator",{options:{
    protocol:"ctap2",transport:"internal",hasResidentKey:true,hasUserVerification:true,
    isUserVerified:true,automaticPresenceSimulation:true
  }});
  await page.goto("/desk");
  assert.equal(page.url(),origin+"/desk/sign-in");
  await button(page,"초대 코드로 패스키 등록").click();
  if(role==="admin")for(const w of [320,390,768,1366])await box(page,w);
  await page.getByLabel("계정 아이디").fill(login);
  await page.getByLabel("초대 코드",{exact:true}).fill(code);
  const started=page.waitForResponse(r=>r.url().endsWith("/api/session/start"));
  await button(page,"이 기기에 패스키 등록").click();
  const start=await started;
  assert.equal(start.status(),200);
  const opts=(await start.json()).options;
  assert.equal(opts.rp.id,"localhost");
  assert.equal(opts.authenticatorSelection.userVerification,"required");
  await page.waitForURL("**/desk");
  await page.getByRole("heading",{name:"글 관리"}).waitFor();
  assert.equal(await page.getByRole("link",{name:"댓글",exact:true}).count(),Number(!own&&["admin","editor"].includes(role)));
  const cookies=await context.cookies();
  const [cookie]=cookies.filter(c=>c.name==="__Host-econ4281");
  assert.ok(cookie?.httpOnly&&cookie.secure&&cookie.sameSite==="Strict"&&cookie.path==="/");
  assert.equal(await page.evaluate(()=>document.cookie.includes("econ4281")),false);
  const member=await page.evaluate(async()=>await (await fetch("/api/session")).json());
  assert.equal(member.mode,"passkey");assert.equal(member.role,role);assert.equal(member.byline,byline);
  const request=async (path,status=200,method="GET",data,seen=member.id)=>{
    const result=await page.evaluate(async({path,method,data,seen})=>{
      const headers={"X-Econ-Editor":"1","X-Econ-Actor":seen};
      const body=data===undefined?undefined:JSON.stringify(data);
      if(body)headers["Content-Type"]="application/json";
      const res=await fetch(path,{method,body,headers});
      const value=res.headers.get("content-type")?.includes("application/json")?await res.json():null;
      return [res.status,value];
    },{path,method,data,seen});
    assert.equal(result[0],status,method+" "+path+" "+result[0]+" expected "+status);
    return result[1];
  };
  await request("/api/session/start",401,"POST",{login,invite:code});
  assert.equal(sql(`SELECT count(*) FROM staff_invites i JOIN staff_accounts u ON i.account=u.id WHERE u.login='${login}'`),"0");
  const save=async (payload,status=200)=>request("/api/articles",status,"POST",payload);
  const make=(action="save",other={})=>({
    request:randomUUID(),action,id:null,base:0,when:"",
    doc:{...blank(),title:group+" 테스트 원고",author:byline,slug:login+"-sample",blocks:[{kind:"paragraph",html:"합성 문단입니다."}]},
    ...other
  });
  return {context,page,request,login,byline,member,save,make,issue};
}
try{
  const admin=await user("lead","admin",false,true);
  console.log("Invitation, verified registration, one-time use and protected cookie OK");
  const initial=admin.page;
  const old=await admin.context.cookies();
  await initial.getByRole("button",{name:/로그아웃/}).click();
  await initial.waitForURL("**/desk/sign-in");
  await button(initial,"패스키로 로그인").waitFor();
  await admin.request("/api/session",401);
  await initial.getByLabel("계정 아이디").fill(admin.login);
  await button(initial,"패스키로 로그인").click();
  await initial.waitForURL("**/desk");
  assert.ok((await admin.context.cookies())[0].value!==old[0].value);
  await admin.request("/api/session");
  console.log("Reauthentication with a virtual Chrome passkey and logout rotation OK");
  if(sql("SELECT count(*) FROM staff_accounts WHERE active AND role='admin'")==="1"){
    assert.throws(()=>sql(`UPDATE staff_accounts SET active=false WHERE login='${admin.login}'`));
  }
  assert.throws(()=>sql(`DELETE FROM staff_keys WHERE account=(SELECT id FROM staff_accounts WHERE login='${admin.login}')`));
  const writer=await user("writer","author");
  const helper=await user("helper","contributor");
  const editor=await user("desk","editor");
  const restricted=await user("limited","editor",true);
  for(const p of [writer,helper,restricted]){
    await p.request("/api/operations",403);
    await p.request("/api/operations",403,"POST",{action:"clear",version:1});
    await p.request("/api/delivery",403);
    await p.request("/api/delivery/1",403,"POST",{attempts:3,generation:1});
    await p.request("/api/distribution",403);
    await p.request("/api/distribution/1",403);
    await p.request("/api/distribution/1",403,"POST",{mode:"remove",headline:"",version:0,live:1});
    await p.request("/api/automation",403);
    await p.request("/api/automation/1",403);
    await p.request("/api/automation/1",403,"POST",{action:"manual",serial:1,base:1});
    await p.request("/api/review",403);
    await p.request("/api/review/1",403,"POST",{action:"verify"});
    await p.request("/api/comments",403);
    await p.request("/api/comments/1",403,"POST",{action:"approve",version:1});
    assert.equal((await p.request("/api/articles")).total,0);
  }
  await editor.request("/api/review");
  await editor.request("/api/operations",403);
  await editor.request("/api/operations",403,"POST",{action:"disable",version:1});
  await admin.request("/api/operations");
  await editor.request("/api/delivery");
  await editor.request("/api/delivery/1",403,"POST",{attempts:3,generation:1});
  await editor.request("/api/distribution");
  await editor.request("/api/automation");
  // Anonymous clients must not cache draft failures. After a staff publication
  // the same file URL is public, and hiding the draft closes it again.
  const auto=Number(sql("SELECT article_id FROM automation_jobs WHERE state='ready' AND expected=6 LIMIT 1"));
  assert(auto>0);
  const autoRow=await editor.request("/api/articles/"+auto);
  assert(autoRow.autoDraft);
  await helper.request("/api/articles/"+auto,404);
  const imagePath=(await editor.request("/api/media/"+autoRow.doc.featured)).url;
  const anon=await browser.newContext({baseURL:origin,serviceWorkers:"block"});
  const mediaStatus=async code=>{
    const r=await anon.request.get(imagePath,{maxRedirects:0});
    assert.equal(r.status(),code);
    assert.ok(r.headers()["cache-control"].includes("no-store"));
  };
  await mediaStatus(404);
  const autoPub=await admin.save(admin.make("publish",{id:auto,base:autoRow.version,doc:{...autoRow.doc,slug:group+"-photo"}}));
  await mediaStatus(200);
  await admin.save(admin.make("unpublish",{id:auto,base:autoPub.version,doc:autoPub.doc}));
  await mediaStatus(404);
  await anon.close();
  console.log("Draft asset 404, visible only while published, no-store and staff-only modifications OK");
  await editor.request("/api/comments");
  await admin.request("/api/inquiries");
  for (const p of [writer,helper,editor,restricted]){
    await p.request("/api/inquiries",403);
    await p.request("/api/inquiries/1",403);
    await p.request("/api/inquiries/export",403,"POST",{state:"pending",page:1});
    await p.request("/api/inquiries/1",403,"POST",{version:1,action:"resolve"});
  }
  console.log("Contact contents and exports restricted to administrators OK");
  const upload=await writer.page.evaluate(async key=>{
    const canvas=document.createElement("canvas");canvas.width=256;canvas.height=123;
    const ctx=canvas.getContext("2d");ctx.fillStyle="#234585";ctx.fillRect(0,0,256,123);
    ctx.fillStyle="white";ctx.fillText(crypto.randomUUID(),11,40);
    const data=new FormData();
    data.append("file",await new Promise(ok=>canvas.toBlob(ok,"image/png")),"원고사진.png");
    const res=await fetch("/api/media",{method:"POST",body:data,headers:{"X-Econ-Editor":"1","X-Econ-Actor":key}});
    return {status:res.status,photo:await res.json()};
  },writer.member.id);
  assert.equal(upload.status,200);
  const pic=upload.photo;
  for(const path of [pic.url,pic.thumb,"/api/media/"+pic.id]){
    await writer.request(path);
    await editor.request(path);
    await helper.request(path,404);
  }
  const update={version:1,alt:"편집 전 사진",caption:"캡션",credit:"시험",description:"제휴용"};
  await helper.request("/api/media/"+pic.id,404,"PUT",update);
  assert.equal((await helper.request("/api/media?ids="+pic.id)).total,0);
  await writer.request("/api/media/"+pic.id,200,"PUT",update);
  const payload=writer.make();
  payload.doc.featured=pic.id;
  const draft=await writer.save(payload);
  assert.equal((await writer.save(payload)).id,draft.id);
  await editor.save(payload,409);
  const receipt="/api/articles/settle";
  assert.deepEqual(await writer.request(receipt,200,"POST",payload),{state:"stored",article:draft,savedVersion:1});
  await editor.request(receipt,409,"POST",payload);
  await writer.request(receipt,401,"POST",payload,helper.member.id);
  await writer.request(receipt,409,"POST",{...payload,doc:{...payload.doc,title:"다른 초안"}});
  await helper.request(receipt,403,"POST",helper.make("publish"));
  await helper.request(receipt,404,"POST",helper.make("save",{id:draft.id,base:1}));
  const own=writer.make("save",{id:draft.id,base:1});
  await writer.request("/api/articles",401,"POST",own,helper.member.id);
  await writer.save({...own,doc:{...own.doc,author:admin.byline}},403);
  for(const path of ["/api/articles/"+draft.id,"/api/articles/"+draft.id+"/versions","/api/articles/"+draft.id+"/versions/1","/preview/"+draft.id,"/preview/"+draft.id+"/?amp=1"]){
    await writer.request(path);await editor.request(path);
    await helper.request(path,404);await restricted.request(path,404);
  }
  for(const limited of [helper,restricted]){
    const all=await limited.request("/api/articles?q="+group);
    assert.equal(all.total,0);assert.deepEqual(all.authors,[]);
    assert.deepEqual(all.counts,{});
    await limited.save(limited.make("save",{id:draft.id,base:1}),404);
    const shared=limited.make();shared.doc.featured=pic.id;
    await limited.save(shared,404);
  }
  console.log("Draft, history, preview, moderation, media, role overrides and replay scopes OK");
  const child=await helper.save(helper.make());
  for(const action of ["publish","schedule","unpublish","cancel","trash","restore"])await helper.save(helper.make(action,{id:child.id,base:1}),403);
  await writer.save(writer.make("trash",{id:draft.id,base:1}),403);
  await editor.save(editor.make("trash",{id:draft.id,base:1}),403);
  const approved=await editor.save(editor.make("publish",{id:child.id,base:1,doc:child.doc}));
  assert.equal(approved.liveVersion,2);
  await helper.request("/api/articles/"+child.id,404);
  await helper.save(helper.make("save",{id:child.id,base:2}),404);
  const published=await writer.save(writer.make("publish",{id:draft.id,base:1,doc:draft.doc}));
  assert.equal(published.liveVersion,2);
  const ownPublished=await writer.request("/api/articles?status=published");
  assert.deepEqual(ownPublished.items.map(item=>item.id),[draft.id]);
  assert.deepEqual(ownPublished.authors,[writer.byline]);
  assert.equal(ownPublished.total,1);
  const noLongerEditable=await helper.request("/api/articles?status=published");
  assert.equal(noLongerEditable.total,0);
  assert.deepEqual(noLongerEditable.authors,[]);
  assert.deepEqual(noLongerEditable.counts,{});
  const shared=await helper.request("/api/media/"+pic.id);
  assert.equal(shared.readOnly,true);
  await helper.request("/api/media/"+pic.id,404,"PUT",{...update,version:2});
  await helper.request(pic.url);
  const retired=await admin.save(admin.make("unpublish",{id:draft.id,base:2,doc:draft.doc}));
  await helper.request(pic.url,404);
  assert.equal(retired.status,"draft");
  const later=new Date(Date.now()+48*3600000).toISOString().slice(0,16);
  const reservation=await writer.save(writer.make("schedule",{id:draft.id,base:3,doc:draft.doc,when:later}));
  assert.ok(reservation.scheduledAt);
  const invite=writer.issue();
  sql(`UPDATE staff_accounts SET role='contributor' WHERE login='${writer.login}';
      UPDATE articles SET due=now()-interval '1 minute' WHERE id=${draft.id}`);
  await writer.request("/api/session",401);
  await writer.request(receipt,401,"POST",payload);
  await writer.save(payload,401);
  await writer.request("/api/session/start",401,"POST",{login:writer.login,invite});
  let held;
  for (let n=0;n<40;n++){
    held=await admin.request("/api/articles/"+draft.id);
    if(held.permissionHold)break;
    await new Promise(resolve=>setTimeout(resolve,300));
  }
  assert.ok(held.permissionHold&&!held.liveVersion&&!held.mediaHold);
  const revised=await editor.save(editor.make("publish",{id:draft.id,base:4,doc:draft.doc}));
  assert.ok(revised.liveVersion&&!revised.permissionHold&&!revised.scheduledAt);
  assert.equal(sql(`SELECT count(*) FROM staff_audit WHERE action='schedule_held' AND object_id=${draft.id}`),"1");
  console.log("Publishing duties, visibility changes, revocation and scheduler re-approval OK");
  await helper.page.goto("/desk/new");
  await button(helper.page,"임시 저장").waitFor();
  assert.equal(await button(helper.page,"발행").count(),0);
  await helper.page.getByLabel("작성자",{exact:true}).waitFor();
  assert.ok(await helper.page.getByLabel("작성자",{exact:true}).isDisabled());
  for(const w of [320,390,768,1366])await box(helper.page,w);
  assert.deepEqual(errors,[]);
}finally{
  await browser.close();
}
