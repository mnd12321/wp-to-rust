import React from "react";
import {createRoot} from "react-dom/client";
import Posts from "./posts.jsx";
import Inspection from "./inspection.jsx";
import Inquiries from "./inquiries.jsx";
import Distribution from "./distribution.jsx";
import Delivery from "./delivery.jsx";
import Operations from "./operations.jsx";
import Redirects from "./redirects.jsx";
import "./redirects.css";
import Automation from "./automation.jsx";
import Discussions from "./discussions.jsx";
import {Library} from "./library.jsx";
import EditorPage from "./editor.jsx";
import {api,member,clearDrafts,ErrorBox} from "./common.jsx";
import SignIn from "./sign-in.jsx";
import "@wordpress/components/build-style/style.css";
import "@wordpress/block-editor/build-style/style.css";
import "./desk.css";
import "./writing.css";
import "./inspection.css";
import "./inquiries.css";
import "./automation.css";
import "./distribution.css";
import "./delivery.css";
import "./operations.css";

const root=createRoot(document.getElementById("editor"));
const path=location.pathname.replace(/\/$/,"");
const edit=/^\/desk\/edit\/([1-9][0-9]*)$/.exec(path);
function signIn(expired=false){
 document.title="로그인 ‹ 이콘밍글 편집실";
 if(path!=="/desk/sign-in")history.replaceState(null,"","/desk/sign-in");
 root.render(<SignIn expired={expired}/>);
}
async function boot(){
 if(path==="/desk/sign-in"){signIn();return}
 try{Object.assign(member,await api("session"))}catch(e){
    if(e.status===401){signIn(true);return}
    root.render(<main className="frame"><ErrorBox error={e.message}/></main>);
    return;
 }
 if(member.id){
    window.addEventListener("desk-expired",()=>signIn(true),{once:true});
    window.addEventListener("pageshow",e=>{if(e.persisted)location.reload()});
    if("BroadcastChannel" in window){
      const channel=new BroadcastChannel("econ-desk");
      channel.onmessage=e=>{if(!member.signingOut&&e.data==="signed-out"){clearDrafts();signIn(true)}};
    }
 }
 const heading=path==="/desk/redirects"?"주소 관리":path==="/desk/operations"?"운영 상태":path==="/desk/delivery"?"발행 알림":path==="/desk/distribution"?"피드 관리":path==="/desk/automation"?"자동 초안":path==="/desk/inquiries"?"문의함":edit?"글 편집":path==="/desk/new"?"새 글 쓰기":path==="/desk/media"?"미디어":path==="/desk/comments"?"댓글 관리":path==="/desk/review"?"이관 검수":"글 관리";
 document.title=heading+" ‹ 이콘밍글 편집실";
 root.render(path==="/desk/redirects"?<Redirects/>:path==="/desk/operations"?<Operations/>:path==="/desk/delivery"?<Delivery/>:path==="/desk/distribution"?<Distribution/>:path==="/desk/automation"?<Automation/>:path==="/desk/inquiries"?<Inquiries/>:path==="/desk/review"?<Inspection/>:path==="/desk/comments"?<Discussions/>:path==="/desk/media"?<Library/>:edit||path==="/desk/new"?<EditorPage id={edit?.[1]}/>:<Posts/>);
}
boot();
