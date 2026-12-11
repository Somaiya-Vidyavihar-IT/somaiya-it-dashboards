// Fixture-only checks for the Fee Migration dashboard (synthetic rows; no real Sheet data).
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const html=fs.readFileSync(path.join(__dirname,'../site/fee-migration/index.html'),'utf8');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
assert.ok(scripts.length>=1,'Page has an inline mapper script');

// ---- Mapper (first inline script) runs with no DOM at all.
const same=(a,b,m)=>assert.equal(JSON.stringify(a),JSON.stringify(b),m);
const mctx=vm.createContext({console});vm.runInContext(scripts[0],mctx);
const F=vm.runInContext('FeeSheet',mctx);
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
module.exports={html,scripts};
