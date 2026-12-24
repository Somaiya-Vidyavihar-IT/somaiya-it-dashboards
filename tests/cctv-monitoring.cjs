// Fixture-only checks for the CCTV Monitoring page. No Google, campus API or SolarWinds is contacted;
// the snapshot below is invented (documentation addresses) and contains no real cameras.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');const html=fs.readFileSync(path.join(root,'site/cctv-monitoring/index.html'),'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];new Function(script);

assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie/.test(script),'CCTV page keeps tokens and data in memory only');
assert.ok(script.includes("Authorization:'Bearer '+accessToken"),'API calls carry the shared Google token');
assert.ok(!/<button(?![^>]*type="button")/.test(html),'Buttons declare type="button"');
assert.ok(!/\/api\/v1\/(me|status|snapshot|run|refresh)'/.test(script),'The CCTV page only calls the CCTV routes');

const API='https://netmon.test:8443';
const dev=(o)=>Object.assign({kind:'camera',matchedBy:'range',location:'',vendor:'Unknown',model:'Unknown',type:'',status:'up',statusText:'',downSince:null,downSinceExact:null,downSinceSource:null,downHours:null,escalated:false},o);
const snapshot={schema:1,generatedAt:'2026-11-10T06:00:00Z',nodesRead:2847,
 summary:{cameras:{total:3,up:1,warning:0,down:2,unmonitored:0,unknown:0,escalated:1},nvrs:{total:2,up:1,warning:0,down:1,unmonitored:0,unknown:0,escalated:1},escalated:2,notInSolarWinds:1},
 institutes:[{name:'Engineering',cameras:3,camerasDown:2,nvrs:1,nvrsDown:1,escalated:2},{name:'Main Gate',cameras:0,camerasDown:0,nvrs:1,nvrsDown:0,escalated:0}],
 devices:[
  dev({id:1,kind:'nvr',matchedBy:'name',name:'ENG-NVR-1',ip:'192.0.2.1',institute:'Engineering',status:'down',downSince:'2026-11-01T06:00:00Z',downSinceExact:true,downSinceSource:'event',downHours:216,escalated:true}),
  dev({id:2,kind:'nvr',matchedBy:'tag',name:'GATE-NVR',ip:'192.0.2.2',institute:'Main Gate',vendor:'net-snmp',model:'Linux',type:'Dahua NVR'}),
  dev({id:3,name:'Lift cam <img src=x onerror=alert(1)>',ip:'192.0.2.10',institute:'Engineering',matchedBy:'tag',type:'CCTV'}),
  dev({id:4,name:'192.0.2.11',ip:'192.0.2.11',institute:'Engineering',status:'down',downSince:'2026-11-09T20:00:00Z',downSinceExact:true,downSinceSource:'event',downHours:10,escalated:false}),
  dev({id:5,name:'=HYPERLINK("http://x")',ip:'192.0.2.12',institute:'Engineering',status:'down',downSince:'2026-10-09T18:33:02Z',downSinceExact:false,downSinceSource:'before-events',downHours:755.4,escalated:true})],
 notInSolarWinds:[{ip:'198.51.100.7',mac:'AA-BB',vendor:'Zhejiang Dahua <b>x</b>',name:'NVR.example',lastSeen:'2026-11-09T22:40:47Z'}],notInSolarWindsAt:'2026-11-10T06:00:00Z',notInSolarWindsError:null,
 rules:{typeProperty:'Device_Type',cameraTypes:['camera','cctv'],nvrTypes:['dahua nvr','nvr'],nvrNamePattern:'(?<![A-Za-z])NVR(?![A-Za-z])',cameraRanges:['192.0.2.0/25'],ipamRanges:['198.51.100.0/24'],escalateHours:48,pollMinutes:5}};

function makeEl(id){return {id,value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,title:'',open:false,dataset:{},
 classList:{set:new Set(),toggle(c,on){on===undefined?(this.set.has(c)?this.set.delete(c):this.set.add(c)):on?this.set.add(c):this.set.delete(c)},add(c){this.set.add(c)},remove(c){this.set.delete(c)},contains(c){return this.set.has(c)}},
 listeners:{},addEventListener(e,fn){this.listeners[e]=fn},style:{},querySelectorAll(){return[]},setAttribute(){},removeAttribute(){},click(){},remove(){}};}
function harness(apiBase,routes){
 const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],makeEl(m[1])]));
 const calls=[],blobs=[];let callback;
 const oauth={initTokenClient(opts){assert.ok(opts.scope.includes('spreadsheets.readonly')&&opts.scope.includes('userinfo.email'));callback=opts.callback;return {requestAccessToken(){}}},hasGrantedAllScopes(){return true}};
 const window={location:{origin:'http://127.0.0.1:8765'},SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com',netmonApiBase:apiBase},google:{accounts:{oauth2:oauth}},addEventListener(){}};
 const fetch=async(url,opts={})=>{calls.push({url,method:opts.method||'GET',auth:opts.headers?.Authorization});
  if(url.includes('userinfo'))return {ok:true,json:async()=>({email:'guard@somaiya.edu'})};
  const route=routes(url.replace(apiBase,''),opts.method||'GET');
  if(route instanceof Error)throw route;
  return {ok:route.status<300,status:route.status,json:async()=>route.body};};
 class FakeBlob{constructor(parts){blobs.push(parts.join(''))}}
 const ctx={console,window,google:window.google,Intl,Date,URL:{createObjectURL:()=>'blob:x',revokeObjectURL(){}},Blob:FakeBlob,AbortSignal,Object,Error,Set,Map,String,Number,Promise,Math,setInterval(){},setTimeout(){},clearTimeout(){},fetch,
  document:{hidden:false,getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(){return[]},addEventListener(){},createElement(){return makeEl('a')},body:{appendChild(){}}}};
 vm.createContext(ctx);vm.runInContext(script,ctx);
 return {ctx,el:id=>elements.get(id),calls,blobs,connect:async()=>{vm.runInContext('initializeGoogle();connectGoogle(false)',ctx);await callback({access_token:'fixture-token',expires_in:3600});}};
}
const viewer=(p,m)=>p==='/api/v1/cctv/me'?{status:200,body:{email:'guard@somaiya.edu',canRefresh:true,apiVersion:3}}:p==='/api/v1/cctv/status'?{status:200,body:{poll:{state:'ok',ok:true,lastSuccessAt:snapshot.generatedAt,finishedAt:snapshot.generatedAt},polling:false,pollMinutes:5}}:p==='/api/v1/cctv/snapshot'?{status:200,body:snapshot}:p==='/api/v1/cctv/refresh'&&m==='POST'?{status:202,body:{started:true}}:{status:404,body:{error:'Not found'}};

(async()=>{
 // CCTV viewer: data loads from the CCTV routes only, device text is escaped, escalations and the IPAM gap show.
 let h=harness(API,viewer);await h.connect();
 assert.ok(h.calls.filter(c=>c.url.startsWith(API)).every(c=>c.auth==='Bearer fixture-token'&&c.url.startsWith(API+'/api/v1/cctv/')),'Only authorised CCTV routes are called');
 assert.ok(h.el('cam-rows').innerHTML.includes('Lift cam &lt;img src=x onerror=alert(1)&gt;'),'Camera names are escaped');
 assert.ok(!h.el('cam-rows').innerHTML.includes('<img'),'No device text becomes markup');
 assert.ok(h.el('stats').innerHTML.includes('CAMERAS DOWN')&&h.el('stats').innerHTML.includes('DOWN &gt; 2 DAYS'));
 assert.ok(h.el('nvr-rows').innerHTML.includes('ENG-NVR-1')&&h.el('nvr-rows').innerHTML.includes('9 d 0 h'),'NVR inventory with down duration');
 assert.ok(h.el('esc-rows').innerHTML.includes('ENG-NVR-1')&&h.el('esc-rows').innerHTML.includes('≥ 31 d'),'Escalations list, approximate duration marked');
 assert.ok(!h.el('esc-rows').innerHTML.includes('192.0.2.11'),'10 hours down is not escalated');
 assert.ok(h.el('esc-rows').innerHTML.indexOf('192.0.2.12')<h.el('esc-rows').innerHTML.indexOf('ENG-NVR-1'),'Longest outage first');
 assert.ok(h.el('cam-rows').innerHTML.includes('before '),'Down since before the oldest kept event');
 assert.ok(h.el('gap-rows').innerHTML.includes('Zhejiang Dahua &lt;b&gt;x&lt;/b&gt;'),'IPAM gap rows are escaped');
 assert.ok(h.el('data-note').textContent.includes('2847 nodes checked'));
 assert.equal(h.el('poll-now').hidden,false,'Read SolarWinds now is offered to viewers');
 // Filters.
 h.el('cam-state').value='escalated';vm.runInContext('renderCameras()',h.ctx);
 assert.equal(h.el('cam-count').textContent,'1 of 3 cameras');
 h.el('cam-state').value='';vm.runInContext('renderCameras()',h.ctx);
 // CSV: formula-looking text is neutralised and quoted.
 assert.equal(vm.runInContext("csvCell('=1+1')",h.ctx),"'=1+1");assert.equal(vm.runInContext("csvCell('-x')",h.ctx),"'-x");assert.equal(vm.runInContext(`csvCell('a,"b"')`,h.ctx),'"a,""b"""');
 vm.runInContext("downloadCsv('camera')",h.ctx);
 assert.ok(h.blobs[0].includes(`"'=HYPERLINK(""http://x"")"`),'Exported names cannot run as formulas');
 assert.ok(!h.blobs[0].includes('fixture-token'),'Exports carry no authentication');
 // Read SolarWinds now.
 await vm.runInContext('pollNow()',h.ctx);
 assert.ok(h.calls.some(c=>c.url===API+'/api/v1/cctv/refresh'&&c.method==='POST'));

 // Not on the CCTV list: data cleared, message shown, session kept.
 h=harness(API,(p)=>p==='/api/v1/cctv/me'?{status:403,body:{error:'This account is not on the CCTV dashboard list. Ask the IT Network Team to add it.'}}:viewer(p));
 await h.connect();
 assert.ok(h.el('data-note').textContent.includes('CCTV dashboard list'));assert.equal(h.el('data-label').textContent,'Campus CCTV API · Access denied');
 assert.ok(h.el('cam-rows').innerHTML.includes('No data'));assert.equal(h.el('account-email').textContent,'guard@somaiya.edu');assert.equal(h.el('poll-now').hidden,true);

 // A server from before the CCTV dashboard answers 404 Not found.
 h=harness(API,()=>({status:404,body:{error:'Not found'}}));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('does not have CCTV monitoring yet'));

 // CCTV not set up on the server: its own message is shown.
 h=harness(API,()=>({status:404,body:{error:'CCTV monitoring is not set up on the campus server ([cctv] in config.toml).'}}));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('not set up'));

 // Off campus: unreachable, with the certificate hint.
 h=harness(API,()=>new TypeError('Failed to fetch'));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('campus network or VPN'));assert.equal(h.el('cert-help').hidden,false);

 // Expiry: 401 clears the data and the session.
 let expired=false;h=harness(API,(p,m)=>expired&&p==='/api/v1/cctv/status'?{status:401,body:{error:'Google authorization expired. Connect with Google again.'}}:viewer(p,m));
 await h.connect();assert.ok(h.el('cam-rows').innerHTML.includes('192.0.2.11'));expired=true;await vm.runInContext('loadAll(true)',h.ctx);
 assert.equal(h.el('account-email').textContent,'Not signed in');assert.ok(!h.el('cam-rows').innerHTML.includes('192.0.2.11'),'Camera data cleared on expiry');

 // Not configured.
 h=harness('',viewer);await h.connect();assert.ok(h.el('data-note').textContent.includes('not configured'));

 // Sheet mode: the CCTV sheet is the source and the collector pings each device itself.
 const sheetSnap={schema:1,source:'sheet',generatedAt:'2026-11-13T06:00:00Z',nodesRead:3,sheetReadAt:'2026-11-13T05:55:00Z',sheetError:'Google answered 503',sheetRowsSkipped:2,
  summary:{cameras:{total:2,up:1,warning:0,down:1,unmonitored:0,unknown:0,escalated:1},nvrs:{total:1,up:1,warning:0,down:0,unmonitored:0,unknown:0,escalated:0},escalated:1,notInSolarWinds:0,sheetProblems:1},
  institutes:[{name:'Lab',cameras:2,camerasDown:1,nvrs:1,nvrsDown:0,escalated:1}],
  devices:[dev({id:undefined,kind:'nvr',matchedBy:'sheet',name:'Lab - NVR',ip:'192.0.2.10',institute:'Lab',tab:'Lab',row:2}),
   dev({kind:'camera',matchedBy:'sheet',name:'Lab - Lobby <i>x</i>',ip:'192.0.2.11',institute:'Lab',tab:'Lab',row:3,nvr:'Lab - NVR (192.0.2.10)',status:'down',downSince:'2026-11-10T06:00:00Z',downSinceExact:true,downSinceSource:'observed',downHours:72,escalated:true}),
   dev({kind:'camera',matchedBy:'sheet',name:'Lab - Gate',ip:'192.0.2.12',institute:'Lab',tab:'Lab',row:4,nvr:'Lab - NVR (192.0.2.10)'})],
  sheetProblems:[{tab:'Lab',row:9,issue:'IP missing or not valid',text:'10.1. <b>1</b>.76'}],notInSolarWinds:[],
  email:{modes:{Lab:'on',Hall:'test',Gym:'off','Pool <b>x</b>':'test'},counts:{live:1,test:1,off:1},monitored:['Gym','Hall','Lab'],anyActive:true,
   mailFrom:'itsurveillance@somaiya.edu',digestTime:'09:00',lastSentAt:'2026-11-13T05:00:00Z',sentToday:2,waiting:1,lastError:'SMTPAuthenticationError: bad <i>password</i>',
   recipients:{Lab:{to:['spoc@somaiya.edu'],cc:['partner<b>@example.com'],escalation:[]},Hall:{to:['hall@somaiya.edu'],cc:[],escalation:[]},
    Gym:{to:['gym@somaiya.edu'],cc:[],escalation:[]},'Pool <b>x</b>':{to:['pool@somaiya.edu'],cc:[],escalation:[]}}},
  rules:{source:'sheet',sheetTabs:['Lab'],tabsFrom:'email-config',check:'ping',tcpPorts:[80,554],checkTries:2,escalateHours:48,pollMinutes:5,sheetMinutes:15,ipamRanges:[]}};
 h=harness(API,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();
 assert.equal(h.el('eyebrow').textContent,'CAMPUS CCTV · FROM THE CCTV SHEET');
 assert.equal(h.el('nav-gap').hidden,true,'No SolarWinds gap tab in sheet mode');assert.equal(h.el('nav-problems').hidden,false);
 assert.ok(h.el('data-note').textContent.includes('3 devices from the CCTV sheet (Lab)'));
 assert.ok(h.el('poll-note').textContent.includes('could not be re-read'),'A failed sheet read is shown, with the copy in use');
 assert.equal(h.el('cam-loc-head').textContent,'NVR');assert.ok(h.el('cam-rows').innerHTML.includes('Lab - NVR (192.0.2.10)'));
 assert.ok(h.el('cam-rows').innerHTML.includes('Lab - Lobby &lt;i&gt;x&lt;/i&gt;')&&h.el('cam-rows').innerHTML.includes('Sheet · Lab row 3'));
 assert.ok(h.el('prob-rows').innerHTML.includes('10.1. &lt;b&gt;1&lt;/b&gt;.76'),'Sheet text is escaped');
 assert.ok(h.el('stats').innerHTML.includes('SHEET PROBLEMS')&&!h.el('stats').innerHTML.includes('NOT IN SOLARWINDS'));
 assert.ok(h.el('esc-rows').innerHTML.includes('3 d 0 h')&&!h.el('esc-rows').innerHTML.includes('≥'),'Observed outages are exact');
 assert.ok(h.el('rules').innerHTML.includes('ping (ICMP)'));
 const rulesCase=async(rules,body,want,note)=>{h=harness(API,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:{...sheetSnap,rules:{...sheetSnap.rules,...rules}}}:viewer(p,m));await h.connect();const t=h.el('rules').innerHTML;assert.ok(t.startsWith('<li>'+want+' Rows whose'),'Rules line exact: '+t.slice(0,160));if(note!==undefined)assert.ok(h.el('prob-note').textContent.startsWith(note),'Problems note: '+h.el('prob-note').textContent)};
 await rulesCase({tabsFrom:'email-config'},0,'Devices come from the CCTV sheet, tabs Lab (from the Email Config Monitor column).','1 row in Lab not monitored · ');
 await rulesCase({tabsFrom:'config'},0,'Devices come from the CCTV sheet, tabs Lab (from the VM config).');
 await rulesCase({tabsFrom:'previous'},0,'Devices come from the CCTV sheet, tabs Lab (previous list kept: see Sheet problems).');
 await rulesCase({tabsFrom:undefined},0,'Devices come from the CCTV sheet, tabs Lab.');
 await rulesCase({sheetTabs:[],tabsFrom:'none'},0,'No sheet tab is monitored: see Sheet problems.','1 row not monitored · no tab is monitored · 2 HDD rows skipped · ');
 h=harness(API,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();assert.equal(h.el('poll-now').textContent,'Check now');
 assert.ok(h.el('email-note').textContent.startsWith("Per entity: Emails column in the sheet's Email Config tab · Live 1 · Trial (Test) 1 · Trial (Off) 1 · from itsurveillance@somaiya.edu · daily report at 09:00 IST"),'Per-entity counts: '+h.el('email-note').textContent);
 assert.ok(h.el('email-note').textContent.includes('1 waiting to be sent')&&h.el('email-note').textContent.includes('last error: SMTPAuthenticationError'));
 assert.ok(h.el('email-note').classList.contains('error-note'),'A send error is highlighted');
 assert.ok(h.el('email-rows').innerHTML.includes('partner&lt;b&gt;@example.com')&&h.el('email-rows').innerHTML.includes('spoc@somaiya.edu'),'Recipients are listed, escaped');
 {const rows=h.el('email-rows').innerHTML.split('</tr>'),row=name=>rows.find(r=>r.includes('<td>'+name+'</td>'))||'';
  assert.ok(row('Lab').includes('>Live<')&&!row('Lab').includes('Trial'),'On = Live: '+row('Lab'));
  assert.ok(row('Hall').includes('>Trial (Test)<'),'Test = Trial (Test)');assert.ok(row('Gym').includes('>Trial (Off)<'),'Off = Trial (Off)');
  assert.ok(row('Pool &lt;b&gt;x&lt;/b&gt;').includes('>Not monitored<'),'An entity that is not monitored is not called Trial');
  assert.ok(!h.el('email-rows').innerHTML.includes('<b>x</b>'),'Entity names are escaped');
  assert.ok(row('Lab').indexOf('>Live<')<row('Lab').indexOf('spoc@somaiya.edu'),'The Emails column comes before the recipients');}
 const emailCase=async email=>{h=harness(API,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:{...sheetSnap,email}}:viewer(p,m));await h.connect();return [h.el('email-note'),h.el('email-rows').innerHTML]};
 {const [note,rows]=await emailCase({mode:'test',switch:'Test',mailFrom:'itsurveillance@somaiya.edu',digestTime:'09:00',sentToday:0,waiting:0,lastError:null,recipients:{Lab:{to:['spoc@somaiya.edu'],cc:[],escalation:[]}}});
  assert.ok(note.textContent.startsWith("Test: emails go only to the IT Network Team · switch in the sheet's Email Config tab"),'Old collector: the old switch note: '+note.textContent);
  assert.ok(rows.includes('<td>Lab</td><td>—</td>'),'Old collector: no per-entity state');}
 {const [note,rows]=await emailCase({mode:'error',lastError:'KeyError: <b>x</b>'});
  assert.ok(note.textContent.startsWith('Email rules failed')&&note.classList.contains('error-note'),'Failed rules: '+note.textContent);
  assert.ok(rows.includes('No entities in the Email Config tab.'));}
 h=harness(API,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();
 h.blobs.length=0;vm.runInContext("downloadCsv('camera')",h.ctx);assert.ok(h.blobs[0].includes('Sheet tab')&&h.blobs[0].includes('Lab - NVR (192.0.2.10)'));


 // Recording check (invented NVR results): columns, tiles, Recording tab, escaping, off and degraded cases.
 const recSnap=()=>{const r=JSON.parse(JSON.stringify(snapshot));
  r.devices.find(d=>d.id===1).recordingCheck={status:'ok',error:null,checkedAt:'2026-11-10T05:30:00Z',retentionDays:12,retentionPlus:false,disksOk:true,clockOffsetMin:5.13,shortRetention:true,clockOff:true};
  r.devices.find(d=>d.id===2).recordingCheck={status:'login-refused',error:'NVR refused the login <b>x</b>',checkedAt:'2026-11-10T05:30:00Z',retentionDays:30,retentionPlus:true,disksOk:false,clockOffsetMin:-1,shortRetention:false,clockOff:false};
  const cam=(id,o)=>Object.assign(r.devices.find(d=>d.id===id),o);
  cam(3,{nvr:'ENG-NVR-1 (192.0.2.1)',nvrChannel:4,recording:{verdict:'gaps',nvr:'192.0.2.1',nvrName:'ENG-NVR-1',channel:4,places:[['192.0.2.1',4]],coveragePct:63,longestGapMin:180,since:null,faultDays:1,stale:false}});
  cam(4,{nvr:'ENG-NVR-1 (192.0.2.1)',nvrChannel:7,recording:{verdict:'not-recording',nvr:'192.0.2.1',nvrName:'ENG-NVR-1',channel:7,places:[['192.0.2.1',7]],coveragePct:0,longestGapMin:1440,since:null,faultDays:2,stale:true}});
  cam(5,{recording:{verdict:'not-checked'}});
  r.devices.push(dev({id:6,name:'Dock cam',ip:'192.0.2.13',institute:'Engineering',nvr:'ENG-NVR-1 (192.0.2.1)',nvrChannel:8,recording:{verdict:'not-recording',nvr:'192.0.2.1',nvrName:'ENG-NVR-1',channel:8,places:[['192.0.2.1',8]],coveragePct:0,longestGapMin:1440,since:null,faultDays:3,stale:false}}));
  r.summary.recording={notRecording:1,gaps:1,nvrsShortRetention:1,nvrsProblem:1};
  r.recording={enabled:true,retentionMinDays:20,generatedAt:'2026-11-10T05:30:00Z',stale:false,
   notOnNvr:[{tab:'Engineering',ip:'192.0.2.12',name:'Camera <img src=x>',row:9}],
   notInSheet:[{tab:'Engineering',nvr:'192.0.2.1',nvrName:'ENG-NVR-1',channel:9,name:'Chan <img src=y onerror=alert(1)>',ip:'192.0.2.99'}],
   recordedTwice:[{tab:'Engineering',ip:'192.0.2.10',name:'Lift cam',places:[['192.0.2.1',3],['192.0.2.2',5]]}],
   seconds:412.3,nvrStatus:{ok:9,partial:1,unreachable:1},
   problems:[{tab:'Engineering',nvr:'192.0.2.2',issue:'Login refused <i>z</i>'}]};
  return r};
 const withSnap=(body)=>(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body}:viewer(p,m);
 h=harness(API,withSnap(recSnap()));await h.connect();
 assert.ok(h.el('stats').innerHTML.includes('NOT RECORDING')&&h.el('stats').innerHTML.includes('RECORDING GAPS')&&h.el('stats').innerHTML.includes('NVRS UNDER 20 DAYS'),'Retention minimum comes from the snapshot');
 assert.ok(h.el('cam-rows').innerHTML.includes('Gaps 3 h')&&h.el('cam-rows').innerHTML.includes('(63%)')&&h.el('cam-rows').innerHTML.includes('Not recording'));
 assert.ok(h.el('cam-rows').innerHTML.includes('Not recording (old)'),'Stale verdicts are marked');
 assert.ok(h.el('cam-rows').innerHTML.includes('Not on NVR'),'A camera missing on the NVR says so');
 assert.ok(h.el('cam-rows').innerHTML.includes('192.0.2.1 · ch 4'),'NVR and channel shown');
 assert.ok(h.el('nvr-rows').innerHTML.includes('12 d')&&h.el('nvr-rows').innerHTML.includes('30+ d')&&h.el('nvr-rows').innerHTML.includes('clock 5.1 min fast'),'NVR retention and clock');
 assert.ok(h.el('nvr-rows').innerHTML.includes('login-refused')&&h.el('nvr-rows').innerHTML.includes('title="NVR refused the login &lt;b&gt;x&lt;/b&gt;"')&&h.el('nvr-rows').innerHTML.includes('Fault'),'NVR check status with escaped error');
 assert.equal(h.el('nav-recording').hidden,false);
 const rr=h.el('rec-rows').innerHTML;
 assert.ok(rr.includes('Sheet and NVR')&&rr.includes('Recorded twice')&&rr.includes('Not recording')&&rr.includes('Recording gaps')&&rr.includes('NVR problems'));
 assert.ok(!rr.includes('<img')&&!rr.includes('<i>')&&rr.includes('Chan &lt;img src=y'),'Channel names from the NVR and the sheet are escaped');
 assert.ok(h.el('rec-problems').innerHTML.includes('Login refused &lt;i&gt;z&lt;/i&gt;'),'Connection lists problems escaped');
 assert.ok(h.el('rec-status').textContent.includes('On'),'Connection shows recording check on');
 assert.ok(rr.includes('192.0.2.1 · ch 3, 192.0.2.2 · ch 5')&&!rr.includes('places'),'Recorded twice lists the NVR channels');
 assert.ok(h.el('rec-last').textContent.endsWith(', took 412 s, NVRs: 9 ok, 1 partial, 1 unreachable'),'Connection shows the round duration and NVR counts: '+h.el('rec-last').textContent);
 h.el('cam-state').value='recording';vm.runInContext('renderCameras()',h.ctx);assert.equal(h.el('cam-count').textContent,'2 of 4 cameras','Recording filter keeps problem cameras, not the ping-down one');
 h.el('cam-state').value='';vm.runInContext('renderCameras()',h.ctx);
 assert.ok(h.el('nvr-rows').innerHTML.includes('&lt; 20 d')&&h.el('rec-rows').innerHTML.includes('minimum 20 d'),'Short-retention text uses the snapshot minimum');
 assert.ok(!h.el('rec-rows').innerHTML.includes('192.0.2.11'),'A ping-down camera is not in the Recording tab');
 assert.ok(h.el('cam-rows').innerHTML.includes('Not recording (old)'),'Cameras tab still shows the true verdict');
 // Stale: a notice replaces the lists.
 const stale=recSnap();stale.recording.stale=true;stale.recording.problems=[{tab:'',nvr:'',issue:'The recording check has not finished since 09 Nov 10:00 IST'}];
 h=harness(API,withSnap(stale));await h.connect();
 assert.ok(h.el('rec-rows').innerHTML.includes('Recording results are out of date')&&h.el('rec-rows').innerHTML.includes('has not finished since 09 Nov')&&!h.el('rec-rows').innerHTML.includes('Recorded twice'));
 // Summary and retention minimum missing: no crash, counts from the devices (ping-down camera left out), minimum 15.
 const nosum=recSnap();delete nosum.summary.recording;delete nosum.recording.retentionMinDays;
 h=harness(API,withSnap(nosum));await h.connect();assert.ok(h.el('stats').innerHTML.includes('NOT RECORDING')&&h.el('stats').innerHTML.includes('NVRS UNDER 15 DAYS'));
 assert.ok(h.el('stats').innerHTML.includes('<strong>1</strong><small>Cameras with no video'),'Fallback count skips the ping-down camera');
 // Recording off: nothing recording-related is shown.
 const off=recSnap();off.recording={enabled:false};delete off.summary.recording;
 h=harness(API,withSnap(off));await h.connect();
 assert.equal(h.el('nav-recording').hidden,true,'No Recording tab when the check is off');
 assert.ok(!h.el('stats').innerHTML.includes('NOT RECORDING')&&!h.el('cam-rows').innerHTML.includes('Not recording')&&!h.el('cam-rows').innerHTML.includes('· ch ')&&!h.el('nvr-rows').innerHTML.includes('12 d'));
 assert.ok(h.el('rec-status').textContent.includes('Off'));
 // A snapshot from before the feature (no recording key at all) behaves like off.
 h=harness(API,viewer);await h.connect();assert.equal(h.el('nav-recording').hidden,true);

 // Progress bars and Check recordings now.
 {const stat=(o)=>({status:200,body:{poll:{state:'running',startedAt:'2026-11-10T06:05:00Z',by:'guard@somaiya.edu',lastSuccessAt:snapshot.generatedAt},polling:false,pollMinutes:5,recordingCheck:{running:false,startedAt:null,by:'',progress:null,error:null},...o}});
  const at=async(o,me,body=recSnap())=>{const x=harness(API,(p,m)=>p==='/api/v1/cctv/status'?stat(typeof o==='function'?o():o):p==='/api/v1/cctv/me'?{status:200,body:{email:'guard@somaiya.edu',canRefresh:true,canCheckRecordings:true,apiVersion:4,...me}}:withSnap(body)(p,m));await x.connect();return x};
  const poll=p=>({polling:true,poll:{state:'running',startedAt:'2026-11-10T06:05:00Z',by:'guard@somaiya.edu',lastSuccessAt:snapshot.generatedAt,progress:p}});
  let x=await at(poll({step:'ping',done:812,total:1988}));
  assert.equal(x.el('poll-bar').hidden,false);assert.equal(x.el('poll-bar-fill').style.width,'40%');assert.ok(!x.el('poll-bar').classList.contains('busy'));
  assert.ok(x.el('poll-note').textContent.startsWith('Checking now · 812 of 1,988 devices · requested by guard@somaiya.edu'),x.el('poll-note').textContent);
  x=await at(poll({step:'sheet',done:0,total:0}));assert.ok(x.el('poll-bar').classList.contains('busy')&&x.el('poll-note').textContent.includes('reading the CCTV sheet'),'No count yet: a moving bar');
  x=await at(poll(undefined));assert.ok(x.el('poll-bar').classList.contains('busy')&&x.el('poll-note').textContent.startsWith('Checking now · requested by'),'API without progress: a moving bar, the old text');
  // Idle: no bars, the button is offered and starts a recording check.
  x=await at({});assert.equal(x.el('poll-bar').hidden,true);assert.equal(x.el('rec-bar').hidden,true);assert.equal(x.el('rec-run').hidden,true);
  assert.equal(x.el('rec-now').hidden,false);assert.equal(x.el('rec-now').disabled,false);assert.equal(x.el('rec-now').textContent,'Check recordings now');
  await vm.runInContext('recNow()',x.ctx);assert.ok(x.calls.some(c=>c.url===API+'/api/v1/cctv/recording-check'&&c.method==='POST'));
  // Running, then finished: text, percentage, toast.
  let rc={running:true,startedAt:'2026-11-10T06:10:00Z',by:'guard@somaiya.edu',progress:{step:'nvrs',done:14,total:60},error:null};
  x=await at(()=>({recordingCheck:rc}));
  assert.equal(x.el('rec-now').disabled,true);assert.equal(x.el('rec-now').textContent,'Checking…');assert.equal(x.el('rec-bar-fill').style.width,'23%');
  assert.ok(x.el('rec-run').textContent.startsWith('Checking recordings · 14 of 60 NVRs · requested by guard@somaiya.edu · started '),x.el('rec-run').textContent);
  rc={...rc,progress:{step:'publishing',done:0,total:0}};await vm.runInContext('loadAll()',x.ctx);assert.ok(x.el('rec-bar').classList.contains('busy')&&x.el('rec-run').textContent.includes('updating the page'));
  rc={running:false,startedAt:'2026-11-10T06:10:00Z',by:'',progress:null,error:null};await vm.runInContext('loadAll()',x.ctx);
  assert.equal(x.el('toast').textContent,'Recording check finished.');assert.equal(x.el('rec-bar').hidden,true);assert.equal(x.el('rec-now').disabled,false);
  rc={...rc,running:true};await vm.runInContext('loadAll()',x.ctx);rc={...rc,running:false,error:'RuntimeError: boom'};await vm.runInContext('loadAll()',x.ctx);
  assert.equal(x.el('toast').textContent,'The recording check failed: RuntimeError: boom');
  // An API without the button's route: not offered.
  x=await at({recordingCheck:undefined},{canCheckRecordings:undefined});assert.equal(x.el('rec-now').hidden,true);assert.equal(x.el('rec-bar').hidden,true);}

 // Cameras on an NVR's own ports: status from the NVR, and the same address in two entities is two cameras.
 {const pc=(tab,status,text,channel)=>({id:'10.1.1.65@'+tab,key:'10.1.1.65@'+tab,behindNvr:true,kind:'camera',matchedBy:'sheet',name:tab+' port camera',ip:'10.1.1.65',institute:tab,tab,row:3,status,statusText:text,downSince:null,downHours:null,escalated:false,sharedWith:[],nvr:null,nvrChannel:channel,recording:{verdict:channel?'ok':'not-checked'}});
  const n={up:1,warning:0,down:0,unmonitored:0,unknown:1,escalated:0,total:2};
  const portSnap={schema:1,source:'sheet',generatedAt:'2026-11-10T06:00:00Z',summary:{cameras:n,nvrs:{...n,up:0,unknown:0,total:0},escalated:0,sheetProblems:0},institutes:[],sheetProblems:[],notInSolarWinds:[],rules:{source:'sheet',sheetTabs:['Hall','Lab'],check:'ping',checkTries:5,checkUpPercent:80,checkRepliesNeeded:4,nvrPortRanges:['10.1.1.0/24']},
   devices:[pc('Hall','up','recording now on NVR 192.0.2.10 channel 4',4),pc('Lab','unknown','not found <b>on</b> any NVR',null)],
   recording:{enabled:true,stale:false,notOnNvr:[{tab:'Lab',ip:'10.1.1.65',name:'Lab port camera',row:3}],notInSheet:[],recordedTwice:[],problems:[]}};
  const p=harness(API,{});vm.runInContext('snap='+JSON.stringify(portSnap)+';me={};render()',p.ctx);
  const [hall,lab]=['Hall port camera','Lab port camera'].map(name=>p.el('cam-rows').innerHTML.split('<tr>').find(r=>r.includes(name)));
  assert.ok(hall.includes('recording now on NVR 192.0.2.10 channel 4')&&!hall.includes('Not on NVR'),'the other entity\'s missing camera does not mark this one');
  assert.ok(lab.includes('Unknown')&&lab.includes('Not on NVR')&&lab.includes('not found &lt;b&gt;on&lt;/b&gt; any NVR'),lab);
  assert.ok(p.el('stats').innerHTML.includes('1 unknown'));
  assert.ok(p.el('rules').innerHTML.includes('10.1.1.0/24'));
  p.el('cam-state').value='unknown';vm.runInContext('renderCameras()',p.ctx);assert.equal(p.el('cam-count').textContent,'1 of 2 cameras');}

 // Unstable ping: devices that lost some but not all pings in the last 24 hours, by entity and NVR, and as a CSV report.
 {const cam=(name,ip,tab,o={})=>({kind:'camera',matchedBy:'sheet',name,ip,institute:tab,tab,row:3,location:'',status:'up',statusText:'',pingReplies:5,pingTries:5,downSince:null,downHours:null,escalated:false,sharedWith:[],nvr:'NVR name (192.0.2.10)',...o});
  const n={up:1,warning:0,down:0,unmonitored:0,unknown:0,escalated:0,total:4};
  const h=(o)=>({rounds:288,unstable:1,silent:0,sent:1440,lost:1,worstHour:'2026-12-24T07:30:00Z',lastUnstable:'2026-12-24T08:10:00Z',...o});
  const pingSnap={schema:1,source:'sheet',generatedAt:'2026-12-24T08:15:00Z',summary:{cameras:n,nvrs:n,escalated:0,sheetProblems:0},institutes:[{name:'Hall',cameras:1,nvrs:0},{name:'Lab',cameras:4,nvrs:1}],sheetProblems:[],notInSolarWinds:[],rules:{source:'sheet',sheetTabs:['Hall','Lab'],check:'ping',checkTries:5,checkUpPercent:80,checkRepliesNeeded:4},
   devices:[cam('Lab - NVR','192.0.2.10','Lab',{kind:'nvr',nvr:null}),cam('Gate <b>2</b>','192.0.2.11','Lab',{status:'down',pingReplies:3,statusText:'3/5 ping replies (needs 4)'}),
    cam('Lobby','192.0.2.12','Lab'),cam('Steady','192.0.2.13','Lab'),cam('Shared','192.0.2.14','Lab',{sharedWith:['Hall']}),cam('Shared','192.0.2.14','Hall',{sharedWith:['Lab'],nvr:null}),
    cam('Port','10.1.1.65','Lab',{behindNvr:true,pingReplies:null,pingTries:null})],
   pingHistory:{hours:24,since:'2026-12-23T08:20:00Z',rounds:288,error:null,devices:{'192.0.2.12':h({unstable:40,lost:72,silent:12,sent:1380}),'192.0.2.11':h({unstable:96,lost:144}),'192.0.2.14':h()}}};
  const show=s=>{const p=harness(API,{});vm.runInContext('snap='+JSON.stringify(s)+';me={};render()',p.ctx);return p};
  let p=show(pingSnap),rows=p.el('unst-rows').innerHTML.split('<tr>').slice(1),groups=p.el('unst-groups').innerHTML.split('<tr>').slice(1);
  assert.equal(p.el('nav-unstable').hidden,false);
  assert.deepEqual(rows.map(r=>r.match(/<b>(.*?)<\/b>/)[1]),['Gate &lt;b&gt;2&lt;/b&gt;','Lobby','Shared'],'most unstable rounds first, a shared camera once, a steady one never');
  assert.ok(rows[0].includes('96 of 288')&&rows[0].includes('10%')&&rows[0].includes('144 of 1440')&&rows[0].includes('24 Dec, 13:00–14:00')&&rows[0].includes('Down</span> <small class="muted" title="3/5'),rows[0]);
  assert.ok(rows[1].includes('12 with no reply')&&rows[1].includes('5.2%')&&!rows[0].includes('with no reply'),rows[1]);
  assert.ok(rows[2].includes('also Hall')&&rows[2].includes('0.1%'),'one lost ping in a day is still visible: '+rows[2]);
  assert.equal(groups.length,2);assert.ok(groups[0].includes('Lab - NVR (192.0.2.10)')&&groups[0].includes('3 of 5')&&groups[0].includes('5.1%'),'NVR and its pinged cameras, the NVR named as in the sheet: '+groups[0]);
  assert.ok(groups[1].includes('Hall')&&groups[1].includes('No NVR in the sheet')&&groups[1].includes('1 of 1'),groups[1]);
  assert.ok(p.el('unst-note').textContent.startsWith('3 cameras or NVRs')&&p.el('unst-note').textContent.includes('last 24 hours'),p.el('unst-note').textContent);
  // Entity filter, and the CSV has the same rows.
  p.el('unst-inst').value='Hall';vm.runInContext('renderUnstable()',p.ctx);
  assert.equal(p.el('unst-rows').innerHTML.split('<tr>').length,2);assert.equal(p.el('unst-groups').innerHTML.split('<tr>').length,2);
  p.el('unst-inst').value='';vm.runInContext('renderUnstable();downloadUnstable()',p.ctx);
  const csv=p.blobs[0].split('\r\n');assert.equal(csv.length,4);
  assert.ok(csv[0].includes('Unstable rounds,Rounds checked,Rounds with no reply,Pings lost,Pings sent,Pings lost %'));
  assert.ok(csv[1].includes('Lab,Lab - NVR (192.0.2.10),96,288,0,144,1440,10,"24 Dec, 13:00–14:00"'),csv[1]);
  // History shorter than 24 hours is said; nothing found; a failure; an older server.
  p=show({...pingSnap,pingHistory:{...pingSnap.pingHistory,since:'2026-12-24T05:15:00Z',rounds:36,devices:{}}});
  assert.ok(p.el('unst-note').textContent.includes('history starts')&&p.el('unst-rows').innerHTML.includes('No camera or NVR lost only some of its pings'),p.el('unst-note').textContent);
  p=show({...pingSnap,pingHistory:{hours:24,since:null,rounds:0,devices:{},error:'OSError: <i>disk full</i>'}});
  assert.ok(p.el('unst-rows').innerHTML.includes('OSError: &lt;i&gt;disk full&lt;/i&gt;'));
  p=show({...pingSnap,pingHistory:undefined});assert.equal(p.el('nav-unstable').hidden,true,'An older server: no tab');}

 console.log('Passed CCTV page: CCTV routes only, escaping, escalations, IPAM gap, filters, safe CSV, Read now, access denied, old server, unreachable, expiry, not configured, sheet mode, recording check, progress bars, check recordings now.');
})().catch(e=>{console.error(e);process.exitCode=1});
