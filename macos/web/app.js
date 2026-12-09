"use strict";
const byId = id => document.getElementById(id);
const states = {checking:"正在检查",waiting:"保活运行中",stopping:"正在停止",stopped:"已停止"};
const authStates = {online:"已认证",offline:"尚未认证",unreachable:"认证入口不可达",needs_attention:"账号需要处理",other_account:"其他账号在线",error:"检查异常"};
const internetStates = {online:"可访问外网",offline:"检查未通过",unknown:"尚未确认"};
const modes = {auto:"自动识别",teaching:"教学区",dorm:"宿舍区"};
const pageNames = ["overview", "settings", "logs"];
function savedToken(value) {
  try {
    if(value===undefined)return sessionStorage.getItem("campus-management-token") || "";
    if(value)sessionStorage.setItem("campus-management-token",value);
    else sessionStorage.removeItem("campus-management-token");
  } catch (_) { /* A blocked storage policy must not prevent this tab connecting. */ }
  return "";
}
let token = savedToken();
let timer = null, hydrated = false, connected = false, commandBusy = false, polling = false, connecting = false;
let selectedPage = null, latestState = null;

function selectTab(name, focus=false) {
  if(!pageNames.includes(name))return;
  selectedPage=name;
  for(const page of pageNames) {
    const selected=page===name, tab=byId("tab-"+page);
    tab.setAttribute("aria-selected",String(selected));
    tab.tabIndex=selected?0:-1;
    byId("panel-"+page).hidden=!selected;
  }
  if(focus)byId("tab-"+name).focus();
}
for(const [index,name] of pageNames.entries()) {
  const tab=byId("tab-"+name);
  tab.addEventListener("click",()=>selectTab(name));
  tab.addEventListener("keydown",event=>{
    let next;
    if(event.key==="ArrowRight")next=(index+1)%pageNames.length;
    else if(event.key==="ArrowLeft")next=(index+pageNames.length-1)%pageNames.length;
    else if(event.key==="Home")next=0;
    else if(event.key==="End")next=pageNames.length-1;
    else return;
    event.preventDefault();selectTab(pageNames[next],true);
  });
}
byId("open-settings").addEventListener("click",()=>selectTab("settings",true));

function refreshControls() {
  const s=latestState, missing=!s || !s.settings.username || !s.settings.has_password;
  byId("start").disabled=commandBusy || missing || s.run_state!=="stopped";
  byId("stop").disabled=commandBusy || !s || s.run_state==="stopped" || s.run_state==="stopping";
  byId("check").disabled=commandBusy || !s || s.run_state==="stopping";
  byId("exit").disabled=commandBusy;
  byId("autostart").disabled=commandBusy || !s || !s.autostart.installed || Boolean(s.autostart.error);
  if(!commandBusy && s)byId("autostart").checked=s.autostart.enabled;
  for(const id of ["save-settings","username","password","mode","interval"])byId(id).disabled=commandBusy;
  byId("settings-form").setAttribute("aria-busy",String(commandBusy));
}
function formatBytes(value) {
  const bytes=Number(value);
  if(!Number.isFinite(bytes) || bytes<0)return String(value);
  if(bytes<1024)return bytes+" B";
  if(bytes<1024*1024)return (bytes/1024).toFixed(1)+" KB";
  if(bytes<1024*1024*1024)return (bytes/(1024*1024)).toFixed(1)+" MB";
  return (bytes/(1024*1024*1024)).toFixed(2)+" GB";
}
function formatDuration(value) {
  const seconds=Number(value);
  if(!Number.isFinite(seconds) || seconds<0)return String(value);
  const total=Math.floor(seconds), hours=Math.floor(total/3600), minutes=Math.floor(total%3600/60), rest=total%60;
  return [hours?hours+" 小时":"",minutes?minutes+" 分":"",rest || !total?rest+" 秒":""].filter(Boolean).join(" ");
}

function notice(text, error=false) {
  byId("notice").textContent = text;
  byId("notice").className = error ? "error" : "";
}
function disconnected(message="面板已断开。") {
  clearTimeout(timer); connected = false; token = ""; hydrated = false;
  selectedPage=null;latestState=null;
  savedToken("");
  byId("token").value = "";
  byId("password").value = "";
  byId("login-panel").hidden = false;
  byId("dashboard").hidden = true;
  byId("connection").textContent = "面板未连接";
  byId("connection").className = "badge";
  notice(message);
}
async function request(path, data) {
  const options = {headers:{Authorization:"Bearer " + token},cache:"no-store",credentials:"omit"};
  if (data !== undefined) { options.method="POST"; options.headers["Content-Type"]="application/json"; options.body=JSON.stringify(data); }
  const abort = new AbortController(); options.signal=abort.signal;
  const deadline = setTimeout(()=>abort.abort(),40000);
  try {
    const response = await fetch(path,options);
    const value = await response.json();
    if (!response.ok) {
      if (response.status===401) disconnected("管理令牌无效或已更换，请重新连接。");
      throw new Error(value.error || "请求失败。");
    }
    return value;
  } catch(error) {
    if (error.name==="AbortError") throw new Error("管理请求超时，请检查服务状态。");
    if (error instanceof TypeError) throw new Error("无法连接后台，请重新打开应用或检查 SSH 隧道和服务。");
    throw error;
  } finally { clearTimeout(deadline); }
}
function render(s) {
  latestState=s;
  byId("login-panel").hidden=true; byId("dashboard").hidden=false;
  byId("connection").textContent="面板已连接"; byId("connection").className="badge good";
  byId("system-time").textContent="主机时间 "+s.system_time;
  byId("run-status").textContent=states[s.run_state] || s.run_state;
  byId("run-status").className="state-value "+(s.run_state==="waiting"?"good-text":s.run_state==="stopped"?"muted-text":"");
  byId("next-check").textContent=s.next_check || (s.run_state==="checking"?"本轮检查完成后安排":"尚未安排");
  const remaining=Number(s.remaining_seconds);
  byId("check-countdown").textContent=s.next_check && Number.isFinite(remaining)?"约 "+formatDuration(Math.max(0,remaining))+"后":"";
  byId("launch").textContent=(s.launched_by==="launchd" ? "本次由 launchd 自动启动，时间：" : "本次手动启动，时间：")+s.started_at;
  const result=s.result;
  byId("login-status").textContent=result ? (authStates[result.state] || result.state) : "尚未检查";
  byId("login-status").className="state-value "+(result?(result.online?"good-text":"warn-text"):"muted-text");
  byId("login-message").textContent=result ? result.message : (s.config_error || "请保存设置并开始保活。");
  byId("identity").textContent=result && result.checked_at?"最近检查 "+result.checked_at:"";
  const internetState=result && internetStates[result.internet_state]?result.internet_state:"unknown";
  byId("internet-status").textContent=result?internetStates[internetState]:"尚未检查";
  byId("internet-status").className="state-value "+(internetState==="online"?"good-text":internetState==="offline"?"warn-text":"muted-text");
  byId("internet-message").textContent=result && result.internet_message || (result?"当前没有外网检查结果。":"检查后显示外网连接结果。");
  byId("internet-checked").textContent=result && result.internet_checked_at?"最近检查 "+result.internet_checked_at:"";
  const details=result && result.details || {};
  byId("detail-account").textContent=result && result.account || details.user_name || details.uid || "未提供";
  byId("detail-ip").textContent=result && result.ip || details.online_ip || details.user_ip || details.client_ip || details.v4ip || details.v46ip || "未提供";
  byId("detail-portal").textContent=result && modes[result.portal] || "未提供";
  byId("detail-auth-checked").textContent=result && result.checked_at || "尚未检查";
  byId("detail-flow-label").textContent=details.sum_bytes==null && details.flow!=null?"流量（认证原值）":"流量";
  byId("detail-flow").textContent=details.sum_bytes!=null?formatBytes(details.sum_bytes):details.flow!=null?String(details.flow):"未提供";
  byId("detail-duration-label").textContent=details.sum_seconds==null && details.time!=null?"时长（认证原值）":"在线时长";
  byId("detail-duration").textContent=details.sum_seconds!=null?formatDuration(details.sum_seconds):details.time!=null?String(details.time):"未提供";
  const a=s.autostart;
  byId("autostart").checked=a.enabled;
  byId("boot-status").textContent=a.error ? "无法读取" : !a.installed?"未安装":a.boot_enabled ? "已开启" : "已关闭";
  byId("boot-status").className="inline-status "+(a.boot_enabled?"good-text":"");
  byId("boot-detail").textContent=a.error || (!a.installed?"请先安装后台服务：在程序目录运行 sh start.sh。":a.boot_enabled?"登录 macOS 后自动在后台运行，无需打开此网页。":"启用后，每次登录 macOS 时由 launchd 自动启动。");
  const missing=!s.settings.username || !s.settings.has_password;
  byId("setup-prompt").hidden=!missing;byId("setup-intro").hidden=!missing;
  byId("saved-config").textContent="每 "+s.settings.interval_minutes+" 分钟检查，"+(modes[s.settings.mode] || s.settings.mode);
  byId("password").placeholder=s.settings.has_password?"留空保留已保存的密码":"请输入校园网密码";
  byId("password").required=!s.settings.has_password;
  if(selectedPage===null)selectTab(missing?"settings":"overview");
  if (!hydrated) {
    byId("username").value=s.settings.username; byId("mode").value=s.settings.mode;
    byId("interval").value=s.settings.interval_minutes; hydrated=true;
  }
  refreshControls();
  const logs=byId("logs"), bottom=logs.scrollTop+logs.clientHeight>=logs.scrollHeight-35;
  logs.textContent=s.logs.length?s.logs.map(item=>item.time+"  "+item.message).join("\n"):"暂无日志。";
  byId("log-count").textContent=s.logs.length?"最近 "+s.logs.length+" 条":"";
  if(bottom) logs.scrollTop=logs.scrollHeight;
}
async function poll() {
  clearTimeout(timer);
  if(!connected || polling)return;
  polling=true;
  const pollToken=token;
  try { const s=await request("/api/state");if(connected && token===pollToken)render(s); }
  catch(error) { if(connected && token===pollToken){byId("connection").textContent="面板连接中断";byId("connection").className="badge";notice(error.message,true);} }
  finally { polling=false;if(connected)timer=setTimeout(poll,3000); }
}
async function action(path,data={},message="操作已提交。") {
  if(commandBusy)return;
  commandBusy=true;refreshControls();
  try { await request(path,data); notice(message); await poll(); }
  catch(error) { notice(error.message,true); }
  finally { commandBusy=false;refreshControls();if(connected) await poll(); }
}
byId("connect-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(connecting)return;
  connecting=true; token=byId("token").value.trim();
  try { await connectPanel(); }
  catch(error) { notice(error.message,true); }
  finally { connecting=false; }
});
byId("settings-form").addEventListener("submit",async event=>{
  event.preventDefault();
  if(commandBusy)return;
  const data={username:byId("username").value,password:byId("password").value,mode:byId("mode").value,interval_minutes:Number(byId("interval").value)};
  commandBusy=true;refreshControls();
  try { await request("/api/settings",data);byId("password").value="";hydrated=false;notice("设置已保存并应用。"); }
  catch(error) { notice(error.message,true); }
  finally {commandBusy=false;refreshControls();await poll();}
});
byId("start").addEventListener("click",()=>action("/api/start"));
byId("stop").addEventListener("click",()=>action("/api/stop",{},"保活正在停止。"));
byId("check").addEventListener("click",()=>action("/api/check",{},"已请求检查。"));
byId("autostart").addEventListener("change",()=>action("/api/autostart",{enabled:byId("autostart").checked},"启动项已更新。"));
byId("disconnect").addEventListener("click",()=>disconnected());
byId("exit").addEventListener("click",async()=>{
  if(commandBusy || !confirm("确定停止保活并退出后台程序吗？"))return;
  commandBusy=true;refreshControls();
  try { await request("/api/exit",{});disconnected("后台已收到退出请求。"); }
  catch(error) {notice(error.message,true);}
  finally {commandBusy=false;refreshControls();}
});
async function connectPanel(message="") {
  const s=await request("/api/state");
  savedToken(token); byId("token").value=""; connected=true;
  notice(message); render(s); clearTimeout(timer); timer=setTimeout(poll,3000);
}
async function bootstrap() {
  const fragment=new URLSearchParams(window.location.hash.slice(1));
  const code=fragment.get("launch");
  // Remove the one-time code before making requests; never put it in a query,
  // localStorage, displayed text, log, referrer, or bookmarked URL.
  if(window.location.hash)history.replaceState(null,"",window.location.pathname+window.location.search);
  if(connecting)return;
  if(code!==null) {
    connecting=true; disconnected("正在自动连接本机管理面板…");
    try {
      if(!/^[A-Za-z0-9_-]{43}$/.test(code))throw new Error("自动连接凭证无效，请再次点击应用图标。");
      const value=await request("/api/ui-connect",{code});
      if(typeof value.token!=="string" || !value.token)throw new Error("后台未返回有效的连接凭证。");
      token=value.token;
      await connectPanel();
    } catch(error) { disconnected(error.message); notice(error.message,true); }
    finally { connecting=false; }
  } else if(token) { connected=true; await poll(); }
}
window.addEventListener("hashchange",bootstrap);
bootstrap();
