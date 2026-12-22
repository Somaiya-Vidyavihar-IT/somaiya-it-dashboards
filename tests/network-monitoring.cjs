// Fixture-only checks for the Network Monitoring page. No Google or campus API is contacted;
// the snapshot below is invented and contains no real hosts.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path'),zlib=require('node:zlib'),{createHash}=require('node:crypto');
const root=path.join(__dirname,'..');const html=fs.readFileSync(path.join(root,'site/network-monitoring/index.html'),'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];new Function(script);
const campusJs=fs.readFileSync(path.join(root,'site/shared/campus.js'),'utf8'),copyJs=fs.readFileSync(path.join(root,'site/shared/copy.js'),'utf8');

assert.ok(!/localStorage|sessionStorage|indexedDB|document\.cookie/.test(script),'Network page keeps tokens and data in memory only');
assert.ok(script.includes("'Bearer '+accessToken"),'API calls carry the shared Google token');
assert.ok(!/<button(?![^>]*type="button")/.test(html),'Buttons declare type="button"');

const API='https://netmon.test:8443';
// One campus with a network address: the page looks and works as it did before campuses.
const ONE=[{code:'AAA',name:'North',network:API}];
const snapshot={schema:1,generatedAt:'2026-11-05T02:30:00Z',trigger:'scheduled',triggeredBy:'',
 summary:{switches:4,collected:2,failed:1,noSsh:1,links:1,linksLost:0,uplinksDown:0,problemPorts:1,poeHigh:1,cpuHigh:0,neighborIssues:1,aps:2,apsUp:1,findings:2},
 institutes:[{name:'DC',switches:1,failed:0,aps:0,apsDown:0,problems:0},{name:'Engineering',switches:2,failed:1,aps:2,apsDown:1,problems:2}],
 devices:[
  {ip:'10.0.0.1',hostname:'core-01',institute:'DC',platform:'cisco_nxos',model:'N9K-C93180YC-FX',serial:'S1',version:'10.2',uptime:'1 week',role:'core',depth:0,status:'ok',error:null,warnings:[],cpu:4,poe:null,ports:{total:54,connected:20,errDisabled:0},errDelta:0,flags:[],neighbors:[]},
  {ip:'10.0.1.1',hostname:'dsw-<img src=x onerror=alert(1)>',institute:'Engineering',platform:'cisco_ios',model:'C9300-48P',serial:'S2',version:'17.9',uptime:'2 weeks',role:'distribution',depth:1,status:'ok',error:null,warnings:[],cpu:10,poe:{availableW:740,usedW:700,pct:95},ports:{total:52,connected:30,errDisabled:1},errDelta:null,flags:['poe','err-disabled'],credentialSet:'set2',loginUser:'ro-<i>user</i>',neighborIssues:[{purpose:'cdp',command:'show cdp neighbors detail',result:'rejected',detail:'% Invalid <b>input</b>',lines:2}],commands:[{command:'terminal width 511',purpose:'session',result:'setup',detail:''},{command:'show power inline',purpose:'poe',result:'rejected',detail:'% Invalid <b>input</b>',lines:2,seconds:0.4}],neighbors:[{localPort:'Te1/1/4',name:'core-01',ip:'10.0.0.1',remotePort:'Eth1/10',platform:'N9K',via:['cdp','lldp'],kind:'switch',peer:'10.0.0.1'}]},
  {ip:'10.0.9.1',hostname:'HOSTEL_DIST_SW',institute:'Engineering',platform:'',model:'C9300-24T',serial:'',version:'',uptime:'',role:'distribution',depth:1,status:'no-ssh',error:'Does not answer SSH (tcp/22) from the collector',warnings:[],cpu:null,poe:null,ports:null,errDelta:null,flags:['no-ssh'],neighbors:[],commands:[],seenFrom:[{ip:'10.0.0.1',hostname:'core-01',port:'Eth1/11',remotePort:'Te1/1/1'}]},
  {ip:'10.0.1.3',hostname:'',institute:'Engineering',platform:'',model:'',serial:'',version:'',uptime:'',role:'unknown',depth:null,status:'failed',error:'SSH authentication failed',warnings:[],cpu:null,poe:null,ports:null,errDelta:null,flags:['ssh-failed'],neighbors:[]}],
 links:[{a:'10.0.0.1',aPort:'Eth1/10',b:'10.0.1.1',bPort:'Te1/1/4',via:['cdp','lldp'],both:true,status:'up',uplink:true,downstream:'10.0.1.1',aName:'core-01',bName:'dsw-01'}],
 problemPorts:[{ip:'10.0.1.1',hostname:'dsw-01',institute:'Engineering',port:'Gi1/0/9',issue:'err-disabled',detail:'Port is err-disabled',neighbor:''}],
 aps:[{name:'ap-lib-01',institute:'Engineering',model:'515',serial:'CNTEST0001',mac:'20:4c:03:00:00:01',ip:'10.60.0.11',group:'campus',status:'Up 3d',clients:12,wlc:'10.0.0.5',switch:'asw-02',switchIp:'10.0.1.2',port:'Gi1/0/1',poeW:12.4,poeClass:'4',seenBy:['ap-lldp','lldp','wlc']},
      {name:'ap-hall-09',institute:'Engineering',model:'303',serial:'CNTEST0009',mac:'',ip:'10.60.0.19',group:'campus',status:'Down',clients:null,wlc:'10.0.0.5',switch:'',switchIp:'',port:'',poeW:null,poeClass:'',seenBy:['wlc']}],
 findings:[{severity:'warning',type:'ssh-failed',ip:'10.0.1.3',hostname:'',message:'SSH collection failed'},{severity:'warning',type:'ap-down',ip:'',hostname:'',message:'AP ap-hall-09 is Down on the WLC'}]};
const reach={checkedAt:'2026-11-05T03:00:00Z',results:{'10.0.0.1':{up:true,since:'2026-11-01T00:00:00Z',latencyMs:1},'10.0.1.1':{up:false,since:'2026-11-05T02:45:00Z',latencyMs:null}}};

function makeEl(id){return {id,value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,title:'',open:false,dataset:{},
 classList:{set:new Set(),toggle(c,on){on===undefined?(this.set.has(c)?this.set.delete(c):this.set.add(c)):on?this.set.add(c):this.set.delete(c)},add(c){this.set.add(c)},remove(c){this.set.delete(c)},contains(c){return this.set.has(c)}},
 listeners:{},addEventListener(e,fn){this.listeners[e]=fn},style:{},clientWidth:800,clientHeight:500,replaceChildren(...k){this.children=k},appendChild(k){(this.children||=[]).push(k)},querySelectorAll(){return[]},setAttribute(){},removeAttribute(){},showModal(){this.open=true},close(){this.open=false},click(){this.clicked=true},remove(){}};}
// extra (optional): window = more window properties (e.g. SomaiyaSession), head(node,window) = what happens to an element added to <head>.
// campuses: the config.js list. routes(path, method, authorization, server address) answers for every server; an address that is not in the list is an error.
// extra.sheet(id) = the off-campus copy with that ID: cells from packed(), {status} for a refusal, or an Error. Only IDs in the list may be asked.
function harness(campuses,routes,extra={}){
 const bases=[...new Set(campuses.map(c=>c.network).filter(Boolean))],copyIds=campuses.map(c=>c.networkCopy).filter(Boolean);
 const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],makeEl(m[1])]));
 const calls=[],tokenRequests=[],winListeners={},appended=[];let callback,grant=true,user='net@somaiya.edu';
 const oauth={initTokenClient(opts){assert.ok(opts.scope.includes('spreadsheets.readonly')&&opts.scope.includes('userinfo.email'));callback=opts.callback;return {requestAccessToken(o){tokenRequests.push(o)}}},hasGrantedAllScopes(){return grant}};
 const window={location:{origin:'http://127.0.0.1:8765'},SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com',campuses},google:{accounts:{oauth2:oauth}},addEventListener(e,fn){(winListeners[e]||=[]).push(fn)},...extra.window};
 const fetch=async(url,opts={})=>{calls.push({url,method:opts.method||'GET',auth:opts.headers?.Authorization,body:opts.body,type:opts.headers?.['Content-Type'],timeout:opts.signal?.ms});
  if(url.includes('userinfo')){if(user instanceof Error)throw user;return {ok:true,json:async()=>({email:user})}}
  if(new URL(url).host==='sheets.googleapis.com'){
   const u=new URL(url),id=copyIds.find(i=>u.pathname==='/v4/spreadsheets/'+i+'/values:batchGet');assert.ok(id,'Only the copy in config.js is read: '+url);
   const sheet=await extra.sheet(id);if(sheet instanceof Error)throw sheet;if(sheet.status)return {ok:false,status:sheet.status,json:async()=>({})};
   return {ok:true,status:200,json:async()=>({valueRanges:u.searchParams.getAll('ranges').map(range=>({range,values:[sheet[/^Copy!([A-Z])/.exec(range)[1]]||[]]}))})};}
  const base=bases.find(b=>url.startsWith(b+'/'));assert.ok(base,'The token goes only to addresses in config.js: '+url);
  const route=await routes(url.slice(base.length),opts.method||'GET',opts.headers?.Authorization,base);
  if(route instanceof Error)throw route;
  return {ok:route.status<300,status:route.status,json:async()=>{if(route.broken)throw route.broken;return route.body},text:async()=>route.body,blob:async()=>({})};};
 const blobs=[],links=[];class FakeBlob extends Blob{constructor(parts){super(parts);if(typeof parts[0]==='string')blobs.push(parts.join(''))}}
 class FakeURL extends URL{static createObjectURL(){return 'blob:x'}static revokeObjectURL(){}}
 const ctx={console,window,google:window.google,Intl,Date,URL:FakeURL,Blob:FakeBlob,AbortSignal:{timeout:ms=>Object.assign(AbortSignal.timeout(ms),{ms})},Response,DecompressionStream,URLSearchParams,atob,Uint8Array,Object,Error,Set,Map,String,Number,Promise,setInterval(){},setTimeout(){},clearTimeout(){},fetch,
  document:{hidden:false,getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(){return[]},addEventListener(){},createElement(){const a=makeEl('a');links.push(a);return a},body:{appendChild(){}},head:{appendChild(n){appended.push(n);extra.head?.(n,window)}}}};
 vm.createContext(ctx);vm.runInContext(campusJs,ctx);vm.runInContext(copyJs,ctx);vm.runInContext(script,ctx);
 return {ctx,choose(i){const s=elements.get('campus-select');s.value=String(i);s.listeners.change()},window,el:id=>elements.get(id),calls,blobs,links,tokenRequests,winListeners,appended,connect:async(token='fixture-token')=>{vm.runInContext('initializeGoogle();connectGoogle(false)',ctx);await callback({access_token:token,expires_in:3600});},
  answer:async(token)=>callback({access_token:token,expires_in:3600}),setGrant(v){grant=v},setUser(v){user=v}};
}
// The sheet as `netmon publish` writes it: A1 describes the files, each file is gzip + base64 in its own column.
function packed(files,copiedAt=new Date().toISOString()){
 const out={},meta={v:1,copiedAt,files:{}};
 for(const [name,data] of Object.entries(files)){const raw=JSON.stringify(data),column={latest:'B',reachability:'C',uplinks:'D'}[name];out[column]=[zlib.gzipSync(raw).toString('base64')];meta.files[name]={column,cells:1,digest:createHash('sha256').update(raw).digest('hex').slice(0,16)}}
 return {...out,A1:JSON.stringify(meta),A:[JSON.stringify(meta)]};
}
const progressDone={startedAt:'2026-11-05T02:20:00Z',finishedAt:'2026-11-05T02:30:00Z',phase:'done',items:[
 {ip:'10.0.0.1',kind:'switch',hostname:'core-01',state:'ok',error:null,seconds:4.2,source:'core seed',at:'2026-11-05T02:21:00Z'},
 {ip:'10.0.1.3',kind:'switch',hostname:'',state:'failed',error:'SSH authentication failed <b>x</b>',seconds:9,source:'neighbour of dsw-01 Gi1/0/3',at:'2026-11-05T02:22:00Z'},
 {ip:'10.0.9.1',kind:'switch',hostname:'HOSTEL_DIST_SW',state:'no-ssh',error:'No answer on SSH (tcp/22)',seconds:null,source:'neighbour of core-01 Eth1/11',at:'2026-11-05T02:21:30Z'},
 {ip:'10.0.0.5',kind:'wlc',hostname:'412 APs',state:'ok',error:null,seconds:null,source:'WLC list in config',at:'2026-11-05T02:29:00Z'}]};
const team=(p,m)=>p==='/api/v1/me'?{status:200,body:{email:'net@somaiya.edu',canRun:true,apiVersion:2}}:p==='/api/v1/status'?{status:200,body:{run:{state:'idle',lastSuccessAt:snapshot.generatedAt},running:false,reachabilityAt:reach.checkedAt}}:p==='/api/v1/snapshot'?{status:200,body:snapshot}:p==='/api/v1/reachability'?{status:200,body:reach}:p==='/api/v1/progress'?{status:200,body:progressDone}:p==='/api/v1/run'&&m==='POST'?{status:202,body:{started:true}}:p==='/api/v1/download/topology.dot'?{status:200,body:'graph campus { "10.0.0.1" }'}:{status:404,body:{error:'Not found'}};

(async()=>{
 // Team member: data loads, untrusted device text is escaped, Run now is offered.
 let h=harness(ONE,team);await h.connect();
 assert.equal(h.el('account-email').textContent,'net@somaiya.edu');
 assert.ok(h.calls.filter(c=>c.url.startsWith(API)).every(c=>c.auth==='Bearer fixture-token'),'Every API call is authorised');
 assert.ok(h.el('sw-rows').innerHTML.includes('dsw-&lt;img src=x onerror=alert(1)&gt;'),'Hostnames are escaped');
 assert.ok(!h.el('sw-rows').innerHTML.includes('<img'),'No device text becomes markup');
 assert.ok(h.el('stats').innerHTML.includes('UNREACHABLE NOW'));assert.ok(h.el('sw-rows').innerHTML.includes('Unreachable'),'Reachability overrides last-run state');
 assert.ok(h.el('sw-rows').innerHTML.includes('SSH failed'));
 assert.ok(h.el('ap-rows').innerHTML.includes('CNTEST0001')&&h.el('ap-rows').innerHTML.includes('Not up')===false);
 assert.ok(h.el('topo').innerHTML.includes('core-01')&&h.el('topo').innerHTML.includes('Not linked to the core'));
 assert.ok(h.el('port-rows').innerHTML.includes('Gi1/0/9'));
 {const nb=h.el('nb-rows').innerHTML;assert.ok(nb.includes('dsw-&lt;img')&&nb.includes('CDP')&&nb.includes('Rejected')&&nb.includes('% Invalid &lt;b&gt;input&lt;/b&gt;')&&!nb.includes('<b>input'),'Neighbour issues listed, detail escaped');
  assert.ok(nb.includes('C9300-48P')&&nb.includes('17.9')&&nb.includes('cisco_ios')&&nb.includes('set2')&&nb.includes('data-ip="10.0.1.1"'),'Neighbour issue columns');
  assert.ok(h.el('stats').innerHTML.includes('NEIGHBOUR ISSUES')&&h.el('stats').innerHTML.includes('data-go="neighbours"'),'Overview tile links to the tab');
  assert.ok(!/id="nb-cmd"/.test(html),'No CDP/LLDP command filter: CDP only');
  vm.runInContext("snap.devices[1].neighborIssues.push({purpose:'lldp',command:'show lldp neighbors detail',result:'failed',detail:'timeout',lines:null});renderNeighbours()",h.ctx);assert.ok(h.el('nb-count').textContent.startsWith('1 of 1')&&!h.el('nb-rows').innerHTML.includes('show lldp'),'LLDP entries from older snapshots are not listed');
  vm.runInContext("document.getElementById('nb-result').value='failed';renderNeighbours()",h.ctx);assert.ok(h.el('nb-count').textContent.startsWith('0 of 1'),'Filter by result');
  vm.runInContext("document.getElementById('nb-result').value='';document.getElementById('nb-inst').value='DC';renderNeighbours()",h.ctx);assert.ok(h.el('nb-count').textContent.startsWith('0 of 1'),'Filter by institute');
  vm.runInContext("document.getElementById('nb-inst').value='';snap.devices.forEach(d=>delete d.neighborIssues);renderNeighbours()",h.ctx);assert.ok(h.el('nb-rows').innerHTML.includes('class="empty"')&&h.el('nb-rows').innerHTML.includes('Listed after the next full run'),'Older snapshot shows the empty-state row');
  vm.runInContext("snap.devices[0].neighborIssues=[];renderNeighbours()",h.ctx);assert.ok(h.el('nb-rows').innerHTML.includes('No neighbour issues.'));
  vm.runInContext("setView('neighbours')",h.ctx);assert.equal(h.el('neighbours-view').classList.contains('hidden'),false);}
assert.ok(h.el('find-list').innerHTML.includes('ap-hall-09'));
 assert.equal(h.el('run-now').hidden,false,'Run now shown to the IT Network Team');assert.equal(h.el('cert-help').hidden,true,'No certificate help once the API answers');
 assert.ok(h.el('data-note').textContent.includes('Last full run'));
 vm.runInContext("document.getElementById('sw-state').value='unreachable';renderSwitches()",h.ctx);assert.ok(h.el('sw-count').textContent.startsWith('1 of 4'));
 // Switches "Download inventory (CSV)": the rows as filtered, state and flags in words, no login account or token in the file.
 {const n=h.blobs.length;vm.runInContext("downloadSwitchesCsv()",h.ctx);const csv=h.blobs[n],lines=csv.replace(/^﻿/,'').split('\r\n');
  assert.ok(csv.startsWith('﻿Switch,Institute,Role,Model,Mgmt IP'),'CSV has a BOM and the header row');
  assert.equal(lines.length,2,'Only the switches that match the filter are exported');
  assert.ok(lines[1].startsWith('dsw-<img src=x onerror=alert(1)>,Engineering,distribution,C9300-48P,10.0.1.1')&&lines[1].includes(',Unreachable,')&&lines[1].includes('PoE budget; Err-disabled'),lines[1]);
  assert.ok(!csv.includes('ro-')&&!csv.includes('set2')&&!csv.includes('fixture-token'),'Exports carry no login account, credential set or token');
  assert.ok(h.links.at(-1).download==='somaiya-switches-2026-11-05.csv'&&h.links.at(-1).clicked,'The file is offered with a dated name');
  vm.runInContext("document.getElementById('sw-state').value='';downloadSwitchesCsv();document.getElementById('sw-search').value='nothing-matches';downloadSwitchesCsv();document.getElementById('sw-search').value='';document.getElementById('sw-state').value='unreachable'",h.ctx);
  assert.equal(h.blobs.length,n+2,'Nothing is downloaded when no switch matches');assert.equal(h.blobs.at(-1).split('\r\n').length,5,'No filter: every switch is exported');}
 vm.runInContext("document.getElementById('ap-state').value='down';renderAps()",h.ctx);assert.ok(h.el('ap-rows').innerHTML.includes('ap-hall-09')&&!h.el('ap-rows').innerHTML.includes('ap-lib-01'));
 // Wireless APs "Download inventory (CSV)": the rows as filtered, formula-looking text neutralised, no token in the file.
 {const n=h.blobs.length;vm.runInContext("snap.aps[1].group='=HYPERLINK(\"http://x\")';downloadApsCsv()",h.ctx);const csv=h.blobs[n],lines=csv.replace(/^﻿/,'').split('\r\n');
  assert.ok(csv.startsWith('﻿AP,Institute,Model,Serial,MAC,IP,Group,WLC status'),'CSV has a BOM and the header row');
  assert.equal(lines.length,2,'Only the APs that match the filter are exported');assert.ok(lines[1].startsWith('ap-hall-09,Engineering,303,CNTEST0009'));
  assert.ok(lines[1].includes(`"'=HYPERLINK(""http://x"")"`),'Exported text cannot run as a formula');assert.ok(!csv.includes('fixture-token'),'Exports carry no authentication');
  assert.ok(h.links.at(-1).download==='somaiya-wireless-aps-2026-11-05.csv'&&h.links.at(-1).clicked,'The file is offered with a dated name');
  vm.runInContext("document.getElementById('ap-state').value='';renderAps();downloadApsCsv();snap.aps[1].group='campus'",h.ctx);assert.equal(h.blobs.at(-1).split('\r\n').length,3,'No filter: every AP is exported');
  vm.runInContext("document.getElementById('ap-search').value='nothing-matches';downloadApsCsv();document.getElementById('ap-search').value='';document.getElementById('ap-state').value='down';renderAps()",h.ctx);assert.equal(h.blobs.length,n+2,'Nothing is downloaded when no AP matches');}
 // Time & NTP: an older snapshot says so; with data, "could not read" is never "not configured" and device text is escaped.
 {assert.ok(h.el('clk-rows').innerHTML.includes('Listed after the next full run'));
  const clk=o=>({readAt:'2026-11-05T02:20:00Z',time:'2026-11-05T07:50:00',zone:'IST',utcOffsetMin:330,zoneAssumed:false,offsetSec:1,off:false,source:'NTP',ntp:'synced',servers:[{host:'10.0.0.53',status:'in use'}],detail:'',...o});
  const base=structuredClone(snapshot),mk=(i,o)=>{base.devices[i].clock=clk(o)};base.summary.clock={limitSec:120,synced:1,notSynced:0,notConfigured:1,unknown:0,off:1};
  mk(0,{});mk(1,{time:'2000-01-01T04:12:00',zone:'UTC',utcOffsetMin:0,offsetSec:-847058880,off:true,ntp:'not-configured',servers:[]});
  base.devices.push({...base.devices[0],ip:'10.0.0.2',hostname:'core-02',clock:clk({offsetSec:-360,off:true,ntp:'unknown',servers:[{host:'=x<b>',status:''}],detail:'NTP command refused <i>'})});
  base.devices.push({...base.devices[0],ip:'10.0.0.3',hostname:'core-03',clock:clk({zone:'GMT',ntp:'default-only',servers:[{host:'pool.ntp.org',status:'Down',default:true},{host:'time-pnp.cisco.com',status:'Down',default:true}]})});
  base.devices.push({...base.devices[0],ip:'10.0.0.4',hostname:'core-04',clock:clk({servers:[{host:'10.0.0.53',status:'Up',default:false},{host:'pool.ntp.org',status:'Down',default:true}]})});
  const t=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:base}:team(p,m));await t.connect();
  assert.ok(t.el('clk-rows').innerHTML.includes('2 factory-default servers')&&t.el('clk-rows').innerHTML.includes('1 factory-default server<')&&t.el('clk-rows').innerHTML.includes('title="pool.ntp.org (Down), time-pnp.cisco.com (Down)"')&&!t.el('clk-rows').innerHTML.includes('>pool.ntp.org'),'Factory-default servers take one line');
  assert.ok(t.el('clk-rows').innerHTML.includes('Default servers only')&&t.el('clk-rows').innerHTML.includes('shows IST time, labelled GMT'));
  const rows=t.el('clk-rows').innerHTML;
  assert.ok(rows.includes('under 5 s')&&rows.includes('27 years slow')&&rows.includes('6 min slow')&&rows.includes('time zone is not IST'),rows);
  assert.ok(rows.includes('=x&lt;b&gt;')&&rows.includes('refused &lt;i&gt;')&&!rows.includes('<b>')&&!rows.includes('<i>'),'Server names and details are escaped');
  assert.ok(t.el('clk-count').textContent.startsWith('7 of 7 switches')&&t.el('clk-count').textContent.includes('Not configured: 1')&&t.el('clk-count').textContent.includes('Could not read: 1')&&t.el('clk-count').textContent.includes('Switch not read: 2')&&t.el('clk-count').textContent.endsWith('Wrong time: 2'),t.el('clk-count').textContent);
  assert.ok(t.el('clk-note').textContent.includes('more than 2 minutes off'));
  const filter=(id,v)=>vm.runInContext(`for(const i of ['clk-search','clk-inst','clk-ntp','clk-time'])document.getElementById(i).value='';document.getElementById('${id}').value='${v}';renderClock()`,t.ctx);
  for(const [id,v,n] of [['clk-ntp','not-configured',1],['clk-ntp','default-only',1],['clk-ntp','needs-ntp',2],['clk-ntp','unknown',1],['clk-ntp','not-read',2],['clk-time','off',2],['clk-time','zone',2],['clk-inst','Engineering',3],['clk-search','10.0.0.53',2],['clk-search','pool.ntp',2]]){filter(id,v);assert.ok(t.el('clk-count').textContent.startsWith(n+' of 7'),id+' '+v+': '+t.el('clk-count').textContent)}
  filter('clk-ntp','unknown');vm.runInContext('downloadClockCsv()',t.ctx);const lines=t.blobs.at(-1).replace(/^\ufeff/,'').split('\r\n');
  assert.equal(lines.length,2,'Only the filtered switches are exported');assert.ok(lines[1].includes(",-360,Wrong time,'=x<b>,Could not read,"),lines[1]);
  assert.equal(t.links.at(-1).download,'somaiya-switch-time-ntp-2026-11-05.csv');
  vm.runInContext("openDevice('10.0.1.1')",t.ctx);assert.ok(t.el('detail-body').innerHTML.includes('<b>NTP</b>')&&t.el('detail-body').innerHTML.includes('Not configured'));
  vm.runInContext("setView('clock')",t.ctx);assert.equal(t.el('clock-view').classList.contains('hidden'),false);
  assert.ok(t.el('sw-rows').innerHTML.includes('core-01')&&vm.runInContext("stateOf(snap.devices[0])",t.ctx)==='ok','Clock problems do not change the State');}
 vm.runInContext("openDevice('10.0.1.1')",h.ctx);assert.equal(h.el('details').open,true);assert.ok(h.el('detail-body').innerHTML.includes('Te1/1/4'));
 {const body=h.el('detail-body').innerHTML;assert.ok(body.includes('<code>show power inline</code>')&&body.includes('Rejected by the switch')&&body.includes('Sent at login'),'Commands sent to the switch are listed with their result');
  assert.ok(body.includes('% Invalid &lt;b&gt;input&lt;/b&gt;')&&!body.includes('<b>input'),'Command output text is escaped');assert.ok(body.includes('1 needs attention'));
  assert.ok(body.includes('<b>Login account</b><span>set2 · user <code>ro-&lt;i&gt;user&lt;/i&gt;</code></span>'),'The credential set and username that logged in are shown, escaped');}
 vm.runInContext("openDevice('10.0.0.1')",h.ctx);assert.ok(h.el('detail-body').innerHTML.includes('Listed after the next full run'),'Older snapshots without a command list say so');
 assert.ok(h.el('detail-body').innerHTML.includes('Login account</b><span><span class="muted">Shown after the next full run'),'Older snapshots without a login account say so');
 vm.runInContext("openDevice('10.0.1.3')",h.ctx);assert.ok(h.el('detail-body').innerHTML.includes('Listed after the next full run'));
 assert.ok(h.el('detail-body').innerHTML.includes('None worked (see Error)'),'An SSH-failed switch has no working account');
 vm.runInContext("openDevice('10.0.9.1')",h.ctx);assert.ok(!h.el('detail-body').innerHTML.includes('Login account'),'No login row for a switch without SSH');
 vm.runInContext("document.getElementById('sw-state').value='';document.getElementById('sw-search').value='set2';renderSwitches()",h.ctx);assert.ok(h.el('sw-count').textContent.startsWith('1 of 4'),'Search finds switches by credential set');
 vm.runInContext("document.getElementById('sw-search').value='';renderSwitches()",h.ctx);
 await vm.runInContext('runNow()',h.ctx);assert.ok(h.calls.some(c=>c.url===API+'/api/v1/run'&&c.method==='POST'),'Run now posts to the API');
 assert.equal(h.el('discovery-view').classList.contains('hidden'),false,'Run now opens the Discovery tab');
 // An older campus API (before single-switch refresh): no button, and the dialog says what to update.
 {const o=harness(ONE,(p,m)=>p==='/api/v1/me'?{status:200,body:{email:'net@somaiya.edu',canRun:true,apiVersion:1}}:team(p,m));await o.connect();
  vm.runInContext("openDevice('10.0.1.3')",o.ctx);assert.equal(o.el('refresh-switch').hidden,true,'No refresh button on an API without the endpoint');
  assert.ok(o.el('refresh-note').textContent.includes('needs the updated collector'));}
 // Per-switch progress of the last full run, and live while one runs.
 {const g=harness(ONE,team);await g.connect();
  assert.equal(g.el('run-line').hidden,true,'No run line when idle');assert.equal(g.el('view-progress').hidden,true);
  assert.ok(g.el('disc-status').textContent.startsWith('Last full run finished'),g.el('disc-status').textContent);
  assert.ok(g.el('progress-summary').textContent.startsWith('Last full run, switch by switch')&&g.el('progress-summary').textContent.includes('2 read · 1 SSH failed · 1 no SSH'));
  const rows=g.el('progress-rows').innerHTML;assert.ok(rows.includes('HOSTEL_DIST_SW')&&rows.includes('WLC · 412 APs')&&rows.includes('neighbour of core-01 Eth1/11'));
  assert.ok(rows.includes('&lt;b&gt;x&lt;/b&gt;')&&!rows.includes('<b>x'),'Errors are escaped');assert.ok(rows.indexOf('10.0.1.3')<rows.indexOf('core-01'),'Failures listed before successes');
  vm.runInContext("document.getElementById('progress-filter').value='no-ssh';renderProgress()",g.ctx);assert.ok(g.el('progress-rows').innerHTML.includes('HOSTEL_DIST_SW')&&!g.el('progress-rows').innerHTML.includes('core seed'),'Filter keeps only no-SSH rows');
  const startedAt='2026-11-05T03:00:00Z',liveProg={startedAt,finishedAt:null,phase:'ssh',items:[{ip:'10.0.0.1',kind:'switch',hostname:'core-01',state:'ok',seconds:3,source:'core seed',at:'2026-11-05T03:00:05Z'},{ip:'10.0.1.1',kind:'switch',hostname:'dsw-01',state:'running',source:'neighbour of core-01 Eth1/10',at:'2026-11-05T03:00:06Z'},{ip:'10.0.1.2',kind:'switch',hostname:'asw-02',state:'waiting',source:'neighbour of dsw-01 Gi1/0/1',at:'2026-11-05T03:00:06Z'}]};
  const l=harness(ONE,(p,m)=>p==='/api/v1/status'?{status:200,body:{run:{state:'running',phase:'ssh',startedAt,lastSuccessAt:snapshot.generatedAt},running:true,reachabilityAt:reach.checkedAt}}:p==='/api/v1/progress'?{status:200,body:liveProg}:team(p,m));await l.connect();
  assert.ok(l.el('progress-summary').textContent.startsWith('Live, switch by switch (ssh): 1 read · 0 SSH failed · 0 no SSH · 1 logging in · 1 waiting'),l.el('progress-summary').textContent);
  assert.equal(l.el('run-line').hidden,false);assert.equal(l.el('view-progress').hidden,false,'Status box links to the Discovery tab while running');
  assert.ok(l.el('disc-status').textContent.startsWith('Discovery running: step 2 of 4, reading switches'));
  vm.runInContext("setView('discovery')",l.ctx);assert.equal(l.el('discovery-view').classList.contains('hidden'),false);assert.equal(l.el('view-progress').hidden,true,'No link while already on the tab');
  assert.ok(l.el('progress-rows').innerHTML.indexOf('Logging in')<l.el('progress-rows').innerHTML.indexOf('Read'),'Switches being read are listed first');
  const before=l.calls.filter(c=>c.url.endsWith('/api/v1/progress')).length;await vm.runInContext('loadAll()',l.ctx);
  assert.equal(l.calls.filter(c=>c.url.endsWith('/api/v1/progress')).length,before+1,'Progress is re-read on every poll while a run is going');
  await vm.runInContext('loadAll()',g.ctx);assert.equal(g.calls.filter(c=>c.url.endsWith('/api/v1/progress')).length,1,'and not polled when idle');}
 // Campus IP scan: counts and the "Cisco web UI only (no SSH)" list on Discovery; hidden for older snapshots.
 {const old=harness(ONE,team);await old.connect();assert.equal(old.el('scan-panel').hidden,true,'No scan section for a snapshot without scan counts');
  const scanned={...snapshot,scan:{subnets:3,addresses:1530,sshOpen:40,webOpen:25,ciscoSsh:4,ciscoWebOnly:1,nonCiscoSkipped:22,collected:38},webOnly:[{ip:'10.0.2.9',institute:'Engineering',ports:[443,80],hint:'Cisco <script>x</script> | cisco-IOS'}]};
  const s=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:scanned}:team(p,m));await s.connect();
  assert.equal(s.el('scan-panel').hidden,false);assert.equal(s.el('web-only-panel').hidden,false);
  const t=s.el('scan-counts').textContent;for(const x of ['1,530 addresses','40 answer SSH','25 ','4 new Cisco','1 Cisco web UI only','22 non-Cisco hosts skipped'])assert.ok(t.includes(x),x+' in '+t);
  const w=s.el('web-only-rows').innerHTML;assert.ok(w.includes('10.0.2.9')&&w.includes('Engineering')&&w.includes('443, 80'),'Web-only row: IP, institute, ports');
  assert.ok(w.includes('Cisco &lt;script&gt;x&lt;/script&gt; | cisco-IOS')&&!w.includes('<script>'),'Page title / server is escaped');
  const none=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:{...scanned,webOnly:[]}}:team(p,m));await none.connect();
  assert.equal(none.el('web-only-panel').hidden,false);assert.ok(none.el('web-only-rows').innerHTML.includes('No Cisco web UI without SSH'),'Empty list says so');
  const noList=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:{...scanned,webOnly:undefined}}:team(p,m));await noList.connect();
  assert.equal(noList.el('scan-panel').hidden,false);assert.equal(noList.el('web-only-panel').hidden,true,'No list without the field');
  const nullList=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:{...scanned,webOnly:null}}:team(p,m));await nullList.connect();
  assert.equal(nullList.el('web-only-panel').hidden,true,'webOnly null (no scan yet): no list and no "none found"');
  // While the scan runs: one phase line with counts, not one row per address.
  const startedAt='2026-11-05T03:00:00Z',running=phase=>({status:200,body:{run:{state:'running',phase,startedAt,lastSuccessAt:snapshot.generatedAt},running:true,reachabilityAt:reach.checkedAt}});
  const sw=harness(ONE,(p,m)=>p==='/api/v1/status'?running('sweep'):p==='/api/v1/progress'?{status:200,body:{startedAt,finishedAt:null,phase:'sweep',sweepDone:4096,sweepTotal:12000,items:[]}}:team(p,m));await sw.connect();
  assert.ok(sw.el('progress-summary').textContent.includes('4,096 of 12,000'),sw.el('progress-summary').textContent);assert.ok(sw.el('run-note').textContent.includes('4,096 of 12,000'),sw.el('run-note').textContent);
  assert.equal(sw.el('run-bar').hidden,false);assert.equal(sw.el('run-bar-fill').style.width,'34%','Share of the address checks done');assert.equal(sw.el('refresh-bar').hidden,true);
  const bar=async(run)=>{const b=harness(ONE,(p,m)=>p==='/api/v1/status'?{status:200,body:{run:{state:'running',startedAt,lastSuccessAt:snapshot.generatedAt,...run},running:true,reachabilityAt:reach.checkedAt}}:p==='/api/v1/progress'?{status:200,body:{startedAt,finishedAt:null,phase:run.phase,items:[]}}:team(p,m));await b.connect();return b};
  let b=await bar({phase:'ssh',done:40,total:160});assert.equal(b.el('run-bar-fill').style.width,'25%');assert.ok(b.el('run-note').textContent.includes('step 2 of 4, reading switches · 40 of 160 switches'),b.el('run-note').textContent);
  b=await bar({phase:'report',done:160,total:160});assert.ok(b.el('run-bar').classList.contains('busy')&&b.el('run-note').textContent.includes('step 4 of 4, building the report')&&!b.el('run-note').textContent.includes('switches'),'No count for this step: a moving bar');
  b=harness(ONE,team);await b.connect();assert.equal(b.el('run-bar').hidden,true,'No bar when idle');
  assert.ok(sw.el('progress-rows').innerHTML.includes('once the scan finishes'));
  const done=harness(ONE,(p,m)=>p==='/api/v1/status'?running('sweep'):p==='/api/v1/progress'?{status:200,body:{startedAt,finishedAt:null,phase:'sweep',sweepDone:12000,sweepTotal:12000,items:[]}}:team(p,m));await done.connect();
  assert.ok(done.el('progress-summary').textContent.includes('checking which hosts are Cisco'));
  const ssh=harness(ONE,(p,m)=>p==='/api/v1/status'?running('ssh'):p==='/api/v1/progress'?{status:200,body:{startedAt,finishedAt:null,phase:'ssh',sweepDone:12000,sweepTotal:12000,scan:scanned.scan,items:[{ip:'10.0.2.1',kind:'switch',hostname:'',state:'waiting',source:'IP scan (Cisco)',at:startedAt}]}}:team(p,m));await ssh.connect();
  assert.ok(ssh.el('progress-summary').textContent.includes('Scan: 4 new Cisco with SSH · 1 Cisco web UI only · 22 non-Cisco skipped'),ssh.el('progress-summary').textContent);
  assert.ok(ssh.el('progress-rows').innerHTML.includes('IP scan (Cisco)'));}
 // Uplink load (10-minute task): own tab, Overview tile, rows in the switch dialog; an API without the endpoint (404) is "no data yet".
 {assert.ok(h.calls.some(c=>c.url===API+'/api/v1/uplinks'&&c.auth==='Bearer fixture-token'),'Uplink load is read from the API');
  assert.ok(h.el('up-rows').innerHTML.includes('No uplink readings yet'),'404 from an older API: empty state');assert.ok(!h.el('data-note').classList.contains('error-note'),'and no error');
  assert.ok(h.el('stats').innerHTML.includes('UPLINKS ≥75% OUT</span><strong>—</strong>'),'Overview tile without readings');
  const R='2026-11-05T03:10:00Z',row=(o)=>({institute:'Engineering',role:'distribution',kind:'port',bundle:'',neighbor:'core-01',bwMbps:1000,outBps:null,outPct:null,interval:'5 minute',readAt:R,state:'ok',detail:'',alert:false,...o});
  const up={checkedAt:R,threshold:75,ports:[
   row({ip:'10.0.1.1',hostname:'dsw-<img src=x onerror=alert(1)>',port:'Te1/1/4',neighbor:'core-<b>01</b>',bwMbps:10000,outBps:1200000000,outPct:12}),
   row({ip:'10.0.1.2',hostname:'asw-02',role:'access',port:'Gi49',neighbor:'dsw-01',bwMbps:null,interval:'',state:'not-read',detail:'No working login known yet'}),
   row({ip:'10.0.0.1',hostname:'core-01',institute:'DC',role:'core',port:'Eth1/49',kind:'member',bundle:'Po10',neighbor:'dsw-01',bwMbps:10000,outBps:8000000000,outPct:80,interval:'30 seconds',alert:true}),
   row({ip:'10.0.1.1',hostname:'dsw-<img src=x onerror=alert(1)>',port:'Te1/1/3',bwMbps:null,state:'failed',detail:'SSH timed out <b>x</b>'}),
   row({ip:'10.0.0.1',hostname:'core-01',institute:'DC',role:'core',port:'Po10',kind:'bundle',bundle:'Po10',neighbor:'dsw-01',bwMbps:20000,outBps:16400000000,outPct:82,interval:'30 seconds',alert:true})]};
  let upBody=up;const u=harness(ONE,(p,m)=>p==='/api/v1/uplinks'?{status:200,body:upBody}:team(p,m));await u.connect();
  const rows=u.el('up-rows').innerHTML,at=s=>rows.indexOf(s);
  assert.ok(at('>Po10<')<at('>Eth1/49<')&&at('>Eth1/49<')<at('>Te1/1/4<')&&at('>Te1/1/4<')<at('>Te1/1/3<')&&at('>Te1/1/3<')<at('>Gi49<'),'Sorted by outgoing load, highest first; unread rows last');
  assert.equal((rows.match(/<tr class="alert-row">/g)||[]).length,2,'Alert rows are highlighted');
  assert.ok(rows.includes('82%')&&rows.includes('16.4 Gb/s')&&rows.includes('20 Gb/s')&&rows.includes('Member of Po10')&&rows.includes('Bundle'),'Load, rate, link speed, bundle and member');
  assert.ok(rows.includes('No working login known yet')&&rows.includes('Not read')&&rows.includes('Failed'),'Not read and failed rows say why');
  assert.ok(rows.includes('dsw-&lt;img')&&rows.includes('core-&lt;b&gt;01')&&rows.includes('SSH timed out &lt;b&gt;x')&&!rows.includes('<img')&&!rows.includes('<b>'),'Switch text is escaped');
  assert.ok(rows.includes('data-ip="10.0.0.1"')&&!rows.includes('data-ip="10.0.1.2"'),'Switches in the snapshot open their details');
  assert.ok(u.el('up-count').textContent.startsWith('5 of 5 uplink ports · 2 at or over 75% out'),u.el('up-count').textContent);
  assert.ok(u.el('up-note').textContent.includes('every 10 minutes')&&u.el('up-note').textContent.includes('05 Nov 2026, 08:40 IST'));
  vm.runInContext("document.getElementById('up-show').value='alert';renderUplinks()",u.ctx);assert.ok(u.el('up-count').textContent.startsWith('2 of 5'),'Alerts only');assert.ok(!u.el('up-rows').innerHTML.includes('Te1/1/4'));
  vm.runInContext("document.getElementById('up-show').value='';document.getElementById('up-inst').value='DC';renderUplinks()",u.ctx);assert.ok(u.el('up-count').textContent.startsWith('2 of 5'),'Filter by institute');
  vm.runInContext("document.getElementById('up-inst').value='';document.getElementById('up-role').value='access';renderUplinks()",u.ctx);assert.ok(u.el('up-count').textContent.startsWith('1 of 5'),'Filter by role');
  vm.runInContext("document.getElementById('up-show').value='alert';renderUplinks()",u.ctx);assert.ok(u.el('up-rows').innerHTML.includes('No uplinks match these filters'));
  vm.runInContext("document.getElementById('up-show').value='';document.getElementById('up-role').value='';renderUplinks()",u.ctx);
  const st=u.el('stats').innerHTML;assert.ok(st.includes('UPLINKS ≥75% OUT</span><strong>2</strong>')&&st.includes('data-go="uplinks"'),'Overview tile counts the alerts and opens the tab');
  vm.runInContext("setView('uplinks')",u.ctx);assert.equal(u.el('uplinks-view').classList.contains('hidden'),false);
  vm.runInContext("openDevice('10.0.0.1')",u.ctx);{const b=u.el('detail-body').innerHTML,t=b.slice(b.indexOf('Uplink load (2)'));const sec=t.slice(0,t.indexOf('</table>'));assert.ok(sec&&sec.includes('Po10')&&sec.includes('Eth1/49')&&sec.includes('82%')&&sec.includes('alert-row')&&!sec.includes('Te1/1/'),'The dialog lists this switch\'s uplinks only');}
  vm.runInContext("openDevice('10.0.9.1')",u.ctx);assert.ok(!u.el('detail-body').innerHTML.includes('Uplink load'),'No uplink section without readings');
  const n=()=>u.calls.filter(c=>c.url===API+'/api/v1/uplinks').length,before=n();
  await vm.runInContext('loadAll()',u.ctx);assert.equal(n(),before,'Not re-read on every 5-second poll');
  upBody={};await vm.runInContext('loadAll(true)',u.ctx);assert.equal(n(),before+1,'Re-read on Refresh');
  assert.ok(u.el('up-rows').innerHTML.includes('No uplink readings yet'),'Empty file: empty state');assert.ok(u.el('stats').innerHTML.includes('UPLINKS ≥75% OUT</span><strong>—</strong>'));
  upBody=up;await vm.runInContext('loadAll(true)',u.ctx);assert.ok(u.el('up-rows').innerHTML.includes('Po10'));
  vm.runInContext('disconnectGoogle()',u.ctx);assert.ok(!u.el('up-rows').innerHTML.includes('Po10'),'Disconnect clears uplink data');}
 // A neighbour switch that does not answer SSH from the collector gets its own row.
 {const n=harness(ONE,team);await n.connect();
  assert.ok(n.el('sw-rows').innerHTML.includes('HOSTEL_DIST_SW')&&n.el('sw-rows').innerHTML.includes('No SSH from collector'),'No-SSH switches are listed');
  assert.ok(n.el('stats').innerHTML.includes('1 no SSH'));
  vm.runInContext("document.getElementById('sw-state').value='no-ssh';renderSwitches()",n.ctx);assert.ok(n.el('sw-count').textContent.startsWith('1 of 4'));
  vm.runInContext("openDevice('10.0.9.1')",n.ctx);const body=n.el('detail-body').innerHTML;
  assert.ok(body.includes('core-01 Eth1/11 (its Te1/1/1)'),'Shows where it was seen');assert.ok(body.includes('does not answer SSH (tcp/22) from the collector'));
  assert.equal(n.el('refresh-switch').textContent,'Reconnect');assert.ok(n.el('refresh-switch').title.startsWith('Check SSH'));}
 // Hourly WLC read: a newer wlc.readAt reloads the snapshot once (generatedAt stays); the page says when the WLCs were read.
 {const at='2026-11-05T05:20:00Z',ws={run:{state:'idle',lastSuccessAt:snapshot.generatedAt},running:false,reachabilityAt:reach.checkedAt,refresh:{},refreshing:false,wlc:{}};
  let current=snapshot;const w=harness(ONE,(p,m)=>p==='/api/v1/status'?{status:200,body:{...ws}}:p==='/api/v1/snapshot'?{status:200,body:current}:team(p,m));await w.connect();
  const snaps=()=>w.calls.filter(c=>c.url===API+'/api/v1/snapshot').length,before=snaps();
  await vm.runInContext('loadAll()',w.ctx);assert.equal(snaps(),before,'No hourly WLC read yet: no reload');
  ws.wlc={readAt:at,trigger:'hourly',wlcs:[{host:'10.0.0.5',ok:false,aps:2,error:'SSH timed out'}]};current={...snapshot,wlcReadAt:at};
  await vm.runInContext('loadAll()',w.ctx);assert.equal(snaps(),before+1,'An hourly WLC read reloads the snapshot');
  await vm.runInContext('loadAll()',w.ctx);assert.equal(snaps(),before+1,'...only once');
  assert.ok(w.el('data-note').textContent.includes('WLCs read'),'The status line says when the WLCs were read');
  vm.runInContext('renderAps()',w.ctx);const apc=w.el('ap-count').textContent;
  assert.ok(apc.includes('WLCs read')&&apc.includes('(every hour)')&&apc.includes('not read: 10.0.0.5'),apc);
  // AP MAC, controller (+ standby) and how long a Down AP has been down; the switch MAC.
  const down=new Date(Date.now()-(2*1440+5*60)*60000).toISOString();
  current={...snapshot,wlcReadAt:at,aps:snapshot.aps.map((a,i)=>i?{...a,status:'Down',downSince:down,controller:'10.0.0.6',standby:'10.0.0.7'}:{...a,controller:'10.0.0.6'}),devices:snapshot.devices.map(d=>d.ip==='10.0.0.1'?{...d,mac:'00:3a:9c:00:00:01'}:d)};
  await vm.runInContext('loadAll(true)',w.ctx);vm.runInContext('renderAps();renderSwitches()',w.ctx);const apr=w.el('ap-rows').innerHTML;
  assert.ok(apr.includes('20:4c:03:00:00:01')&&apr.includes('10.0.0.6')&&apr.includes('standby 10.0.0.7'),'AP MAC, controller and standby are shown');
  assert.ok(apr.includes('since ')&&apr.includes('2 d 5 h'),'A Down AP shows since when and for how long');
  assert.ok(w.el('sw-rows').innerHTML.includes('00:3a:9c:00:00:01'),'Switch MAC column');
  vm.runInContext("openDevice('10.0.0.1')",w.ctx);assert.ok(w.el('detail-body').innerHTML.includes('MAC address'),'Switch MAC in the details');}
 // Refresh / reconnect one switch from its details dialog.
 {const rs={run:{state:'idle',lastSuccessAt:snapshot.generatedAt},running:false,reachabilityAt:reach.checkedAt,refresh:{},refreshing:false};
  const at='2026-11-05T04:00:00Z',refreshed={...snapshot,refreshedAt:at,devices:snapshot.devices.map(d=>d.ip==='10.0.1.3'?{...d,hostname:'asw-03',status:'ok',error:null,flags:[],refreshedAt:at,refreshedBy:'net@somaiya.edu'}:d)};
  let current=snapshot,refreshReply={status:202,body:{started:true}};
  const r=harness(ONE,(p,m)=>p==='/api/v1/status'?{status:200,body:{...rs}}:p==='/api/v1/snapshot'?{status:200,body:current}:p==='/api/v1/refresh'&&m==='POST'?refreshReply:team(p,m));await r.connect();
  vm.runInContext("openDevice('10.0.0.1')",r.ctx);assert.equal(r.el('refresh-switch').hidden,false,'Team members can refresh a switch');assert.equal(r.el('refresh-switch').textContent,'Refresh switch');
  vm.runInContext("openDevice('10.0.1.3')",r.ctx);assert.equal(r.el('refresh-switch').textContent,'Reconnect','An SSH-failed switch offers Reconnect');assert.equal(r.el('refresh-switch').disabled,false);
  refreshReply={status:409,body:{error:'10.0.0.1 is being refreshed. Try again when it finishes (usually under a minute).'}};
  await vm.runInContext('refreshSwitch()',r.ctx);assert.ok(r.el('toast').textContent.includes('is being refreshed'),'API refusals are shown');
  refreshReply={status:202,body:{started:true}};rs.refreshing=true;rs.refresh={state:'running',ip:'10.0.1.3',by:'net@somaiya.edu'};
  await vm.runInContext('refreshSwitch()',r.ctx);
  const post=r.calls.filter(c=>c.url===API+'/api/v1/refresh').pop();assert.equal(post.method,'POST');assert.equal(post.body,'{"ip":"10.0.1.3"}');assert.equal(post.type,'application/json');assert.equal(post.auth,'Bearer fixture-token');
  assert.equal(r.el('refresh-switch').textContent,'Refreshing…');assert.equal(r.el('refresh-switch').disabled,true);assert.ok(r.el('refresh-note').textContent.startsWith('Refreshing: logging in to this switch again'));assert.equal(r.el('refresh-bar').hidden,false);assert.ok(r.el('refresh-bar').classList.contains('busy'));
  vm.runInContext("openDevice('10.0.0.1')",r.ctx);assert.equal(r.el('refresh-switch').disabled,true,'One refresh at a time');assert.ok(r.el('refresh-note').textContent.includes('10.0.1.3 is being refreshed'));
  vm.runInContext("openDevice('10.0.1.3')",r.ctx);
  const snaps=()=>r.calls.filter(c=>c.url===API+'/api/v1/snapshot').length,before=snaps();
  rs.refreshing=false;rs.refresh={state:'done',ip:'10.0.1.3',by:'net@somaiya.edu',ok:true,hostname:'asw-03',finishedAt:'2026-11-05T04:00:02Z',snapshotRefreshedAt:at};current=refreshed;
  await vm.runInContext('loadAll()',r.ctx);assert.equal(snaps(),before+1,'A finished refresh reloads the snapshot');
  assert.equal(r.el('detail-title').textContent,'asw-03','The open dialog shows the refreshed switch');assert.ok(r.el('detail-body').innerHTML.includes('Last refreshed'));
  assert.equal(r.el('refresh-switch').textContent,'Refresh switch');assert.equal(r.el('refresh-switch').disabled,false);
  assert.ok(r.el('refresh-note').textContent.startsWith('Refreshed '));assert.equal(r.el('toast').textContent,'asw-03 refreshed.');
  assert.ok(r.el('data-note').textContent.includes('Last single-switch refresh'));
  await vm.runInContext('loadAll()',r.ctx);assert.equal(snaps(),before+1,'No reload once the refreshed snapshot is shown');}
 // A switch read before that stopped answering tcp/22: Down with its last-known inventory; team members can Remove it (API 4+).
 {const downDev={ip:'10.0.1.7',hostname:'asw-07',institute:'Engineering',platform:'cisco_s300',model:'SG350-28P',serial:'S7',version:'2.5.9',uptime:'',role:'access',depth:null,status:'down',error:'Stopped answering the up/down check (tcp/22) from the collector',warnings:[],cpu:null,poe:null,ports:null,errDelta:null,flags:['down'],neighbors:[],commands:[],neighborIssues:[],credentialSet:'',loginUser:'',downSince:'2026-11-05T01:15:00Z',lastSeenOk:'2026-11-04T11:00:00Z',lastUplinks:[{localPort:'Gi1/0/28',name:'dsw-<b>01</b>',ip:'10.0.1.1',remotePort:'Gi1/0/7'}]};
  const withDown={...snapshot,summary:{...snapshot.summary,switches:5,down:1},devices:[...snapshot.devices,downDev]},at='2026-11-05T05:00:00Z';
  const st={run:{state:'idle',lastSuccessAt:snapshot.generatedAt},running:false,reachabilityAt:reach.checkedAt,refresh:{},refreshing:false};
  let current=withDown,forgetReply={status:202,body:{started:true,ip:'10.0.1.7'}};
  const routes=v=>(p,m)=>p==='/api/v1/me'?{status:200,body:{email:'net@somaiya.edu',canRun:true,apiVersion:v}}:p==='/api/v1/status'?{status:200,body:{...st}}:p==='/api/v1/snapshot'?{status:200,body:current}:p==='/api/v1/forget'&&m==='POST'?forgetReply:team(p,m);
  const d=harness(ONE,routes(4));await d.connect();
  assert.ok(d.el('sw-rows').innerHTML.includes('asw-07')&&d.el('sw-rows').innerHTML.includes('<span class="badge bad">Down</span>'),'Down switches are listed with a Down badge');
  assert.ok(d.el('stats').innerHTML.includes('1 down'),'Overview counts Down switches');
  vm.runInContext("document.getElementById('sw-state').value='down';renderSwitches()",d.ctx);assert.ok(d.el('sw-count').textContent.startsWith('1 of 5'),'Filter Down');assert.ok(d.el('sw-rows').innerHTML.includes('asw-07'));
  vm.runInContext("document.getElementById('sw-state').value='';renderSwitches()",d.ctx);
  vm.runInContext("openDevice('10.0.1.7')",d.ctx);const body=d.el('detail-body').innerHTML;
  assert.ok(body.includes('<b>Down since</b><span>05 Nov 2026, 06:45 IST</span>'),'Down since is shown');assert.ok(body.includes('Last read'),'When it was last read');
  assert.ok(body.includes('Last-known uplinks')&&body.includes('Gi1/0/28')&&body.includes('Gi1/0/7')&&body.includes('dsw-&lt;b&gt;01')&&!body.includes('<b>01'),'Last-known uplinks, escaped');
  assert.ok(!body.includes('Login account'),'No login row for a Down switch');
  assert.equal(d.el('remove-switch').hidden,false,'Team members can Remove a Down switch');assert.equal(d.el('remove-switch').disabled,false);
  d.ctx.window.confirm=()=>false;await vm.runInContext('removeSwitch()',d.ctx);assert.ok(!d.calls.some(c=>c.url===API+'/api/v1/forget'),'Nothing is removed without confirming');
  let asked='';d.ctx.window.confirm=q=>{asked=q;return true};
  forgetReply={status:409,body:{error:'10.0.0.1 is being refreshed or removed. Try again when it finishes.'}};await vm.runInContext('removeSwitch()',d.ctx);assert.ok(d.el('toast').textContent.includes('being refreshed or removed'),'API refusals are shown');
  assert.ok(asked.includes('asw-07 (10.0.1.7)'),asked);
  forgetReply={status:202,body:{started:true,ip:'10.0.1.7'}};st.refreshing=true;st.refresh={action:'forget',state:'running',ip:'10.0.1.7',by:'net@somaiya.edu'};
  await vm.runInContext('removeSwitch()',d.ctx);
  const post=d.calls.filter(c=>c.url===API+'/api/v1/forget').pop();assert.equal(post.method,'POST');assert.equal(post.body,'{"ip":"10.0.1.7"}');assert.equal(post.type,'application/json');assert.equal(post.auth,'Bearer fixture-token');
  assert.equal(d.el('remove-switch').disabled,true);assert.ok(d.el('refresh-note').textContent.startsWith('Removing this switch'),d.el('refresh-note').textContent);
  vm.runInContext("openDevice('10.0.0.1')",d.ctx);assert.equal(d.el('remove-switch').hidden,true,'Remove only on Down rows');vm.runInContext("openDevice('10.0.1.7')",d.ctx);
  st.refreshing=false;st.refresh={action:'forget',state:'done',ip:'10.0.1.7',by:'net@somaiya.edu',ok:true,hostname:'asw-07',finishedAt:'2026-11-05T05:00:01Z',snapshotRefreshedAt:at};current={...snapshot,refreshedAt:at};
  await vm.runInContext('loadAll()',d.ctx);assert.equal(d.el('toast').textContent,'asw-07 removed from the dashboard.');assert.equal(d.el('details').open,false,'The dialog of a removed switch closes');
  assert.ok(!d.el('sw-rows').innerHTML.includes('asw-07'));
  current=withDown;const o=harness(ONE,routes(3));await o.connect();vm.runInContext("openDevice('10.0.1.7')",o.ctx);assert.equal(o.el('remove-switch').hidden,true,'No Remove on an API without the endpoint');
  // Between full runs: 2 missed up/down checks on a listed switch show Down too.
  const reach2={checkedAt:'2026-11-05T03:15:00Z',results:{...reach.results,'10.0.0.1':{up:false,since:'2026-11-05T02:45:00Z',latencyMs:null,misses:2}}};
  const l=harness(ONE,(p,m)=>p==='/api/v1/reachability'?{status:200,body:reach2}:p==='/api/v1/status'?{status:200,body:{...st,reachabilityAt:reach2.checkedAt}}:routes(4)(p,m));await l.connect();
  vm.runInContext("document.getElementById('sw-state').value='down';renderSwitches()",l.ctx);assert.ok(l.el('sw-count').textContent.startsWith('2 of 5'),l.el('sw-count').textContent);assert.ok(l.el('sw-rows').innerHTML.includes('core-01'),'A live row with 2 misses shows Down');
  vm.runInContext("document.getElementById('sw-state').value='unreachable';renderSwitches()",l.ctx);assert.ok(l.el('sw-count').textContent.startsWith('1 of 5'),'One miss is still Unreachable');
  vm.runInContext("openDevice('10.0.0.1')",l.ctx);assert.ok(l.el('detail-body').innerHTML.includes('<b>Down since</b><span>05 Nov 2026, 08:15 IST</span>'));assert.equal(l.el('remove-switch').hidden,true,'A switch read on the last run cannot be removed');
  // R5: a known switch that missed only this run's check is listed as Not answering; Down once the live check counts 2 misses.
  // R6: a Down or Not answering row whose live check answers again says so instead of Down.
  const naDev={...downDev,ip:'10.0.1.8',hostname:'asw-08',status:'unreachable',flags:['unreachable'],error:'Did not answer SSH (tcp/22) from the collector on this run',downSince:'2026-11-05T02:20:00Z'};
  current={...withDown,summary:{...withDown.summary,switches:6,unreachable:1},devices:[...withDown.devices,naDev]};
  const live=extra=>{const rc={checkedAt:'2026-11-05T03:30:00Z',results:{...reach.results,...extra}};return harness(ONE,(p,m)=>p==='/api/v1/reachability'?{status:200,body:rc}:p==='/api/v1/status'?{status:200,body:{...st,reachabilityAt:rc.checkedAt}}:routes(4)(p,m))};
  const rowOf=(h,name)=>h.el('sw-rows').innerHTML.split('<tr>').find(r=>r.includes('>'+name+'<'))||'';
  const na=live({});await na.connect();
  assert.ok(na.el('sw-rows').innerHTML.includes('<span class="badge bad">Not answering</span>'),'An unreachable row shows Not answering');
  assert.ok(na.el('stats').innerHTML.includes('1 not answering'));
  vm.runInContext("document.getElementById('sw-state').value='not-answering';renderSwitches()",na.ctx);assert.ok(na.el('sw-count').textContent.startsWith('1 of 6'),'Filter Not answering');
  vm.runInContext("openDevice('10.0.1.8')",na.ctx);{const b=na.el('detail-body').innerHTML;assert.ok(b.includes('<b>Not answering since</b>')&&b.includes('Last-known uplinks'),'Last-known details of a Not answering switch');}
  assert.equal(na.el('remove-switch').hidden,true,'Not answering is not Down: no Remove');
  const nd=live({'10.0.1.8':{up:false,since:'2026-11-05T02:20:00Z',latencyMs:null,misses:2}});await nd.connect();
  assert.ok(rowOf(nd,'asw-08').includes('<span class="badge bad">Down</span>'),'2 live misses turn it Down');
  vm.runInContext("openDevice('10.0.1.8')",nd.ctx);assert.equal(nd.el('remove-switch').hidden,true,'R7: no Remove until the snapshot lists it as Down');
  nd.ctx.window.confirm=()=>true;await vm.runInContext('removeSwitch()',nd.ctx);assert.ok(!nd.calls.some(c=>c.url===API+'/api/v1/forget'),'removeSwitch does nothing for it either');
  vm.runInContext("openDevice('10.0.1.7')",nd.ctx);assert.equal(nd.el('remove-switch').hidden,false,'A Down row from the snapshot still offers Remove');
  const back=live({'10.0.1.7':{up:true,since:'2026-11-05T03:30:00Z',latencyMs:2,misses:0},'10.0.1.8':{up:true,since:'2026-11-05T03:30:00Z',latencyMs:2,misses:0}});await back.connect();
  {assert.ok(rowOf(back,'asw-07').includes('Answering again (read at the next full run)')&&rowOf(back,'asw-08').includes('Answering again (read at the next full run)'),'Answering again instead of Down');}
  vm.runInContext("document.getElementById('sw-state').value='down';renderSwitches()",back.ctx);assert.ok(back.el('sw-count').textContent.startsWith('0 of 6'));
  vm.runInContext("openDevice('10.0.1.7')",back.ctx);assert.equal(back.el('remove-switch').hidden,true,'No Remove while it answers again');assert.ok(!back.el('detail-body').innerHTML.includes('Down since'));
  // R10: an SSH-failed row (removable: true from the collector, never a core seed) can be removed too, so the collector stops logging in there.
  const failDev={...downDev,ip:'10.0.1.9',hostname:'asw-09',status:'failed',flags:['ssh-failed'],error:'SSH authentication failed with all 2 credential sets',removable:true,downSince:undefined,lastUplinks:undefined,lastSeenOk:undefined};
  const seedDev={...failDev,ip:'10.0.0.9',hostname:'core-09',removable:undefined};
  current={...snapshot,summary:{...snapshot.summary,switches:6,failed:2},devices:[...snapshot.devices,failDev,seedDev]};
  const f=harness(ONE,routes(4));await f.connect();
  vm.runInContext("openDevice('10.0.0.9')",f.ctx);assert.equal(f.el('remove-switch').hidden,true,'A core seed whose login fails cannot be removed');
  f.ctx.window.confirm=()=>true;await vm.runInContext('removeSwitch()',f.ctx);assert.ok(!f.calls.some(c=>c.url===API+'/api/v1/forget'),'removeSwitch does nothing for it either');
  vm.runInContext("openDevice('10.0.1.9')",f.ctx);assert.equal(f.el('remove-switch').hidden,false,'SSH failed row of a known switch offers Remove');assert.equal(f.el('remove-switch').disabled,false);
  assert.ok(f.el('remove-switch').title.includes('stop logging in'),f.el('remove-switch').title);
  let q='';f.ctx.window.confirm=x=>{q=x;return true};forgetReply={status:202,body:{started:true,ip:'10.0.1.9'}};
  await vm.runInContext('removeSwitch()',f.ctx);
  assert.ok(q.includes('asw-09 (10.0.1.9)')&&q.includes('SSH login fails')&&q.includes('stop logging in to this address')&&q.includes('neighbour')&&q.includes('Cisco host'),q);
  assert.equal(f.calls.filter(c=>c.url===API+'/api/v1/forget').pop().body,'{"ip":"10.0.1.9"}');
  const f3=harness(ONE,routes(3));await f3.connect();vm.runInContext("openDevice('10.0.1.9')",f3.ctx);assert.equal(f3.el('remove-switch').hidden,true,'Not on an API without the endpoint');}
 // Topology diagram: built in the page from the snapshot, laid out by Viz.js (stubbed here); active SVG content is removed.
 // No institute: the institute map. An institute: its switches, outside neighbours dashed, uplink ports inside the boxes.
 {const removed=[],script={remove(){removed.push('script')}},title={textContent:'10.0.0.1'};
  const node={attributes:[{name:'xlink:href'},{name:'class'}],dataset:{},removeAttribute(n){removed.push(n)},querySelector:s=>s==='title'?title:null};
  const svg={viewBox:{baseVal:{width:400,height:200}},attributes:[{name:'onload'}],setAttribute(){},removeAttribute(n){removed.push(n)},
   querySelectorAll:s=>s==='script,foreignObject'?[script]:s==='*'?[node]:s==='g.node'?[node]:s==='g.edge'?[{}]:[]};
  let laidOut='';h.ctx.window.Viz={instance:async()=>({renderSVGElement(text){laidOut=text;return svg}})};
  const settle=async()=>{for(let i=0;i<5;i++)await new Promise(r=>setImmediate(r))};
  vm.runInContext("document.getElementById('topo-inst').value='';setView('topology');setTopoMode('dot')",h.ctx);await settle();
  assert.equal(h.el('topo-dot-view').hidden,false);assert.equal(h.el('topo-tree-view').hidden,true);
  assert.ok(!h.calls.some(c=>c.url===API+'/api/v1/download/topology.dot'),'The diagram is drawn from the snapshot, not the DOT file');
  assert.ok(laidOut.startsWith('digraph map'),'No institute: the institute map');
  assert.ok(laidOut.includes('"inst:Engineering" [label="Engineering\\n3 switches\\n')&&laidOut.includes('not healthy'),'One box per institute with its counts');
  assert.ok(laidOut.includes('"inst:Engineering" -> "10.0.0.1" [color="#58595b"]')&&laidOut.includes('{ rank=same; "10.0.0.1" }'),'The core links to the institutes it connects (first half above the core)');
  {const t=vm.runInContext("(()=>{const s0=snap;snap={...s0,devices:[...s0.devices,{...s0.devices[2],ip:'10.0.5.1',institute:'Arts',role:'access'}]};const t0=mapDot().text;snap=s0;return t0})()",h.ctx);
   assert.ok(t.includes('"inst:Arts" -> "10.0.0.1" [style=invis]'),'An institute with no core link keeps its row (Arts, above)');
   assert.ok(t.includes('"10.0.0.1" -> "inst:Engineering" [color="#58595b"]'),'The second half sits below the core');}
  assert.ok(!laidOut.includes('"10.0.1.1"'),'The map has no access or distribution switches');
  assert.deepEqual(removed.sort(),['onload','script','xlink:href'],'Scripts, event handlers and links are stripped from the SVG');
  assert.equal(node.dataset.ip,'10.0.0.1','Switch nodes open switch details');assert.ok(h.el('dot-note').textContent.startsWith('Institute map · 1 institute · 1 core switch'),h.el('dot-note').textContent);
  assert.ok(h.el('dot-canvas').children[0].style.transform.includes('scale('),'Diagram is fitted to the canvas');
  // Clicking an institute box opens that institute's diagram.
  h.el('dot-canvas').listeners.click({target:{closest:s=>s==='[data-map-inst]'?{dataset:{mapInst:'Engineering'}}:null},stopPropagation(){}});await settle();
  assert.equal(h.el('topo-inst').value,'Engineering');assert.ok(laidOut.startsWith('digraph institute')&&!laidOut.includes('inst:'),'An institute: its own diagram');
  assert.ok(laidOut.includes('"10.0.1.1" [label="dsw-<img src=x onerror=alert(1)>\\nC9300-48P · 10.0.1.1\\nUnreachable\\nEth1/10 ⇄ Te1/1/4"'),'Uplink ports sit inside the switch box');
  assert.ok(laidOut.includes('"10.0.0.1" [label="core-01\\ncore\\n10.0.0.1", style="rounded,filled,dashed"'),'The outside core switch is a dashed box');
  assert.ok(laidOut.includes('"10.0.0.1" -> "10.0.1.1" [color="#58595b"]')&&laidOut.includes('"10.0.1.3" [label='),'Uplinks and unlinked switches are drawn');
  assert.ok(h.el('dot-note').textContent.startsWith('Engineering · 3 switches'),h.el('dot-note').textContent);
  // Untrusted names cannot break out of a DOT string.
  assert.ok(vm.runInContext(`(()=>{const o=snap.devices[1].hostname;snap.devices[1].hostname=${JSON.stringify('q"x\\y\nz')};const t=instDot('Engineering').text;snap.devices[1].hostname=o;return t})()`,h.ctx).includes('[label="q x y z\\n'),'Quotes, backslashes and line breaks are neutralised');
  // Three or more child switches of one box sit in one grid block with one line; their text is HTML-escaped.
  // A switch daisy-chained below one of them (a5 below a2) sits right after it in the same block, marked "via a2".
  {const r=JSON.parse(vm.runInContext(`(()=>{const s0=snap,kid=(i,n)=>({...s0.devices[0],ip:'10.0.7.'+i,hostname:n,institute:'Engineering',role:'access',status:'ok',flags:[]});
    const up=(a,ap,b,status='up')=>({a,aPort:ap,b,bPort:'Gi24',via:['cdp'],both:true,status,uplink:true,downstream:b});
    snap={...s0,devices:[...s0.devices,kid(1,'a<1>'),kid(2,'a2'),kid(3,'a3'),kid(4,'a"4&'),kid(5,'a5')],links:[...s0.links,...[1,2,3,4].map(i=>up('10.0.1.1','Gi1/0/'+i,'10.0.7.'+i,i===3?'down':'up')),up('10.0.7.2','Gi52','10.0.7.5')]};
    const r=instDot('Engineering');snap=s0;return JSON.stringify(r)})()`,h.ctx));
   assert.deepEqual(r.cells,['10.0.7.4','10.0.7.1','10.0.7.2','10.0.7.5','10.0.7.3'],'Each grid cell maps to its switch (for the click), by name, a chained switch after its parent');
   assert.ok(r.text.includes('"10.0.1.1" -> "grid:0" [label="5 switches"')&&!r.text.includes('"10.0.7.1" [label'),'One line to the block, no separate boxes');
   assert.ok(/<TD ID="cell_3" [^>]*>.*?via a2<BR\/>Gi52 ⇄ Gi24<\/TD>/.test(r.text)&&!r.text.includes('-> "grid:0":'),'The chained switch says via its parent; no line inside the block');
   assert.ok(r.text.includes('<B>a&lt;1&gt;</B>')&&r.text.includes('a&quot;4&amp;')&&!r.text.includes('a<1>'),'Grid text is escaped');
   assert.ok(/<TD ID="cell_4" PORT="c4" [^>]*COLOR="#ed1c24"/.test(r.text)&&/<TD ID="cell_1" PORT="c1" [^>]*COLOR="#8a8c8e"/.test(r.text),'A down uplink gives the cell a red border');}
  vm.runInContext("document.getElementById('topo-inst').value='';setTopoMode('tree')",h.ctx);assert.equal(h.el('topo-tree-view').hidden,false);vm.runInContext("setTopoMode('dot')",h.ctx);}
 vm.runInContext('disconnectGoogle()',h.ctx);assert.equal(h.el('account-email').textContent,'Not signed in');assert.ok(!h.el('sw-rows').innerHTML.includes('core-01'),'Disconnect clears network data');assert.equal(h.el('run-now').hidden,true);
 assert.ok(h.el('dot-canvas').innerHTML.includes('No discovery data'),'Disconnect clears the diagram');

 // Signed in but not on the IT Network Team list: nothing is shown.
 h=harness(ONE,(p)=>p==='/api/v1/me'?{status:403,body:{error:'This account is not on the IT Network Team list for the network dashboard.'}}:team(p));await h.connect();
 assert.ok(h.el('data-note').textContent.includes('IT Network Team list'));assert.equal(h.el('data-label').textContent,'Campus network API · Access denied');
 assert.equal(h.el('run-now').hidden,true);assert.ok(!h.calls.some(c=>c.url.endsWith('/api/v1/snapshot')),'Snapshot never requested when denied');assert.ok(h.el('sw-rows').innerHTML.includes('No data'));

 // Off campus: the API cannot be reached.
 h=harness(ONE,()=>new TypeError('Failed to fetch'));await h.connect();assert.ok(h.el('data-note').textContent.includes('only on the campus network'));
 assert.equal(h.el('cert-help').hidden,false,'Self-signed certificate help shown when the API cannot be reached');assert.equal(h.el('cert-link').href,API+'/api/v1/health');

 // Google token rejected by the API: treated as expiry.
 h=harness(ONE,()=>({status:401,body:{error:'Google authorization is invalid or expired. Connect with Google again.'}}));await h.connect();
 assert.equal(h.el('account-email').textContent,'Not signed in');assert.ok(h.el('data-note').textContent.includes('expired'));

 // API address not configured yet.
 h=harness([],team);await h.connect();assert.ok(h.el('data-note').textContent.includes('campuses in config.js'));assert.equal(h.el('data-label').textContent,'Campus network API · Not configured');

 // Topology tree: one row per switch under a parent, all its links in that row; a lost link to an old parent joins the current row.
 {const base=snapshot.devices[0],dev=(ip,hostname,role)=>({...base,ip,hostname,role,institute:'Engineering'});
  const ln=(a,aPort,b,bPort,status)=>({a,aPort,b,bPort,via:status==='up'?['cdp']:[],both:false,status,uplink:true,downstream:b});
  const snapTree={...snapshot,devices:[base,dev('10.0.1.1','dsw-01','distribution'),dev('10.0.1.2','asw-02','access'),dev('10.0.1.4','asw-04','access')],
   links:[ln('10.0.0.1','Eth1/12','10.0.1.1','Te1/1/3','lost'),ln('10.0.0.1','Eth1/10','10.0.1.1','Te1/1/4','up'),
    ln('10.0.1.1','Gi1/0/11','10.0.1.2','Gi24','lost'),ln('10.0.1.1','Gi1/0/11','10.0.1.2','Gi7','up'),
    ln('10.0.0.1','Eth1/20','10.0.1.4','Gi25','lost'),ln('10.0.1.1','Gi1/0/5','10.0.1.4','Gi26','up')]};
  const t=harness(ONE,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:snapTree}:team(p,m));await t.connect();const topo=t.el('topo').innerHTML,count=s=>topo.split(s).length-1;
  assert.equal(count('data-ip="10.0.1.1"'),1,'dsw-01 has two links to the core but one row');
  assert.equal(count('data-ip="10.0.1.2"'),1,'asw-02 has a lost and a current link on the same parent port but one row');
  assert.equal(count('data-ip="10.0.1.4"'),1,'asw-04 moved from core-01 to dsw-01: one row, under dsw-01');
  assert.ok(topo.indexOf('Gi1/0/11 ⇄ Gi7')<topo.indexOf('Gi1/0/11 ⇄ Gi24')&&topo.includes('link lost'),'Current link first, lost link after it with its badge');
  assert.ok(topo.includes('was on core-01 Eth1/20 ⇄ Gi25'),'A lost link to an old parent names that parent');
  assert.ok(topo.includes('(1 downstream)')&&topo.includes('(2 downstream)'),'Downstream counts switches, not links');}

 // One row per physical switch: other IPs, serials, warning state, replaced switch, old rows without id.
 {const base=snapshot.devices[0],stack={...base,id:'FOC0000AAAA',ip:'10.20.0.5',ips:['10.20.0.5','10.30.0.5'],otherIps:['10.30.0.5'],serials:['FOC0000AAAA','FOC0000BBBB'],serial:'FOC0000AAAA',hostname:'stack-01',mainInRange:true,mainIpChanged:{from:'10.20.0.9',at:'2026-11-04T10:00:00Z'},flags:[],status:'ok'};
  const repl={...base,id:'FOC0000CCCC',ip:'',ips:['10.20.0.7'],otherIps:[],serials:['FOC0000CCCC'],hostname:'old-sw',status:'down',flags:['down'],error:'Not seen since 2026-11-01; its IP 10.20.0.7 now answers as stack-02',downSince:'2026-11-01T00:00:00Z',lastSeenOk:'2026-11-01T00:00:00Z',neighbors:[],commands:[],neighborIssues:[]};
  const old={...base,ip:'10.0.7.7',hostname:'legacy-sw',flags:[],status:'ok'};delete old.id;
  const snapIdent={...snapshot,summary:{...snapshot.summary,switches:3,down:1},devices:[stack,repl,old],links:[],problemPorts:[],findings:[{severity:'critical',type:'down',ip:'',hostname:'old-sw',message:'old-sw is down'}]};
  let cur=snapIdent,bump=0;const rt={checkedAt:'2026-11-05T03:00:00Z',results:{'10.20.0.5':{up:true,since:'2026-11-01T00:00:00Z',latencyMs:1,misses:0},'10.30.0.5':{up:true,since:'2026-11-01T00:00:00Z',latencyMs:1,misses:0}}};
  const stt={run:{state:'idle',lastSuccessAt:snapshot.generatedAt},running:false,reachabilityAt:rt.checkedAt,refresh:{},refreshing:false};
  const reload=async()=>{rt.checkedAt='2026-11-05T03:0'+(++bump)+':00Z';stt.reachabilityAt=rt.checkedAt;await vm.runInContext('loadAll(true)',g.ctx)};
  const rr=(p,m)=>p==='/api/v1/me'?{status:200,body:{email:'net@somaiya.edu',canRun:true,apiVersion:4}}:p==='/api/v1/status'?{status:200,body:{...stt}}:p==='/api/v1/snapshot'?{status:200,body:cur}:p==='/api/v1/reachability'?{status:200,body:rt}:p==='/api/v1/forget'&&m==='POST'?{status:202,body:{started:true}}:team(p,m);
  const g=harness(ONE,rr);await g.connect();const rows=g.el('sw-rows').innerHTML;
  assert.ok(rows.includes('10.20.0.5 +1')&&rows.includes('title="Also on 10.30.0.5"'),'Main IP with +N and the others in the title');
  assert.ok(rows.includes('data-id="FOC0000AAAA"')&&rows.includes('data-id="FOC0000CCCC"')&&rows.includes('data-ip="10.0.7.7"'),'Rows carry data-id, old rows fall back to ip');
  vm.runInContext("document.getElementById('sw-search').value='10.30.0.5';renderSwitches()",g.ctx);assert.ok(g.el('sw-count').textContent.startsWith('1 of 3')&&g.el('sw-rows').innerHTML.includes('stack-01'),'Search by the other IP');
  vm.runInContext("document.getElementById('sw-search').value='foc0000bbbb';renderSwitches()",g.ctx);assert.ok(g.el('sw-count').textContent.startsWith('1 of 3'),'Search by the second serial');
  vm.runInContext("document.getElementById('sw-search').value='';renderSwitches()",g.ctx);
  vm.runInContext("openDevice('FOC0000AAAA')",g.ctx);{const b=g.el('detail-body').innerHTML;assert.equal(g.el('details').open,true);
   assert.ok(b.includes('10.20.0.5 (main, management range)')&&b.includes('<b>Also on</b><span>10.30.0.5')&&b.includes('FOC0000AAAA, FOC0000BBBB (stack of 2)')&&b.includes('<b>Main IP changed</b><span>from 10.20.0.9'),b);}
  stack.mainInRange=false;cur={...snapIdent};await vm.runInContext('loadAll()',g.ctx);vm.runInContext("openDevice('10.30.0.5')",g.ctx);assert.ok(g.el('detail-title').textContent==='stack-01'&&!g.el('detail-body').innerHTML.includes('management range'),'Opens by any of its IPs; no range text unless the device says so');
  stack.mainInRange=true;
  vm.runInContext("openDevice('10.0.7.7')",g.ctx);assert.equal(g.el('detail-title').textContent,'legacy-sw','Old rows without id still open');
  vm.runInContext("openDevice('FOC0000CCCC')",g.ctx);assert.equal(g.el('detail-title').textContent,'old-sw');assert.ok(g.el('detail-body').innerHTML.includes('Down'));assert.equal(g.el('remove-switch').hidden,false,'Replaced row can be removed');
  assert.equal(g.el('refresh-switch').hidden,true,'Nothing to refresh without a main IP');
  g.ctx.window.confirm=()=>true;await vm.runInContext('removeSwitch()',g.ctx);assert.equal(g.calls.filter(c=>c.url===API+'/api/v1/forget').pop().body,'{"id":"FOC0000CCCC"}','Replaced row posts id');
  vm.runInContext("openDevice('10.0.7.7')",g.ctx);
  vm.runInContext("renderSwitches();renderTopology();renderFindings()",g.ctx);
  assert.ok(g.el('find-list').innerHTML.includes('old-sw is down'),'A finding without an IP renders');
  assert.ok(g.el('stats').innerHTML.includes('SWITCHES')&&g.el('stats').innerHTML.includes('<strong>3</strong>'),'Switch counts per row');
  // A normal switch posts {ip}.
  const norm={...stack,status:'down',flags:['down'],downSince:'2026-11-05T01:00:00Z'};cur={...snapIdent,devices:[norm,repl,old]};rt.results['10.20.0.5']={up:false,since:'2026-11-05T01:00:00Z',latencyMs:null,misses:3};rt.results['10.30.0.5']={up:false,since:'2026-11-05T01:00:00Z',latencyMs:null,misses:3};
  await reload();vm.runInContext("openDevice('FOC0000AAAA')",g.ctx);await vm.runInContext('removeSwitch()',g.ctx);assert.equal(g.calls.filter(c=>c.url===API+'/api/v1/forget').pop().body,'{"ip":"10.20.0.5"}','Normal switch posts ip');
  // Warning: main not answering (2 misses) while another IP is up.
  cur={...snapIdent,devices:[stack,repl,old]};rt.results['10.20.0.5']={up:false,since:'2026-11-05T01:00:00Z',latencyMs:null,misses:1};rt.results['10.30.0.5']={up:true,since:'2026-11-01T00:00:00Z',latencyMs:1,misses:0};
  await reload();
  assert.equal(vm.runInContext("stateOf(snap.devices[0])",g.ctx),'warning','Live main down, other IP up: warning');
  assert.ok(g.el('sw-rows').innerHTML.includes('Up · warning'),'Badge text');
  assert.ok(g.el('stats').innerHTML.includes('1 answering only on another IP'),'Overview counts warning rows');
  vm.runInContext("openDevice('FOC0000AAAA')",g.ctx);assert.equal(g.el('remove-switch').hidden,true,'No Remove on a warning row');
  assert.ok(g.el('stats').innerHTML.includes('UNREACHABLE NOW</span><strong>0</strong>'),'A warning switch is not counted as unreachable');
  assert.ok(g.el('detail-body').innerHTML.includes('<b>Warning</b><span>Main IP 10.20.0.5 not answering; answers on 10.30.0.5</span>'),'Live warning text in the dialog');
  const stState=()=>vm.runInContext("stateOf(snap.devices[0])",g.ctx);
  // A snapshot Down row whose other IP answers live is a warning too, and cannot be removed.
  cur={...snapIdent,devices:[{...stack,status:'down',flags:['down']},repl,old]};await reload();assert.equal(stState(),'warning','Down in the snapshot, other IP answers: warning');
  vm.runInContext("openDevice('FOC0000AAAA')",g.ctx);assert.equal(g.el('remove-switch').hidden,true,'No Remove while another IP answers');
  const wsnap={...stack,status:'warning',flags:['warning'],ipWarning:'Main IP 10.20.0.5 did not answer; read on 10.30.0.5',error:'Main IP 10.20.0.5 is not answering; 10.30.0.5 is'};cur={...snapIdent,devices:[wsnap,repl,old]};delete rt.results['10.20.0.5'];delete rt.results['10.30.0.5'];
  await reload();assert.equal(stState(),'warning','Snapshot warning, no live data');
  vm.runInContext("openDevice('FOC0000AAAA')",g.ctx);assert.ok(g.el('detail-body').innerHTML.includes('<b>Warning</b><span>Main IP 10.20.0.5 did not answer; read on 10.30.0.5</span>'),'ipWarning shown in the dialog');
  assert.equal(g.el('remove-switch').hidden,true);
  rt.results['10.20.0.5']={up:false,since:'2026-11-05T04:00:00Z',latencyMs:null,misses:1};rt.results['10.30.0.5']={up:false,since:'2026-11-05T04:00:00Z',latencyMs:null,misses:1};await reload();assert.equal(stState(),'not-answering','Every IP silent: follows the main IP misses');
  rt.results['10.20.0.5'].misses=2;await reload();assert.equal(stState(),'down');
  rt.results['10.20.0.5']={up:true,since:'2026-11-05T04:00:00Z',latencyMs:1,misses:0};await reload();assert.equal(stState(),'answering','Main answers again: answering, read at the next full run');
  assert.ok(g.el('sw-rows').innerHTML.includes('Answering again')&&!g.el('sw-rows').innerHTML.includes('Needs attention'));
  assert.ok(vm.runInContext("FLAG_TEXT.warning",g.ctx)==='Main IP not answering');
  // Discovery: skipped other IPs are not failures.
  vm.runInContext("progress={startedAt:'a',finishedAt:'b',phase:'done',items:[{ip:'10.30.0.5',kind:'switch',hostname:'',state:'skipped',error:'Other IP of stack-01; re-checked daily',seconds:null,source:'x',at:'2026-11-05T02:21:00Z'}]};renderProgress()",g.ctx);
  assert.ok(g.el('progress-rows').innerHTML.includes('Skipped (other IP)')&&g.el('progress-summary').textContent.includes('1 skipped')&&g.el('progress-summary').textContent.includes('0 SSH failed'),g.el('progress-summary').textContent);
  // Sorting key with an empty IP.
  assert.equal(vm.runInContext("ipKey({ip:''})",g.ctx),'','Empty IP sorts first');assert.equal(vm.runInContext("ipKey({ip:'10.2.3.4'})",g.ctx),'010.002.003.004');}

 // ---------- several network servers (invented: AAA North, BBB South) ----------
 const NORTH='https://north.test:8443',SOUTH='https://south.test:8443',TWO=[{code:'AAA',name:'North',network:NORTH},{code:'BBB',name:'South',network:SOUTH}];
 const southSnap={...snapshot,institutes:snapshot.institutes.map(i=>({...i})),devices:snapshot.devices.map((d,i)=>({...d,hostname:i?'south-sw-'+i:'south-core'}))};
 const campusRoutes=(p,m,a,b)=>b===SOUTH&&p==='/api/v1/snapshot'?{status:200,body:southSnap}:team(p,m);
 const until=async()=>{for(let i=0;i<8;i++)await new Promise(ok=>setImmediate(ok))};
 // One server: no selector, and it is the one that is called. A blank address is not offered; campuses on one server are one choice.
 for(const campuses of [ONE,[TWO[0],{code:'BBB',name:'South',network:''}],[TWO[0],{...TWO[1],network:NORTH}]]){
  const x=harness(campuses,team);await x.connect();assert.equal(x.el('campus-pick').hidden,true);assert.ok(x.calls.find(c=>c.url.includes('/api/v1/')).url.startsWith(campuses[0].network+'/api/v1/me'));}
 {const x=harness([{...TWO[0],network:''},TWO[1]],campusRoutes);await x.connect();assert.ok(x.calls.filter(c=>c.url.includes('/api/v1/')).every(c=>c.url.startsWith(SOUTH)),'The first campus with an address is the start');
  const three=harness([...TWO,{code:'CCC',name:'East <b>',network:SOUTH}],campusRoutes);await three.connect();assert.ok(three.el('campus-select').innerHTML.includes('>South + East &lt;b&gt;<'),'A server is listed by its campuses, escaped');}
 // Two servers: one at a time.
 {const x=harness(TWO,campusRoutes);await x.connect();assert.equal(x.el('campus-pick').hidden,false);assert.ok(/North.*South/.test(x.el('campus-select').innerHTML)&&!x.el('campus-select').innerHTML.includes('All'));
  assert.ok(x.calls.filter(c=>c.url.includes('/api/v1/')).every(c=>c.url.startsWith(NORTH)),'The first campus first');assert.ok(x.el('sw-rows').innerHTML.includes('core-01'));
  vm.runInContext("openDevice('10.0.1.1')",x.ctx);for(const id of ['sw-inst','topo-inst','port-inst','nb-inst','clk-inst','ap-inst','up-inst'])x.el(id).value='Engineering';
  const before=x.calls.length;x.choose(1);
  assert.ok(!x.el('sw-rows').innerHTML.includes('core-01'),'The first campus is gone at once');assert.equal(x.el('details').open,false);for(const id of ['sw-inst','topo-inst','port-inst','nb-inst','clk-inst','ap-inst','up-inst'])assert.equal(x.el(id).value,'',id+' reset');
  await until();assert.ok(x.calls.length>before&&x.calls.slice(before).every(c=>c.url.startsWith(SOUTH)),'Every later call goes to the second server');
  assert.ok(x.el('sw-rows').innerHTML.includes('south-core')&&!x.el('sw-rows').innerHTML.includes('>core-01<'));assert.equal(x.el('api-base').textContent,SOUTH);
  await vm.runInContext('runNow()',x.ctx);assert.deepEqual(x.calls.filter(c=>c.method==='POST').map(c=>c.url),[SOUTH+'/api/v1/run']);}
 {const evil='<img src=x>',x=harness(TWO,(p,m,a,b)=>p==='/api/v1/snapshot'?{status:200,body:{...snapshot,institutes:[{...snapshot.institutes[0],switches:evil,aps:evil}]}}:team(p,m));await x.connect();assert.ok(!x.el('inst-rows').innerHTML.includes('<img'),'Counts from a server are escaped too');}
 // Switching while a load runs: the late answer (or late failure) of the first server changes nothing.
 for(const late of ['answer','error','expired']){
  let hold=null;const x=harness(TWO,async(p,m,a,b)=>{if(b===NORTH&&p==='/api/v1/snapshot'&&hold){await hold.wait;if(late==='error')return new TypeError('Failed to fetch');if(late==='expired')return {status:401,body:{error:'expired'}}}return campusRoutes(p,m,a,b)});await x.connect();
  hold={};hold.wait=new Promise(ok=>hold.go=ok);const first=vm.runInContext('loadAll(true)',x.ctx);await until();assert.equal(x.el('refresh').disabled,true);
  x.choose(1);await until();assert.ok(x.el('sw-rows').innerHTML.includes('south-core'));assert.equal(x.el('refresh').disabled,false,'The new load is finished');
  const calls=x.calls.length;hold.go();await first;await until();
  assert.ok(x.el('sw-rows').innerHTML.includes('south-core'),late+': the second campus stays');assert.equal(x.el('refresh').disabled,false);assert.equal(x.calls.length,calls,late+': the old load asks nothing more');
  assert.ok(!x.el('data-note').classList.contains('error-note'),late+': no error on the wrong campus');assert.equal(x.el('account-email').textContent,'net@somaiya.edu');}
 // A switch refresh, a removal or a run that answers after the campus changed: nothing of it shows on the new campus.
 for(const [path,start] of [['refresh','refreshSwitch()'],['forget','removeSwitch()'],['run','runNow()']])for(const fail of [false,true]){
  let go;const wait=new Promise(ok=>go=ok);const x=harness(TWO,async(p,m,a,b)=>{if(m==='POST'){await wait;return fail?{status:500,body:{error:'north failed'}}:{status:202,body:{started:true}}}return campusRoutes(p,m,a,b)},{window:{confirm:()=>true}});await x.connect();
  vm.runInContext("me.apiVersion=6;openDevice('10.0.0.1');removable=()=>true",x.ctx);const job=vm.runInContext(start,x.ctx);await until();assert.ok(x.calls.some(c=>c.method==='POST'&&c.url===NORTH+'/api/v1/'+path));
  x.choose(1);await until();assert.equal(vm.runInContext('refreshPending||removePending',x.ctx),false,path+': not pending on the new campus');
  const calls=x.calls.length,before=x.el('toast').textContent;go();await job;await until();assert.equal(x.el('toast').textContent,before,path+': no message on the wrong campus');assert.equal(x.calls.length,calls);assert.equal(vm.runInContext('view',x.ctx),'overview');}
 // The first server answers late while the second is still loading: it does not end that load.
 {const gate=()=>{const g={};g.wait=new Promise(ok=>g.go=ok);return g},n=gate(),s=gate();let on=false;
  const x=harness(TWO,async(p,m,a,b)=>{if(on&&p==='/api/v1/snapshot')await (b===NORTH?n:s).wait;return campusRoutes(p,m,a,b)});await x.connect();on=true;
  const first=vm.runInContext('loadAll(true)',x.ctx);await until();x.choose(1);await until();n.go();await first;await until();
  assert.equal(x.el('refresh').disabled,true,'Still loading the second campus');assert.ok(!x.el('sw-rows').innerHTML.includes('core-01'));s.go();await until();assert.equal(x.el('refresh').disabled,false);assert.ok(x.el('sw-rows').innerHTML.includes('south-core'));}

 // Switch terminal: the Terminal button and the terminal box in the switch window. NetmonTerminal is a fake here,
 // and the libraries "load" when the page adds them to <head>.
 {const TOKEN='2026-12-22-2',REFUSED='The dashboard cannot log in to this switch. Use Reconnect first.',termMe={email:'net@somaiya.edu',canRun:true,canTerminal:true,apiVersion:5};
  const settle=async()=>{for(let i=0;i<8;i++)await new Promise(r=>setImmediate(r))};
  // One session per screen; opening again closes the old one inside open(), as terminal.js does.
  const fakeTerminal=()=>{const t={sessions:[],screens:new Map()};
   t.lib={open(o){const prev=t.screens.get(o.screen);if(prev?.active)prev.close();
    let st={phase:'connecting',user:'',ip:o.ip,message:'',warning:'',notice:''};
    const s={opts:o,active:true,closes:0,closedWith:null,signed:0,fits:0,focused:0,
     set(ch){st={...st,...ch};if(st.phase==='ended'){s.active=false;st.warning=''}o.onState({...st})},
     close(){s.closes++;if(s.closedWith===null)s.closedWith=o.token();if(s.active)s.set({phase:'ended',message:'Disconnected.'})},
     signedIn(){s.signed++},focus(){s.focused++},fit(){s.fits++}};
    t.screens.set(o.screen,s);t.sessions.push(s);o.onState({...st});return s}};
   return t};
  // The shared hub session: subscribe gets every change, as in shared/session.js.
  const fakeSession=()=>{const s={fn:null,subscribe(fn){s.fn=fn},set(v){s.fn?.({...v,reason:''})},clear(reason){s.fn?.({accessToken:'',expiresAt:0,email:'',reason})},lastAccount(){return 'net@somaiya.edu'},forget(){}};return s};
  const make=async(meBody=termMe,routes=team,campuses=ONE)=>{const ft=fakeTerminal(),ss=fakeSession(),fail={on:false};
   const h=harness(campuses,(p,m,a,b)=>p==='/api/v1/me'?{status:200,body:meBody}:routes(p,m,a,b),{window:{SomaiyaSession:ss},head(n,win){setImmediate(()=>{if(fail.on){n.onerror?.();return}const src=n.src||n.href||'';
    if(src.includes('vendor/xterm/xterm.js'))win.Terminal=function Terminal(){};if(src.includes('vendor/xterm/addon-fit.js'))win.FitAddon={FitAddon:function FitAddon(){}};if(src.startsWith('terminal.js'))win.NetmonTerminal=ft.lib;n.onload?.()})}});
   await h.connect();return {h,ft,ss,fail,run:c=>vm.runInContext(c,h.ctx)}};
  const click=(h,id)=>h.el(id).listeners.click({target:h.el(id)});
  // The box sits between the progress bar and the details, with the exact text under the screen and no "recorded" wording.
  {const at=id=>html.indexOf(`id="${id}"`);
   assert.ok(at('refresh-bar')>0&&at('refresh-bar')<at('term-box')&&at('term-box')<at('detail-body'),'The terminal box sits between the progress bar and the details');
   for(const id of ['term-status','term-end','term-screen','term-note','term-stay','term-again','term-msg'])assert.ok(at(id)>at('term-box')&&at(id)<at('detail-body'),id+' is inside the terminal box');
   assert.ok(at('open-terminal')>at('detail-title')&&at('open-terminal')<at('refresh-switch'),'Terminal sits in the window header, before Refresh switch');
   assert.ok(/id="term-note"[^>]*>Closes after 5 minutes without typing\.</.test(html),'Text under the screen');
   assert.ok(/id="open-terminal"[^>]*>Terminal</.test(html)&&/id="term-end"[^>]*>Disconnect</.test(html)&&/id="term-stay"[^>]*>Stay signed in</.test(html)&&/id="term-again"[^>]*>Reconnect</.test(html),'Button labels');
   assert.ok(!/record/i.test(html.slice(at('term-box'),at('detail-body'))),'Nothing says commands are recorded');
   assert.ok(!/\$\('term-[a-z]+'\)\.innerHTML/.test(script),'Terminal texts never go in as HTML');}
  // The button: only for users the server allows (canTerminal) on an API that has the terminal (apiVersion 5).
  for(const [meBody,why] of [[{email:'net@somaiya.edu',canRun:true,apiVersion:4},'an older API without canTerminal'],[{...termMe,apiVersion:4},'apiVersion below 5'],[{...termMe,canTerminal:false},'canTerminal false'],[{email:'net@somaiya.edu',canRun:true,apiVersion:5},'no canTerminal field']]){
   const {h,run}=await make(meBody);run("openDevice('10.0.1.1')");assert.equal(h.el('open-terminal').hidden,true,'No Terminal button: '+why);}
  {const {h,run}=await make();run("openDevice('10.0.1.1')");
   assert.equal(h.el('open-terminal').hidden,false,'Terminal shown to a permitted user');assert.equal(h.el('open-terminal').disabled,false);assert.notEqual(h.el('open-terminal').title,REFUSED);
   assert.equal(h.el('term-box').hidden,true,'No terminal box until Terminal is selected');
   run("snap={...snap,devices:snap.devices.map(d=>d.ip==='10.0.1.3'?{...d,credentialSet:'set1'}:d)}");// SSH failed at the last read, with a set remembered from earlier
   for(const ip of ['10.0.0.1','10.0.1.3']){run(`openDevice('${ip}')`);assert.equal(h.el('open-terminal').hidden,false);assert.equal(h.el('open-terminal').disabled,true,ip+': disabled (no saved login set, or not read OK)');assert.equal(h.el('open-terminal').title,REFUSED)}
   await run('openTerminal()');await settle();assert.equal(h.appended.length,0,'A switch the dashboard cannot log in to opens nothing');}
  // Open, show, type-side callbacks, refresh, Close, another switch, Disconnect, Reconnect, leaving the page.
  {let cur=snapshot;const {h,ft,run}=await make(termMe,(p,m)=>p==='/api/v1/snapshot'?{status:200,body:cur}:team(p,m));const el=h.el;
   run("openDevice('10.0.1.1')");assert.equal(h.appended.length,0,'Nothing is loaded before the first Terminal click');
   click(h,'open-terminal');assert.equal(el('term-box').hidden,false,'The box shows at once');assert.ok(el('details').classList.contains('term-on'),'The window is wider while the terminal shows');
   assert.equal(el('term-status').textContent,'Loading the terminal…');
   await settle();
   assert.deepEqual(h.appended.map(n=>n.src||n.href),['../vendor/xterm/xterm.css?v='+TOKEN,'../vendor/xterm/xterm.js?v='+TOKEN,'../vendor/xterm/addon-fit.js?v='+TOKEN,'terminal.js?v='+TOKEN],'xterm.css, xterm.js, the fit add-on and terminal.js load on the first click, with the release token');
   assert.equal(ft.sessions.length,1);const s=ft.sessions[0],o=s.opts;
   assert.equal(o.ip,'10.0.1.1');assert.equal(o.base,API);assert.equal(o.screen,el('term-screen'));assert.equal(o.token(),'fixture-token');assert.ok(Math.abs(o.expiresAt()-(Date.now()+3600000))<5000,'expiresAt is the sign-in expiry');
   assert.equal(o.libs.Terminal,h.window.Terminal);assert.equal(o.libs.FitAddon,h.window.FitAddon);assert.equal(s.focused,1,'The screen gets the focus');
   assert.equal(el('term-status').textContent,'Connecting to 10.0.1.1…');assert.equal(el('term-end').hidden,false,'Disconnect while connecting');assert.equal(el('term-again').hidden,true);assert.equal(el('term-stay').hidden,true);
   // Server and page texts go in as text only.
   s.set({phase:'open',user:'user-<b>two</b>',ip:'10.0.1.6',message:'<img src=x onerror=alert(1)> expired',notice:''});
   assert.ok(el('term-status').textContent.startsWith('Connected to 10.0.1.6 as user-<b>two</b> · 00:00:0'),el('term-status').textContent);
   assert.ok(el('term-msg').textContent.includes('<img src=x onerror=alert(1)> expired'));assert.equal(el('term-msg').hidden,false);
   s.set({message:'',notice:'Wait until connected.'});assert.equal(el('term-msg').textContent,'Wait until connected.','The notice is shown');
   s.set({notice:''});assert.equal(el('term-msg').hidden,true,'No message line when there is nothing to say');
   for(const id of ['term-status','term-msg','term-note','term-screen'])assert.equal(el(id).innerHTML,'',id+' never gets HTML');
   s.set({warning:'idle'});assert.ok(el('term-msg').textContent.includes('1 minute'),'Idle warning');assert.equal(el('term-stay').hidden,true);
   s.set({warning:'sign-in'});assert.equal(el('term-stay').hidden,false,'Stay signed in shows with the sign-in warning');assert.ok(el('term-msg').textContent.includes('Google sign-in'));
   s.set({warning:''});assert.equal(el('term-stay').hidden,true);
   // A paste of more than one line: the lines are shown, and only yes sends them.
   let asked='';h.window.confirm=q=>{asked=q;return false};assert.equal(await o.confirmPaste(['show vlan','show int status']),false);assert.ok(asked.includes('show vlan\nshow int status'),asked);
   h.window.confirm=()=>true;assert.equal(await o.confirmPaste(['a','b']),true);
   // Terminal again while it runs: the focus, no second session.
   click(h,'open-terminal');await settle();assert.equal(ft.sessions.length,1);assert.equal(s.focused,2);
   // Resize fits the screen; Esc is blocked; a click outside does nothing; if the browser closes the window anyway, it comes back.
   h.winListeners.resize.forEach(f=>f());assert.equal(s.fits,1,'Resize fits the terminal');
   let prevented=false;el('details').listeners.cancel({preventDefault(){prevented=true}});assert.equal(prevented,true,'Esc does not close the window');
   el('details').listeners.click({target:el('details')});assert.equal(el('details').open,true,'A click outside does nothing while the terminal runs');
   el('details').open=false;el('details').listeners.close();assert.equal(el('details').open,true,'The window stays open while the terminal runs');assert.equal(s.active,true);
   // The background refresh updates the details only: the window, the box and the session stay, even when the switch drops out.
   cur={...snapshot,devices:snapshot.devices.map(d=>d.ip==='10.0.1.1'?{...d,model:'C9300-48P-NEW'}:d)};await run('loadAll(true)');
   assert.ok(el('detail-body').innerHTML.includes('C9300-48P-NEW'),'The details are updated');assert.equal(el('details').open,true);assert.equal(el('term-box').hidden,false);assert.equal(s.active,true);assert.equal(s.closes,0);assert.equal(ft.sessions.length,1);
   cur={...snapshot,devices:snapshot.devices.filter(d=>d.ip!=='10.0.1.1')};await run('loadAll(true)');
   assert.equal(el('details').open,true,'The window stays open when the switch drops out of the data');assert.equal(s.active,true);assert.equal(el('term-box').hidden,false);assert.equal(s.closes,0);
   cur=snapshot;await run('loadAll(true)');
   // Close asks first; No keeps everything. Opening another switch from inside the window asks too.
   let q='';h.window.confirm=x=>{q=x;return false};click(h,'close-details');
   assert.equal(q,'Close the terminal on dsw-<img src=x onerror=alert(1)>?');assert.equal(el('details').open,true);assert.equal(s.active,true);
   q='';run("openDevice('10.0.0.1')");assert.equal(q,'Close the terminal on dsw-<img src=x onerror=alert(1)>?','Another switch asks first');assert.equal(el('detail-title').textContent,'dsw-<img src=x onerror=alert(1)>','No: the window stays on this switch');assert.equal(s.active,true);
   h.window.confirm=x=>{q=x;return true};run("openDevice('10.0.0.1')");
   assert.equal(s.closes,1);assert.equal(s.active,false);assert.equal(el('detail-title').textContent,'core-01');assert.equal(el('term-box').hidden,true,'Another switch: the box goes');assert.ok(!el('details').classList.contains('term-on'),'and the window is narrow again');
   // Disconnect ends the session; the text stays, with Reconnect. Reconnect opens a new session in the same screen; the libraries load once.
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s2=ft.sessions[1];assert.equal(h.appended.length,4,'The libraries load once');
   s2.set({phase:'open',user:'user-two',ip:'10.0.1.1'});click(h,'term-end');
   assert.equal(s2.closes,1);assert.equal(s2.active,false);assert.equal(el('term-box').hidden,false,'The text stays');assert.equal(el('term-msg').textContent,'Disconnected.');
   assert.equal(el('term-again').hidden,false);assert.equal(el('term-again').disabled,false);assert.equal(el('term-end').hidden,true);
   prevented=false;el('details').listeners.cancel({preventDefault(){prevented=true}});assert.equal(prevented,false,'Esc closes the window again once the session ended');
   click(h,'term-again');await settle();const s3=ft.sessions[2];assert.ok(s3&&s3.opts.screen===el('term-screen'),'Reconnect: a new session in the same screen');assert.equal(h.appended.length,4);
   s2.opts.onState({phase:'ended',user:'',ip:'10.0.1.1',message:'late text from the old session',warning:'',notice:''});assert.ok(!el('term-msg').textContent.includes('late text'),'The old session no longer writes to the box');
   // Leaving the page closes the session.
   h.winListeners.pagehide.forEach(f=>f({persisted:false}));assert.equal(s3.closes,1,'Leaving the page closes the session');
   // Once it has ended: a click outside closes the window, and the box goes with it; Close does not ask.
   el('details').listeners.click({target:el('details')});assert.equal(el('details').open,false);assert.equal(el('term-box').hidden,true);
   run("openDevice('10.0.1.1')");q='';click(h,'close-details');assert.equal(q,'','No question without a session');assert.equal(el('details').open,false);}
  // The same switch under a new key (it gains an id between snapshots): the refresh asks nothing, now or on later polls.
  // A window the browser cannot show again ends the session; one shown again gives the focus back to the screen.
  // Access refused (403) on a refresh: the terminal closes before the data is cleared.
  {let cur=snapshot,deny=false;const {h,ft,run}=await make(termMe,(p,m)=>deny&&p==='/api/v1/status'?{status:403,body:{error:'This account is not on the IT Network Team list for the network dashboard.'}}:p==='/api/v1/snapshot'?{status:200,body:cur}:team(p,m));const el=h.el;
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s=ft.sessions[0];
   let q='';h.window.confirm=x=>{q=x;return false};
   cur={...snapshot,devices:snapshot.devices.map(d=>d.ip==='10.0.1.1'?{...d,id:'FOC0000DDDD'}:d)};await run('loadAll(true)');
   assert.equal(q,'','A new id for the same switch asks nothing');assert.equal(s.active,true);assert.equal(s.closes,0);assert.equal(el('details').open,true);assert.equal(el('term-box').hidden,false);
   cur={...cur};await run('loadAll(true)');assert.equal(q,'','Nor on the next poll');assert.equal(s.active,true);
   assert.equal(el('term-again').disabled,false,'Reconnect still finds the switch');
   el('details').open=false;const focused=s.focused;el('details').listeners.close();assert.equal(el('details').open,true);assert.equal(s.focused,focused+1,'The screen gets the focus back');
   el('details').open=false;el('details').showModal=()=>{throw Error('InvalidStateError')};el('details').listeners.close();
   assert.equal(s.closes,1,'A window that cannot be shown again ends the session');assert.equal(el('term-box').hidden,true);
   delete el('details').showModal;el('details').showModal=function(){this.open=true};
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s2=ft.sessions[1];assert.equal(s2.active,true);
   deny=true;await run('loadAll()');assert.equal(s2.closes,1,'403: the terminal closes');assert.equal(s2.closedWith,'fixture-token');assert.equal(el('term-box').hidden,true);assert.ok(el('data-note').textContent.includes('IT Network Team list'));}
  // Closing the window while the libraries load opens nothing. A failed load says so and Reconnect tries again.
  {const {h,ft,run}=await make();run("openDevice('10.0.1.1')");click(h,'open-terminal');click(h,'close-details');await settle();assert.equal(ft.sessions.length,0,'Closed while loading: no session');assert.equal(h.el('term-box').hidden,true);}
  {const {h,ft,fail,run}=await make();run("openDevice('10.0.1.1')");fail.on=true;click(h,'open-terminal');await settle();
   assert.ok(h.el('term-msg').textContent.includes('could not load'),h.el('term-msg').textContent);assert.equal(h.el('term-again').hidden,false);assert.equal(ft.sessions.length,0);
   fail.on=false;const n=h.appended.length;click(h,'term-again');await settle();assert.ok(h.appended.length>n,'Loaded again after a failure');assert.equal(ft.sessions.length,1);}
  // A renewed sign-in for the same account (another tab, or Stay signed in): new token, same window, data and session.
  {const {h,ft,ss,run}=await make();const el=h.el;
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s=ft.sessions[0];s.set({phase:'open',user:'user-two',ip:'10.0.1.1'});
   ss.fn({accessToken:'tab-two-token',expiresAt:Date.now()+3600000,email:'net@somaiya.edu'});
   assert.equal(s.opts.token(),'tab-two-token','The terminal uses the renewed token');assert.equal(s.signed,1,'The session is told');assert.equal(s.active,true);assert.equal(el('details').open,true);
   assert.ok(el('sw-rows').innerHTML.includes('core-01'),'The data stays');assert.equal(el('account-email').textContent,'net@somaiya.edu');
   s.set({warning:'sign-in'});click(h,'term-stay');assert.deepEqual({...h.tokenRequests.at(-1)},{prompt:'',login_hint:'net@somaiya.edu'},'Stay signed in renews the remembered account');
   await h.answer('renewed-token');await settle();
   assert.equal(s.opts.token(),'renewed-token');assert.equal(s.signed,2);assert.equal(s.active,true);assert.equal(el('details').open,true);assert.ok(el('sw-rows').innerHTML.includes('core-01'));assert.equal(el('term-box').hidden,false);
   // The identity check fails during a renewal: the old sign-in stays in use while it is valid.
   h.setUser(new TypeError('Failed to fetch'));run('connectGoogle(false)');await h.answer('unconfirmed-token');await settle();
   assert.equal(s.opts.token(),'renewed-token','The old token stays in use');assert.equal(el('account-email').textContent,'net@somaiya.edu');assert.equal(s.active,true);assert.equal(s.closes,0);assert.equal(el('details').open,true);
   assert.ok(el('toast').textContent.includes('stays in use'),el('toast').textContent);
   // A renewal that answers with another account closes the terminal first (with the old token), then changes account.
   h.setUser('other@somaiya.edu');run('connectGoogle(false)');await h.answer('other-token');await settle();
   assert.equal(s.closes,1);assert.equal(s.closedWith,'renewed-token','Closed before the token changed');assert.equal(el('details').open,false);assert.equal(el('term-box').hidden,true);assert.equal(el('account-email').textContent,'other@somaiya.edu');}
  // Another campus while a terminal runs: asked first. No keeps the server and the terminal; Yes closes it on its own server, then changes.
  {const {h,ft,run}=await make(termMe,campusRoutes,TWO);const el=h.el;let asked='',yes=false;h.window.confirm=t=>{asked=t;return yes};
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s=ft.sessions[0];assert.equal(s.opts.base,NORTH,'The terminal opens on the server on screen');s.set({phase:'open',user:'u',ip:'10.0.1.1'});
   const calls=h.calls.length;h.choose(1);await settle();
   assert.ok(asked.startsWith('Close the terminal on '),asked);assert.equal(s.active,true);assert.equal(s.closes,0);assert.equal(el('campus-select').value,'0','The choice goes back');assert.equal(el('details').open,true);assert.equal(h.calls.length,calls);assert.ok(el('sw-rows').innerHTML.includes('core-01'));
   yes=true;h.choose(1);await settle();assert.equal(s.closes,1);assert.equal(s.closedWith,'fixture-token');assert.equal(el('details').open,false);assert.equal(el('term-box').hidden,true);assert.ok(el('sw-rows').innerHTML.includes('south-core'));
   run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();assert.equal(ft.sessions[1].opts.base,SOUTH);}
  // Another account, a sign-out, an expiry or Disconnect: the terminal closes first, then the page does what it did before.
  for(const [why,act] of [['another account in another tab',(ss)=>ss.fn({accessToken:'x-token',expiresAt:Date.now()+3600000,email:'other@somaiya.edu'})],['signed out in another tab',(ss)=>ss.fn({accessToken:'',expiresAt:0,email:'',reason:'Disconnected across all dashboards.'})],['expiry',(ss,run)=>run('expire()')],['Disconnect all',(ss,run)=>run('disconnectGoogle()')],['Disconnect all without the shared session',(ss,run,h)=>{delete h.window.SomaiyaSession;run('disconnectGoogle()')}]]){
   const {h,ft,ss,run}=await make();run("openDevice('10.0.1.1')");click(h,'open-terminal');await settle();const s=ft.sessions[0];
   act(ss,run,h);assert.equal(s.closes,1,why+': the terminal closes');assert.equal(s.closedWith,'fixture-token',why+': closed before the sign-in changed');assert.equal(h.el('term-box').hidden,true);assert.equal(h.el('details').open,false,why+': then the window closes');}}

 // ---------- off-campus copy: a private Google Sheet, read only when the campus server cannot be reached ----------
 {const WITH=[{...ONE[0],networkCopy:'made-up-copy-id'}],ago=min=>new Date(Date.now()-min*60000).toISOString(),lost=()=>new TypeError('Failed to fetch');
  const upCopy={checkedAt:'2026-11-05T03:20:00Z',limits:{},ports:[],switches:[]},copySnap={...snapshot,devices:snapshot.devices.map((d,i)=>i?d:{...d,hostname:'copy-core'})},files={latest:copySnap,reachability:{...reach,checkedAt:ago(3)},uplinks:upCopy};
  // on: the campus server answers; sheet: what Google gives.
  const make=async(o={},campuses=WITH,routes=team)=>{const s={on:false,sheet:packed(files),...o};s.h=harness(campuses,(p,m,a,b)=>s.on?routes(p,m,a,b):lost(),{sheet:id=>typeof s.sheet==='function'?s.sheet(id):s.sheet});
   s.el=s.h.el;s.run=c=>vm.runInContext(c,s.h.ctx);s.load=()=>s.run('loadAll()');s.minute=()=>s.run('lastSync=new Date(Date.now()-61000).toISOString()');s.sheets=()=>s.h.calls.filter(c=>c.url.includes('sheets.googleapis.com'));s.api=()=>s.h.calls.filter(c=>c.url.includes('/api/v1/'));await s.h.connect();return s};
  const inCopy=(s,why)=>{assert.equal(s.el('copy-note').hidden,false,why);assert.ok(s.el('data-label').textContent.endsWith('Off-campus copy'),why+': '+s.el('data-label').textContent)};
  const isLive=(s,why)=>{assert.equal(s.el('copy-note').hidden,true,why);assert.ok(!s.el('data-label').textContent.includes('copy'),why)};
  assert.ok(/<p id="copy-note" class="notice" role="status" hidden><\/p>/.test(html)&&html.indexOf('id="copy-note"')>html.indexOf('id="data-note"'),'The note sits under the status line');
  assert.equal(html.match(/shared\/copy\.js\?v=([\w-]+)/)?.[1],html.match(/shared\/campus\.js\?v=([\w-]+)/)[1],'copy.js is loaded with the release token of the other scripts');

  // off campus: the data of the copy, view-only.
  {const s=await make(),el=s.el;inCopy(s,'off campus');
   assert.ok(el('sw-rows').innerHTML.includes('copy-core')&&el('sw-rows').innerHTML.includes('Unreachable'),'Switches and reachability come from the copy');
   assert.equal(s.run('uplinks.checkedAt'),upCopy.checkedAt);assert.ok(!el('sw-rows').innerHTML.includes('<img'),'Text from the copy is escaped');
   assert.match(el('copy-note').textContent,/^Off campus: copy from \d\d \w+ \d{4}, \d\d:\d\d IST\. Run now, Refresh switch, Remove and the terminal work on campus or VPN\.$/);
   assert.equal(el('copy-note').classList.contains('error-note'),false);assert.equal(el('data-note').classList.contains('error-note'),false);assert.ok(el('data-note').textContent.startsWith('Last full run'));
   assert.equal(el('cert-help').hidden,false,'A new computer on campus also lands here');assert.equal(el('access-note').textContent,'Viewing the off-campus copy');
   assert.equal(el('run-now').hidden,false);assert.equal(el('run-now').disabled,true);assert.equal(el('run-now').title,'Works on campus or VPN');
   for(const id of ['dl-xlsx','dl-dot'])assert.equal(el(id).disabled,true,id+' asks the campus server');
   s.run("openDevice('10.0.0.1')");assert.equal(el('refresh-switch').hidden,false);assert.equal(el('refresh-switch').disabled,true);assert.equal(el('refresh-switch').title,'Works on campus or VPN');
   assert.equal(el('open-terminal').hidden,true);assert.equal(el('remove-switch').hidden,true);
   for(const id of ['run-now','refresh-switch','remove-switch','open-terminal'])await el(id).listeners.click();
   assert.ok(s.h.calls.every(c=>c.method==='GET'),'Nothing is started from the copy');assert.ok(s.sheets().every(c=>c.auth==='Bearer fixture-token'));
   assert.ok(!el('progress-rows').innerHTML.includes('updated collector')&&el('progress-rows').innerHTML.includes('campus or VPN'),'No false reason for the missing run list');
   // Later loads: the server first, then only what changed in the copy.
   const n=s.h.calls.length;await s.load();const later=s.h.calls.slice(n);assert.deepEqual(later.map(c=>new URL(c.url).host),['netmon.test:8443','sheets.googleapis.com']);inCopy(s,'still off campus');assert.ok(el('sw-rows').innerHTML.includes('copy-core'));
   s.sheet=packed({...files,latest:{...copySnap,devices:[{...copySnap.devices[0],hostname:'newer-core'}]}});await s.load();assert.ok(el('sw-rows').innerHTML.includes('newer-core'));assert.ok(el('sw-rows').innerHTML.includes('10.0.0.1'));
   // Google fails later: the copy stays, with the reason.
   s.sheet=lost();await s.load();inCopy(s,'Google lost');assert.ok(el('sw-rows').innerHTML.includes('newer-core'));assert.equal(el('data-note').textContent,'The off-campus copy could not be reached. Check the internet connection. Showing the last loaded data.');
   // No longer shared: the data goes, as with a 403 from the server.
   el('details').open=true;s.sheet={status:403};await s.load();assert.equal(el('details').open,false,'An open switch window is closed too');assert.ok(!el('sw-rows').innerHTML.includes('newer-core'));assert.equal(el('copy-note').hidden,true);assert.ok(el('data-note').textContent.startsWith('This account cannot open the off-campus copy.'));assert.equal(el('refresh').disabled,false);}
  // A copy without a full run yet says so, and never "Checking".
  {const s=await make({sheet:packed({reachability:reach})});inCopy(s,'no latest');assert.ok(s.el('data-note').textContent.startsWith('No discovery data yet.'));}

  // slow address: only the first request of a load is cut short.
  {const s=await make({on:true});assert.deepEqual(s.api().map(c=>c.timeout),[8000,...s.api().slice(1).map(()=>20000)]);assert.ok(s.api()[0].url.endsWith('/me')&&s.api().length>4);
   const n=s.api().length;await s.load();assert.ok(s.api()[n].url.endsWith('/status'));assert.deepEqual(s.api().slice(n).map(c=>c.timeout),[8000,...s.api().slice(n+1).map(()=>20000)]);
   assert.equal(s.sheets().length,0,'On campus the copy is never read');isLive(s,'on campus');assert.equal(s.el('run-now').disabled,false);assert.equal(s.el('run-now').title,'');assert.equal(s.el('dl-xlsx').disabled,false);
   s.h.calls.length=0;await s.run('runNow()');assert.equal(s.api()[0].timeout,20000,'A button keeps 20 seconds');
   const none=await make({on:true},ONE);assert.ok(none.api().every(c=>c.timeout===20000),'Without a copy every request keeps 20 seconds');}

  // short drop: live data stays after one failed load; the second in a row shows the copy.
  {const s=await make({on:true}),el=s.el;s.on=false;await s.load();isLive(s,'one failure');assert.equal(s.sheets().length,0);assert.ok(el('sw-rows').innerHTML.includes('>core-01<'));assert.ok(el('data-note').textContent.endsWith('Showing the last loaded data.'));
   s.on=true;await s.load();s.on=false;await s.load();isLive(s,'one failure again, after a good load');assert.equal(s.sheets().length,0);
   await s.load();await s.load();isLive(s,'many failures within a minute: a run is followed every 5 seconds');assert.equal(s.sheets().length,0);
   s.minute();await s.load();inCopy(s,'failures for a minute');assert.ok(el('sw-rows').innerHTML.includes('copy-core'));assert.equal(s.run('me'),null);assert.equal(s.run('status'),null);
   // A server that answers with an error was reached: not a drop.
   let bad=false;const e=await make({on:true},WITH,(p,m)=>bad?{status:500,body:{error:'made-up error'}}:team(p,m));e.on=false;await e.load();e.on=bad=true;await e.load();e.on=false;await e.load();isLive(e,'an error between two drops');assert.equal(e.sheets().length,0);
   // Live data stays when the copy cannot be read either.
   const c=await make({on:true,sheet:{status:403}});c.on=false;await c.load();c.minute();await c.load();isLive(c,'no copy to show');assert.ok(c.el('sw-rows').innerHTML.includes('>core-01<'));assert.ok(c.el('data-note').textContent.startsWith('This account cannot open')&&c.el('data-note').textContent.endsWith('Showing the last loaded data.'));}
  // The connection drops in the middle of an answer: the same as no answer.
  {const s=await make({on:true},WITH,(p,m)=>p==='/api/v1/snapshot'?{status:200,broken:new TypeError('terminated')}:team(p,m));inCopy(s,'answer cut off');assert.equal(s.run('me'),null);}

  // terminal open: never replaced by a copy, also while it is still loading or was opened during the read.
  {const s=await make({on:true});s.run("term={active:true,close(){this.active=false}}");s.on=false;s.minute();await s.load();await s.load();await s.load();isLive(s,'terminal open');assert.equal(s.sheets().length,0);
   s.run("term=null;termState={phase:'loading',ip:'10.0.1.1',message:'',warning:'',notice:''}");await s.load();isLive(s,'terminal loading');assert.equal(s.sheets().length,0);
   s.run('termState=null');s.sheet=()=>{s.run("term={active:true,close(){this.active=false}}");return packed(files)};await s.load();isLive(s,'terminal opened meanwhile');assert.ok(s.el('sw-rows').innerHTML.includes('>core-01<'));assert.ok(s.el('data-note').textContent.endsWith('Showing the last loaded data.'));
   // An ended session: its text stays readable, but Reconnect has no server to go to.
   s.run("term={active:false,close(){}};termKey='10.0.1.1';termState={phase:'ended',ip:'10.0.1.1',message:'Disconnected.',warning:'',notice:''}");s.sheet=packed(files);await s.load();inCopy(s,'terminal ended');assert.equal(s.el('term-box').hidden,false);assert.equal(s.el('term-again').disabled,true);}

  // back on campus: everything is read from the server again.
  {const s=await make(),el=s.el;inCopy(s,'before');s.on=true;s.h.calls.length=0;await s.load();isLive(s,'back');
   for(const p of ['me','status','snapshot','reachability','uplinks'])assert.ok(s.api().some(c=>c.url.endsWith('/api/v1/'+p)),p+' is read again');assert.equal(s.sheets().length,0);
   assert.ok(el('sw-rows').innerHTML.includes('>core-01<')&&!el('sw-rows').innerHTML.includes('copy-core'));assert.equal(el('run-now').disabled,false);assert.equal(el('run-now').title,'');assert.equal(el('cert-help').hidden,true);assert.ok(el('data-label').textContent.endsWith('Connected'));}
  // The server answers, then fails: the copy stays, named as a copy, and nothing can be started. Then live.
  {const s=await make({},WITH,(p,m)=>p==='/api/v1/snapshot'?{status:500,body:{error:'made-up error'}}:team(p,m));s.on=true;await s.load();inCopy(s,'half back');assert.ok(s.el('sw-rows').innerHTML.includes('copy-core'));assert.equal(s.run('me'),null);assert.equal(s.run('status'),null);assert.equal(s.el('run-now').disabled,true);
   assert.equal(s.el('data-note').textContent,'made-up error Showing the last loaded data.');s.on=false;s.h.calls.length=0;await s.load();inCopy(s,'gone again');assert.equal(s.sheets().length,1,'The copy on screen is not read again');}
  {let cut=true;const s=await make({},WITH,(p,m)=>cut&&p==='/api/v1/reachability'?lost():team(p,m));s.on=true;await s.load();inCopy(s,'lost half way');assert.ok(s.el('sw-rows').innerHTML.includes('copy-core')&&!s.el('sw-rows').innerHTML.includes('>core-01<'));
   cut=false;await s.load();isLive(s,'back');assert.ok(!s.el('sw-rows').innerHTML.includes('copy-core'));}

  // denied: the server's no is final, at the start and in copy mode.
  {const no=()=>({status:403,body:{error:'Not on the list.'}}),s=await make({on:true},WITH,no);assert.equal(s.sheets().length,0);assert.equal(s.el('data-note').textContent,'Not on the list.');isLive(s,'denied');assert.equal(s.el('run-now').hidden,true);
   const t=await make({},WITH,no);inCopy(t,'before the no');const n=t.sheets().length;t.on=true;await t.load();assert.equal(t.sheets().length,n);isLive(t,'denied later');assert.ok(!t.el('sw-rows').innerHTML.includes('copy-core'));}

  // not shared: a clear message, not an endless "Checking".
  {const s=await make({sheet:{status:403}});assert.equal(s.el('data-note').textContent,'This account cannot open the off-campus copy. Ask the IT team for access, or use the campus network or VPN.');assert.ok(s.el('data-label').textContent.endsWith('Not reachable'),s.el('data-label').textContent);assert.equal(s.el('access-note').textContent,'Not reachable');assert.equal(s.el('copy-note').hidden,true);assert.equal(s.el('run-now').hidden,true);assert.equal(s.el('cert-help').hidden,false);}
  // Google rejects the sign-in: the session ends.
  {const s=await make({sheet:{status:401}});assert.equal(s.el('account-email').textContent,'Not signed in');assert.ok(s.el('data-note').textContent.includes('Google authorization expired'));}

  // old copy: a warning after 30 minutes.
  {const s=await make({sheet:packed(files,ago(31))});inCopy(s,'old');assert.ok(s.el('copy-note').textContent.startsWith('Old copy. Off campus: copy from'));assert.ok(s.el('copy-note').classList.contains('error-note'));
   s.sheet=packed(files,ago(29));await s.load();assert.ok(s.el('copy-note').textContent.startsWith('Off campus:'));assert.equal(s.el('copy-note').classList.contains('error-note'),false);
   // A new copy of old data: the up/down check on the server has stopped.
   s.sheet=packed({...files,reachability:{...reach,checkedAt:ago(31)}},ago(1));await s.load();inCopy(s,'old data');assert.match(s.el('copy-note').textContent,/^Old data: last up\/down check \d\d \w+ \d{4}, \d\d:\d\d IST\. Off campus: copy from/);assert.ok(s.el('copy-note').classList.contains('error-note'));}

  // another campus: nothing of the old copy stays, and a late answer of the old sheet changes nothing.
  {const two=[{...TWO[0],networkCopy:'north-copy'},{...TWO[1],networkCopy:'south-copy'}],southFiles=packed({latest:southSnap});
   const s=await make({sheet:id=>id==='north-copy'?packed(files):southFiles},two);inCopy(s,'north');s.h.calls.length=0;s.h.choose(1);
   assert.equal(s.el('copy-note').hidden,true);assert.ok(!s.el('sw-rows').innerHTML.includes('copy-core'));await until();for(let i=0;i<50&&s.el('copy-note').hidden;i++)await new Promise(ok=>setTimeout(ok,5));
   inCopy(s,'south');assert.ok(s.el('sw-rows').innerHTML.includes('south-core'));assert.ok(s.sheets().every(c=>c.url.includes('/south-copy/')));assert.equal(s.run('reach'),null,'Not the reachability of the first campus');
   const alone=await make({},[two[0],TWO[1]]);inCopy(alone,'north has a copy');alone.on=true;alone.h.choose(1);await until();isLive(alone,'south is live');
   let go;const wait=new Promise(ok=>go=ok);const late=await make({on:true,sheet:async()=>{await wait;return packed(files)}},two,campusRoutes);late.on=false;await late.load();late.minute();const old=late.load();await until();late.on=true;late.h.choose(1);await until();go();await old;isLive(late,'late copy');assert.equal(late.run('copy'),null);assert.equal(late.run('snap.devices[0].hostname'),'south-core');assert.ok(late.el('sw-rows').innerHTML.includes('south-core'));}

  // no copy ID: as before.
  {const s=await make({},ONE);isLive(s,'no copy ID');assert.equal(s.sheets().length,0);assert.equal(s.el('data-note').textContent,'The campus network API is unreachable. It is available only on the campus network or VPN.');await s.load();await s.load();assert.equal(s.sheets().length,0);}
 }

 // Missing Google scopes.
 h=harness(ONE,team);h.setGrant(false);await h.connect();assert.ok(h.el('data-note').textContent.includes('grant'));assert.equal(h.el('account-email').textContent,'Not signed in');

 console.log('Passed Network Monitoring fixtures: team access, escaping, reachability, filters, details, commands run, Run now, run progress, campus scan and Cisco web UI list, uplink load, single-switch refresh, Down switches and Remove, DOT diagram, denial, off-campus, expiry, unconfigured API, scopes, disconnect, switch terminal window, several campuses, off-campus copy.');
})().catch(e=>{console.error(e);process.exitCode=1});
