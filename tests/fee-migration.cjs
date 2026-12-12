// Fixture-only checks for the Fee Migration dashboard (synthetic rows; no real Sheet data).
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../site/fee-migration/index.html'),'utf8');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
assert.ok(scripts.length>=1,'Page has an inline mapper script');

// ---- Mapper (first inline script) runs with no DOM at all.
const same=(a,b,m)=>assert.equal(JSON.stringify(a),JSON.stringify(b),m);
const mctx=vm.createContext({console});vm.runInContext(scripts[0],mctx);
const F=vm.runInContext('FeeSheet',mctx);
const AHEAD_PRE=['Time','User','Salesforce org','Action','Institute','Programme type','Batch','Academic year','File','Result'];
const arowPre=(i,org='somaiya-prod')=>['2026-12-11 10:0'+i+':00','op'+i+'@fixture.example',org,'verify','16_FIXA','Bachelor Degree','2023-27','2023-24_y1','f.csv','ok'];
const HEAD=['Key','Salesforce org','Institute','Programme type','Batch','Academic year','Step','Step name','Files','Verified','Status','Last result','Last action by','Updated'];
const NAMES={'01':'Fee heads','02':'Category & quota','04':'Fee plan','06a':'Student category & quota (Account)','06b':'Go-ahead: term enrollment','10':'Payments','11':'Reconciliation'};
const row=(o)=>{const r={org:'somaiya-prod',inst:'16_FIXA',prog:'Bachelor Degree',batch:'2023-27',year:'2023-24_y1',files:'1',verified:'0',last:'',by:'op@fixture.example',updated:'2026-12-11 10:00:00',...o};
 const key=[r.org,r.inst,r.prog,r.batch,r.year,r.step].join('|');
 return [key,r.org,r.inst,r.prog,r.batch,r.year,r.step,NAMES[r.step]||('Step '+r.step),r.step==='11'?'':r.files,r.step==='11'?'':r.verified,r.status,r.last,r.by,r.updated];};
const mapOne=(rows,head=HEAD)=>F.mapStatus([head,...rows]);
const year=(...steps)=>{const rows=steps.map(([step,status,files,verified])=>row({step,status,files:files??'1',verified:verified??(status==='Verified'?'1':'0')}));return mapOne(rows).years[0];};
const stage=(...steps)=>year(...steps,['11','Not run']).stage;
const stageRecon=s=>year(['01','Verified'],['11',s]).stage;

assert.deepEqual([...F.STEP_ORDER],['01','02','03','04','05','06','06a','06b','07','08','09','10','11']);
assert.equal(F.PROD_ORG,'somaiya-prod');

// Stage rules (mirror the tool's engine.summary()).
assert.equal(stage(['01','Verified'],['04','Problems']),'Problems to fix');
assert.equal(stage(['01','Verified'],['04','In progress']),'In progress');
assert.equal(stage(['01','In progress'],['04','Locked']),'Ready to start','Downloaded only is still Ready to start');
assert.equal(stage(['01','Locked'],['04','Locked']),'Waiting for previous year');
assert.equal(stage(['01','Verified'],['06a','Locked']),'Waiting for previous year','First unverified step Locked means the year is not open');
assert.equal(stage(['01','Verified'],['06b','Verified'],['10','Verified']),'Ready to reconcile');
assert.equal(stage(['01','Ready'],['04','Locked']),'Ready to start');
assert.equal(stageRecon('Matched'),'Reconciled');
assert.equal(stageRecon('Mismatch'),'Reconciliation mismatch');
assert.equal(stageRecon('Signed off'),'Signed off');
assert.equal(F.stageOf([{step:'01',status:'Verified',files:1,verified:1}],'Not run'),'Ready to reconcile');

// Missing step 11 row → Not run; year with no file steps → Not built.
assert.equal(mapOne([row({step:'01',status:'Verified',verified:'1'})]).years[0].recon.status,'Not run');
const nb=mapOne([row({step:'11',status:'Not run'})]).years[0];assert.equal(nb.stage,'Not built');assert.equal(nb.files,0);

// Progress counts 06a/06b; step 11 never counted in files.
const prog=year(['01','Verified','2','2'],['06a','Verified','1','1'],['06b','In progress','3','1'],['11','Not run']);
assert.equal(prog.files,6);assert.equal(prog.verified,4);assert.equal(prog.nextStep,'Go-ahead: term enrollment');
same(prog.steps.map(s=>s.step),['01','06a','06b']);

// Duplicate step-11 rows (tool's reconciliation workbook quirk): the reconciliation row wins, files unchanged.
const dup=mapOne([row({step:'01',status:'Verified',verified:'1'}),row({step:'11',status:'Matched',last:'0 of 40 students differ'}),
 [...row({step:'11',status:'Ready'}).slice(0,8),'1','0','Ready','','op@fixture.example','2026-12-11 10:05:00']]).years[0];
assert.equal(dup.recon.status,'Matched');assert.equal(dup.files,1);assert.equal(dup.stage,'Reconciled');

// Signed off by comes from step 11's Last result, only when Signed off.
assert.equal(F.signedOffBy('0 of 120 students differ; signed off by Lead Fixture','Signed off'),'Lead Fixture');
assert.equal(F.signedOffBy('signed off by Lead Fixture','Signed off'),'Lead Fixture');
assert.equal(F.signedOffBy('signed off by Lead Fixture','Matched'),'');
assert.equal(year(['01','Verified'],['11','Signed off']).signedBy,'',"No 'signed off by' text → blank");
assert.equal(mapOne([row({step:'01',status:'Verified',verified:'1'}),row({step:'11',status:'Signed off',last:'0 of 9 students differ; signed off by Lead Fixture'})]).years[0].signedBy,'Lead Fixture');

// The UAT trial view maps the somaiya-uat rows instead, and counts production rows as the other org.
assert.equal(F.UAT_ORG,'somaiya-uat');
const trialView=F.mapStatus([HEAD,row({step:'01',status:'Verified',verified:'1'}),row({org:'somaiya-uat',step:'01',status:'Problems'}),row({org:'somaiya-uat',step:'11',status:'Not run'})],'somaiya-uat');
assert.equal(trialView.years.length,1);assert.equal(trialView.years[0].stage,'Problems to fix');assert.equal(trialView.otherOrgRows,1);
assert.equal(F.mapActivity(AHEAD_PRE,[arowPre(1,'somaiya-uat'),arowPre(2)],'somaiya-uat').rows.length,1);
// Other orgs (UAT trial) excluded and counted.
const mixed=mapOne([row({step:'01',status:'Verified',verified:'1'}),row({org:'somaiya-uat',step:'01',status:'Problems'}),row({org:'somaiya-uat',step:'11',status:'Not run'})]);
assert.equal(mixed.years.length,1);assert.equal(mixed.otherOrgRows,2);assert.equal(mixed.years[0].stage,'Ready to reconcile');

// Reordered columns give the same result; headers matched by name (case/space tolerant).
const order=[13,12,11,10,9,8,7,6,5,4,3,2,1,0];
const re=F.mapStatus([order.map(i=>' '+HEAD[i].toUpperCase()+' '),...[row({step:'01',status:'Verified',verified:'1'}),row({step:'04',status:'Problems'})].map(r=>order.map(i=>r[i]))]);
assert.equal(re.years[0].stage,'Problems to fix');assert.equal(re.years[0].institute,'16_FIXA');

// Missing header → error naming it.
assert.throws(()=>F.mapStatus([HEAD.filter(h=>h!=='Status'),row({step:'01',status:'Verified'})]),/Status tab is missing: Status/);
assert.throws(()=>F.mapStatus([]),/Status tab is missing/);

// Unexpected step-11 status: not used as a reconciliation result, but warned about.
const odd11=mapOne([row({step:'01',status:'Verified',verified:'1'}),row({step:'11',status:'Signed Off'})]);
assert.equal(odd11.years[0].recon.status,'Not run');assert.ok(odd11.warnings.some(w=>w.includes('Signed Off')),'Unexpected step-11 status is warned');
// Unknown status: kept as written, neither done nor problem, warned.
const odd=mapOne([row({step:'01',status:'Verified',verified:'1'}),row({step:'04',status:'Paused'}),row({step:'11',status:'Not run'})]);
assert.equal(odd.years[0].steps[1].status,'Paused');assert.equal(odd.years[0].stage,'In progress');
assert.ok(odd.warnings.some(w=>w.includes('Paused')));

// Next step only for working stages.
assert.equal(year(['01','Verified'],['04','Problems'],['11','Not run']).nextStep,'Fee plan');
assert.equal(year(['01','Verified'],['11','Matched']).nextStep,'');
assert.equal(year(['01','Locked'],['11','Not run']).nextStep,'');
assert.equal(year(['01','Verified'],['11','Not run']).nextStep,'');

// Grouping, sorting, last action, totals.
const many=mapOne([
 row({inst:'21_FIXB',step:'01',status:'Problems'}),
 row({year:'2024-25_y2',step:'01',status:'Locked'}),
 row({step:'01',status:'Verified',verified:'1'}),row({step:'11',status:'Signed off',last:'signed off by Lead Fixture'}),
 row({batch:'2024-28',step:'01',status:'Verified',verified:'1'}),row({batch:'2024-28',step:'11',status:'Mismatch',last:'3 of 40 students differ'}),
]);
same(many.years.map(y=>[y.institute,y.batch,y.year]),[['16_FIXA','2023-27','2023-24_y1'],['16_FIXA','2023-27','2024-25_y2'],['16_FIXA','2024-28','2023-24_y1'],['21_FIXB','2023-27','2023-24_y1']]);
assert.equal(many.years[0].lastBy,'op@fixture.example');assert.equal(many.years[0].updated,'2026-12-11 10:00:00');
assert.equal(many.years[0].recon.lastResult,'signed off by Lead Fixture');
same(F.totals(many.years),{institutes:2,years:4,signedOff:1,reconciled:1,inProgress:2,problems:2,files:4,verified:2});
// inProgress = In progress + Problems to fix + Ready to reconcile + Reconciliation mismatch (as the tool counts it)
const ip=mapOne([row({step:'01',status:'Verified',verified:'1'}),row({inst:'21_FIXB',step:'01',status:'Problems'})]);
assert.equal(F.totals(ip.years).inProgress,2);

// Cell text is data: kept verbatim for the UI to escape.
assert.equal(mapOne([row({inst:'<img src=x onerror=alert(1)>',step:'01',status:'Verified',verified:'1'})]).years[0].institute,'<img src=x onerror=alert(1)>');

// ---- Activity: bounded read and mapping.
assert.equal(F.ACTIVITY_WINDOW,200);assert.equal(F.ACTIVITY_SHOW,50);assert.equal(F.ACTIVITY_EVERY_MS,120000);
assert.equal(F.activityRange([['Time'],['a'],['b']]),'Activity!A2:J3');
assert.equal(F.activityRange([['Time']]),'');
assert.equal(F.activityRange([]),'');
assert.equal(F.activityRange([['Time'],...Array.from({length:2000},(_,i)=>['t'+i])]),'Activity!A1802:J2001');
const AHEAD=['Time','User','Salesforce org','Action','Institute','Programme type','Batch','Academic year','File','Result'];
const arow=(i,org='somaiya-prod')=>[`2026-12-11 ${String(Math.floor(i/60)).padStart(2,'0')}:${String(i%60).padStart(2,'0')}:00`,`op${i}@fixture.example`,org,'verify','16_FIXA','Bachelor Degree','2023-27','2023-24_y1','01_Fee_Heads/f.xlsx','All 3 checked rows are in SF.'];
const act=F.mapActivity(AHEAD,[...Array.from({length:60},(_,i)=>arow(i)),arow(70,'somaiya-uat'),arow(71,'somaiya-uat')]);
assert.equal(act.rows.length,50);assert.equal(act.otherOrgRows,2);
assert.equal(act.rows[0].user,'op59@fixture.example','Newest first');assert.equal(act.rows[49].user,'op10@fixture.example');
same(Object.keys(act.rows[0]),['time','user','action','institute','programme','batch','year','file','result']);
const tie=F.mapActivity(AHEAD,[arow(1),[...arow(1).slice(0,1),'later@fixture.example',...arow(1).slice(2)]]);
assert.equal(tie.rows[0].user,'later@fixture.example','Same time: later sheet row first');
const rev=[9,8,7,6,5,4,3,2,1,0];
assert.equal(F.mapActivity(rev.map(i=>AHEAD[i]),[rev.map(i=>arow(5)[i])]).rows[0].user,'op5@fixture.example','Activity headers matched by name');
assert.throws(()=>F.mapActivity(AHEAD.slice(1),[]),/Activity tab is missing: Time/);

console.log('Passed Fee Migration mapping: stage rules, 06a/06b, step 11 duplicates, sign-off, other orgs, headers by name, totals, activity window.');

// ---- Page lifecycle (all inline scripts, fake DOM and fake Google).
assert.ok(!html.includes('localStorage'));assert.ok(!html.includes('sessionStorage'));assert.ok(!html.includes('client_secret'));
assert.ok(html.includes('shared/session.js?v=')&&html.includes('shared/table-sort.js?v=')&&html.includes('shared/embed.js?v='));
function page({sheetId='',toolUrl='',source=scripts.join('\n')}={}){
 const setConst=(src,name,value)=>{const re=new RegExp(name+"='[^']*'");assert.ok(re.test(src),'Page defines '+name);return src.replace(re,name+'='+JSON.stringify(value));};
 const code=setConst(setConst(source,'SHEET_ID',sheetId),'TOOL_URL',toolUrl);
 const el=()=>({value:'',textContent:'',innerHTML:'',href:'',hidden:false,disabled:false,title:'',open:false,classList:{toggle(){},add(){},remove(){}},addEventListener(){},showModal(){this.open=true},close(){this.open=false}});
 const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],el()]));
 const st={callback:null,subscriber:null,failed:0,failOn:'',tokenRequests:0,requests:[],clears:0,status:null,activity:null,colA:null,win:null};
 const oauth={initTokenClient(o){st.callback=o.callback;return {requestAccessToken(){st.tokenRequests++}}},hasGrantedAllScopes(){return true}};
 const window={location:{origin:'http://127.0.0.1:8765'},SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com'},google:{accounts:{oauth2:oauth}},addEventListener(){},SomaiyaSession:{subscribe(fn){st.subscriber=fn},set(){},clear(){st.clears++}}};
 const ctx={console,window,google:window.google,Intl,Date,URL,Blob,AbortSignal,setInterval(){},setTimeout(){},clearTimeout(){},
  document:{hidden:false,getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(){return[]},addEventListener(){}},
  fetch:async(url,opts)=>{st.requests.push(decodeURIComponent(url));assert.equal(opts.cache,'no-store');assert.ok(opts.headers.Authorization.startsWith('Bearer '));
   const u=decodeURIComponent(url);if(st.failed&&(!st.failOn||u.includes(st.failOn)))return {ok:false,status:st.failed};
   const body=u.includes('userinfo')?{email:'viewer@fixture.example'}:u.includes('Status!A:N')?{values:st.status}:u.includes('Activity!1:1')?{values:[st.activity[0]]}:u.includes('Activity!A:A')?{values:st.colA}:u.includes('/values/Activity!')?{values:st.win}:{};
   return {ok:true,json:async()=>body};}};
 vm.createContext(ctx);vm.runInContext(code,ctx);
 return {st,elements,run:s=>vm.runInContext(s,ctx),E:id=>elements.get(id)};
}
const STATUS=[HEAD,
 row({inst:'<img src=x onerror=alert(1)>',step:'01',status:'Verified',verified:'1'}),row({inst:'<img src=x onerror=alert(1)>',step:'11',status:'Signed off',last:'0 of 5 students differ; signed off by Lead Fixture'}),
 row({step:'01',status:'Verified',verified:'1'}),row({step:'04',status:'Problems',last:'2 problem(s) in 160 rows'}),row({step:'11',status:'Not run'}),
 row({batch:'2024-28',step:'01',status:'Verified',verified:'1'}),row({batch:'2024-28',step:'11',status:'Mismatch',last:'=HYPERLINK("x")'}),
 row({org:'somaiya-uat',step:'01',status:'Problems'})];
const ACTIVITY=[AHEAD,...Array.from({length:3},(_,i)=>arow(i))];
const connect=async p=>{p.run('initializeGoogle();connectGoogle()');await p.st.callback({access_token:'fixture-access-token',expires_in:3600});await new Promise(r=>setImmediate(r));};
const activityReads=p=>p.st.requests.filter(u=>u.includes('Activity!')).length;
(async()=>{
 // Not set up: no Sheet ID → no Sheets request at all.
 const blank=page();Object.assign(blank.st,{status:STATUS,activity:ACTIVITY,colA:ACTIVITY.map(r=>[r[0]]),win:ACTIVITY.slice(1)});
 await connect(blank);
 assert.equal(blank.st.requests.filter(u=>u.includes('sheets.googleapis.com')).length,0,'No Sheet requests before the Sheet exists');
 assert.equal(blank.E('setup-note').hidden,false);assert.ok(blank.E('setup-note').textContent.includes('not set up yet'));
 assert.equal(blank.E('tool-link').hidden,true);

 // The tests still control the Sheet ID once a real one is filled in.
 const filled=scripts.join('\n').replace("SHEET_ID=''","SHEET_ID='real-sheet-id'").replace("TOOL_URL=''","TOOL_URL='https://real.example/'");
 const blank2=page({source:filled});Object.assign(blank2.st,{status:STATUS,activity:ACTIVITY,colA:ACTIVITY.map(r=>[r[0]]),win:ACTIVITY.slice(1)});
 await connect(blank2);assert.equal(blank2.st.requests.filter(u=>u.includes('sheets.googleapis.com')).length,0,'Blank fixture ID overrides a filled-in Sheet ID');
 // Configured.
 const p=page({sheetId:'fixture-sheet-id',toolUrl:'https://fee.fixture.example/'});Object.assign(p.st,{status:STATUS,activity:ACTIVITY,colA:ACTIVITY.map(r=>[r[0]]),win:ACTIVITY.slice(1)});
 await connect(p);
 assert.equal(p.E('account-email').textContent,'viewer@fixture.example');
 assert.ok(p.st.requests.some(u=>u.includes('/spreadsheets/fixture-sheet-id/values/Status!A:N')));
 assert.ok(p.st.requests.some(u=>u.includes('/values/Activity!A2:J4')),'Activity window read');
 assert.equal(p.E('setup-note').hidden,true);
 assert.equal(p.E('tool-link').hidden,false);assert.equal(p.E('tool-link').href,'https://fee.fixture.example/');
 assert.equal(p.run('years.length'),3);
 assert.ok(p.E('tiles').innerHTML.includes('Signed off'));assert.ok(p.E('tiles').innerHTML.includes('not listed'));
 assert.ok(p.E('other-org-note').textContent.includes('1 UAT trial row'));assert.equal(p.E('other-org-note').hidden,false);
 for(const id of ['year-rows','institute-rows']){assert.ok(p.E(id).innerHTML.includes('&lt;img'),id+' escapes cells');assert.ok(!p.E(id).innerHTML.includes('<img src=x'),id+' has no raw HTML');}
 assert.ok(p.E('year-rows').innerHTML.includes('Problems to fix'));assert.ok(p.E('year-rows').innerHTML.includes('Fee plan'));
 assert.ok(p.E('activity-list').innerHTML.includes('op2@fixture.example'));
 // Filters.
 p.E('filter-stage').value='Problems to fix';assert.equal(p.run('filtered().length'),1);
 p.E('filter-stage').value='';p.E('search').value='lead fixture';assert.equal(p.run('filtered().length'),1);
 p.E('search').value='';p.E('filter-institute').value='16_FIXA';assert.equal(p.run('filtered().length'),2);
 p.E('filter-institute').value='';
 // Details dialog lists the steps.
 p.run("showYear(years.find(y=>y.stage==='Problems to fix').key)");assert.ok(p.E('details').open);
 assert.ok(p.E('detail-body').innerHTML.includes('2 problem(s) in 160 rows'));assert.ok(p.E('detail-body').innerHTML.includes('Fee plan'));
 // CSV: formula-safe, no auth state.
 assert.ok(p.run("csvCell('=HYPERLINK(\"x\")')").startsWith('"\''));
 const csv=p.run('csvText(years)');assert.ok(csv.includes("'=HYPERLINK"));assert.ok(!csv.includes('fixture-access-token'));assert.ok(csv.startsWith('"Institute"'));
 // Activity at most every 2 minutes.
 const before=activityReads(p);await p.run('refreshSheet()');assert.equal(activityReads(p),before,'Activity not re-read within 2 minutes');
 p.run('activityAt=0');await p.run('refreshSheet()');assert.ok(activityReads(p)>before);
 // An Activity failure does not hide Status.
 p.run('activityAt=0');Object.assign(p.st,{failed:400,failOn:'Activity!'});await p.run('refreshSheet()');
 assert.equal(p.run('years.length'),3);assert.ok(p.E('activity-note').textContent.length>0);Object.assign(p.st,{failed:0,failOn:''});
 // Missing header: clear error, no partial numbers.
 p.st.status=[HEAD.filter(h=>h!=='Status'),...STATUS.slice(1)];await p.run('refreshSheet()');
 assert.equal(p.run('years.length'),0);assert.ok(p.E('data-note').textContent.includes('missing: Status'));
 p.st.status=STATUS;await p.run('refreshSheet()');assert.equal(p.run('years.length'),3);
 // Sheet exists but the app has not written its tabs yet (Google answers 400 for an unknown range): clear note, no stale data.
 Object.assign(p.st,{failed:400,failOn:'Status!'});await p.run('refreshSheet()');
 assert.equal(p.run('years.length'),0);assert.equal(p.st.clears,0);
 assert.ok(p.E('data-note').textContent.includes('no Status tab yet'),p.E('data-note').textContent);
 assert.ok(!p.E('data-note').textContent.includes('could not be reached'));
 Object.assign(p.st,{failed:0,failOn:''});await p.run('refreshSheet()');assert.equal(p.run('years.length'),3);
 // No access to the Sheet: data cleared, session kept.
 p.st.failed=403;await p.run('refreshSheet()');assert.equal(p.run('years.length'),0);
 assert.ok(p.E('data-note').textContent.includes('not available to this account'));assert.equal(p.run('authState.authenticated'),true);assert.equal(p.st.clears,0);
 p.st.failed=0;await p.run('refreshSheet()');assert.equal(p.run('years.length'),3);
 // Global logout clears the view; shared session reconnects without a popup.
 await p.st.subscriber({accessToken:'',expiresAt:0,reason:'Fixture global logout'});assert.equal(p.run('years.length'),0);assert.equal(p.E('details').open,false);
 await p.st.subscriber({accessToken:'fixture-shared-token',expiresAt:Date.now()+3600000,email:'shared@fixture.example'});await new Promise(r=>setImmediate(r));
 assert.equal(p.run('years.length'),3);assert.equal(p.st.tokenRequests,1);
 // Production / UAT trial switch: same rows, no new Google request, clear trial label.
 const reqs=p.st.requests.length;
 assert.equal(p.E('org-view').value,'prod');assert.equal(p.E('trial-note').hidden,true);
 p.E('org-view').value='uat';p.run('changeView()');
 assert.equal(p.st.requests.length,reqs,'switching does not read the Sheet again');
 assert.equal(p.run('years.length'),1);assert.ok(p.E('year-rows').innerHTML.includes('Problems to fix'));
 assert.equal(p.E('trial-note').hidden,false);assert.ok(p.E('trial-note').textContent.includes('not real migration progress'));
 assert.ok(p.E('other-org-note').textContent.includes('production row'));
 assert.ok(p.run('exportName()').startsWith('fee-migration-uat-trial-'));
 p.E('org-view').value='prod';p.run('changeView()');assert.equal(p.run('years.length'),3);assert.equal(p.E('trial-note').hidden,true);
 assert.ok(p.run('exportName()').startsWith('fee-migration-production-'));
 // Expiry propagates globally.
 p.st.failed=401;await p.run('refreshSheet()');assert.equal(p.st.clears,1);assert.equal(p.run('years.length'),0);
 console.log('Passed Fee Migration page: not set up, reads, escaping, filters, details, safe CSV, activity cadence, header errors, access denied, logout, shared session, expiry.');
})().catch(e=>{console.error(e);process.exitCode=1});
