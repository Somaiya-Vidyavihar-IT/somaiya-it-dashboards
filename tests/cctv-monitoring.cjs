// Fixture-only checks for the CCTV Monitoring page. No Google, campus API or SolarWinds is contacted;
// the snapshot below is invented (documentation addresses) and contains no real cameras.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const root=path.join(__dirname,'..');const html=fs.readFileSync(path.join(root,'site/cctv-monitoring/index.html'),'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];new Function(script);
const campusJs=fs.readFileSync(path.join(root,'site/shared/campus.js'),'utf8'),copyJs=fs.readFileSync(path.join(root,'site/shared/copy.js'),'utf8');
const zlib=require('node:zlib'),{createHash}=require('node:crypto');

assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie/.test(script),'CCTV page keeps tokens and data in memory only');
assert.ok(script.includes("Authorization:'Bearer '+accessToken"),'API calls carry the shared Google token');
assert.ok(!/<button(?![^>]*type="button")/.test(html),'Buttons declare type="button"');
assert.ok(!/\/api\/v1\/(me|status|snapshot|run|refresh)'/.test(script),'The CCTV page only calls the CCTV routes');

const API='https://netmon.test:8443';
// One campus on one server: the page looks and works as it did before campuses.
const ONE=[{code:'AAA',name:'North',cctv:API}];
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
// An off-campus copy as `netmon publish` writes it: A1 and the parts of cctv.json in column B.
function sheetCopy(snap,copiedAt=new Date().toISOString()){
 const raw=JSON.stringify(snap),cells=zlib.gzipSync(raw).toString('base64').match(/.{1,400}/g);
 return {A1:JSON.stringify({v:1,copiedAt,files:{cctv:{column:'B',cells:cells.length,digest:createHash('sha256').update(raw).digest('hex').slice(0,16)}}}),B:cells};
}
// sheets[id] is that spreadsheet: a sheetCopy, an HTTP status, or an Error to throw. Only the configured cctvCopy IDs may be read.
function sheetAnswer(url,campuses,sheets){
 const u=new URL(url),id=u.pathname.split('/')[3];assert.ok(campuses.some(c=>c.cctvCopy===id),'Only the configured copy is read: '+url);
 const sheet=sheets[id];if(sheet instanceof Error)throw sheet;
 if(typeof sheet==='number')return {ok:false,status:sheet,json:async()=>({})};
 return {ok:true,status:200,json:async()=>({valueRanges:u.searchParams.getAll('ranges').map(x=>({range:x,values:[x==='Copy!A1'?[sheet.A1]:sheet.B]}))})};
}
// campuses: the config.js list. routes(path, method, server address) answers for every server; an address that is not in the list is an error.
function harness(campuses,routes,sheets={}){
 const bases=[...new Set(campuses.map(c=>c.cctv).filter(Boolean))],campusCols=[...html.matchAll(/class="campus-col"/g)].map(()=>makeEl('campus-col'));
 const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],makeEl(m[1])]));
 const calls=[],blobs=[];let callback;
 const oauth={initTokenClient(opts){assert.ok(opts.scope.includes('spreadsheets.readonly')&&opts.scope.includes('userinfo.email'));callback=opts.callback;return {requestAccessToken(){}}},hasGrantedAllScopes(){return true}};
 const window={location:{origin:'http://127.0.0.1:8765'},SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com',campuses},google:{accounts:{oauth2:oauth}},addEventListener(){}};
 const fetch=async(url,opts={})=>{calls.push({url,method:opts.method||'GET',auth:opts.headers?.Authorization,timeout:opts.signal?.ms});
  if(url.includes('userinfo'))return {ok:true,json:async()=>({email:'guard@somaiya.edu'})};
  if(url.startsWith('https://sheets.googleapis.com/'))return sheetAnswer(url,campuses,sheets);
  const base=bases.find(b=>url.startsWith(b+'/'));assert.ok(base,'The token goes only to addresses in config.js: '+url);
  const route=await routes(url.slice(base.length),opts.method||'GET',base);
  if(route instanceof Error)throw route;
  return {ok:route.status<300,status:route.status,json:async()=>{if(route.body instanceof Error)throw route.body;return route.body}};};
 class FakeBlob extends Blob{constructor(parts,o){super(parts,o);if(o?.type==='text/csv')blobs.push(parts.join(''))}}
 const ctx={console,window,google:window.google,Intl,Date,URL:{createObjectURL:()=>'blob:x',revokeObjectURL(){}},Blob:FakeBlob,AbortSignal:{timeout:ms=>({ms})},Response,DecompressionStream,URLSearchParams,atob,Object,Error,Set,Map,String,Number,Promise,Math,setInterval(){},setTimeout(){},clearTimeout(){},fetch,
  document:{hidden:false,getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(q){return q==='.campus-col'?campusCols:[]},addEventListener(){},createElement(){return makeEl('a')},body:{appendChild(){}}}};
 vm.createContext(ctx);vm.runInContext(campusJs,ctx);vm.runInContext(copyJs,ctx);vm.runInContext(script,ctx);
 return {ctx,campusCols,choose(code){const s=elements.get('campus-select');s.value=code;s.listeners.change()},el:id=>elements.get(id),calls,blobs,connect:async()=>{vm.runInContext('initializeGoogle();connectGoogle(false)',ctx);await callback({access_token:'fixture-token',expires_in:3600});}};
}
const viewer=(p,m)=>p==='/api/v1/cctv/me'?{status:200,body:{email:'guard@somaiya.edu',canRefresh:true,apiVersion:3}}:p==='/api/v1/cctv/status'?{status:200,body:{poll:{state:'ok',ok:true,lastSuccessAt:snapshot.generatedAt,finishedAt:snapshot.generatedAt},polling:false,pollMinutes:5}}:p==='/api/v1/cctv/snapshot'?{status:200,body:snapshot}:p==='/api/v1/cctv/refresh'&&m==='POST'?{status:202,body:{started:true}}:{status:404,body:{error:'Not found'}};

(async()=>{
 // CCTV viewer: data loads from the CCTV routes only, device text is escaped, escalations and the IPAM gap show.
 let h=harness(ONE,viewer);await h.connect();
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
 h=harness(ONE,(p)=>p==='/api/v1/cctv/me'?{status:403,body:{error:'This account is not on the CCTV dashboard list. Ask the IT Network Team to add it.'}}:viewer(p));
 await h.connect();
 assert.ok(h.el('data-note').textContent.includes('CCTV dashboard list'));assert.equal(h.el('data-label').textContent,'Campus CCTV API · Access denied');
 assert.ok(h.el('cam-rows').innerHTML.includes('No data'));assert.equal(h.el('account-email').textContent,'guard@somaiya.edu');assert.equal(h.el('poll-now').hidden,true);

 // A server from before the CCTV dashboard answers 404 Not found.
 h=harness(ONE,()=>({status:404,body:{error:'Not found'}}));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('does not have CCTV monitoring yet'));

 // CCTV not set up on the server: its own message is shown.
 h=harness(ONE,()=>({status:404,body:{error:'CCTV monitoring is not set up on the campus server ([cctv] in config.toml).'}}));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('not set up'));

 // Off campus: unreachable, with the certificate hint.
 h=harness(ONE,()=>new TypeError('Failed to fetch'));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('campus network or VPN'));assert.equal(h.el('cert-help').hidden,false);

 // Expiry: 401 clears the data and the session.
 let expired=false;h=harness(ONE,(p,m)=>expired&&p==='/api/v1/cctv/status'?{status:401,body:{error:'Google authorization expired. Connect with Google again.'}}:viewer(p,m));
 await h.connect();assert.ok(h.el('cam-rows').innerHTML.includes('192.0.2.11'));expired=true;await vm.runInContext('loadAll(true)',h.ctx);
 assert.equal(h.el('account-email').textContent,'Not signed in');assert.ok(!h.el('cam-rows').innerHTML.includes('192.0.2.11'),'Camera data cleared on expiry');

 // Not configured.
 h=harness([{code:'AAA',name:'North',cctv:''}],viewer);await h.connect();assert.ok(h.el('data-note').textContent.includes('not configured'));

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
 h=harness(ONE,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();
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
 const rulesCase=async(rules,body,want,note)=>{h=harness(ONE,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:{...sheetSnap,rules:{...sheetSnap.rules,...rules}}}:viewer(p,m));await h.connect();const t=h.el('rules').innerHTML;assert.ok(t.startsWith('<li>'+want+' Rows whose'),'Rules line exact: '+t.slice(0,160));if(note!==undefined)assert.ok(h.el('prob-note').textContent.startsWith(note),'Problems note: '+h.el('prob-note').textContent)};
 await rulesCase({tabsFrom:'email-config'},0,'Devices come from the CCTV sheet, tabs Lab (from the Email Config Monitor column).','1 row in Lab not monitored · ');
 await rulesCase({tabsFrom:'config'},0,'Devices come from the CCTV sheet, tabs Lab (from the VM config).');
 await rulesCase({tabsFrom:'previous'},0,'Devices come from the CCTV sheet, tabs Lab (previous list kept: see Sheet problems).');
 await rulesCase({tabsFrom:undefined},0,'Devices come from the CCTV sheet, tabs Lab.');
 await rulesCase({sheetTabs:[],tabsFrom:'none'},0,'No sheet tab is monitored: see Sheet problems.','1 row not monitored · no tab is monitored · 2 HDD rows skipped · ');
 h=harness(ONE,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();assert.equal(h.el('poll-now').textContent,'Check now');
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
 const emailCase=async email=>{h=harness(ONE,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:{...sheetSnap,email}}:viewer(p,m));await h.connect();return [h.el('email-note'),h.el('email-rows').innerHTML]};
 {const [note,rows]=await emailCase({mode:'test',switch:'Test',mailFrom:'itsurveillance@somaiya.edu',digestTime:'09:00',sentToday:0,waiting:0,lastError:null,recipients:{Lab:{to:['spoc@somaiya.edu'],cc:[],escalation:[]}}});
  assert.ok(note.textContent.startsWith("Test: emails go only to the IT Network Team · switch in the sheet's Email Config tab"),'Old collector: the old switch note: '+note.textContent);
  assert.ok(rows.includes('<td>Lab</td><td>—</td>'),'Old collector: no per-entity state');}
 {const [note,rows]=await emailCase({mode:'error',lastError:'KeyError: <b>x</b>'});
  assert.ok(note.textContent.startsWith('Email rules failed')&&note.classList.contains('error-note'),'Failed rules: '+note.textContent);
  assert.ok(rows.includes('No entities in the Email Config tab.'));}
 h=harness(ONE,(p,m)=>p==='/api/v1/cctv/snapshot'?{status:200,body:sheetSnap}:viewer(p,m));await h.connect();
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
 h=harness(ONE,withSnap(recSnap()));await h.connect();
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
 h=harness(ONE,withSnap(stale));await h.connect();
 assert.ok(h.el('rec-rows').innerHTML.includes('Recording results are out of date')&&h.el('rec-rows').innerHTML.includes('has not finished since 09 Nov')&&!h.el('rec-rows').innerHTML.includes('Recorded twice'));
 // Summary and retention minimum missing: no crash, counts from the devices (ping-down camera left out), minimum 15.
 const nosum=recSnap();delete nosum.summary.recording;delete nosum.recording.retentionMinDays;
 h=harness(ONE,withSnap(nosum));await h.connect();assert.ok(h.el('stats').innerHTML.includes('NOT RECORDING')&&h.el('stats').innerHTML.includes('NVRS UNDER 15 DAYS'));
 assert.ok(h.el('stats').innerHTML.includes('<strong>1</strong><small>Cameras with no video'),'Fallback count skips the ping-down camera');
 // Recording off: nothing recording-related is shown.
 const off=recSnap();off.recording={enabled:false};delete off.summary.recording;
 h=harness(ONE,withSnap(off));await h.connect();
 assert.equal(h.el('nav-recording').hidden,true,'No Recording tab when the check is off');
 assert.ok(!h.el('stats').innerHTML.includes('NOT RECORDING')&&!h.el('cam-rows').innerHTML.includes('Not recording')&&!h.el('cam-rows').innerHTML.includes('· ch ')&&!h.el('nvr-rows').innerHTML.includes('12 d'));
 assert.ok(h.el('rec-status').textContent.includes('Off'));
 // A snapshot from before the feature (no recording key at all) behaves like off.
 h=harness(ONE,viewer);await h.connect();assert.equal(h.el('nav-recording').hidden,true);

 // Progress bars and Check recordings now.
 {const stat=(o)=>({status:200,body:{poll:{state:'running',startedAt:'2026-11-10T06:05:00Z',by:'guard@somaiya.edu',lastSuccessAt:snapshot.generatedAt},polling:false,pollMinutes:5,recordingCheck:{running:false,startedAt:null,by:'',progress:null,error:null},...o}});
  const at=async(o,me,body=recSnap())=>{const x=harness(ONE,(p,m)=>p==='/api/v1/cctv/status'?stat(typeof o==='function'?o():o):p==='/api/v1/cctv/me'?{status:200,body:{email:'guard@somaiya.edu',canRefresh:true,canCheckRecordings:true,apiVersion:4,...me}}:withSnap(body)(p,m));await x.connect();return x};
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

 // ---------- several campuses (invented: AAA North, BBB South) ----------
 const NORTH='https://north.test:8443',SOUTH='https://south.test:8443';
 const TWO=[{code:'AAA',name:'North',cctv:NORTH},{code:'BBB',name:'South',cctv:SOUTH}],SHARED=[{code:'AAA',name:'North',cctv:NORTH},{code:'BBB',name:'South',cctv:NORTH}];
 const names={AAA:'North',BBB:'South'},tabOf={AAA:'Lab',BBB:'Hall'};
 const camp=(codes,o={})=>{const devices=codes.flatMap(c=>{const t=tabOf[c],d=x=>dev({matchedBy:'sheet',institute:t,tab:t,campus:c,sharedWith:[],...x,key:x.ip});return [
   d({kind:'nvr',name:t+' NVR',ip:'192.0.2.10',row:2,recordingCheck:{status:'ok'}}),d({name:t+' Lobby',ip:'192.0.2.11',row:3,recording:{verdict:'ok'}}),
   d({name:t+' Gate',ip:c==='AAA'?'192.0.2.12':'192.0.2.22',row:4,recording:{verdict:'ok'},...(c==='BBB'?{status:'down',downSince:'2026-11-10T06:00:00Z',downSinceExact:true,downHours:72,escalated:true}:{})})]});
  return {schema:1,source:'sheet',generatedAt:'2026-11-13T06:00:00Z',sheetReadAt:'2026-11-13T05:55:00Z',sheetError:null,sheetRowsSkipped:0,nodesRead:devices.length,
   campuses:codes.map(code=>({code,name:names[code]})),entityCampus:Object.fromEntries(codes.map(c=>[tabOf[c],c])),
   summary:{},institutes:codes.map(c=>({name:tabOf[c],cameras:2,camerasDown:c==='BBB'?1:0,nvrs:1,nvrsDown:0,escalated:c==='BBB'?1:0})),devices,
   sheetProblems:codes.map(c=>({tab:tabOf[c],row:9,issue:'IP is blank',text:'',campus:c})),notInSolarWinds:[],
   rules:{source:'sheet',sheetTabs:codes.map(c=>tabOf[c]),tabsFrom:'email-config',check:'ping',checkTries:5,escalateHours:48,pollMinutes:5,sheetMinutes:15,sharedTabs:[],ipamRanges:[]},
   recording:{enabled:true,retentionMinDays:15,generatedAt:'2026-11-13T05:30:00Z',stale:false,seconds:60,nvrStatus:{ok:1},notOnNvr:[],notInSheet:[],recordedTwice:[],problems:[],...o.recording},
   email:{modes:Object.fromEntries(codes.map(c=>[tabOf[c],'on'])),monitored:codes.map(c=>tabOf[c]),recipients:Object.fromEntries(codes.map(c=>[tabOf[c],{to:[tabOf[c].toLowerCase()+'@example.com'],cc:[],escalation:[]}])),sentToday:0,waiting:0}}};
 // world[address] = {codes, release, me, status, snap, fail}: what that server answers.
 const world=w=>(p,m,base)=>{const x=w[base],f=typeof x.fail==='function'?x.fail(p,m):x.fail;if(f)return f;
  if(p==='/api/v1/cctv/me')return {status:200,body:{email:'guard@somaiya.edu',canRefresh:true,canCheckRecordings:true,apiVersion:6,campuses:x.codes,release:x.release||'abc1234',...x.me}};
  if(p==='/api/v1/cctv/status')return {status:200,body:{poll:{state:'ok',ok:true,lastSuccessAt:'2026-11-13T06:00:00Z'},polling:false,pollMinutes:5,recordingCheck:{running:false},...x.status}};
  if(p==='/api/v1/cctv/snapshot')return {status:200,body:x.snap||camp(x.codes)};
  return m==='POST'?{status:202,body:{started:true}}:{status:404,body:{error:'Not found'}}};
 const pair=(n={},s={})=>({[NORTH]:{codes:['AAA'],...n},[SOUTH]:{codes:['BBB'],...s}});
 const open=async(campuses,w)=>{const x=harness(campuses,world(w));await x.connect();return x};
 const posts=x=>x.calls.filter(c=>c.method==='POST').map(c=>c.url),tile=(x,label)=>x.el('stats').innerHTML.split('<div class="stat').find(t=>t.includes('>'+label+'<'))||'';
 const text=(x,id)=>x.el(id).textContent;

 // One campus: nothing new on the main screen.
 h=harness(ONE,viewer);await h.connect();
 assert.equal(h.el('campus-pick').hidden,true,'No selector for one campus');assert.equal(h.el('campus-note').hidden,true);assert.ok(h.campusCols.length>=5&&h.campusCols.every(c=>c.hidden),'No Campus column');
 vm.runInContext("downloadCsv('camera')",h.ctx);assert.ok(!h.blobs[0].includes('Campus'));

 // Two servers, both loaded.
 h=await open(TWO,pair());
 assert.equal(h.el('campus-pick').hidden,false);assert.ok(/All campuses.*North.*South/.test(h.el('campus-select').innerHTML));
 assert.equal(text(h,'data-label'),'Campus CCTV API · 2 of 2 connected');assert.equal(h.el('campus-note').hidden,true);
 assert.ok(tile(h,'CAMERAS UP').includes('<strong>3 / 4<'),'Totals add up: '+tile(h,'CAMERAS UP'));assert.ok(tile(h,'NVRS UP').includes('<strong>2 / 2<'));
 assert.ok(h.campusCols.every(c=>!c.hidden));assert.ok(h.el('cam-rows').innerHTML.includes('<td>Lab</td><td>North</td>')&&h.el('cam-rows').innerHTML.includes('<td>Hall</td><td>South</td>'));
 assert.ok(h.el('nvr-rows').innerHTML.includes('<td>Hall</td><td>South</td>')&&h.el('esc-rows').innerHTML.includes('<td>Hall</td><td>South</td>')&&h.el('prob-rows').innerHTML.includes('<td>Lab</td><td>North</td>'));
 vm.runInContext("downloadCsv('camera')",h.ctx);{const lines=h.blobs[0].split('\r\n');assert.ok(lines[0].includes('Institute,Campus,IP'));assert.ok(lines.some(l=>l.includes('Hall,South,192.0.2.11')));}
 assert.ok(h.calls.filter(c=>c.url.startsWith(SOUTH)).every(c=>c.auth==='Bearer fixture-token'&&c.url.startsWith(SOUTH+'/api/v1/cctv/')),'Only CCTV routes on every server');
 // All campuses on two servers: which one to start is not clear, so nothing can be started.
 for(const id of ['poll-now','rec-now']){assert.equal(h.el(id).hidden,false);assert.equal(h.el(id).disabled,true);assert.equal(h.el(id).title,'Choose a campus first')}
 await vm.runInContext('pollNow()',h.ctx);await vm.runInContext('recNow()',h.ctx);assert.deepEqual(posts(h),[]);
 // South chosen: only South, and the buttons act on its server.
 h.choose('BBB');
 assert.ok(!h.el('cam-rows').innerHTML.includes('Lab')&&h.el('cam-rows').innerHTML.includes('Hall Lobby'));assert.ok(tile(h,'CAMERAS UP').includes('<strong>1 / 2<'));assert.ok(!h.el('inst-rows').innerHTML.includes('Lab'));assert.ok(!h.el('email-rows').innerHTML.includes('lab@example.com'));
 assert.equal(text(h,'data-label'),'Campus CCTV API · Connected');assert.equal(h.el('poll-now').disabled,false);assert.equal(h.el('poll-now').title,'');assert.equal(text(h,'poll-now'),'Check now');
 await vm.runInContext('pollNow()',h.ctx);await vm.runInContext('recNow()',h.ctx);assert.deepEqual(posts(h),[SOUTH+'/api/v1/cctv/refresh',SOUTH+'/api/v1/cctv/recording-check']);
 h.choose('');assert.ok(h.el('cam-rows').innerHTML.includes('Lab Lobby'),'Back to all');

 // South cannot be reached: North stays, South is named, and nothing of it is shown as zero.
 h=await open(TWO,pair({},{fail:new TypeError('Failed to fetch')}));
 assert.ok(tile(h,'CAMERAS UP').includes('<strong>2 / 2<'));assert.equal(text(h,'data-label'),'Campus CCTV API · 1 of 2 connected');
 assert.equal(h.el('campus-note').hidden,false);assert.equal(text(h,'campus-note'),'South not loaded: The campus API is unreachable. It is available only on the campus network or VPN. Totals are partial.');
 assert.ok(!h.el('inst-rows').innerHTML.includes('Hall'));assert.equal(h.el('cert-help').hidden,false);assert.equal(h.el('cert-link').href,SOUTH+'/api/v1/health','The certificate link is for the server that failed');
 assert.ok(text(h,'access-note').endsWith('South: Not reachable'),text(h,'access-note'));
 h.choose('BBB');assert.equal(h.el('stats').innerHTML,'','No zeros');assert.equal(h.el('nav-gap').hidden,true,'Still the CCTV sheet: no SolarWinds tab');assert.ok(h.el('cam-rows').innerHTML.includes('No CCTV data loaded.')&&h.el('inst-rows').innerHTML.includes('No CCTV data loaded.'));assert.equal(text(h,'cam-count'),'');
 assert.ok(text(h,'campus-note').startsWith('South not loaded: ')&&!text(h,'campus-note').includes('partial'));
 // A slow server does not hold back the other one.
 {let release;const wait=new Promise(ok=>release=ok),w=world(pair());h=harness(TWO,async(p,m,b)=>{if(b===SOUTH)await wait;return w(p,m,b)});const done=h.connect();
  for(let i=0;i<50;i++)await null;await new Promise(ok=>setImmediate(ok));
  assert.ok(h.el('cam-rows').innerHTML.includes('Lab Lobby'),'North is shown while South is still loading');assert.equal(text(h,'campus-note'),'South not loaded: still loading. Totals are partial.');
  release();await done;assert.equal(h.el('campus-note').hidden,true);assert.ok(h.el('cam-rows').innerHTML.includes('Hall Lobby'));}
 // South answered before and fails now: its last data stays, with its time.
 {const w=pair();h=await open(TWO,w);w[SOUTH].fail={status:500,body:{error:'Disk <b>full</b>'}};await vm.runInContext('loadAll(true)',h.ctx);
  assert.ok(h.el('cam-rows').innerHTML.includes('Hall Lobby'));assert.ok(text(h,'campus-note').startsWith('South: showing data from 13 Nov 2026, 11:30 IST.'),text(h,'campus-note'));assert.equal(text(h,'data-label'),'Campus CCTV API · 1 of 2 connected');}
 // South refuses this account: its message is shown, its data is cleared, North and the session stay.
 {const w=pair();h=await open(TWO,w);w[SOUTH].fail={status:403,body:{error:'This account is not on the South list.'}};await vm.runInContext('loadAll(true)',h.ctx);
  assert.ok(h.el('cam-rows').innerHTML.includes('Lab Lobby')&&!h.el('cam-rows').innerHTML.includes('Hall'));assert.equal(text(h,'campus-note'),'South not loaded: This account is not on the South list. Totals are partial.');assert.equal(text(h,'account-email'),'guard@somaiya.edu');
  h.choose('BBB');assert.equal(text(h,'data-label'),'Campus CCTV API · Access denied');assert.ok(h.el('cam-rows').innerHTML.includes('No data: This account is not on the South list.'));}
 // South says the sign-in ended: signed out everywhere.
 {const w=pair();h=await open(TWO,w);w[SOUTH].fail={status:401,body:{error:'Google authorization expired.'}};await vm.runInContext('loadAll(true)',h.ctx);
  assert.equal(text(h,'account-email'),'Not signed in');for(const id of ['cam-rows','nvr-rows','inst-rows','email-rows'])assert.ok(!/Lab|Hall/.test(h.el(id).innerHTML),id+' cleared');assert.equal(h.el('stats').innerHTML,'');}

 // One server for both campuses: read once, and All can start a check.
 h=await open(SHARED,{[NORTH]:{codes:['AAA','BBB']}});
 assert.equal(h.calls.filter(c=>c.url.endsWith('/snapshot')).length,1);assert.equal(text(h,'data-label'),'Campus CCTV API · Connected');assert.ok(tile(h,'CAMERAS UP').includes('<strong>2 / 3<'),'One server counts an IP once');
 assert.equal(h.el('poll-now').disabled,false);assert.equal(text(h,'poll-now'),'Check now');await vm.runInContext('pollNow()',h.ctx);assert.deepEqual(posts(h),[NORTH+'/api/v1/cctv/refresh']);
 h.choose('BBB');assert.equal(text(h,'poll-now'),'Check now (North + South)','The button says what it really checks');assert.equal(text(h,'rec-now'),'Check recordings now (North + South)');assert.ok(!h.el('cam-rows').innerHTML.includes('Lab'));
 // The server does not check a campus it is listed for (for example during a move): not zero cameras.
 h=await open(SHARED,{[NORTH]:{codes:['AAA']}});assert.equal(text(h,'campus-note'),'South not loaded: its server does not check this campus. Totals are partial.');
 h.choose('BBB');assert.equal(h.el('stats').innerHTML,'');assert.ok(h.el('cam-rows').innerHTML.includes('No CCTV data loaded.'));

 // A server that covers none of its campuses: no zeros, and the reason from its sheet problems.
 {const none=why=>{const s=camp([]);Object.assign(s,{sheetProblems:[why]});return s},unread={tab:'Email Config',row:null,text:'',campus:null,issue:'Campus could not be read (no Campus column); nothing is checked until it can be read'};
  let x=await open(TWO,pair({},{snap:none(unread)}));assert.equal(text(x,'campus-note'),'South not loaded: '+unread.issue+'. Totals are partial.');assert.ok(tile(x,'CAMERAS UP').includes('<strong>2 / 2<'));
  x.choose('BBB');assert.equal(x.el('stats').innerHTML,'','No zeros');
  x=await open(ONE.map(c=>({...c,cctv:NORTH})),{[NORTH]:{snap:none(unread)}});assert.equal(x.el('stats').innerHTML,'');assert.equal(text(x,'data-note'),'No CCTV data: '+unread.issue+'.');
  const typo=camp(['AAA']);typo.sheetProblems.push({tab:'Campuses',row:null,text:'BBB',campus:null,issue:'this server is set to check BBB, which is not in the Campuses tab, so nothing is checked for it'});
  x=await open(SHARED,{[NORTH]:{codes:['AAA','BBB'],snap:typo}});assert.ok(text(x,'campus-note').startsWith('South not loaded: this server is set to check BBB, which is not in the Campuses tab'),text(x,'campus-note'));}

 // The same address on both campuses: a fault on one never marks the other.
 h=await open(TWO,pair({snap:camp(['AAA'],{recording:{notOnNvr:[{tab:'Lab',ip:'192.0.2.11',name:'Lab Lobby',row:3}]}})}));
 {const rows=h.el('cam-rows').innerHTML.split('</tr>').filter(t=>t.includes('Not on NVR'));assert.equal(rows.length,1);assert.ok(rows[0].includes('Lab Lobby'));
  assert.ok(h.el('rec-rows').innerHTML.includes('<td>Lab</td><td>North</td>'),'Campus in the Recording tab');}
 // Recording results out of date on one server: the other's stay, and it is named.
 h=await open(TWO,pair({snap:camp(['AAA'],{recording:{stale:true,generatedAt:null,problems:[{tab:'',nvr:'',issue:'not finished'}]}})},{snap:camp(['BBB'],{recording:{notInSheet:[{tab:'Hall',nvr:'192.0.2.10',nvrName:'n',channel:2,name:'Extra',ip:'192.0.2.40'}]}})}));
 assert.ok(h.el('rec-rows').innerHTML.includes('Extra'));assert.ok(text(h,'rec-note').includes('North: results out of date, not shown'),text(h,'rec-note'));assert.ok(tile(h,'NOT RECORDING').includes('North out of date'));
 {const s=camp(['AAA'],{recording:{stale:true,generatedAt:null}});s.devices[0].recordingCheck={status:'stale'};const x=await open(TWO,pair({snap:s}));assert.ok(!x.el('rec-rows').innerHTML.includes('check stale'),'Out-of-date NVR checks are not listed as faults');}
 // The recording check is off on one server: its cameras are not "0 not recording".
 {const x=await open(TWO,pair({},{snap:camp(['BBB'],{recording:{enabled:false}})}));assert.ok(tile(x,'NOT RECORDING').includes('South: check is off'),tile(x,'NOT RECORDING'));assert.equal(text(x,'rec-status'),'On · off for South');assert.ok(text(x,'rec-note').includes('South: check is off'));}
 // Two servers report one campus: the totals say so.
 {const x=await open(TWO,pair({codes:['AAA','BBB']}));assert.ok(text(x,'campus-note').includes('South is checked by 2 servers, so it is counted more than once.'),text(x,'campus-note'));x.choose('AAA');assert.equal(x.el('campus-note').hidden,true);}
 // One server for both campuses: its email counts are for both.
 {const x=await open(SHARED,{[NORTH]:{codes:['AAA','BBB']}});assert.ok(!text(x,'email-note').includes('whole campus server'));x.choose('BBB');assert.ok(text(x,'email-note').includes('sent, waiting and errors are for the whole campus server'));}
 h.choose('AAA');assert.ok(h.el('rec-rows').innerHTML.includes('Recording results are out of date'));assert.ok(tile(h,'NOT RECORDING').includes('<strong>–<'),'Out of date is not zero');

 // A check that runs on one server: named, and finished with its name.
 {const w=pair({},{status:{polling:true,poll:{state:'running',startedAt:'2026-11-13T06:01:00Z',progress:{step:'ping',done:1,total:4}}}});h=await open(TWO,w);
  assert.ok(text(h,'poll-note').startsWith('South: Checking now · 1 of 4 devices'));assert.equal(h.el('poll-bar-fill').style.width,'25%');
  w[SOUTH].status={};await vm.runInContext('loadAll()',h.ctx);assert.equal(text(h,'toast'),'South: Check finished.');assert.equal(h.el('poll-bar').hidden,true);}

 // Connection tab: one row per server, and what is wrong between them.
 h=await open(TWO,pair());{const r=h.el('server-rows').innerHTML;assert.equal(r.split('<tr>').length-1,2);assert.ok(r.includes(NORTH)&&r.includes(`href="${SOUTH}/api/v1/health"`)&&r.includes('abc1234')&&r.includes('North')&&r.includes('13 Nov 2026, 11:30 IST'));assert.equal(h.el('server-warn').hidden,true);}
 h=await open(TWO,pair({release:'abc1234'},{release:'def5678'}));assert.equal(h.el('server-warn').hidden,false);assert.ok(h.el('server-warn').innerHTML.includes('Releases differ: North abc1234, South def5678'));
 h=await open(TWO,pair({codes:['AAA','BBB']}));assert.ok(h.el('server-warn').innerHTML.includes('South is checked by 2 servers'),h.el('server-warn').innerHTML);
 h=await open(TWO,pair({},{codes:['AAA']}));assert.ok(h.el('server-warn').innerHTML.includes(SOUTH+' is listed for South in config.js but does not report it'));
 h=await open(TWO,pair({},{fail:new TypeError('x')}));assert.ok(h.el('server-rows').innerHTML.includes('Not reachable'));
 // Campus and release text from a server is escaped.
 {const evil='<img src=x onerror=alert(1)>',snap=camp(['AAA']);snap.campuses.push({code:evil,name:evil});snap.devices[1].campus=evil;snap.sheetProblems.push({tab:'t',row:1,issue:'i',text:'',campus:evil});Object.assign(snap.institutes[0],{cameras:evil,nvrs:evil});
  h=await open(TWO,pair({codes:['AAA',evil],release:evil,snap}));
  for(const id of ['server-rows','server-warn','cam-rows','prob-rows','campus-select','inst-rows','rec-rows'])assert.ok(!h.el(id).innerHTML.includes('<img'),id);
  assert.ok(h.el('server-rows').innerHTML.includes('&lt;img')&&h.el('cam-rows').innerHTML.includes('&lt;img')&&h.el('server-warn').innerHTML.includes('&lt;img'));}
 h=harness([],viewer);await h.connect();assert.ok(text(h,'data-note').includes('campuses in config.js'));

 // ---------- off-campus copy (made-up sheet IDs) ----------
 const COPY_N='made-up-north-copy',COPY_S='made-up-south-copy',GOOGLE='https://sheets.googleapis.com/',LOST=()=>new TypeError('Failed to fetch');
 const HOME=[{code:'AAA',name:'North',cctv:NORTH,cctvCopy:COPY_N}],BOTH=[HOME[0],{code:'BBB',name:'South',cctv:SOUTH,cctvCopy:COPY_S}];
 const NO_ACCESS='This account cannot open the off-campus copy. Ask the IT team for access, or use the campus network or VPN.',ELSEWHERE='Works on campus or VPN';
 const ago=min=>new Date(Date.now()-min*60000).toISOString(),load=x=>vm.runInContext('loadAll()',x.ctx),minute=x=>vm.runInContext('for(const s of SERVERS)s.lastSync=new Date(Date.now()-61000).toISOString()',x.ctx),fresh=(codes,min=3)=>({...camp(codes),generatedAt:ago(min)}),reads=x=>x.calls.filter(c=>c.url.startsWith(GOOGLE)).length;
 const away=async(campuses,w,sheets)=>{const x=harness(campuses,world(w),sheets);await x.connect();return x};
 const isCopy=(x,yes,why)=>assert.equal(x.el('copy-note').hidden,!yes,why+': '+text(x,'copy-note'));

 // off campus: the copy is shown, and nothing can be started from it.
 {const x=await away(HOME,{[NORTH]:{codes:['AAA'],fail:LOST()}},{[COPY_N]:sheetCopy(camp(['AAA']),'2026-12-22T10:10:00Z')});
  isCopy(x,true,'off campus');assert.ok(text(x,'copy-note').endsWith('Off campus: copy from 22 Dec 2026, 15:40 IST. Check now and Check recordings now work on campus or VPN.'),text(x,'copy-note'));
  assert.ok(x.el('cam-rows').innerHTML.includes('Lab Lobby')&&x.el('nvr-rows').innerHTML.includes('Lab NVR'));assert.ok(tile(x,'CAMERAS UP').includes('<strong>2 / 2<'));
  assert.ok(text(x,'data-note').startsWith('Checked 13 Nov 2026, 11:30 IST'),'The time of the data stays: '+text(x,'data-note'));assert.equal(x.el('data-note').classList.contains('error-note'),false);
  assert.equal(text(x,'data-label'),'Campus CCTV API · Off-campus copy');assert.equal(text(x,'access-note'),'Viewing the off-campus copy');assert.ok(x.el('server-rows').innerHTML.includes('<span class="badge warn">Off-campus copy</span>'));
  assert.equal(x.el('cert-help').hidden,false,'A new computer on campus also lands here');
  for(const id of ['poll-now','rec-now']){assert.equal(x.el(id).hidden,false,id);assert.equal(x.el(id).disabled,true,id);assert.equal(x.el(id).title,ELSEWHERE)}
  await x.el('poll-now').listeners.click();await x.el('rec-now').listeners.click();assert.deepEqual(posts(x),[]);
  assert.ok(x.calls.filter(c=>c.url.startsWith(GOOGLE)).every(c=>c.auth==='Bearer fixture-token'&&c.method==='GET'));
  // Every later load asks the server first; an unchanged copy is not read again.
  x.calls.length=0;await load(x);assert.equal(x.calls[0].url,NORTH+'/api/v1/cctv/me');assert.equal(reads(x),1);isCopy(x,true,'still off campus');assert.ok(x.el('cam-rows').innerHTML.includes('Lab Lobby'));}
 // slow address: 8 seconds for the first request of a load, 20 for the others.
 {const x=await away(HOME,{[NORTH]:{codes:['AAA']}},{}),times=()=>x.calls.filter(c=>c.url.startsWith(NORTH)).map(c=>c.timeout);
  assert.deepEqual(times(),[8000,20000,20000]);x.calls.length=0;await vm.runInContext('loadAll(true)',x.ctx);assert.deepEqual(times(),[8000,20000]);assert.ok(x.calls[0].url.endsWith('/status'));
  // The list is known but the first status was lost: that status is the first request of the next load.
  const w={[NORTH]:{codes:['AAA'],fail:p=>p.endsWith('/status')&&LOST()}},v=await away(HOME,w,{[COPY_N]:403});w[NORTH].fail=null;v.calls.length=0;await load(v);assert.deepEqual(v.calls.map(c=>c.timeout),[8000,20000]);
  const y=await away(HOME.map(({cctvCopy,...c})=>c),{[NORTH]:{codes:['AAA']}});assert.ok(y.calls.filter(c=>c.url.startsWith(NORTH)).every(c=>c.timeout===20000),'No copy: 20 seconds as before');
  const late=Object.assign(Error('timed out'),{name:'TimeoutError'}),z=await away(HOME,{[NORTH]:{codes:['AAA'],fail:late}},{[COPY_N]:sheetCopy(camp(['AAA']))});isCopy(z,true,'an address that never answers');
  const cut=await away(HOME,{[NORTH]:{codes:['AAA'],fail:p=>p.endsWith('/snapshot')&&{status:200,body:late}}},{[COPY_N]:sheetCopy(camp(['AAA']))});isCopy(cut,true,'the answer stops half way');}
 // short drop: one failed load keeps the live data, the second in a row shows the copy.
 {const w={[NORTH]:{codes:['AAA']}},x=await away(HOME,w,{[COPY_N]:sheetCopy(camp(['AAA']))});isCopy(x,false,'live');
  w[NORTH].fail=LOST();await load(x);isCopy(x,false,'one failed load');assert.equal(reads(x),0);assert.ok(text(x,'data-note').endsWith('Showing the last loaded data.'),text(x,'data-note'));assert.equal(x.el('poll-now').title,'');
  w[NORTH].fail=null;await load(x);w[NORTH].fail=LOST();await load(x);isCopy(x,false,'not in a row');assert.equal(reads(x),0);
  w[NORTH].fail={status:500,body:{error:'Disk full'}};await load(x);w[NORTH].fail=LOST();await load(x);isCopy(x,false,'an error answer in between: the server was reached');
  await load(x);await load(x);isCopy(x,false,'many failures within a minute: a check is followed every 2.5 seconds');assert.equal(reads(x),0);
  minute(x);await load(x);isCopy(x,true,'failures for a minute');assert.ok(!text(x,'data-note').includes('last loaded'));}
 // Live data stays when the copy cannot be read.
 {const w={[NORTH]:{codes:['AAA']}},x=await away(HOME,w,{[COPY_N]:403});w[NORTH].fail=LOST();await load(x);minute(x);await load(x);
  isCopy(x,false,'no copy');assert.ok(x.el('cam-rows').innerHTML.includes('Lab Lobby'));assert.equal(text(x,'data-note'),NO_ACCESS+' Showing the last loaded data.');}
 // back on campus: live again, all of it from the server.
 {const w={[NORTH]:{codes:['AAA'],fail:LOST()}},x=await away(HOME,w,{[COPY_N]:sheetCopy(camp(['AAA']))});isCopy(x,true,'off campus');
  // The server answers but not with data: the copy stays, and nothing can be started.
  w[NORTH].fail=p=>p.endsWith('/me')?null:{status:500,body:{error:'Disk full'}};await load(x);isCopy(x,true,'no good answer yet');assert.equal(x.el('poll-now').disabled,true);assert.ok(text(x,'data-note').startsWith('Disk full'));
  w[NORTH].fail=null;w[NORTH].snap=camp(['AAA']);w[NORTH].snap.devices[1].name='Lab Live';x.calls.length=0;await load(x);
  assert.ok(x.calls.some(c=>c.url===NORTH+'/api/v1/cctv/snapshot'));assert.equal(reads(x),0);isCopy(x,false,'live');assert.ok(x.el('cam-rows').innerHTML.includes('Lab Live')&&!x.el('cam-rows').innerHTML.includes('Lab Lobby'));
  assert.equal(x.el('poll-now').disabled,false);assert.equal(x.el('poll-now').title,'');assert.equal(x.el('rec-now').disabled,false);assert.equal(text(x,'data-label'),'Campus CCTV API · Connected');assert.equal(x.el('cert-help').hidden,true);}
 // denied: the copy is never a way around the server's list.
 {const w={[NORTH]:{codes:['AAA'],fail:{status:403,body:{error:'Not on the list.'}}}},sheets={[COPY_N]:sheetCopy(camp(['AAA']))};let x=await away(HOME,w,sheets);
  assert.equal(reads(x),0);isCopy(x,false,'denied');assert.equal(text(x,'data-note'),'Not on the list.');
  w[NORTH].fail=LOST();x=await away(HOME,w,sheets);isCopy(x,true,'off campus');w[NORTH].fail={status:403,body:{error:'Not on the list.'}};await load(x);
  isCopy(x,false,'denied later');assert.ok(!x.el('cam-rows').innerHTML.includes('Lab'),'The copy is cleared');}
 // not shared: a clear message, not an endless "Checking".
 {const sheets={[COPY_N]:403},w={[NORTH]:{codes:['AAA'],fail:LOST()}};let x=await away(HOME,w,sheets);
  assert.equal(text(x,'data-note'),NO_ACCESS);isCopy(x,false,'not shared');assert.equal(text(x,'data-label'),'Campus CCTV API · Not reachable');assert.equal(text(x,'access-note'),'Not reachable');assert.equal(x.el('cert-help').hidden,false);assert.equal(text(x,'account-email'),'guard@somaiya.edu');
  // Sharing taken away while the copy is open: it is cleared. A short Google fault keeps it.
  sheets[COPY_N]=sheetCopy(camp(['AAA']));x=await away(HOME,w,sheets);sheets[COPY_N]=LOST();await load(x);isCopy(x,true,'Google unreachable');assert.ok(text(x,'data-note').includes('could not be reached'));
  sheets[COPY_N]=404;await load(x);isCopy(x,false,'not shared any more');assert.ok(!x.el('cam-rows').innerHTML.includes('Lab'));assert.equal(text(x,'data-note'),NO_ACCESS);}
 // A copy without the CCTV file, and a sign-in that Google no longer accepts.
 {const x=await away(HOME,{[NORTH]:{codes:['AAA'],fail:LOST()}},{[COPY_N]:{A1:JSON.stringify({v:1,copiedAt:ago(1),files:{}}),B:[]}});assert.equal(text(x,'data-note'),'The off-campus copy is not ready yet.');isCopy(x,false,'nothing in it');
  const y=await away(HOME,{[NORTH]:{codes:['AAA'],fail:LOST()}},{[COPY_N]:401});assert.equal(text(y,'account-email'),'Not signed in');assert.ok(text(y,'data-note').includes('expired'));}
 // old copy.
 {const at=async(min,data=3)=>away(HOME,{[NORTH]:{codes:['AAA'],fail:LOST()}},{[COPY_N]:sheetCopy(fresh(['AAA'],data),ago(min))});let x=await at(31);
  assert.ok(text(x,'copy-note').startsWith('Old copy. Off campus: copy from'),text(x,'copy-note'));assert.ok(x.el('copy-note').classList.contains('error-note'));
  x=await at(29);assert.ok(text(x,'copy-note').startsWith('Off campus: '));assert.ok(!x.el('copy-note').classList.contains('error-note'));
  // A new copy of old data: the checks on the server have stopped.
  x=await at(1,31);assert.match(text(x,'copy-note'),/^Old data: last check \d\d \w+ \d{4}, \d\d:\d\d IST\. Off campus: copy from/);assert.ok(x.el('copy-note').classList.contains('error-note'));}
 // two servers: North live, South from its copy; both are in the totals. Then another campus.
 {const w=pair({},{fail:LOST()}),sheets={[COPY_S]:sheetCopy(camp(['BBB']),ago(31))},x=await away(BOTH,w,sheets);
  assert.ok(tile(x,'CAMERAS UP').includes('<strong>3 / 4<'),tile(x,'CAMERAS UP'));assert.ok(tile(x,'NVRS UP').includes('<strong>2 / 2<'));assert.equal(x.el('campus-note').hidden,true,text(x,'campus-note'));
  assert.ok(text(x,'copy-note').startsWith('South: Old copy. Off campus: copy from'),text(x,'copy-note'));assert.ok(!text(x,'copy-note').includes('North'));
  assert.equal(text(x,'data-label'),'Campus CCTV API · 1 of 2 connected · Off-campus copy');assert.ok(text(x,'access-note').startsWith('North: On the CCTV')&&text(x,'access-note').endsWith('South: Viewing the off-campus copy'));
  assert.equal(x.el('poll-now').title,'Choose a campus first');assert.equal(x.el('cert-link').href,SOUTH+'/api/v1/health');
  x.choose('BBB');isCopy(x,true,'South');assert.equal(x.el('poll-now').hidden,false);assert.equal(x.el('poll-now').disabled,true);assert.equal(x.el('poll-now').title,ELSEWHERE);assert.equal(text(x,'data-label'),'Campus CCTV API · Off-campus copy');
  // another campus: nothing of the copy stays.
  x.choose('AAA');isCopy(x,false,'North');assert.ok(!x.el('cam-rows').innerHTML.includes('Hall'));assert.equal(x.el('poll-now').disabled,false);assert.equal(x.el('poll-now').title,'');
  // Both from copies: the oldest decides.
  x.choose('');w[NORTH].fail=LOST();sheets[COPY_N]=sheetCopy(camp(['AAA']),ago(2));await load(x);minute(x);await load(x);
  assert.ok(text(x,'copy-note').startsWith('North, South: Old copy. Off campus: copy from '+vm.runInContext(`fmt(${JSON.stringify(JSON.parse(sheets[COPY_S].A1).copiedAt)})`,x.ctx)),text(x,'copy-note'));
  assert.equal(text(x,'data-label'),'Campus CCTV API · Off-campus copy');assert.equal(x.el('poll-now').title,ELSEWHERE,'Choosing a campus would not help');}
 // south has neither: named, and never zero.
 {const x=await away(BOTH,pair({},{fail:LOST()}),{[COPY_S]:403});isCopy(x,false,'South has no copy');
  assert.equal(text(x,'campus-note'),'South not loaded: '+NO_ACCESS+' Totals are partial.');assert.ok(tile(x,'CAMERAS UP').includes('<strong>2 / 2<'));assert.ok(!x.el('inst-rows').innerHTML.includes('Hall'));
  x.choose('BBB');assert.equal(x.el('stats').innerHTML,'','No zeros');}
 // no copy ID: the text from before, and Google Sheets is not asked.
 {const x=await away(HOME.map(({cctvCopy,...c})=>c),{[NORTH]:{codes:['AAA'],fail:LOST()}});assert.equal(reads(x),0);isCopy(x,false,'no copy ID');assert.equal(text(x,'data-note'),'The campus API is unreachable. It is available only on the campus network or VPN.');}

 console.log('Passed CCTV page: CCTV routes only, escaping, escalations, IPAM gap, filters, safe CSV, Read now, access denied, old server, unreachable, expiry, not configured, sheet mode, recording check, progress bars, check recordings now, several campuses, off-campus copy.');
})().catch(e=>{console.error(e);process.exitCode=1});
