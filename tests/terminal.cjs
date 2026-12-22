// Fixture-only checks for the browser side of a switch terminal session (site/network-monitoring/terminal.js).
// Fake fetch, fake xterm.js and fake timers: no campus API or switch is contacted. Addresses and names are invented.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path'),crypto=require('node:crypto');
const root=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(root,'site/network-monitoring/terminal.js'),'utf8');
new Function(source);

const API='https://netmon.test:8443',ID='0123456789abcdef0123456789abcdef',START=1_000_000_000;
const settle=async()=>{for(let i=0;i<6;i++)await new Promise(r=>setImmediate(r))};

// ---- fakes ----
function stream(){
 const queue=[];let waiting=null,done=false,error=null;
 const s={
  push(x){const v=new Uint8Array(typeof x==='string'?Buffer.from(x):x);if(waiting){const w=waiting;waiting=null;w.resolve({done:false,value:v})}else queue.push(v)},
  send(event){s.push(JSON.stringify(event)+'\n')},
  end(){done=true;if(waiting){const w=waiting;waiting=null;w.resolve({done:true,value:undefined})}},
  fail(e){error=e;if(waiting){const w=waiting;waiting=null;w.reject(e)}},
  reader:{read(){if(queue.length)return Promise.resolve({done:false,value:queue.shift()});if(error)return Promise.reject(error);if(done)return Promise.resolve({done:true,value:undefined});return new Promise((resolve,reject)=>{waiting={resolve,reject}})},cancel(){s.end();return Promise.resolve()},releaseLock(){}}
 };
 return s;
}

class FakeTerm{
 constructor(opts){this.opts=opts;this.options=opts;this.written=[];this.data=[];this.resizes=[];this.keyHandler=null;this.selection='';this.cols=80;this.rows=24;this.osc={};this.focused=0;this.disposed=false;FakeTerm.last=this;
  const term=this;this.parser={registerOscHandler(id,fn){term.osc[id]=fn;return {dispose(){}}}}}
 open(el){this.element=el}
 loadAddon(addon){addon.activate(this)}
 onData(fn){this.data.push(fn);return {dispose(){}}}
 onResize(fn){this.resizes.push(fn);return {dispose(){}}}
 write(d){this.written.push(d)}
 attachCustomKeyEventHandler(fn){this.keyHandler=fn}
 hasSelection(){return this.selection!==''}
 getSelection(){return this.selection}
 clearSelection(){this.selection=''}
 paste(text){this.type(text.replace(/\r?\n/g,'\r'))}            // as xterm.js: line breaks become CR
 type(d){if(!this.options.disableStdin)for(const fn of this.data)fn(d)}
 resize(cols,rows){this.cols=cols;this.rows=rows;for(const fn of this.resizes)fn({cols,rows})}
 key(ev){const e=Object.assign({type:'keydown',ctrlKey:false,altKey:false,shiftKey:false,metaKey:false,prevented:false},ev);e.preventDefault=()=>{e.prevented=true};
  const result=this.keyHandler?this.keyHandler(e):true;
  if(result!==false&&e.type==='keydown'&&e.ctrlKey&&e.key.length===1)this.type(String.fromCharCode(e.key.toUpperCase().charCodeAt(0)-64));
  return {result,event:e}}
 focus(){this.focused++}
 dispose(){this.disposed=true}
}
class FakeFit{activate(term){this.term=term}fit(){if(FakeFit.next)this.term.resize(FakeFit.next.cols,FakeFit.next.rows)}dispose(){}}

function screen(){
 const listeners=[];
 return {listeners,addEventListener(type,fn,capture){listeners.push({type,fn,capture})},removeEventListener(type,fn,capture){const i=listeners.findIndex(l=>l.type===type&&l.fn===fn&&l.capture===capture);if(i>=0)listeners.splice(i,1)},
  dispatch(type,extra){const ev=Object.assign({type,prevented:false,stopped:false},extra);ev.preventDefault=()=>{ev.prevented=true};ev.stopPropagation=()=>{ev.stopped=true};ev.stopImmediatePropagation=ev.stopPropagation;for(const l of listeners.filter(l=>l.type===type))l.fn(ev);return ev}};
}

function makeEnv(){
 const env={now:START,timers:[],nextTimer:1,calls:[],token:'token-one',expires:START+3600_000,answer:true,asked:[],states:[],clip:'',copied:[],opened:[],out:null,timeouts:[]};
 env.route=call=>call.action==='open'?{status:202,body:{id:ID}}:call.action==='output'?{status:200,stream:(env.out=stream())}:{status:200,body:{ok:true}};
 const add=(fn,ms,every)=>{const t={id:env.nextTimer++,at:env.now+Math.max(0,Number(ms)||0),fn,every};env.timers.push(t);return t.id};
 const clear=id=>{env.timers=env.timers.filter(t=>t.id!==id)};
 env.advance=async ms=>{const end=env.now+ms;for(;;){const due=env.timers.filter(t=>t.at<=end).sort((a,b)=>a.at-b.at||a.id-b.id)[0];if(!due)break;env.now=due.at;if(due.every)due.at+=due.every;else clear(due.id);due.fn();await settle()}env.now=end;await settle()};
 env.fetch=(url,init={})=>{
  const action=url.startsWith(API+'/api/v1/terminal/')?url.slice((API+'/api/v1/terminal/').length).split('/').pop():'?';
  const call={url,init,action,body:init.body===undefined?undefined:JSON.parse(init.body),auth:(init.headers||{}).Authorization};env.calls.push(call);
  if(init.signal&&init.signal.addEventListener)init.signal.addEventListener('abort',()=>{if(call.stream)call.stream.fail(Object.assign(Error('aborted'),{name:'AbortError'}))});
  return new Promise((resolve,reject)=>{call.resolve=resolve;call.reject=reject;call.answer=r=>respond(call,r);const r=env.route(call);if(r==='pending')return;if(r instanceof Error)return reject(r);call.answer(r)});
 };
 const respond=(call,r)=>{call.stream=r.stream;call.resolve({ok:r.status>=200&&r.status<300,status:r.status,json:async()=>{if(r.body===undefined)throw SyntaxError('no body');return r.body},body:r.stream?{getReader:()=>r.stream.reader}:null})};
 const ctx={window:{open(){env.opened.push([...arguments])}},navigator:{clipboard:{writeText(t){if(env.copyFail)return Promise.reject(Error('denied'));env.copied.push(t);return Promise.resolve()},readText(){return env.readFail?Promise.reject(Error('denied')):Promise.resolve(env.clip)}}},
  Date:{now:()=>env.now},setTimeout:(fn,ms)=>add(fn,ms),clearTimeout:clear,setInterval:(fn,ms)=>add(fn,ms,Math.max(1,ms)),clearInterval:clear,
  AbortController,AbortSignal:{timeout(ms){const s=new AbortController().signal;env.timeouts.push(s);s.timeoutMs=ms;return s}},TextDecoder,Uint8Array,fetch(){throw Error('the global fetch must not be used')}};
 vm.createContext(ctx);vm.runInContext(source,ctx);
 env.T=ctx.window.NetmonTerminal;env.ctx=ctx;
 return env;
}
async function start(o={}){
 const env=makeEnv();if(o.route){const base=env.route;env.route=call=>o.route(call,base)}
 FakeFit.next=o.size||{cols:100,rows:30};env.screen=screen();
 env.session=env.T.open({base:API+'/',ip:'10.0.0.5',token:()=>env.token,expiresAt:()=>env.expires,screen:env.screen,onState:s=>env.states.push(s),
  confirmPaste:lines=>{env.asked.push([...lines]);return Promise.resolve(env.answer)},fetch:env.fetch,libs:{Terminal:FakeTerm,FitAddon:{FitAddon:FakeFit}}});
 env.term=FakeTerm.last;env.state=()=>env.states[env.states.length-1];
 await settle();
 if(o.open!==false&&env.out){env.out.send({t:'state',state:'connecting',user:'user-two',ip:'10.0.0.5',note:''});env.out.send({t:'state',state:'open',user:'user-two',ip:'10.0.0.6',note:''});await settle()}
 return env;
}
const of=(env,action)=>env.calls.filter(c=>c.action===action);
const typed=env=>of(env,'input').map(c=>c.body);

const tests=[];const test=(name,fn)=>tests.push([name,fn]);

test('opens, reports each state and writes switch text only to xterm.js',async()=>{
 const env=await start({open:false});
 assert.equal(env.states[0].phase,'connecting');assert.equal(env.states[0].ip,'10.0.0.5');assert.equal(env.states[0].warning,'');
 const [opened]=of(env,'open');assert.equal(opened.url,API+'/api/v1/terminal/open');assert.equal(opened.init.method,'POST');
 assert.deepEqual(opened.body,{ip:'10.0.0.5',cols:100,rows:30});assert.equal(opened.auth,'Bearer token-one');
 const [output]=of(env,'output');assert.equal(output.url,API+'/api/v1/terminal/'+ID+'/output');assert.equal(output.auth,'Bearer token-one');
 assert.ok(!env.timeouts.includes(output.init.signal),'the output request has no 20-second limit');assert.ok(!output.init.keepalive);
 env.out.send({t:'state',state:'open',user:'user-two',ip:'10.0.0.6',note:'The password for this account has expired on this switch.'});await settle();
 assert.deepEqual({...env.state()},{phase:'open',user:'user-two',ip:'10.0.0.6',message:'The password for this account has expired on this switch.',warning:'',notice:''});
 assert.equal(env.session.active,true);
 env.out.send({t:'out',d:'<img src=x onerror=alert(1)>\r\nasw-test-01#'});env.out.send({t:'beat'});await settle();
 assert.deepEqual(env.term.written,['<img src=x onerror=alert(1)>\r\nasw-test-01#']);
 env.out.send({t:'end',reason:'idle',message:'Closed after 5 minutes without typing.'});env.out.end();await settle();
 assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'Closed after 5 minutes without typing.');assert.equal(env.session.active,false);
 assert.equal(of(env,'close').length,0,'the server ended it: nothing to close');
 assert.equal(env.term.options.disableStdin,true);env.term.type('x');await env.advance(60_000);assert.equal(of(env,'input').length,0);
 env.session.focus();assert.equal(env.term.focused,1);
});

test('xterm.js has no links, 5,000 lines of scroll-back, no window operations and no clipboard access from the switch',async()=>{
 const env=await start();const o=env.term.opts;
 assert.equal(o.scrollback,5000);
 assert.equal(typeof o.linkHandler.activate,'function');o.linkHandler.activate({},'https://example.test/x',{});o.linkHandler.activate({},'javascript:alert(1)',{});assert.deepEqual(env.opened,[]);
 assert.ok(o.windowOptions&&Object.values(o.windowOptions).every(v=>!v),'no window operations');
 assert.equal(typeof env.term.osc[52],'function','OSC 52 is taken by a handler');assert.equal(env.term.osc[52]('c;'+Buffer.from('copied').toString('base64')),true);assert.equal(env.term.osc[52]('c;?'),true);
 await settle();assert.deepEqual(env.copied,[]);
});

test('typed text arrives complete and in order when the first request is slow',async()=>{
 let first=null;
 const env=await start({route:(call,base)=>{if(call.action==='input'&&!first){first=call;return 'pending'}return base(call)}});
 env.term.type('s');await settle();env.term.type('how');env.term.type(' ver');await settle();env.term.type('\r');await settle();
 assert.equal(of(env,'input').length,1,'one request at a time');
 first.answer({status:200,body:{ok:true}});await settle();
 assert.deepEqual(typed(env),[{seq:1,data:'s'},{seq:2,data:'how ver\r'}]);
});

test('a 1,000-character paste needs 7 requests of at most 1,024 bytes, also with control characters',async()=>{
 for(const text of ['a'.repeat(1000),Array.from({length:1000},(_,i)=>String.fromCharCode(1+i%8)).join(''),'\x1b'.repeat(150)+'b'.repeat(850)]){
  const env=await start();
  if(/^a+$/.test(text)){const ev=env.screen.dispatch('paste',{clipboardData:{getData:t=>t==='text/plain'?text:''}});assert.ok(ev.prevented);await settle()}
  else{env.term.type(text);await settle()}
  const sent=of(env,'input');assert.equal(sent.length,7);
  assert.deepEqual(sent.map(c=>c.body.seq),[1,2,3,4,5,6,7]);
  for(const c of sent){assert.ok(Buffer.byteLength(c.init.body)<=1024,'body of '+Buffer.byteLength(c.init.body)+' bytes');assert.ok(c.body.data.length<=150)}
  assert.equal(sent.map(c=>c.body.data).join(''),text);assert.deepEqual(env.asked,[]);
 }
 const env=await start();const text='abc'+'\u00e9\u2500\ud83d\ude00'.repeat(250);  // unit 150 is the first half of an emoji
 env.term.type(text);await settle();
 for(const c of of(env,'input')){assert.ok(Buffer.byteLength(c.init.body)<=1024);assert.ok(!/[\ud800-\udbff]$/.test(c.body.data),'a character is never cut in two')}
 assert.equal(typed(env).map(b=>b.data).join(''),text);
});

test('a failed request is sent again with the same seq and the same text',async()=>{
 let fails=1;
 let env=await start({route:(call,base)=>call.action==='input'&&fails-->0?new TypeError('Failed to fetch'):base(call)});
 env.term.type('a');await settle();env.term.type('b');await settle();
 assert.deepEqual(typed(env),[{seq:1,data:'a'}]);
 await env.advance(10_000);
 assert.deepEqual(typed(env),[{seq:1,data:'a'},{seq:1,data:'a'},{seq:2,data:'b'}]);assert.equal(env.session.active,true);

 let busy=1;
 env=await start({route:(call,base)=>call.action==='input'&&busy-->0?{status:409,body:{error:'The switch is not taking input right now.',retry:true}}:base(call)});
 env.term.type('show');await settle();env.term.type(' clock');await env.advance(10_000);
 assert.deepEqual(typed(env),[{seq:1,data:'show'},{seq:1,data:'show'},{seq:2,data:' clock'}]);assert.equal(env.session.active,true);

 env=await start({route:(call,base)=>call.action==='input'?{status:409,body:{error:'Typing was sent out of order. Reconnect.'}}:base(call)});
 env.term.type('a');await settle();env.term.type('b');await env.advance(60_000);
 assert.equal(of(env,'input').length,1,'a 409 without retry is never sent again');
 assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'Typing was sent out of order. Reconnect.');

 env=await start({route:(call,base)=>call.action==='input'?new TypeError('Failed to fetch'):base(call)});
 env.term.type('a');await env.advance(120_000);
 assert.equal(of(env,'input').length,4,'tried again 3 times');assert.ok(of(env,'input').every(c=>c.body.seq===1&&c.body.data==='a'));
 assert.equal(env.state().phase,'ended');assert.match(env.state().message,/could not be sent/);
 assert.equal(of(env,'close').length,1,'the switch is freed');
});

test('typing and pasting before the switch is open are dropped, with one note',async()=>{
 const env=await start({open:false});
 assert.equal(env.states[0].notice,'');
 env.term.type('x');await settle();assert.equal(env.state().notice,'Wait until connected.');assert.equal(env.state().phase,'connecting');
 const count=env.states.length;
 env.term.type('y');env.screen.dispatch('paste',{clipboardData:{getData:()=>'show ver'}});env.screen.dispatch('paste',{clipboardData:{getData:()=>'a\nb'}});
 env.clip='show clock';env.screen.dispatch('contextmenu',{});await settle();
 assert.equal(env.states.length,count,'the note is given once');assert.deepEqual(env.asked,[],'a paste before open does not even ask');
 env.out.send({t:'state',state:'connecting',user:'user-two',ip:'10.0.0.5',note:''});await settle();
 env.out.send({t:'state',state:'open',user:'user-two',ip:'10.0.0.5',note:''});await settle();
 assert.equal(of(env,'input').length,0,'nothing typed blind reaches the switch');assert.equal(env.state().notice,'');
 env.term.type('z');await settle();assert.deepEqual(typed(env),[{seq:1,data:'z'}]);
});

test('pasting two lines asks first; "no" sends nothing; one line does not ask',async()=>{
 const env=await start();const paste=text=>env.screen.dispatch('paste',{clipboardData:{getData:t=>t==='text/plain'?text:''}});
 env.answer=false;const ev=paste('show ver\nshow clock');await settle();
 assert.ok(ev.prevented&&ev.stopped,'xterm.js does not see the paste itself');
 assert.deepEqual(env.asked,[['show ver','show clock']]);assert.equal(of(env,'input').length,0);
 env.answer=true;paste('conf t\r\nhostname asw-test-02\r\n');await settle();
 assert.deepEqual(env.asked[1],['conf t','hostname asw-test-02']);assert.deepEqual(typed(env),[{seq:1,data:'conf t\rhostname asw-test-02\r'}]);
 paste('show vlan\n');await settle();paste('show clock');await settle();assert.equal(env.asked.length,2,'one line does not ask');
 assert.deepEqual(typed(env).slice(1).map(b=>b.data),['show vlan\r','show clock']);
 const r=env.term.key({key:'v',ctrlKey:true});assert.equal(r.result,false,'Ctrl+V is left to the browser, which pastes');assert.equal(r.event.prevented,false);
 env.clip='a\nb';env.answer=false;const menu=env.screen.dispatch('contextmenu',{});await settle();
 assert.ok(menu.prevented,'right-click pastes');assert.deepEqual(env.asked[2],['a','b']);
 env.clip='show users';env.screen.dispatch('contextmenu',{});await settle();
 assert.equal(typed(env).at(-1).data,'show users');
});

test('output split inside a JSON line and inside a UTF-8 character is put together',async()=>{
 const env=await start();
 const bytes=Buffer.from(JSON.stringify({t:'out',d:'Gr\u00fc\u00dfe \u2500 \ud83d\ude00'})+'\n'+JSON.stringify({t:'out',d:'\r\nasw-test-01#'})+'\n');
 const at=bytes.indexOf(0xc3)+1;env.out.push(bytes.subarray(0,10));await settle();env.out.push(bytes.subarray(10,at));await settle();
 assert.deepEqual(env.term.written,[]);env.out.push(bytes.subarray(at));await settle();
 assert.deepEqual(env.term.written,['Gr\u00fc\u00dfe \u2500 \ud83d\ude00','\r\nasw-test-01#']);
 env.term.written.length=0;for(const b of bytes){env.out.push(Buffer.from([b]))}await settle();
 assert.deepEqual(env.term.written,['Gr\u00fc\u00dfe \u2500 \ud83d\ude00','\r\nasw-test-01#'],'one byte at a time');
});

test('alive every 20 seconds with the current token; after signedIn() the next one carries the new token',async()=>{
 const env=await start();
 await env.advance(19_000);assert.equal(of(env,'alive').length,0);
 await env.advance(1_000);assert.equal(of(env,'alive').length,1);
 const [a]=of(env,'alive');assert.equal(a.url,API+'/api/v1/terminal/'+ID+'/alive');assert.equal(a.init.method,'POST');assert.equal(a.auth,'Bearer token-one');
 await env.advance(20_000);assert.equal(of(env,'alive').length,2);
 env.token='token-two';env.session.signedIn();await env.advance(20_000);
 const after=of(env,'alive').slice(2);assert.ok(after.length>=1);assert.ok(after.every(c=>c.auth==='Bearer token-two'));
 env.token='token-three';await env.advance(20_000);assert.equal(of(env,'alive').at(-1).auth,'Bearer token-three','the token is read at each request');
});

test('a refused sign of life ends the session with the server message',async()=>{
 const env=await start({route:(call,base)=>call.action==='alive'?{status:404,body:{error:'This terminal is not open any more.'}}:base(call)});
 await env.advance(20_000);assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'This terminal is not open any more.');
 const env2=await start({route:(call,base)=>call.action==='alive'?new TypeError('Failed to fetch'):base(call)});
 await env2.advance(60_000);assert.equal(env2.session.active,true,'a network error alone does not end it: the server allows 150 seconds');
});

test('the sign-in warning comes 5 minutes before expiresAt() and goes away after a renewal; the idle warning until typing',async()=>{
 const env=await start();env.expires=START+10*60_000;
 await env.advance(4*60_000+50_000);assert.equal(env.state().warning,'');
 await env.advance(15_000);assert.equal(env.state().warning,'sign-in');assert.equal(env.state().phase,'open');
 env.expires=START+70*60_000;env.session.signedIn();await settle();assert.equal(env.state().warning,'');
 env.out.send({t:'warn',reason:'idle'});await settle();assert.equal(env.state().warning,'idle');
 env.term.type('\r');await settle();assert.equal(env.state().warning,'','typing that reached the switch clears it');
});

test('close() sends one close with keepalive and the token from before a sign-out',async()=>{
 let env=await start();
 await env.advance(20_000);env.token='';
 env.session.close();env.session.close();await settle();
 const closes=of(env,'close');assert.equal(closes.length,1);
 assert.equal(closes[0].url,API+'/api/v1/terminal/'+ID+'/close');assert.equal(closes[0].init.method,'POST');assert.equal(closes[0].init.keepalive,true);assert.equal(closes[0].auth,'Bearer token-one');
 assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'Disconnected.');assert.equal(env.session.active,false);
 const alive=of(env,'alive').length;env.term.type('x');await env.advance(60_000);assert.equal(of(env,'alive').length,alive);assert.equal(of(env,'input').length,0);
 env.out.send({t:'out',d:'more'});env.out.send({t:'end',reason:'user',message:'Disconnected.'});env.out.end();await settle();assert.equal(of(env,'close').length,1);

 let openCall;env=await start({open:false,route:(call,base)=>{if(call.action==='open'){openCall=call;return 'pending'}return base(call)}});
 env.session.close();await settle();assert.equal(of(env,'close').length,0);
 openCall.answer({status:202,body:{id:ID}});await settle();
 assert.equal(of(env,'close').length,1,'closed as soon as its id is known');assert.equal(of(env,'close')[0].init.keepalive,true);assert.equal(of(env,'output').length,0);
});

test('close() while connecting: the late close carries the sign-in from the moment of close(), not a later one',async()=>{
 for(const later of ['token-of-another-account','']){
  let openCall;const env=await start({open:false,route:(call,base)=>{if(call.action==='open'){openCall=call;return 'pending'}return base(call)}});
  env.session.close();env.token=later;await settle();
  openCall.answer({status:202,body:{id:ID}});await settle();
  const closes=of(env,'close');assert.equal(closes.length,1);assert.equal(closes[0].auth,'Bearer token-one','token later '+JSON.stringify(later));
 }
});

test('a lost output connection ends the session and frees the switch',async()=>{
 const env=await start();env.out.end();await settle();
 assert.equal(env.state().phase,'ended');assert.match(env.state().message,/lost/);
 assert.equal(of(env,'close').length,1);assert.equal(of(env,'close')[0].init.keepalive,true);
});

test('a refused or unreachable open shows the reason',async()=>{
 let env=await start({open:false,route:(call,base)=>call.action==='open'?{status:409,body:{error:'3 terminals are already open. Close one first.'}}:base(call)});
 assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'3 terminals are already open. Close one first.');assert.equal(of(env,'output').length,0);
 env=await start({open:false,route:(call,base)=>call.action==='open'?new TypeError('Failed to fetch'):base(call)});
 assert.equal(env.state().phase,'ended');assert.match(env.state().message,/campus network/);
 env=await start({open:false,route:(call,base)=>call.action==='output'?{status:409,body:{error:'This terminal is already shown in another window.'}}:base(call)});
 assert.equal(env.state().message,'This terminal is already shown in another window.');
});

test('a copy the browser refuses keeps the selection and says so',async()=>{
 const env=await start();env.copyFail=true;env.term.selection='asw-test-01#show ver';
 const r=env.term.key({key:'c',ctrlKey:true});await settle();
 assert.equal(r.result,false);assert.equal(env.term.selection,'asw-test-01#show ver');assert.match(env.state().notice,/copy/);assert.equal(of(env,'input').length,0);
});

test('right-click opens the browser menu again after a refused clipboard read, said once',async()=>{
 const env=await start();env.readFail=true;
 const m1=env.screen.dispatch('contextmenu',{});await settle();assert.ok(m1.prevented);assert.match(env.state().notice,/clipboard/);
 const count=env.states.length;
 const m2=env.screen.dispatch('contextmenu',{});await settle();assert.equal(m2.prevented,false,'the browser menu is back');
 env.readFail=false;env.screen.dispatch('contextmenu',{});await settle();
 assert.equal(env.states.length,count,'said once');assert.equal(of(env,'input').length,0);
 env.term.type('a');await settle();assert.equal(env.state().notice,'','typing that reached the switch clears the note');
});

test('Ctrl+C with a selection copies and sends nothing; without one it sends ^C',async()=>{
 const env=await start();
 env.term.selection='asw-test-01#show ver';const r=env.term.key({key:'c',ctrlKey:true});await settle();
 assert.equal(r.result,false);assert.deepEqual(env.copied,['asw-test-01#show ver']);assert.equal(of(env,'input').length,0);assert.equal(env.term.selection,'');assert.equal(env.state().notice,'');
 env.term.key({type:'keyup',key:'c',ctrlKey:true});await settle();assert.equal(of(env,'input').length,0);
 const r2=env.term.key({key:'c',ctrlKey:true});await settle();assert.notEqual(r2.result,false);
 assert.deepEqual(typed(env),[{seq:1,data:'\x03'}]);
});

test('"not taking input" is tried again for up to 60 seconds; other failures only 3 times',async()=>{
 const env=await start({route:(call,base)=>call.action==='input'?{status:409,body:{error:'The switch is not taking input right now.',retry:true}}:base(call)});
 env.term.type('a');await settle();env.term.type('b');await env.advance(55_000);
 assert.equal(env.session.active,true);assert.ok(of(env,'input').length>4,'more than 3 tries');
 assert.ok(typed(env).every(b=>b.seq===1&&b.data==='a'),'always the same seq and text');
 await env.advance(10_000);assert.equal(env.session.active,false);assert.match(env.state().message,/could not be sent/);
});

test('a 503 on typing (sign-in check unavailable) is tried again every second like "retry", for up to 60 seconds',async()=>{
 const unavailable={status:503,body:{error:'Google sign-in could not be checked from the campus server. Try again shortly.'}};
 let busy=10;
 let env=await start({route:(call,base)=>call.action==='input'&&busy-->0?unavailable:base(call)});
 env.term.type('a');await settle();env.term.type('b');await env.advance(10_000);
 assert.equal(env.session.active,true,'more than 3 failures do not end the session');
 assert.equal(typed(env).filter(b=>b.seq===1&&b.data==='a').length,11,'the same seq and text every second');
 assert.deepEqual(typed(env).pop(),{seq:2,data:'b'});
 env=await start({route:(call,base)=>call.action==='input'?unavailable:base(call)});
 env.term.type('a');await env.advance(55_000);
 assert.equal(env.session.active,true);assert.ok(of(env,'input').length>50);
 await env.advance(10_000);assert.equal(env.session.active,false);assert.match(env.state().message,/could not be sent/);
});

test("xterm.js's own replies (device attributes, cursor position, focus, mouse) are not sent and are not activity",async()=>{
 const replies=['\x1b[?1;2c','\x1b[?62;22c','\x1b[>0;276;0c','\x1b[>41;354;0c','\x1b[24;80R','\x1b[3;1R','\x1b[1;20R','\x1b[I','\x1b[O',
  '\x1b[<0;10;5M','\x1b[<0;10;5m','\x1b[<64;3;4M','\x1b[32;10;5M','\x1b[M #!','\x1b[?1;2c\x1b[24;80R'];
 let env=await start({open:false});
 for(const reply of replies)env.term.type(reply);
 await settle();assert.equal(env.state().notice,'','a reply before the switch is open is no key: no "wait" note');
 env=await start();
 env.out.send({t:'warn',reason:'idle'});await settle();assert.equal(env.state().warning,'idle');
 for(const reply of replies)env.term.type(reply);
 await env.advance(5_000);
 assert.equal(of(env,'input').length,0,'none is sent to the switch');assert.equal(env.state().warning,'idle','the idle warning stays');
 const keys=['\x1b[A','\x1b[B','\x1b[C','\x1b[D','\x1bOA','\x1bOD','\x1b[H','\x1b[F','\x1bOH','\x1bOF','\x1b[1~','\x1b[4~','\x1bOP','\x1bOR',
  '\x1b[15~','\x1b[24~','\x1b[1;2R','\x1b[1;5P','\x1b[1;3A','\x1b[2~','\x1b[3~','\x1b[5~','\x1b[6~','\x1b[Z','\x1b','\x1b\x1b','a','\r','\x03'];
 for(const k of keys){env.term.type(k);await settle()}
 assert.equal(typed(env).map(b=>b.data).join(''),keys.join(''),'arrows, Home/End, function keys (also Shift+F3) and Esc are sent');
 assert.equal(env.state().warning,'');
});

test('no sign-in warning when the expiry is not known',async()=>{
 const env=await start();
 for(const value of [0,undefined,NaN]){env.expires=value;await env.advance(10_000);assert.equal(env.state().warning,'',String(value))}
 env.expires=env.now+60_000;await env.advance(5_000);assert.equal(env.state().warning,'sign-in');
});

test('a size that could not be sent goes again with the next sign of life',async()=>{
 for(const failure of [new TypeError('Failed to fetch'),{status:503,body:{error:'The campus server is restarting.'}}]){
  let fail=true;
  const env=await start({route:(call,base)=>call.action==='resize'&&fail?failure:base(call)});
  FakeFit.next={cols:120,rows:40};env.session.fit();await settle();assert.equal(of(env,'resize').length,1);
  await env.advance(10_000);assert.equal(of(env,'resize').length,1,'not sent again in a loop');
  fail=false;await env.advance(10_000);assert.equal(of(env,'alive').length,1);
  assert.deepEqual(of(env,'resize').map(c=>c.body),[{cols:120,rows:40},{cols:120,rows:40}]);
  await env.advance(20_000);assert.equal(of(env,'resize').length,2,'sent once it got through');
 }
});

test('a session id that is not 32 hex digits never goes into a URL',async()=>{
 for(const id of ['../../me','0123456789ABCDEF0123456789ABCDEF',ID+'0',ID.slice(1),'',42,null]){
  const env=await start({open:false,route:(call,base)=>call.action==='open'?{status:202,body:{id}}:base(call)});
  assert.equal(env.state().phase,'ended',String(id));assert.equal(env.state().message,'The campus server did not start the terminal.');
  assert.deepEqual(env.calls.map(c=>c.action),['open']);
 }
});

test('fit() sends the new size to the switch',async()=>{
 const env=await start();FakeFit.next={cols:120,rows:40};env.session.fit();await settle();
 assert.deepEqual(of(env,'resize').map(c=>c.body),[{cols:120,rows:40}]);
 env.session.fit();await settle();assert.equal(of(env,'resize').length,1,'the same size is not sent again');
});

test('opening again in a screen with a live session closes that session first',async()=>{
 const ID2='fedcba9876543210fedcba9876543210';let opens=0;
 const env=await start({route:(call,base)=>call.action==='open'&&++opens>1?{status:202,body:{id:ID2}}:base(call)});
 await env.advance(20_000);const first=env.session,old=env.term,oldOut=env.out,aliveBefore=of(env,'alive').length;
 env.T.open({base:API,ip:'10.0.0.7',token:()=>env.token,expiresAt:()=>env.expires,screen:env.screen,onState(){},confirmPaste:()=>false,fetch:env.fetch,libs:{Terminal:FakeTerm,FitAddon:FakeFit}});
 await settle();
 assert.equal(first.active,false);assert.equal(env.state().phase,'ended');assert.equal(env.state().message,'Disconnected.');
 const closes=of(env,'close');assert.equal(closes.length,1);assert.equal(closes[0].url,API+'/api/v1/terminal/'+ID+'/close');assert.equal(closes[0].init.keepalive,true);
 assert.equal(old.disposed,true);
 oldOut.send({t:'out',d:'late text'});await env.advance(60_000);
 assert.deepEqual(old.written,[],'nothing is written to the disposed terminal');
 assert.equal(of(env,'alive').filter(c=>c.url.includes(ID)).length,aliveBefore,'no more signs of life from the first session');
 assert.ok(of(env,'alive').filter(c=>c.url.includes(ID2)).length>=3,'the new session lives on');
});

test('a new session in the same screen replaces the old terminal',async()=>{
 const env=await start();const old=env.term;env.session.close();
 env.T.open({base:API,ip:'10.0.0.5',token:()=>env.token,expiresAt:()=>env.expires,screen:env.screen,onState(){},confirmPaste:()=>false,fetch:env.fetch,libs:{Terminal:FakeTerm,FitAddon:FakeFit}});
 assert.equal(old.disposed,true);assert.notEqual(FakeTerm.last,old);
 assert.equal(env.screen.listeners.filter(l=>l.type==='paste').length,1);assert.equal(env.screen.listeners.filter(l=>l.type==='contextmenu').length,1);
});

test('the token is in no URL, storage or log',async()=>{
 const env=await start();env.term.type('show ver\r');await env.advance(20_000);env.token='token-two';env.session.signedIn();FakeFit.next={cols:90,rows:20};env.session.fit();await settle();env.session.close();await settle();
 assert.deepEqual([...new Set(env.calls.map(c=>c.action))].sort(),['alive','close','input','open','output','resize']);
 for(const c of env.calls){assert.ok(!/token-/.test(c.url),c.url);assert.match(c.auth,/^Bearer token-(one|two)$/);assert.ok(!c.init.body||!/token-/.test(c.init.body))}
 assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie|console\./.test(source));
 assert.ok(!/innerHTML|outerHTML|insertAdjacentHTML|document\.write/.test(source),'switch text never goes into HTML');
});

test('the vendored xterm.js files are the ones recorded in their README',()=>{
 const dir=path.join(root,'site/vendor/xterm'),readme=fs.readFileSync(path.join(dir,'README.md'),'utf8');
 for(const name of ['xterm.js','xterm.css','addon-fit.js']){
  const m=readme.match(new RegExp('`'+name.replace('.','\\.')+'`[^\\n]*SHA-256 `([0-9a-f]{64})`'));assert.ok(m,'README records the SHA-256 of '+name);
  assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path.join(dir,name))).digest('hex'),m[1],name+' is unmodified');
 }
 for(const name of fs.readdirSync(dir))assert.ok(!name.endsWith('.map'),'no source maps');
 assert.ok(readme.includes('sha512-TQwDdQGtwwDt+2cgKDLn0IRaSxYu1tSUjgKarSDkUM0ZNiSRXFpjxEsvc/Zgc5kq5omJ+V0a8/kIM2WD3sMOYg=='));
 assert.ok(readme.includes('sha512-jYcgT6xtVYhnhgxh3QgYDnnNMYTcf8ElbxxFzX0IZo+vabQqSPAjC3c1wJrKB5E19VwQei89QCiZZP86DCPF7g=='));
});

(async()=>{
 const failed=[];
 for(const [name,fn] of tests){try{await fn()}catch(e){failed.push(name);console.error('FAILED: '+name+'\n  '+String(e.message).split('\n')[0])}}
 if(failed.length)throw Error(failed.length+' of '+tests.length+' switch terminal checks failed');
 console.log('Passed '+tests.length+' switch terminal checks: queue, retries, paste, output framing, sign of life, sign-in warning, close, copy, no token in URLs.');
})().catch(e=>{console.error(e);process.exitCode=1});
