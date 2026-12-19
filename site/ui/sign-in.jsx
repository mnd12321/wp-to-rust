import React,{useState} from "react";
import {Fingerprint,KeyRound,LockKeyhole} from "lucide-react";
import {api,Brand,ErrorBox} from "./common.jsx";
import "./staff.css";

export default function SignIn({expired=false}){
 const [enroll,mode]=useState(false);
 const [error,fail]=useState(""),[busy,wait]=useState(false);
 const available=window.isSecureContext&&window.PublicKeyCredential?.parseCreationOptionsFromJSON
    &&window.PublicKeyCredential?.parseRequestOptionsFromJSON&&window.PublicKeyCredential?.prototype.toJSON;
 const submit=async e=>{
   e.preventDefault();
   if(busy||!available)return;
   const form=e.currentTarget;
   const first={login:form.elements.login.value.trim()};
   if(enroll)first.invite=form.elements.invite.value.trim();
   fail("");wait(true);
   try{
     const {ticket,options,enroll:create}=await api("session/start",{method:"POST",body:first});
     const credential=create
       ?await navigator.credentials.create({publicKey:PublicKeyCredential.parseCreationOptionsFromJSON(options)})
       :await navigator.credentials.get({publicKey:PublicKeyCredential.parseRequestOptionsFromJSON(options)});
     if(!credential)throw new Error("기기에서 인증을 완료해 주세요.");
     await api("session/finish",{method:"POST",body:{ticket,credential:credential.toJSON()}});
     if(enroll)form.reset();
     location.replace("/desk");
   }catch(err){
     fail(err instanceof DOMException?"기기 인증을 완료하지 못했습니다. 패스키를 확인하고 다시 시도해 주세요.":err.message);
   }finally{wait(false)}
 };
 return <main className="gate"><div className="access-box">
  <Brand/>
  <div className="access-copy">
    <h1>{enroll?"패스키 등록":"편집실 로그인"}</h1>
    <p>{enroll?"관리자에게 받은 일회용 초대 코드는 15분 동안 유효합니다.":expired?"세션이 끝났습니다. 다시 로그인해 주세요.":"계정 아이디를 입력하고 기기에서 본인 인증을 완료해 주세요."}</p>
  </div>
  <form onSubmit={submit}>
    <label className="field"><span>계정 아이디</span><input name="login" autoComplete="username" autoCapitalize="none" required minLength={3} maxLength={48} disabled={busy} placeholder="아이디 입력"/></label>
    {enroll&&<label className="field"><span>초대 코드</span><input name="invite" type="password" autoComplete="off" required minLength={64} maxLength={64} disabled={busy} placeholder="발급받은 코드를 붙여넣으세요"/></label>}
    <ErrorBox error={!available?"패스키를 지원하는 최신 브라우저가 필요합니다.":error}/>
    <button className="btn primary" type="submit" disabled={busy||!available}>{enroll?<KeyRound/>:<Fingerprint/>}{busy?"인증 대기 중":enroll?"이 기기에 패스키 등록":"패스키로 로그인"}</button>
  </form>
  <button className="link" disabled={busy} onClick={()=>{fail("");mode(!enroll)}}>{enroll?"로그인으로 돌아가기":"초대 코드로 패스키 등록"}</button>
  <div className="private-note"><LockKeyhole/>비공개 개발 서버</div>
 </div></main>
}
