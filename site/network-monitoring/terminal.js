// Switch terminal: the browser side of one session on the Network Monitoring page.
// The page calls NetmonTerminal.open(options) after loading xterm.js (site/vendor/xterm) and gets a session back.
// - Everything the switch prints goes only to xterm.js (terminal.write), never into the page's HTML.
// - The Google token is read from options.token() for each request and sent only in the Authorization header:
//   never in a URL, in storage or in a log. Nothing typed or printed is logged here either.
// Server side: collector/netmon/server.py (/api/v1/terminal/*) and collector/netmon/terminal.py.
(function(){
'use strict';
const PATH='/api/v1/terminal/';
const PIECE=150;               // most characters of typing in one request (a body stays under 1,024 bytes)
const RETRIES=3;               // a failed typing request is sent again up to 3 times, with the same seq
const BUSY_MS=60000;           // "not taking input right now" (retry) and 503 are sent again for up to 60 seconds
const ALIVE_MS=20000;          // sign of life; the server closes after 150 s without one (hidden tabs slow timers)
const CHECK_MS=5000;           // how often the sign-in warning is worked out
const SIGN_IN_WARN_MS=5*60000; // the sign-in warning comes 5 minutes before the Google sign-in ends
const REQUEST_MS=20000;        // time limit of the short requests; the output request has none
const CLOSE_WAIT_MS=10000;     // after close(), how long the output may run on before the page cuts it
const UNREACHABLE='The campus network API is unreachable. It is available only on the campus network or VPN.';
const LOST='The connection to the campus server was lost.';
const NOT_SENT='What you typed could not be sent to the switch. Reconnect to carry on.';
const WAIT='Wait until connected.';
const NO_COPY='The browser did not allow copying. The text is still selected.';
const NO_READ='The browser did not allow reading the clipboard. Paste with Ctrl+V; right-click now opens the browser menu.';
const ID_FORM=/^[0-9a-f]{32}$/;   // the only session ids that go into a URL
// What xterm.js sends by itself, not typed: its answers to the switch's questions (device attributes ESC[?..c and
// ESC[>..c, cursor position ESC[<row>;<col>R) and the focus (ESC[I, ESC[O) and mouse reports the switch can turn on.
// They are not sent and do not count as typing. ESC[1;<2-16>R is Shift/Ctrl/Alt+F3, the same form as a cursor
// position in row 1: it stays a key.
const REPLY=/^(?:\x1b\[[?>][\d;]*c|\x1b\[(?!1;(?:[2-9]|1[0-6])R)\d+;\d+R|\x1b\[[IO]|\x1b\[<\d+;\d+;\d+[Mm]|\x1b\[\d+;\d+;\d+M|\x1b\[M[\s\S]{3})+$/;
const screens=new WeakMap();   // screen element -> how to end and remove the session last drawn in it

// How much of `text` goes in the next request: at most PIECE UTF-16 units, without cutting a character in two.
function pieceLength(text){
 let n=Math.min(PIECE,text.length);const last=text.charCodeAt(n-1);
 if(n<text.length&&n>1&&last>=0xD800&&last<=0xDBFF)n--;
 return n;
}
function clipboard(){return typeof navigator!=='undefined'&&navigator.clipboard||null}

function open(options){
 const fetchFn=options.fetch||((url,init)=>fetch(url,init));
 const base=String(options.base||'').replace(/\/+$/,'')+PATH;
 const screen=options.screen,libs=options.libs||{};
 const Fit=libs.FitAddon&&libs.FitAddon.FitAddon||libs.FitAddon;
 const previous=screens.get(screen);if(previous)previous();  // its session is closed first: one session per screen

 const term=new libs.Terminal({
  scrollback:5000,
  linkHandler:{activate(){},hover(){},leave(){}},  // links in switch output open nothing
  windowOptions:{},                                // no window operations
  cursorBlink:true,fontFamily:'Consolas, "Courier New", monospace',fontSize:14
 });
 const fit=new Fit();term.loadAddon(fit);
 term.parser.registerOscHandler(52,()=>true);      // the switch may not read or set the clipboard (OSC 52)
 term.open(screen);fit.fit();

 let state={phase:'',user:'',ip:String(options.ip||''),message:'',warning:'',notice:''};
 let id='',lastToken='',closeToken='',ended=false,serverEnded=false,closeSent=false,idleWarned=false,waitNoted=false,menuOff=false;
 let waiting='',seq=0,sending=null;                // typing not sent yet; the typing request on its way
 let sentSize={cols:term.cols,rows:term.rows},size=sentSize,sizing=false;
 const output=new AbortController(),timers=[];

 // An expiry that is not known (missing, 0) gives no warning.
 function signInSoon(){const at=Number(options.expiresAt&&options.expiresAt());return !!at&&at-Date.now()<=SIGN_IN_WARN_MS}
 // The idle warning comes first: it closes the session sooner than the sign-in does.
 function update(change){
  const next=Object.assign({},state,change);
  if(next.phase!==state.phase&&!('notice' in change))next.notice='';  // a note belongs to one phase
  if(next.phase==='ended')next.notice='';
  next.warning=next.phase==='ended'?'':idleWarned&&next.phase==='open'?'idle':signInSoon()?'sign-in':'';
  if(Object.keys(next).every(k=>next[k]===state[k]))return;
  state=next;if(options.onState)options.onState(Object.assign({},state));
 }
 function token(){const t=String(options.token&&options.token()||'');if(t)lastToken=t;return t}
 function errorText(r){return r.data.error?String(r.data.error):'Network API error '+r.status}
 async function post(action,body){
  const headers={Authorization:'Bearer '+token()};if(body!==undefined)headers['Content-Type']='application/json';
  const r=await fetchFn(base+(action==='open'?action:id+'/'+action),{method:'POST',headers,body:body===undefined?undefined:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(REQUEST_MS)});
  let data=null;try{data=await r.json()}catch(e){}
  return {ok:r.ok,status:r.status,data:data&&typeof data==='object'?data:{}};
 }
 // Tells the server once, also while the page is being left, and with the token from before a sign-out.
 function sendClose(){
  if(!id||closeSent||serverEnded)return;closeSent=true;
  fetchFn(base+id+'/close',{method:'POST',headers:{Authorization:'Bearer '+closeToken},cache:'no-store',keepalive:true}).catch(()=>{});
 }
 function finish(message){
  if(ended)return;ended=true;
  closeToken=token()||lastToken;                   // the sign-in when it ended: a close sent later (once open answers) uses it too
  timers.forEach(clearInterval);term.options.disableStdin=true;
  update({phase:'ended',message});
  sendClose();
  if(id)setTimeout(()=>output.abort(),CLOSE_WAIT_MS);
 }

 // ---- typing: one queue, one request at a time ----
 function pump(){
  if(ended||state.phase!=='open'||sending||!waiting)return;
  const n=pieceLength(waiting);
  sending={seq:++seq,data:waiting.slice(0,n),fails:0};waiting=waiting.slice(n);
  sendTyping();
 }
 async function sendTyping(){
  const job=sending;let r=null;
  try{r=await post('input',{seq:job.seq,data:job.data})}catch(e){}
  if(ended)return;
  if(r&&r.ok){sending=null;idleWarned=false;update({notice:''});pump();return}
  // Only a network error, a server error or "not taking input right now" (retry) may be sent again. Retry and 503
  // (Google sign-in could not be checked for a moment) are sent again every second for up to 60 seconds.
  if(r&&(r.status===409&&r.data.retry===true||r.status===503)){
   job.busySince=job.busySince||Date.now();
   if(Date.now()-job.busySince>=BUSY_MS){finish(NOT_SENT);return}
   setTimeout(sendTyping,1000);return;
  }
  if(r&&r.status<500){finish(errorText(r));return}
  if(++job.fails>RETRIES){finish(NOT_SENT);return}
  setTimeout(sendTyping,1000*job.fails);
 }
 // Before the switch is open, keys and pastes are dropped: nothing is typed blind into a login.
 function notOpen(){
  if(ended)return true;
  if(state.phase==='open')return false;
  if(!waitNoted){waitNoted=true;update({notice:WAIT})}
  return true;
 }
 term.onData(data=>{if(REPLY.test(data)||notOpen())return;waiting+=data;pump()});

 // ---- copy and paste ----
 term.attachCustomKeyEventHandler(ev=>{
  if(!ev.ctrlKey||ev.altKey||ev.metaKey)return true;
  const key=String(ev.key||'').toLowerCase();
  if(key==='v')return false;                       // the browser pastes; the paste listener below takes it
  if(key==='c'&&term.hasSelection()){              // Ctrl+C copies a selection, and otherwise goes to the switch
   const clip=clipboard();
   if(ev.type==='keydown'&&clip&&clip.writeText){ev.preventDefault();clip.writeText(term.getSelection()).then(()=>term.clearSelection(),()=>{if(!ended)update({notice:NO_COPY})})}
   return false;                                   // without the clipboard API the browser copies the selection
  }
  return true;
 });
 function paste(text){
  text=String(text||'');if(!text||notOpen())return;
  const lines=text.replace(/(\r\n|\r|\n)$/,'').split(/\r\n|\r|\n/);
  if(lines.length<2){term.paste(text);return}
  Promise.resolve(options.confirmPaste?options.confirmPaste(lines):false).then(yes=>{if(yes&&!notOpen())term.paste(text)},()=>{});
 }
 const onPaste=ev=>{ev.preventDefault();ev.stopPropagation();paste(ev.clipboardData?ev.clipboardData.getData('text/plain'):'')};
 // Right-click pastes; after the first refused read the browser's own menu comes back.
 const onMenu=ev=>{
  const clip=clipboard();if(menuOff||!clip||!clip.readText)return;
  ev.preventDefault();
  clip.readText().then(paste,()=>{if(menuOff)return;menuOff=true;if(!ended)update({notice:NO_READ})});
 };
 screen.addEventListener('paste',onPaste,true);screen.addEventListener('contextmenu',onMenu,true);
 screens.set(screen,()=>{finish('Disconnected.');screen.removeEventListener('paste',onPaste,true);screen.removeEventListener('contextmenu',onMenu,true);term.dispose()});

 // ---- window size ----
 async function sendSize(){
  if(ended||!id||sizing||(size.cols===sentSize.cols&&size.rows===sentSize.rows))return;
  sizing=true;const sent=size;let ok=false;
  try{ok=(await post('resize',sent)).ok}catch(e){}
  sizing=false;
  if(ok){sentSize=sent;sendSize()}                 // a failed size goes again with the next sign of life
 }
 term.onResize(s=>{size={cols:s.cols,rows:s.rows};sendSize()});

 // ---- the output: one long answer, one JSON line per event ----
 function handle(event){
  if(ended||!event||typeof event!=='object')return;
  if(event.t==='out')term.write(String(event.d||''));
  else if(event.t==='state'){update({phase:event.state==='open'?'open':'connecting',user:String(event.user||''),ip:String(event.ip||state.ip),message:String(event.note||'')});pump()}
  else if(event.t==='warn'&&event.reason==='idle'){idleWarned=true;update({})}
  else if(event.t==='end'){serverEnded=true;finish(String(event.message||'The terminal session ended.'))}
 }
 async function readOutput(){
  let r;
  try{r=await fetchFn(base+id+'/output',{headers:{Authorization:'Bearer '+token()},cache:'no-store',signal:output.signal})}
  catch(e){finish(LOST);return}
  if(!r.ok||!r.body){let data=null;try{data=await r.json()}catch(e){}finish(errorText({status:r.status,data:data&&typeof data==='object'?data:{}}));return}
  const reader=r.body.getReader(),decoder=new TextDecoder();let text='';
  try{
   for(;;){
    const {done,value}=await reader.read();
    text+=done?decoder.decode():decoder.decode(value,{stream:true});
    let at;
    while((at=text.indexOf('\n'))>=0){
     const line=text.slice(0,at);text=text.slice(at+1);
     if(line.trim()){let event=null;try{event=JSON.parse(line)}catch(e){}handle(event)}
    }
    if(done||serverEnded)break;
   }
  }catch(e){}
  finish(LOST);                                    // does nothing after `end` or close()
 }

 // ---- start ----
 update({phase:'connecting'});
 timers.push(setInterval(()=>update({}),CHECK_MS));
 async function alive(){
  if(ended||!id)return;let r;
  sendSize();
  try{r=await post('alive')}catch(e){return}       // the server allows 150 seconds: a network error can pass
  if(!ended&&r.status>=400&&r.status<500)finish(errorText(r));
 }
 (async()=>{
  let r;
  try{r=await post('open',{ip:state.ip,cols:sentSize.cols,rows:sentSize.rows})}catch(e){finish(UNREACHABLE);return}
  if(r.ok&&typeof r.data.id==='string'&&ID_FORM.test(r.data.id))id=r.data.id;
  if(ended){sendClose();return}                    // close() came while opening
  if(!id){finish(r.ok?'The campus server did not start the terminal.':errorText(r));return}
  readOutput();
  timers.push(setInterval(alive,ALIVE_MS));
  sendSize();
 })();

 return {
  get active(){return !ended},
  close(){finish('Disconnected.')},
  signedIn(){if(ended)return;update({});alive()}, // a renewed sign-in: the warning is worked out again, the server told
  focus(){term.focus()},
  fit(){fit.fit()}
 };
}

window.NetmonTerminal={open};
})();
