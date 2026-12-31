"use strict";
const $=id=>document.getElementById(id);
let token=null;
const text=(tag,value,cls)=>{const node=document.createElement(tag);node.textContent=value;if(cls)node.className=cls;return node};
function status(msg,error=false){$("status").textContent=msg;$("status").className=error?"error":""}
async function api(path,opts={}){
 const headers=new Headers(opts.headers||{});
 if(token)headers.set("Authorization","Bearer "+token);
 if(opts.body&&!(opts.body instanceof FormData)){headers.set("Content-Type","application/json");opts.body=JSON.stringify(opts.body)}
 const res=await fetch(path,{...opts,headers});
 if(res.status===401&&token){token=null;show(false)}
 const data=await res.json().catch(()=>({detail:"Unexpected server response"}));
 if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:JSON.stringify(data.detail));
 return data
}
function show(online){$("auth").hidden=online;$("workspace").hidden=!online;$("password").value="";if(!online){$("docs").replaceChildren();$("reviews").replaceChildren();$("audit").replaceChildren();$("result").replaceChildren();$("question").value="";$("file").value=""}}
const credentials=()=>({email:$("email").value,password:$("password").value});
async function refresh(){
 const [docs,reviews,audit]=await Promise.all([api("/api/documents"),api("/api/reviews"),api("/api/audit")]);
 $("docs").replaceChildren(...docs.map(d=>{
  const li=text("li",d.filename+" — "+d.chunks+" chunks, "+d.quarantined+" quarantined");
  const btn=text("button","Delete","secondary");btn.type="button";btn.onclick=()=>safe(async()=>{if(confirm("Delete this source and linked review snapshots?")){await api("/api/documents/"+encodeURIComponent(d.id),{method:"DELETE"});$("result").replaceChildren();await refresh()}});li.append(document.createElement("br"),btn);return li
 }));
 $("reviews").replaceChildren(...reviews.map(r=>{
  const card=text("div","","review-card");card.append(text("strong",r.question),text("p",r.status+" — "+r.result.reason));
  for(const c of r.result.citations||[])card.append(text("blockquote",c.quote),text("small",c.filename+" · "+c.locator));
  if(r.status==="pending"){
   const inp=document.createElement("input");inp.placeholder="Decision rationale";inp.setAttribute("aria-label","Decision rationale");
   const buttons=text("div","","actions");
   for(const st of ["approved","rejected"]){const b=text("button",st);b.onclick=()=>safe(async()=>{if(!inp.value.trim())throw Error("Enter a rationale");await api("/api/reviews/"+r.id,{method:"POST",body:{status:st,rationale:inp.value}});await refresh()});buttons.append(b)}
   card.append(inp,buttons)
  }else card.append(text("p",r.reason||""));return card
 }));
 $("audit").replaceChildren(...audit.map(e=>text("li",new Date(e.created*1000).toLocaleString()+" — "+e.action)))
}
async function safe(f){try{status("");await f()}catch(e){status(e.message,true)}}
$("auth-form").onsubmit=e=>{e.preventDefault();safe(async()=>{const r=await api("/api/auth/login",{method:"POST",body:credentials()});token=r.access_token;show(true);await refresh();status("Signed in")})}
$("register").onclick=()=>safe(async()=>{const body=credentials();await api("/api/auth/register",{method:"POST",body});status("Account created. Sign in to continue.")})
$("logout").onclick=()=>safe(async()=>{await api("/api/auth/logout",{method:"POST"});token=null;show(false);status("Signed out")})
$("upload").onsubmit=e=>{e.preventDefault();safe(async()=>{const form=new FormData();form.append("file",$("file").files[0]);const r=await api("/api/documents",{method:"POST",body:form});status(r.duplicate?"Already indexed":"Indexed "+r.chunks+" chunks; "+r.quarantined+" quarantined");$("file").value="";await refresh()})}
$("query").onsubmit=e=>{e.preventDefault();safe(async()=>{const r=await api("/api/query",{method:"POST",body:{question:$("question").value,review:$("review").checked}});$("result").replaceChildren(text("h3",r.status.replaceAll("_"," ")),text("p",r.answer||r.reason),text("small",r.latency_ms+" ms · "+r.answer_mode));for(const c of r.citations)$("result").append(text("blockquote",c.quote),text("small",c.filename+" · "+c.locator+" · characters "+c.start+"–"+c.end+" · SHA-256 "+c.sha256));await refresh()})}
safe(async()=>{const h=await api("/health");$("health").textContent=h.status+" · "+h.retrieval})
