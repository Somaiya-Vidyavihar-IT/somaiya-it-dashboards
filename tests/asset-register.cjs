// Fixture-only checks for the IT Asset Register page (invented assets; no real Sheet data).
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const dir=path.join(__dirname,'../site/asset-register');
const html=fs.readFileSync(path.join(dir,'index.html'),'utf8');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const same=(a,b,...m)=>assert.deepEqual(JSON.parse(JSON.stringify(a)),JSON.parse(JSON.stringify(b)),...m);

// ---- Mapper (first inline script) runs with no DOM at all.
const mctx=vm.createContext({console});vm.runInContext(scripts[0],mctx);
const A=vm.runInContext('ArSheet',mctx);
const XSS='<img src=x onerror=alert(1)>';
const HEAD={info:['Data as of','Last attempt','Last result','Switches checked','CCTV checked','Register read'],
 assets:['ID','Name','Category','Type','Campus','Location','Division','Asset status','NTP status','Reason','Action','Access','Last checked'],
 pending:['Category','Division','Contact','Asset list','Access','Due date']};
const NET='Network Infrastructure',TV='CCTV & Surveillance';
const asset=o=>({id:'VV-SW-001',name:'Switch one',category:NET,type:'Switch',campus:'Vidyavihar',location:'Block A',division:NET,assetStatus:'Active',ntpStatus:'Compliant',reason:'',action:'',access:'Accessible',lastChecked:'2026-12-22 08:00',...o});
const row=o=>{const a=asset(o);return [a.id,a.name,a.category,a.type,a.campus,a.location,a.division,a.assetStatus,a.ntpStatus,a.reason,a.action,a.access,a.lastChecked];};
const many=(n,o)=>Array.from({length:n},()=>asset(o));
const wait=o=>({category:'AV Equipment',division:'AV team',contact:'Contact one',list:'Not received',access:'Pending',due:'2026-12-23',...o});

assert.equal(A.SHEET_ID,'','Not live yet: sample data');
same(A.RANGES,['Info!A:F','Assets!A:M','Pending!A:F']);
const tabs=()=>({info:[HEAD.info,['2026-12-22 16:30','2026-12-22 16:30','ok','2026-12-22 08:04','2026-12-22 16:20','2026-12-22 16:30']],
 assets:[HEAD.assets,row({}),row({id:'VV-CAM-001',name:'Camera one',category:TV,type:'IP Camera',ntpStatus:'Under review'}),['','']],
 pending:[HEAD.pending,['AV Equipment','AV team','Contact one','Not received','Pending','2026-12-23']]});
const mapped=A.map(tabs());
same(mapped.info,{asOf:'2026-12-22 16:30',attempt:'2026-12-22 16:30',result:'ok',switches:'2026-12-22 08:04',cctv:'2026-12-22 16:20',register:'2026-12-22 16:30'});
same(mapped.assets[0],asset({}));assert.equal(mapped.assets.length,2,'Blank rows are not assets');same(mapped.pending,[wait({})]);
{const f=tabs();for(const t of Object.keys(f))f[t]=f[t].map((r,i)=>Array.from({length:HEAD[t].length},(_,j)=>r[j]??'').reverse().map(c=>i?c:' '+c.toUpperCase()+' '));
 same(A.map(f),mapped,'Columns are matched by name');}
const fails=(change,text)=>{const t=tabs();change(t);assert.throws(()=>A.map(t),e=>e.format===true&&text.test(e.message),String(text));};
for(const [tab,col,label] of [['info','CCTV checked','Info'],['assets','Reason','Assets'],['pending','Due date','Pending']])
 fails(t=>{const i=t[tab][0].indexOf(col);t[tab]=t[tab].map(r=>r.filter((_,j)=>j!==i));},new RegExp(label+' tab is missing: '+col));
fails(t=>{t.info=[HEAD.info];},/Info tab is empty/);
fails(t=>{t.assets=[HEAD.assets];},/Assets tab is empty/); // never shown as zero assets
fails(t=>{t.assets=undefined;},/Assets tab is missing/);
fails(t=>{t.assets[1][8]='Fine';},/NTP status.*Fine/); // an uncounted asset would make the figures wrong
fails(t=>{t.assets[1][11]='';},/Access/);

// The netmon job's own output (collector/tests/test_assets_job.py checks that the job still writes exactly this).
{const job=A.map(JSON.parse(fs.readFileSync(path.join(__dirname,'../collector/tests/data/asset-register-tabs.json'),'utf8')));
 assert.equal(job.info.result,'ok');same(A.warnings(job.info,Date.parse('2026-12-22T11:05:00Z')),[]);
 same(A.totals(job.assets).byStatus,{Compliant:1,'Not synced':1,'NTP pending':1,'Cannot verify':3,'Under review':5,'Not applicable':1,Inactive:1});
 same(A.groups(job.assets,job.pending).map(g=>g.label),['Switches','Wi-Fi access points','Firewall, Wi-Fi and network systems','Servers & Storage','CCTV recorders','Cameras','AV Equipment']);
 assert.equal(job.pending.length,1);}

// Percentage: rounded down, only over the four eligible statuses.
const pct=(ok,all)=>A.totals([...many(ok,{}),...many(all-ok,{ntpStatus:'NTP pending'})]).percent;
assert.equal(pct(312,671),46.4);assert.equal(pct(670,671),99.8);assert.equal(pct(671,671),100);assert.equal(pct(0,5),0);
assert.equal(pct(1999,2000),99.9,'Only all is 100');
const mixed=[...many(2,{}),asset({ntpStatus:'Not synced'}),asset({ntpStatus:'NTP pending',access:'Not accessible'}),asset({ntpStatus:'Cannot verify',access:'Access pending'}),
 asset({ntpStatus:'Under review',assetStatus:'To confirm'}),asset({ntpStatus:'Not applicable'}),asset({ntpStatus:'Inactive',assetStatus:'Inactive'})];
const t=A.totals(mixed);
same([t.total,t.eligible,t.compliant,t.percent],[8,5,2,40]);
same(t.byStatus,{Compliant:2,'Not synced':1,'NTP pending':1,'Cannot verify':1,'Under review':1,'Not applicable':1,Inactive:1});
same(t.access,{Accessible:6,'Not accessible':1,'Access pending':1});same(t.assetStatus,{Active:6,'To confirm':1,Inactive:1});
assert.equal(A.totals([asset({ntpStatus:'Under review'}),asset({ntpStatus:'Inactive'})]).percent,null,'Nothing eligible is not 0%');
assert.equal(A.totals([]).percent,null);

// Categories.
{const list=[asset({}),asset({type:'Wi-Fi Access Point',ntpStatus:'Under review'}),asset({type:'Firewall',ntpStatus:'Cannot verify'}),asset({category:'Servers & Storage',type:'Virtual server',division:'Servers'}),
  asset({category:TV,type:'NVR',division:TV,ntpStatus:'Cannot verify'}),asset({category:TV,type:'IP Camera',division:TV,ntpStatus:'Under review'})];
 const g=A.groups(list,[wait({}),wait({category:'Biometrics',list:'Received'}),wait({category:TV,division:TV})]);
 same(g.map(x=>x.label),['Switches','Wi-Fi access points','Firewall, Wi-Fi and network systems','Servers & Storage','CCTV recorders','Cameras','AV Equipment']);
 same(g.map(x=>x.waiting),[false,false,false,false,false,false,true]);
 const av=g.at(-1);same([av.division,av.total,av.percent],['AV team',0,null]);
 assert.equal(g[0].percent,100);assert.equal(g[1].percent,null);assert.equal(g[3].division,'Servers');
 // Switches come from netmon, so they do not prove that the network team's own list has arrived.
 const n=A.groups([asset({})],[wait({category:NET,division:NET})]);same(n.map(x=>[x.label,x.waiting]),[['Switches',false],['Firewall, Wi-Fi and network systems',true]]);
 // CCTV assets show as two rows, so a missing CCTV list is noted on both; without CCTV assets it is a row of its own.
 for(const category of [TV,TV.toUpperCase()+' ']){const c=A.groups(list,[wait({category,division:TV})]);
  same(c.filter(x=>x.missing.length).map(x=>[x.label,x.missing]),[['CCTV recorders',[TV]],['Cameras',[TV]]]);assert.ok(!c.some(x=>x.waiting));
  same(A.groups([asset({})],[wait({category,division:TV})]).map(x=>[x.label,x.waiting]),[['Switches',false],[TV,true]]);}
 same(A.groups([...list,asset({category:TV.toLowerCase(),type:'Video wall'})],[wait({category:TV,division:TV})]).filter(x=>x.missing.length).map(x=>x.label),[TV.toLowerCase(),'CCTV recorders','Cameras']);
 same(A.groups(list,[wait({category:TV,list:'Received'})]).filter(x=>x.missing.length),[]);
 // One division's list is in, another's is not.
 const p=A.groups([asset({category:'Printers',type:'Printer',division:'Lab'})],[wait({category:'Printers',division:'Office'})]);
 same([p.length,p[0].waiting,p[0].missing],[1,false,['Office']]);}
// People type the Pending tab and the register: another letter case must not hide a missing list, and no word may break the page.
{const g=A.groups([asset({category:'Printers',type:'Printer',division:'Lab'})],[wait({category:'PRINTERS ',division:'Office'})]);same(g.map(x=>[x.label,x.waiting,x.missing]),[['Printers',false,['Office']]]);
 for(const word of ['constructor','__proto__','toString']){const l=[asset({category:word,type:word,assetStatus:word})];same(A.groups(l,[]).map(x=>[x.label,x.total]),[[word,1]]);same(Object.entries(A.totals(l).assetStatus),[[word,1]]);}
 const t=tabs();t.assets[1][1]='';assert.equal(A.map(t).assets[0].name,'VV-SW-001','An asset without a name shows its ID');}
same(A.by([asset({campus:'Vidyavihar'}),asset({campus:'Ayurvihar',ntpStatus:'Not synced'}),asset({campus:''})],'campus').map(x=>[x.label,x.total,x.percent]),[['Ayurvihar',1,0],['Not given',1,100],['Vidyavihar',1,100]]);

// Warnings: silent at the limit, shown one minute later.
{const at=s=>Date.parse(s.replace(' ','T')+':00+05:30'),info=o=>({asOf:'2026-12-22 16:00',attempt:'2026-12-22 16:00',result:'ok',switches:'2026-12-22 16:00',cctv:'2026-12-22 16:00',register:'2026-12-22 16:00',...o});
 const w=(o,now)=>[...A.warnings(info(o),at(now))];
 same(w({},'2026-12-22 17:30'),[]);assert.match(w({},'2026-12-22 17:31').join(),/^These figures are 1 h 31 min old/);
 same(w({switches:'2026-12-21 16:05'},'2026-12-22 16:05'),[]);assert.match(w({switches:'2026-12-21 16:05'},'2026-12-22 16:06').join(),/^Switches were last checked 24 h 1 min ago/);
 same(w({cctv:'2026-12-22 13:05'},'2026-12-22 16:05'),[]);assert.match(w({cctv:'2026-12-22 13:05'},'2026-12-22 16:06').join(),/^CCTV was last checked 3 h 1 min ago/);
 const f=w({attempt:'2026-12-22 16:30',result:'register-empty'},'2026-12-22 16:31');
 assert.equal(f.length,1);assert.match(f[0],/last update failed.*22 Dec 2026, 4:30 PM.*register-empty.*from 22 Dec 2026, 4:00 PM/);
 assert.match(w({result:''},'2026-12-22 16:01').join(),/failed/,'No result is not a success');
 for(const k of ['asOf','switches','cctv'])assert.match(w({[k]:''},'2026-12-22 16:01').join(),/not known/,k+' unknown is never shown as fine');}
assert.equal(A.fmtTime('2026-12-22 00:05'),'22 Dec 2026, 12:05 AM');assert.equal(A.fmtTime('2026-12-22 12:00'),'22 Dec 2026, 12:00 PM');
assert.equal(A.fmtTime('2026-12-23'),'23 Dec 2026');assert.equal(A.fmtTime('soon'),'soon','Text a person typed stays');
// Lists.
{const list=[asset({id:'1',name:'b',division:'Net',ntpStatus:'NTP pending'}),asset({id:'2',name:'z',division:'Net',ntpStatus:'Not synced'}),asset({id:'3',name:'a',division:'Net',ntpStatus:'NTP pending'}),asset({id:'4',division:'CCTV',ntpStatus:'Cannot verify'}),
  asset({id:'5'}),asset({id:'6',ntpStatus:'Under review'}),asset({id:'7',ntpStatus:'Not applicable'}),asset({id:'8',ntpStatus:'Inactive'})];
 same(A.needsAction(list).map(a=>a.id),['4','2','3','1'],'By division, status, name; only what counts against the percentage');
 assert.equal(list[0].id,'1','The source order is not changed');}
{const list=[asset({id:'VV-SW-007',name:'Core switch',location:'Library Block'}),asset({id:'AV-CAM-001',name:'Gate camera',type:'IP Camera',category:TV,division:TV,campus:'Ayurvihar',location:'Main gate',ntpStatus:'Under review',access:'Not accessible',assetStatus:'To confirm'}),
  asset({id:'VV-CAM-002',name:'Hall camera',type:'IP Camera',category:TV,division:TV,location:'',ntpStatus:'Under review',campus:''})];
 const ids=f=>A.filter(list,f).map(a=>a.id).join();
 assert.equal(ids({}),'VV-SW-007,AV-CAM-001,VV-CAM-002');
 for(const [f,want] of [[{campus:'Ayurvihar'},'AV-CAM-001'],[{campus:'Not given'},'VV-CAM-002'],[{division:NET},'VV-SW-007'],[{group:'Cameras'},'AV-CAM-001,VV-CAM-002'],[{status:'Compliant'},'VV-SW-007'],[{access:'Not accessible'},'AV-CAM-001'],[{assetStatus:'To confirm'},'AV-CAM-001'],
  [{group:'Cameras',access:'Accessible'},'VV-CAM-002'],[{group:'Cameras',status:'Compliant'},''],[{text:'core SW'},'VV-SW-007'],[{text:' main GATE '},'AV-CAM-001'],[{text:'vv-cam'},'VV-CAM-002'],[{text:'under review'},'']])assert.equal(ids(f),want,JSON.stringify(f));}
{const c=A.csv([asset({name:'=1+1',location:'Room 1, "A"\nfloor 2',reason:'+x',action:'-y',division:'@z',category:'\u0009=2',type:'plain'})]),lines=c.split('\r\n');
 assert.equal(lines[0],HEAD.assets.join(','));assert.equal(lines.length,2);
 assert.equal(lines[1],`VV-SW-001,'=1+1,'\t=2,plain,Vidyavihar,"Room 1, ""A""\nfloor 2",'@z,Active,Compliant,'+x,'-y,Accessible,2026-12-22 08:00`);}
console.log('Passed IT Asset Register mapping: columns by name, unknown statuses, percentage, categories, missing lists, warnings, lists, filters, CSV.');

{const hub=fs.readFileSync(path.join(__dirname,'../site/index.html'),'utf8');
 assert.ok(hub.includes("'asset-register':'IT Asset Register'"),'Hub route');assert.ok(hub.includes('<a href="#asset-register">IT Asset Register</a>'),'Hub tab');
 const card=hub.match(/<article[^>]*aria-labelledby="card-assets">[\s\S]*?<\/article>/)?.[0]||'';assert.ok(card.includes('href="asset-register/" aria-label="Open IT Asset Register dashboard"'),'Hub card');
 assert.equal(card.includes('PREVIEW · SAMPLE DATA'),!A.SHEET_ID,'The card says so while the page shows sample data');}

// ---- Page (all scripts, fake DOM and fake Google).
for(const word of ['localStorage','sessionStorage','indexedDB','client_secret'])assert.ok(!html.includes(word),'Page does not use '+word);
assert.ok(html.includes('auth/spreadsheets.readonly')&&!/auth\/spreadsheets['" ]/.test(html),'Read-only Sheets scope');
assert.ok(!/\bsites?\b/i.test(html.replace(/<style>[\s\S]*?<\/style>/,'')),'Users see the word entity');
const sampleJs=fs.readFileSync(path.join(dir,'sample.js'),'utf8');
assert.ok(!/\d+\.\d+\.\d+\.\d+/.test(html+sampleJs),'No addresses');
const now=Date.now(),ist=(min=0)=>new Date(now+19800000-min*60000).toISOString().slice(0,16).replace('T',' ');
const live=()=>({Info:[HEAD.info,[ist(5),ist(5),'ok',ist(60),ist(10),ist(5)]],
 Assets:[HEAD.assets,row({}),row({id:'VV-SW-002',name:XSS,location:XSS,ntpStatus:'NTP pending',reason:'No time server set',action:'Set the approved time server'}),
  row({id:'AV-NVR-001',name:'Recorder one',category:TV,type:'NVR',campus:'Ayurvihar',division:TV,ntpStatus:'Cannot verify',reason:'Clock correct, NTP not confirmed',action:'Confirm the NTP setting on the recorder'}),
  row({id:'AV-CAM-001',name:'Camera one',category:TV,type:'IP Camera',campus:'Ayurvihar',division:TV,ntpStatus:'Under review'}),
  row({id:'VV-OT-001',name:'Panel one',category:XSS,type:'Panel',division:XSS,ntpStatus:'Not applicable',reason:'No NTP client '+XSS,access:'Access pending',lastChecked:''})],
 Pending:[HEAD.pending,['AV Equipment','AV team',XSS,'Not received','Pending','2026-12-23'],['Biometrics','Security','Contact two','Received','Granted','2026-12-23']]});
function page(sheetId=''){
 const all=scripts.join('\n');assert.ok(all.includes("SHEET_ID=''"));
 const attrs=tag=>Object.fromEntries([...tag.matchAll(/([\w-]+)="([^"]*)"/g)].map(m=>[m[1],m[2]]));
 const make=(tag={})=>({attrs:{...tag},value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,title:'',tabIndex:0,focused:0,children:[],classList:{add(){},remove(){}},addEventListener(e,fn){this['on'+e]=fn},setAttribute(k,v){this.attrs[k]=String(v)},getAttribute(k){return this.attrs[k]??null},appendChild(c){this.children.push(c)},focus(){this.focused++},remove(){},click(){this.onclick?.({target:this})},querySelectorAll(){return[]}});
 const elements=new Map([...html.replace(/<script>[\s\S]*?<\/script>/g,'').matchAll(/<\w+[^>]*\bid="([^"]+)"[^>]*>/g)].map(x=>[x[1],make(attrs(x[0]))]));
 const st={requests:[],clears:0,failed:0,sheet:live(),network:false,files:[],printed:0};
 const heads=[...(html.match(/<table[^>]*id="all-table"[\s\S]*?<\/thead>/)?.[0]||'').matchAll(/<th[^>]*>([^<]*)<\/th>/g)].map(m=>Object.assign(make(),{textContent:m[1]}));
 if(elements.has('all-table'))elements.get('all-table').querySelectorAll=()=>heads;st.heads=heads;
 const oauth={initTokenClient(o){st.callback=o.callback;return {requestAccessToken(){}}},hasGrantedAllScopes(){return true}};
 const window={SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com'},google:{accounts:{oauth2:oauth}},addEventListener(){},print(){st.printed++},SomaiyaSession:{subscribe(fn){st.subscriber=fn},set(){},clear(){st.clears++}}};
 const ctx={console,window,google:window.google,Intl,Date,AbortSignal,setInterval(){},setTimeout(){},clearTimeout(){},
  Blob:class{constructor(parts){this.text=parts.join('')}},URL:{createObjectURL(b){st.files.push(b.text);return 'blob:x'},revokeObjectURL(){}},
  document:{hidden:false,createElement:()=>make(),body:make(),getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(){return[]},addEventListener(){}},
  fetch:async(url,opts)=>{const u=decodeURIComponent(url);st.requests.push(u);assert.equal(opts.cache,'no-store');assert.ok(opts.headers.Authorization.startsWith('Bearer '));
   if(u.includes('userinfo'))return {ok:true,json:async()=>({email:'viewer@fixture.example'})};
   if(st.hold)await st.hold;
   if(st.network)throw new TypeError('Failed to fetch');
   if(st.failed)return {ok:false,status:st.failed};
   return {ok:true,json:async()=>({valueRanges:[...u.matchAll(/ranges=(\w+)!/g)].map(m=>({values:st.sheet[m[1]]}))})};}};
 vm.createContext(ctx);
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../site/shared/table-sort.js'),'utf8'),ctx);
 if(sheetId)Object.defineProperty(window,'AR_SAMPLE',{get(){throw Error('Sample data read on a live page')}});else vm.runInContext(sampleJs,ctx);
 vm.runInContext(all.replace("SHEET_ID=''",'SHEET_ID='+JSON.stringify(sheetId)),ctx);
 return {st,ctx,run:s=>vm.runInContext(s,ctx),E:id=>elements.get(id)};
}
const tick=()=>new Promise(r=>setImmediate(r));
const connect=async p=>{p.run('initializeGoogle();connectGoogle()');await p.st.callback({access_token:'fixture-access-token',expires_in:3600});await tick();};
const sheets=p=>p.st.requests.filter(u=>u.includes('sheets.googleapis.com'));
const parts=['overview-body','action-rows','all-rows','waiting-rows','exception-rows'];
const shown=p=>!p.E('content').hidden;
(async()=>{
 // Not live: invented data under a notice, and no Sheets request even when signed in.
 const s=page();
 assert.equal(s.E('sample-note').hidden,false);assert.ok(html.includes('Sample data: every asset on this page is made up.'));
 assert.ok(shown(s));for(const word of ['Compliant','Not synced','NTP pending','Cannot verify','under review','not applicable','List not received'])assert.ok(s.E('overview-body').innerHTML.includes(word),'Sample shows '+word);
 {const n=s.run('data.assets.length');assert.ok(n>=50&&n<=80,'About 60 invented assets: '+n);
  same([...new Set(s.run('data.assets.map(a=>a.ntpStatus)'))].sort(),['Cannot verify','Compliant','Inactive','NTP pending','Not applicable','Not synced','Under review']);}
 await s.st.subscriber({accessToken:'t',expiresAt:Date.now()+3600000,email:'viewer@fixture.example'});await s.run('refreshSheet(true)');
 s.run('disconnectGoogle()');assert.equal(sheets(s).length,0);assert.ok(shown(s));

 // Live: nothing before sign-in, then one request for the three tabs. The sample is never read.
 const p=page('fixture-sheet-id'),over=()=>p.E('overview-body').innerHTML,note=()=>p.E('message').textContent;
 assert.equal(p.E('sample-note').hidden,true);assert.ok(!shown(p));assert.ok(note().includes('Connect with Google'));
 await connect(p);
 assert.equal(sheets(p).length,1);assert.ok(sheets(p)[0].endsWith('/spreadsheets/fixture-sheet-id/values:batchGet?ranges=Info!A:F&ranges=Assets!A:M&ranges=Pending!A:F'),sheets(p)[0]);
 assert.ok(shown(p));assert.ok(over().includes('33.3%')&&over().includes('1 of 3'));assert.ok(over().includes('List not received'));
 assert.ok(!/AV Equipment[\s\S]*?>0<[\s\S]*?List not received/.test(over()),'A missing list is never 0 assets');
 assert.ok(over().includes('Only entities netmon monitors'));assert.ok(p.E('data-label').textContent.startsWith('Data as of '));
 for(const id of parts){const h=p.E(id).innerHTML;assert.ok(h.includes('&lt;img'),id+' escapes cells');assert.ok(!h.includes('<img'),id+' has no raw HTML');}
 // Lists: each tab, the campus and the filters.
 {const h=id=>p.E(id).innerHTML,set=(id,v)=>{p.E(id).value=v;p.E(id).oninput();},press=(id,data)=>p.E(id).onclick({target:{closest:()=>({dataset:data})}});
  const label=t=>p.E('tab-'+t).textContent;
  assert.equal(label('action'),'Needs action (2)');assert.equal(label('all'),'All assets (5)');
  assert.ok(h('action-rows').includes('No time server set')&&h('action-rows').includes('Set the approved time server')&&!h('action-rows').includes('Camera one'));
  assert.ok(h('waiting-rows').includes('AV Equipment')&&h('waiting-rows').includes('23 Dec 2026')&&!h('waiting-rows').includes('Biometrics'),'Only what is still waiting');
  assert.ok(h('exception-rows').includes('Panel one')&&h('exception-rows').includes('No NTP client')&&!h('exception-rows').includes('Switch one'));
  {const last=status=>p.run(`LISTS.all.row(ArSheet.map({info:[${JSON.stringify(HEAD.info)},['x']],pending:[${JSON.stringify(HEAD.pending)}],assets:[${JSON.stringify(HEAD.assets)},${JSON.stringify(row({ntpStatus:status,lastChecked:''}))}]}).assets[0])`).match(/Last checked">([^<]*)/)[1];
   assert.equal(last('Cannot verify'),'No recent check','Never would be untrue for a check over 48 hours old');assert.equal(last('Under review'),'–','No check is expected');}
  assert.match(h('all-rows'),/^<tr role="row"><td role="cell" data-label="Asset">Switch one</,'The name leads each row, and is its title on a phone');
  set('campus','Ayurvihar');assert.equal(label('action'),'Needs action (1)');assert.equal(label('all'),'All assets (2)');assert.ok(!h('all-rows').includes('Switch one')&&!h('exception-rows').includes('Panel one')&&over().includes('0 of 1'));
  assert.ok(h('waiting-rows').includes('AV Equipment'),'Lists are not kept per campus');set('campus','');
  // The overview opens All assets with that one filter; the campus stays.
  set('all-text','zzz');assert.ok(h('all-rows').includes('No asset matches'));press('overview-body',{status:'Compliant'});
  assert.equal(p.run('tab'),'all');assert.equal(p.E('panel-all').hidden,false);assert.equal(p.E('panel-overview').hidden,true);assert.equal(p.E('all-status').value,'Compliant');assert.equal(p.E('all-text').value,'');assert.equal(p.E('tab-all').focused,1);
  assert.ok(h('all-rows').includes('Switch one')&&!h('all-rows').includes('Camera one'));assert.equal(p.E('all-count').textContent,'Showing 1 of 1');
  press('overview-body',{group:'Cameras'});assert.equal(p.E('all-status').value,'');assert.equal(p.E('all-group').value,'Cameras');assert.ok(h('all-rows').includes('Camera one')&&!h('all-rows').includes('Switch one'));
  // CSV holds what the filters show, campus included.
  p.E('all-csv').onclick();assert.ok(p.st.files.at(-1).startsWith('\ufeffID,Name')&&p.st.files.at(-1).includes('Camera one')&&!p.st.files.at(-1).includes('Switch one'));
  p.E('all-clear').onclick();assert.equal(p.E('all-group').value,'');
  set('action-division',TV);assert.ok(h('action-rows').includes('Recorder one')&&!h('action-rows').includes('VV-SW-002'));p.E('action-csv').onclick();assert.equal(p.st.files.at(-1).split('\r\n').length,2);
  set('action-division','');set('action-status','NTP pending');assert.ok(!h('action-rows').includes('Recorder one'));set('action-status','');set('action-text','recorder');assert.equal(p.E('action-count').textContent,'Showing 1 of 1');set('action-text','');
  // Arrow keys move between tabs.
  let stopped=0;const key=(id,k)=>p.E(id).onkeydown({key:k,preventDefault(){stopped++}});
  key('tab-all','ArrowRight');assert.equal(p.run('tab'),'access');key('tab-access','ArrowRight');assert.equal(p.run('tab'),'overview');key('tab-overview','ArrowLeft');assert.equal(p.run('tab'),'access');key('tab-access','Home');assert.equal(p.run('tab'),'overview');key('tab-overview','x');assert.equal(stopped,4);
  assert.equal(p.E('tab-overview').tabIndex,0);assert.equal(p.E('tab-all').tabIndex,-1);}
 // A long list draws 100 rows at a time; sorting and the CSV cover every row.
 {const b=page('fixture-sheet-id');b.st.sheet.Assets=[HEAD.assets,...Array.from({length:3000},(_,i)=>row({id:'VV-SW-'+String(3000-i).padStart(4,'0'),ntpStatus:'Not synced'}))];await connect(b);
  const n=id=>(b.E(id).innerHTML.match(/<tr/g)||[]).length;
  assert.equal(n('all-rows'),100);assert.equal(n('action-rows'),100);assert.equal(b.E('all-count').textContent,'Showing 100 of 3,000');
  b.E('all-more').onclick();assert.equal(n('all-rows'),200);assert.equal(n('action-rows'),100);
  b.st.sheet.Info[1][0]=ist(0);await b.run('refreshSheet()');assert.equal(n('all-rows'),200,'A refresh keeps the place');
  assert.equal(b.st.heads.length,b.run('SORT.length'),'One sort rule for each column');
  assert.equal(b.st.heads[1].children[0].textContent,'ID');b.st.heads[1].children[0].onclick();assert.ok(b.E('all-rows').innerHTML.includes('VV-SW-0001')&&!b.E('all-rows').innerHTML.includes('VV-SW-2999'));assert.equal(n('all-rows'),100);
  b.E('all-csv').onclick();assert.equal(b.st.files[0].split('\r\n').length,3001);assert.ok(b.st.files[0].split('\r\n')[1].startsWith('VV-SW-0001'),'In the order shown');
  b.E('all-text').value='0042';b.E('all-text').oninput();assert.equal(n('all-rows'),1);assert.equal(b.E('all-more').hidden,true);}
 // Print: overview, then access and exceptions, whatever tab is open.
 {p.E('print').onclick();assert.equal(p.st.printed,1);const css=html.match(/@media print\{[\s\S]*?\n\}/)[0];
  assert.match(css,/#panel-overview\[hidden\],#panel-access\[hidden\]\{display:block!important\}/);assert.match(css,/#panel-action,#panel-all[^{]*\{display:none!important\}/);assert.ok(css.includes('button:not(.link)'),'Category names are buttons and must still print');}
 // The same update: Info only. A new one, or the Refresh button: all three tabs again.
 await p.run('refreshSheet()');assert.equal(sheets(p).length,2);assert.ok(sheets(p)[1].endsWith('?ranges=Info!A:F'));
 p.E('refresh').onclick();await tick();assert.equal(sheets(p).length,3);assert.ok(sheets(p)[2].includes('Assets!'));
 p.st.sheet.Info[1][0]=ist(1);p.st.sheet.Assets.splice(1,1);await p.run('refreshSheet()');assert.equal(sheets(p).length,5);assert.ok(over().includes('0 of 2'));
 // A failed update keeps the figures under a warning.
 p.st.sheet.Info[1][2]='register-empty';await p.run('refreshSheet()');assert.equal(sheets(p).length,6);assert.ok(p.E('warnings').innerHTML.includes('register-empty')&&over().includes('0 of 2'));
 p.st.sheet.Info[1][2]=XSS;await p.run('refreshSheet()');assert.ok(!p.E('warnings').innerHTML.includes('<img'));
 p.st.sheet=live();await p.run('refreshSheet(true)');assert.equal(p.E('warnings').innerHTML,'');
 // Temporary errors keep the figures and say so.
 const kept=()=>{assert.ok(shown(p)&&over().includes('1 of 3'));assert.ok(p.E('data-note').textContent.includes('may be out of date'),p.E('data-note').textContent);};
 p.st.failed=500;await p.run('refreshSheet()');kept();p.st.failed=0;p.st.network=true;await p.run('refreshSheet()');kept();p.st.network=false;
 await p.run('refreshSheet()');assert.ok(!p.E('data-note').textContent.includes('out of date'));
 // A missing column: the error, no tables.
 {const good=p.st.sheet.Assets;p.st.sheet.Assets=good.map(r=>r.slice(0,12));await p.run('refreshSheet(true)');assert.ok(!shown(p)&&note().includes('Assets tab is missing: Last checked'));assert.equal(over(),'');p.st.sheet.Assets=good;await p.run('refreshSheet()');assert.ok(shown(p));}
 // No access: whom to ask; the Google session stays for the other dashboards.
 for(const code of [403,404]){p.st.failed=code;await p.run('refreshSheet()');assert.ok(!shown(p));assert.equal(note(),'You do not have access to this dashboard. Ask the IT dashboards administrator.');assert.equal(over(),'');
  assert.equal(p.run('authState.authenticated'),true);assert.equal(p.st.clears,0);p.st.failed=0;await p.run('refreshSheet()');assert.ok(shown(p));}
 // Logout elsewhere clears; a shared session reconnects.
 await p.st.subscriber({accessToken:'',expiresAt:0,reason:'Fixture global logout'});assert.ok(!shown(p)&&note().includes('Fixture global logout'));assert.equal(over(),'');
 await p.st.subscriber({accessToken:'shared',expiresAt:Date.now()+3600000,email:'shared@fixture.example'});await tick();assert.ok(shown(p));
 // Another account takes over while a read is running: the old answer is dropped.
 {const n=sheets(p).length;p.st.hold=new Promise(r=>{p.st.release=r;});const old=p.run('refreshSheet()');
  await p.st.subscriber({accessToken:'other',expiresAt:Date.now()+3600000,email:'other@fixture.example'});p.st.hold=null;p.st.release();await old;await tick();
  assert.equal(sheets(p).length,n+2);assert.ok(shown(p));assert.equal(p.E('account-email').textContent,'other@fixture.example');}
 // Expiry ends the shared session; disconnect clears.
 p.st.failed=401;await p.run('refreshSheet()');assert.equal(p.st.clears,1);assert.ok(!shown(p)&&note().includes('expired'));
 p.st.failed=0;await connect(p);assert.ok(shown(p));p.run('disconnectGoogle()');assert.equal(p.st.clears,2);assert.ok(!shown(p));assert.equal(over(),'');
 console.log('Passed IT Asset Register page: sample mode, one read per update, escaping, tabs, filters, CSV, 3,000 rows, print, warnings, old figures, missing column, access denied, logout, expiry, disconnect.');
})().catch(e=>{console.error(e);process.exitCode=1});
