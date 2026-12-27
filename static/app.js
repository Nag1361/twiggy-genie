"use strict";
const $=id=>document.getElementById(id);
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n};
let speakReplies=false;
let token=sessionStorage.getItem("twiggy-token")||"",profile=null,cart=null,busy=false,mode="signup",eventController=null,lastOrder=null,toastTimer=null;
const savedTheme=localStorage.getItem("twiggy-theme");
const preferredTheme=savedTheme||(window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light");
document.documentElement.dataset.theme=preferredTheme;
const syncThemeButton=()=>{
  const dark=document.documentElement.dataset.theme==="dark";
  $("themeToggle").setAttribute("aria-label",dark?"Switch to light mode":"Switch to dark mode");
  $("themeToggle").textContent=dark?"☀":"☾";
};
const dietNames={veg:"Vegetarian",jain:"Jain",eggetarian:"Eggetarian",nonveg:"Non-vegetarian"};
const money=n=>"₹"+Number(n).toLocaleString("en-IN");
function toast(message){$("toast").textContent=message;$("toast").hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$("toast").hidden=true,4000)}
async function api(path,options={}){const res=await fetch(path,{...options,headers:{"Content-Type":"application/json",...(token?{Authorization:"Bearer "+token}:{}),...options.headers}});if(!res.ok){let x;try{x=await res.json()}catch{};throw Error(typeof x?.detail==="string"?x.detail:x?.detail?.[0]?.msg||"Request failed ("+res.status+")")}return res.json()}
function showProfile(modeNext="edit"){mode=modeNext;const edit=mode==="edit";$("authTitle").textContent=edit?"Your food preferences":"Welcome to Genie";$("authDescription").textContent=edit?"Preferences are enforced for every order.":"Create your profile to order safely.";$("authTabs").hidden=edit;$("credentialFields").hidden=edit||mode==="demo";$("profileFields").hidden=mode==="login";$("authSubmit").textContent=edit?"Save preferences":mode==="login"?"Log in →":mode==="demo"?"Start demo →":"Create account →";$("logoutButton").hidden=!edit;$("closeProfile").hidden=!edit;$("authError").textContent="";document.querySelectorAll("[data-mode]").forEach(b=>b.classList.toggle("active",b.dataset.mode===mode));$("email").required=!edit&&mode!=="demo";$("password").required=!edit&&mode!=="demo";if(edit&&profile){for(const f of ["city","diet","address","budget","lat","lng"])$(f).value=profile[f]??"";$("allergens").value=profile.allergens.join(", ")}if(!$("authDialog").open)$("authDialog").showModal()}
function syncProfile(){if(!profile)return;$("location").textContent=profile.city;$("sideProfile").textContent=dietNames[profile.diet]+" • "+money(profile.budget)+" budget"+(profile.allergens.length?"\nAvoid: "+profile.allergens.join(", "):"\nNo saved allergens");$("sideProfile").style.whiteSpace="pre-line"}
function formProfile(){const p={city:$("city").value,diet:$("diet").value,address:$("address").value,allergens:$("allergens").value.split(",").map(s=>s.trim()).filter(Boolean),budget:Number($("budget").value)};if($("lat").value||$("lng").value){if(!$("lat").value||!$("lng").value)throw Error("Provide both coordinates");p.lat=Number($("lat").value);p.lng=Number($("lng").value)}return p}
async function startSession(){profile=await api("/api/profile");syncProfile();renderCart(await api("/api/cart"));const orders=await api("/api/orders");if(orders.length)renderOrder(orders[0],false);else {$("orderContent").textContent="No active orders yet.";lastOrder=null}if(eventController)eventController.abort();eventController=new AbortController();listenOrders(eventController.signal)}
$("authForm").addEventListener("submit",async e=>{e.preventDefault();$("authError").textContent="";$("authSubmit").disabled=true;try{if(mode==="edit"){profile=await api("/api/profile",{method:"PUT",body:JSON.stringify(formProfile())});toast("Preferences saved. Cart reset to ensure safety.")}else{let result;if(mode==="demo")result=await api("/api/eval/token",{method:"POST",body:JSON.stringify(formProfile())});else result=await api("/api/auth/"+mode,{method:"POST",body:JSON.stringify({email:$("email").value,password:$("password").value,...(mode==="signup"?{profile:formProfile()}:{})})});token=result.token;sessionStorage.setItem("twiggy-token",token)}await startSession();$("authDialog").close();$("messageInput").focus()}catch(err){$("authError").textContent=err.message}finally{$("authSubmit").disabled=false}});
document.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>showProfile(b.dataset.mode));
$("profileButton").onclick=$("editProfile").onclick=()=>showProfile(token?"edit":"signup");
$("closeProfile").onclick=()=>$("authDialog").close();
$("authDialog").addEventListener("cancel",e=>{if(!token)e.preventDefault()});
$("logoutButton").onclick=async()=>{if(eventController)eventController.abort();try{await api("/api/auth/logout",{method:"POST"})}catch{}token="";profile=null;sessionStorage.removeItem("twiggy-token");location.reload()};
function renderCart(data){cart=data;$("cartCount").textContent=$("mobileCount").textContent=data.items.reduce((s,x)=>s+x.quantity,0);$("cartTotal").textContent=money(data.total);$("budgetRow").textContent="Budget: "+money(data.budget)+(data.over_budget?" · Above default budget":"")+(data.items.length?" · "+data.eta_minutes+" min ETA":"");$("budgetRow").classList.toggle("over",data.over_budget);$("reviewCart").disabled=!data.items.length||busy;const target=$("cartContent");target.replaceChildren();if(!data.items.length){const empty=el("div","empty-cart");empty.append(el("div","basket","🛍️"),el("strong","","Your cart is empty"),el("span","","Ask Genie to find something delicious."));target.append(empty);return}for(const item of data.items){const card=el("div","cart-item"),top=el("div","item-top"),bottom=el("div","item-bottom"),qty=el("div","qty");top.append(el("span","item-name",item.name),el("span","item-price",money(item.subtotal)));const minus=el("button","","−"),plus=el("button","","+");minus.setAttribute("aria-label","Decrease "+item.name+" quantity");plus.setAttribute("aria-label","Increase "+item.name+" quantity");minus.disabled=plus.disabled=busy;minus.onclick=()=>editCart(item,item.quantity-1);plus.onclick=()=>editCart(item,item.quantity+1);qty.append(minus,el("span","",item.quantity),plus);bottom.append(el("span","item-tag "+(item.veg_type==="nonveg"?"nonveg":""),item.jain_friendly?"Jain-friendly":item.veg_type==="veg"?"Veg":item.veg_type==="egg"?"Egg":"Non-veg"),qty);card.append(top,el("p","restaurant-name",item.restaurant+" · "+item.eta_minutes+" min"),bottom);target.append(card)}}
async function editCart(item,quantity){if(busy)return;try{renderCart(await api("/api/cart",{method:"POST",body:JSON.stringify({dish_id:item.dish_id,quantity:Math.max(1,quantity),operation:quantity===0?"remove":"set"})}));$("confirmationActions").hidden=true;toast("Cart updated. Review again before ordering.")}catch(e){toast(e.message)}}
function renderOrder(order,announce=true){if(lastOrder&&lastOrder.order_id!==order.order_id&&lastOrder.created_at>order.created_at)return;const prior=lastOrder;lastOrder=order;const box=$("orderContent");box.replaceChildren();box.append(el("p","",order.order_id+" • "+money(order.total)),el("strong","",order.status.replaceAll("_"," ")));const timeline=el("div","order-timeline");for(const stage of ["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"]){timeline.append(el("div","order-step "+(order.status_history.includes(stage)?"done":""),stage.replaceAll("_"," ").toLowerCase().replace(/^./,s=>s.toUpperCase())))}if(order.status==="CANCELLED")timeline.append(el("div","order-step done","Cancelled"));box.append(timeline);if(announce&&prior?.order_id===order.order_id&&prior.status!==order.status){$("messages").append(el("div","order-update",order.order_id+" · "+order.status.replaceAll("_"," ")));scroll()}}
async function consumeSSE(response,callback){if(!response.ok)throw Error("Server request failed ("+response.status+")");const reader=response.body.getReader(),decoder=new TextDecoder();let buf="";try{while(true){const {done,value}=await reader.read();if(done)break;buf+=decoder.decode(value,{stream:true});let ix;while((ix=buf.indexOf("\n\n"))>=0){const event=buf.slice(0,ix);buf=buf.slice(ix+2);const data=event.split("\n").filter(x=>x.startsWith("data:")).map(x=>x.slice(5).trim()).join("\n");if(data)callback(JSON.parse(data))}}}finally{reader.releaseLock()}}
async function listenOrders(signal){try{while(!signal.aborted){try{const res=await fetch("/api/events",{headers:{Authorization:"Bearer "+token},signal});await consumeSSE(res,event=>{if(event.type==="order")renderOrder(event.order)})}catch(e){if(signal.aborted)return}await new Promise(r=>setTimeout(r,2500))}}catch{}}
function scroll(){const messages=$("messages");messages.scrollTop=messages.scrollHeight}
function appendMessage(role,content){
  $("welcome")?.remove();
  const row=el("div","message "+role),bubble=el("div","bubble",content);
  if(role==="assistant"){
    if(content==="Finding your best match…"){
      bubble.textContent="";
      bubble.classList.add("typing");
      bubble.setAttribute("aria-label","Genie is thinking");
      bubble.append(el("span","typing-dot"),el("span","typing-dot"),el("span","typing-dot"));
    }
    const body=el("div","assistant-body");
    body.append(bubble);row.append(el("div","mini-avatar","✳"),body);$("messages").append(row);scroll();return {bubble,body};
  }
  row.append(bubble);$("messages").append(row);scroll();return {bubble};
}
function renderText(container,text){container.replaceChildren();const parts=text.split("**");parts.forEach((p,i)=>container.append(i%2?el("strong","",p):document.createTextNode(p)))}
async function send(message){message=message.trim();if(!message||busy)return;if(!token){showProfile("signup");return}busy=true;$("messageInput").value="";$("sendButton").disabled=true;$("confirmationActions").hidden=true;if(cart)renderCart(cart);appendMessage("user",message);const {bubble,body}=appendMessage("assistant","Finding your best match…");const trace=el("details","trace"),sum=el("summary","","Tool activity"),traceList=el("div","trace-list");trace.append(sum,traceList);body.append(trace);trace.open=true;let responseText="",num=0,activeRow=null;try{const res=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},body:JSON.stringify({message})});await consumeSSE(res,event=>{if(event.type==="tool_start"){num++;sum.textContent=num+" MCP tool call"+(num===1?"":"s");activeRow=el("div","trace-row");activeRow.append(el("b","",event.name),el("span","","Running…"));traceList.append(activeRow)}else if(event.type==="tool_end"){if(activeRow){activeRow.lastChild.textContent=(event.ok?"✓ ":"! ")+event.summary+" · "+event.ms+"ms";if(!event.ok)activeRow.lastChild.className="fail"}}else if(event.type==="delta"){responseText+=event.text;renderText(bubble,responseText)}else if(event.type==="cart")renderCart(event.cart);else if(event.type==="order")renderOrder(event.order);else if(event.type==="done"){trace.open=false;if(!num)trace.hidden=true;renderText(bubble,event.result.text);if(event.result.outcome==="preview"||event.result.outcome==="extra_confirmation"){$("confirmationActions").hidden=false;$("confirmYes").textContent=event.result.outcome==="extra_confirmation"?"Yes, approve amount":"Yes, confirm order"}if(event.result.cart)renderCart(event.result.cart);if(speakReplies&&"speechSynthesis" in window){speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(event.result.text.replaceAll("**",""));utterance.lang="en-IN";speechSynthesis.speak(utterance)}}else if(event.type==="error")bubble.textContent=event.message;scroll()})}catch(e){bubble.textContent="Something went wrong. "+e.message}finally{busy=false;$("sendButton").disabled=false;if(cart)renderCart(cart);$("messageInput").focus();scroll()}}
$("composer").addEventListener("submit",e=>{e.preventDefault();send($("messageInput").value)});document.querySelectorAll("[data-prompt]").forEach(b=>b.addEventListener("click",()=>send(b.dataset.prompt)));
$("confirmYes").onclick=()=>send("yes");$("confirmNo").onclick=()=>send("no");$("reviewCart").onclick=()=>send("checkout");
$("newChat").onclick=async()=>{if(busy||!token)return;try{await api("/api/chat/reset",{method:"POST"})}catch(e){toast(e.message);return}$("messages").replaceChildren();appendMessage("assistant","Starting fresh! What would you like to eat? Your current cart is still available.");$("confirmationActions").hidden=true};
$("cartToggle").onclick=()=>$("cartPanel").classList.toggle("open");$("closeCart").onclick=()=>$("cartPanel").classList.remove("open");
(async()=>{if(token){try{await startSession();return}catch{sessionStorage.removeItem("twiggy-token");token=""}}showProfile("demo")})();

const SpeechRecognition=window.SpeechRecognition||window.webkitSpeechRecognition;
if(!SpeechRecognition){$("micButton").disabled=true;$("micButton").title="Voice input is not supported in this browser"}else{
 const recognition=new SpeechRecognition();recognition.lang="en-IN";recognition.interimResults=false;recognition.maxAlternatives=1;
 $("micButton").onclick=()=>{if(busy)return;try{recognition.start()}catch(e){toast("Microphone is already listening")}};
 recognition.onstart=()=>{$("micButton").classList.add("listening");toast("Listening…")};
 recognition.onend=()=>$("micButton").classList.remove("listening");
 recognition.onerror=()=>toast("Voice input unavailable. Check microphone permissions.");
 recognition.onresult=e=>{$("messageInput").value=e.results[0][0].transcript;$("messageInput").focus();toast("Review your message, then send.")};
}
if(!("speechSynthesis" in window))$("voiceToggle").disabled=true;
$("voiceToggle").onclick=()=>{speakReplies=!speakReplies;$("voiceToggle").setAttribute("aria-pressed",String(speakReplies));$("voiceToggle").textContent=speakReplies?"🔊":"🔈";if(!speakReplies&&"speechSynthesis" in window)speechSynthesis.cancel();toast(speakReplies?"Genie will read future replies aloud":"Voice replies off")};
$("themeToggle").onclick=()=>{
  const next=document.documentElement.dataset.theme==="dark"?"light":"dark";
  document.documentElement.dataset.theme=next;
  localStorage.setItem("twiggy-theme",next);
  syncThemeButton();
};
syncThemeButton();
