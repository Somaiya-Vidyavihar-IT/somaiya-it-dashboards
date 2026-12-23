// Fixture-only checks for the NetSuite Sync dashboard (made-up rows; no real Sheet data).
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const dir=path.join(__dirname,'../site/netsuite-sync');
const html=fs.readFileSync(path.join(dir,'index.html'),'utf8');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
const same=(a,b,m)=>assert.equal(JSON.stringify(a),JSON.stringify(b),m);

// ---- Mapper (first inline script) runs with no DOM at all.
const mctx=vm.createContext({console});vm.runInContext(scripts[0],mctx);
const N=vm.runInContext('NsSheet',mctx);
const T='2026-12-17';
const d=o=>({institute:'Inst A',records:5,successful:5,syncedUpTo:T,lastSent:T+' 11:05',countsDate:T,ok:0,failed:0,pending:0,...o});
const m=o=>({institute:'Inst A',records:5,successful:5,categories:'Domestic',lastSent:T+' 11:05',countsDate:T,ok:0,failed:0,pending:0,...o});
const day=(upTo,o={})=>N.dailyStatus(d({syncedUpTo:upTo,...o}),T).label;
assert.equal(day('2026-12-17'),'Up to date');assert.equal(day('2026-12-14'),'Up to date');
assert.equal(day('2026-12-13'),'Lagging');assert.equal(day('2026-11-17'),'Lagging');
assert.equal(day('2026-11-16'),'Behind');
assert.equal(day('2026-12-20'),'Up to date','A future date is not behind');
assert.equal(day(''),'Behind','A success without a date cannot be up to date');
assert.equal(day('',{records:0,successful:0}),'Not started');
assert.equal(day('2026-12-17',{pending:2}),'Failure pending (2)');
assert.equal(day('',{successful:0,pending:1}),'Failure pending (1)','Pending comes before no successful sync');
assert.equal(day('',{successful:0}),'No successful sync');
const tone=(upTo,o)=>N.dailyStatus(d({syncedUpTo:upTo,...o}),T).tone;
same([tone(T),tone('2026-12-13'),tone('2026-01-01'),tone(T,{pending:1}),tone('',{records:0}),tone('',{successful:0})],['green','amber','red','red','grey','red']);
assert.equal(N.demandStatus(m({})).label,'Synced');assert.equal(N.demandStatus(m({records:0,successful:0})).label,'Not started');
assert.equal(N.demandStatus(m({pending:3})).label,'Failure pending (3)');assert.equal(N.demandStatus(m({successful:0})).label,'No successful sync');
assert.equal(N.sentToday(d({ok:4}),T),'4 ok');
assert.equal(N.sentToday(d({ok:4,failed:1}),T),'4 ok / 1 failed');
assert.equal(N.sentToday(d({failed:2}),T),'0 ok / 2 failed');
assert.equal(N.sentToday(d({}),T),'-');
assert.equal(N.sentToday(d({countsDate:'2026-12-16',ok:4}),T),'Not read yet today');
assert.equal(N.fmtDate('2026-12-16'),'16-Dec-26');assert.equal(N.fmtTime('2026-12-17 11:05'),'17-Dec-26 11:05');
assert.equal(N.fmtDate(''),'-');assert.equal(N.fmtTime(''),'-');
assert.equal(N.summary([d({ok:9,failed:1,pending:2}),d({records:0,successful:0})],T),'Started: 1 / 2 | Pending failures: 2 | Sent today: 9 ok, 1 failed');
assert.ok(N.summary([d({countsDate:'2026-12-16',ok:9})],T).endsWith('Sent today: not read yet today'));
// Demand failures are not saved in Salesforce: never shown as "0". Once a failed record exists, they are counted.
assert.equal(N.failuresRecorded([m({}),m({records:0,successful:0})]),false);assert.equal(N.failuresRecorded([m({}),m({records:3,successful:2})]),true);
assert.equal(N.summary([m({ok:2}),m({records:0,successful:0})],T,false),'Started: 1 / 2 | Pending failures: not recorded | Sent today: 2 ok');
assert.equal(N.summary([m({countsDate:'2026-12-16'})],T,false),'Started: 1 / 1 | Pending failures: not recorded | Sent today: not read yet today');
// Freshness.
const at=t=>Date.parse('2026-12-17T'+t+':00+05:30'),info=o=>({asOf:'2026-12-17 14:00',attempt:'2026-12-17 14:00',result:'ok',institutes:1,outside:0,...o});
assert.equal(N.freshness(info({}),at('15:30')),'','90 minutes is still fine');
assert.ok(N.freshness(info({}),at('15:31')).includes('1 h 31 min'));
const bad=N.freshness(info({attempt:'2026-12-17 14:30',result:'salesforce-http-500'}),at('14:31'));
assert.ok(bad.includes('failed')&&bad.includes('17-Dec-26 14:30')&&bad.includes('salesforce-http-500')&&bad.includes('17-Dec-26 14:00'),bad);
assert.ok(/^The last read of Salesforce failed/.test(bad));assert.ok(/^The last update of the status Sheet failed/.test(N.freshness(info({result:'sheet-http-500'}),at('14:01'))),'A Sheet error does not blame Salesforce');
assert.ok(N.freshness(info({asOf:''}),at('14:01')).length>0,'An unknown read time is never shown as fine');
// Mapping: columns by name, in any order and case.
const HEAD={info:['Data as of','Last attempt','Last result','Institutes','Records outside SVU'],
 daily:['Institute','Records','Successful','Synced up to','Last sent','Counts date','Sent ok','Sent failed','Pending'],
 demand:['Institute','Records','Successful','Categories','Last sent','Counts date','Sent ok','Sent failed','Pending'],
 failures:['Sync','Institute','Date','Bank account','Category','Last failed','Failed attempts']};
const XSS='<img src=x onerror=alert(1)>';
const nowIst=new Date(Date.now()+19800000).toISOString(),DAY=nowIst.slice(0,10),MIN=DAY+' '+nowIst.slice(11,16);
const sheet=()=>({info:[HEAD.info,[MIN,MIN,'ok','3','2']],
 daily:[HEAD.daily,['Inst A','10','9',DAY,MIN,DAY,'4','1','2'],['Inst B','3','3','2026-01-05','2026-01-06 10:00',DAY,'0','0','0'],[XSS,'1','0','',MIN,DAY,'0','1','1']],
 demand:[HEAD.demand,['Inst A','2','2','Domestic, International',MIN,DAY,'1','0','0'],['Inst B','0','0','','',DAY,'0','0','0'],[XSS,'1','0','',MIN,DAY,'0','1','1']],
 failures:[HEAD.failures,['Daily','Inst A','2026-12-16','Bank One','',MIN,'3'],['Daily','Inst A','','','',MIN,'1'],['Daily',XSS,'2026-12-11',XSS,'',MIN,'1'],['Demand',XSS,'2026-12-12','',XSS,MIN,'1']]});
const mapped=N.map(sheet());
same([mapped.daily.length,mapped.demand.length,mapped.failures.length,mapped.info.outside],[3,3,4,2]);
same(mapped.daily[0],{institute:'Inst A',records:10,successful:9,syncedUpTo:DAY,lastSent:MIN,countsDate:DAY,ok:4,failed:1,pending:2});
const flipped=sheet();for(const t of Object.keys(flipped))flipped[t]=flipped[t].map((r,i)=>[...r].reverse().map(c=>i?c:' '+c.toUpperCase()+' '));
same(N.map(flipped),mapped,'Columns are matched by name');
for(const [tab,col,label] of [['daily','Pending','Daily'],['demand','Categories','Demand'],['failures','Sync','Failures'],['failures','Bank account','Failures'],['info','Last result','Info']]){
 const s=sheet(),i=s[tab][0].indexOf(col);s[tab]=s[tab].map(r=>r.filter((_,j)=>j!==i));assert.throws(()=>N.map(s),new RegExp(label+' tab is missing: '+col));}
assert.throws(()=>N.map({...sheet(),info:[HEAD.info]}),/Info tab is empty/);
assert.throws(()=>N.map({...sheet(),daily:undefined}),/Daily tab is missing/);
{const s=sheet();s.daily[1][8]='x';assert.throws(()=>N.map(s),/Daily tab.*Pending.*not a number/);}
{const s=sheet();s.daily[1][8]='';assert.throws(()=>N.map(s),/not a number/,'A blank count is not 0');}
assert.equal(N.SHEET_ID,'','Not live yet');
console.log('Passed NetSuite Sync mapping: status rules and limits, sent today, freshness, columns by name, unreadable counts.');

// ---- Page (all scripts, fake DOM and fake Google).
for(const word of ['localStorage','sessionStorage','indexedDB','client_secret'])assert.ok(!html.includes(word),'Page does not use '+word);
assert.ok(html.includes('auth/spreadsheets.readonly')&&!/auth\/spreadsheets['" ]/.test(html),'Read-only Sheets scope');
const sampleJs=fs.readFileSync(path.join(dir,'sample.js'),'utf8');
function page(sheetId=''){
 const all=scripts.join('\n');assert.ok(all.includes("SHEET_ID=''"));
 const el=()=>({value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,title:'',open:false,classList:{add(){},remove(){}},addEventListener(){},showModal(){this.open=true},close(){this.open=false}});
 const elements=new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(x=>[x[1],el()]));
 const st={requests:[],clears:0,failed:0,sheet:sheet(),sampleRead:0,network:false};
 const oauth={initTokenClient(o){st.callback=o.callback;return {requestAccessToken(){}}},hasGrantedAllScopes(){return true}};
 const window={SOMAIYA_CONFIG:{googleClientId:'fixture.apps.googleusercontent.com'},google:{accounts:{oauth2:oauth}},addEventListener(){},SomaiyaSession:{subscribe(fn){st.subscriber=fn},set(){},clear(){st.clears++}}};
 const ctx={console,window,google:window.google,Intl,Date,AbortSignal,setInterval(){},setTimeout(){},clearTimeout(){},
  document:{hidden:false,getElementById(id){assert.ok(elements.has(id),'Missing element '+id);return elements.get(id)},querySelectorAll(){return[]},addEventListener(){}},
  fetch:async(url,opts)=>{const u=decodeURIComponent(url);st.requests.push(u);assert.equal(opts.cache,'no-store');assert.ok(opts.headers.Authorization.startsWith('Bearer '));
   if(u.includes('userinfo'))return {ok:true,json:async()=>({email:'viewer@fixture.example'})};
   if(st.hold)await st.hold;
   if(st.network)throw new TypeError('Failed to fetch');
   if(st.failed)return {ok:false,status:st.failed};
   return {ok:true,json:async()=>({valueRanges:['info','daily','demand','failures'].map(k=>({values:st.sheet[k]}))})};}};
 vm.createContext(ctx);vm.runInContext(sampleJs,ctx);
 const sample=window.NS_SAMPLE;Object.defineProperty(window,'NS_SAMPLE',{get(){st.sampleRead++;return sample}});
 vm.runInContext(all.replace("SHEET_ID=''",'SHEET_ID='+JSON.stringify(sheetId)),ctx);
 return {st,run:s=>vm.runInContext(s,ctx),E:id=>elements.get(id)};
}
const tick=()=>new Promise(r=>setImmediate(r));
const connect=async p=>{p.run('initializeGoogle();connectGoogle()');await p.st.callback({access_token:'fixture-access-token',expires_in:3600});await tick();};
const sheets=p=>p.st.requests.filter(u=>u.includes('sheets.googleapis.com'));
(async()=>{
 // Not live: made-up data under a notice, and no Sheets request even when signed in.
 const s=page();
 assert.equal(s.E('sample-note').hidden,false);assert.ok(s.E('daily-rows').innerHTML.includes('Sample Institute of Arts'));
 for(const kind of ['Up to date','Lagging','Behind','Failure pending (2)','Not started'])assert.ok(s.E('daily-rows').innerHTML.includes(kind),'Sample shows '+kind);
 assert.equal(s.E('demand-note').hidden,false,'The sample shows the present position');assert.ok(!s.E('demand-rows').innerHTML.includes('Failure pending'));
 assert.equal(s.E('stale-note').hidden,true);assert.equal(s.E('google-connect').hidden,true);
 await s.st.subscriber({accessToken:'t',expiresAt:Date.now()+3600000,email:'viewer@fixture.example'});await s.run('refreshSheet()');
 s.run('disconnectGoogle()');assert.ok(!s.E('data-note').textContent.includes('Disconnected'),'No false warning over sample data');
 assert.equal(sheets(s).length,0);assert.ok(s.E('daily-rows').innerHTML.includes('Sample Institute'));

 // Live: one request for the four tabs; the sample is never used.
 const p=page('fixture-sheet-id');
 assert.equal(p.E('sample-note').hidden,true);assert.equal(p.E('demand-note').hidden,true,'Nothing is claimed before the Sheet is read');assert.ok(p.E('daily-rows').innerHTML.includes('Connect with Google'));
 await connect(p);
 assert.equal(p.st.sampleRead,0);assert.equal(sheets(p).length,1);
 assert.ok(sheets(p)[0].endsWith('/spreadsheets/fixture-sheet-id/values:batchGet?ranges=Info!A:E&ranges=Daily!A:I&ranges=Demand!A:I&ranges=Failures!A:G'));
 const rows=k=>p.E(k+'-rows').innerHTML;
 assert.ok(rows('daily').includes('4 ok / 1 failed'));assert.ok(rows('daily').includes('Failure pending (2)'));assert.ok(rows('demand').includes('Domestic, International'));
 assert.equal(p.E('daily-summary').textContent,'Started: 3 / 3 | Pending failures: 3 | Sent today: 4 ok, 2 failed');
 assert.ok(p.E('outside-note').textContent.startsWith('2 sync records are not counted above'));
 assert.ok(p.E('data-label').textContent.startsWith('Data as of '));
 assert.equal(p.E('demand-note').hidden,true,'A failed Demand record exists, so failures are counted');
 // Cells are text.
 p.run('showFailures("daily",data.daily[2].institute)');assert.ok(p.E('detail-body').innerHTML.includes('&lt;img')&&!p.E('detail-body').innerHTML.includes('<img'),'The bank account is escaped');
 p.run('showFailures("demand",data.demand[2].institute)');
 for(const id of ['daily-rows','demand-rows','detail-body']){assert.ok(p.E(id).innerHTML.includes('&lt;img'),id+' escapes cells');assert.ok(!p.E(id).innerHTML.includes('<img'),id+' has no raw HTML');}
 p.run('closeDetails()');
 // A filter narrows its own table only.
 p.E('daily-filter').value='Behind';p.run("renderTable('daily');renderTable('demand')");
 assert.ok(rows('daily').includes('Inst B')&&!rows('daily').includes('Inst A'));assert.ok(rows('demand').includes('Inst A'));
 p.E('daily-filter').value='Lagging';p.run("renderTable('daily')");assert.ok(rows('daily').includes('No institute has this status'));
 assert.ok(p.E('daily-summary').textContent.includes('3 / 3'),'The summary always covers all institutes');
 p.E('daily-filter').value='';p.run("renderTable('daily')");
 // Failed dates: this institute and this sync only; an unknown date is "-".
 p.run("showFailures('daily','Inst A')");assert.ok(p.E('details').open);assert.equal(p.E('detail-title').textContent,'Inst A');
 const body=p.E('detail-body').innerHTML;assert.ok(body.includes('16-Dec-26')&&body.includes('<td>-</td>')&&!body.includes('11-Dec-26')&&!body.includes('12-Dec-26'));assert.ok(!body.includes('Category'));
 assert.ok(body.includes('<th>Bank account</th>')&&body.includes('<td>Bank One</td>'));
 p.run("showFailures('demand',data.demand[2].institute)");assert.ok(!p.E('detail-body').innerHTML.includes('Bank account'));p.run("showFailures('daily','Inst A')");
 // Fixed meanwhile: the open list closes by itself.
 p.st.sheet.failures=[HEAD.failures];p.st.sheet.daily[1][8]='0';await p.run('refreshSheet()');assert.equal(p.E('details').open,false);
 // No failed Demand record: the page says that failures are not recorded, and never "0".
 {const old=p.st.sheet.demand;p.st.sheet.demand=old.slice(0,3);await p.run('refreshSheet()');
  assert.equal(p.E('demand-note').hidden,false);assert.ok(p.E('demand-summary').textContent.includes('Pending failures: not recorded'));assert.ok(!p.E('daily-summary').textContent.includes('not recorded'));
  p.st.sheet.demand=old;await p.run('refreshSheet()');assert.equal(p.E('demand-note').hidden,true);}
 // Temporary errors keep the figures and say so.
 const kept=()=>{assert.ok(rows('daily').includes('Inst A'));assert.ok(p.E('data-note').textContent.includes('may be out of date'),p.E('data-note').textContent);};
 p.st.failed=500;await p.run('refreshSheet()');kept();p.st.failed=0;p.st.network=true;await p.run('refreshSheet()');kept();assert.ok(p.E('data-note').textContent.includes('Check your network'));
 p.st.network=false;await p.run('refreshSheet()');assert.ok(!p.E('data-note').textContent.includes('out of date'));
 // A failed Salesforce read shows a warning above the figures.
 p.st.sheet.info[1][2]='salesforce-login';await p.run('refreshSheet()');assert.equal(p.E('stale-note').hidden,false);assert.ok(p.E('stale-note').textContent.includes('salesforce-login'));
 p.st.sheet.info[1][2]='ok';
 // A missing column: the error, no rows.
 const good=p.st.sheet.daily;p.st.sheet.daily=good.map(r=>r.slice(0,8));await p.run('refreshSheet()');
 assert.ok(rows('daily').includes('Daily tab is missing: Pending')&&!rows('daily').includes('Inst A')&&!rows('demand').includes('Inst A'));assert.equal(p.E('daily-summary').textContent,'');
 p.st.sheet.daily=good;await p.run('refreshSheet()');assert.ok(rows('daily').includes('Inst A'));
 // Not shared with this account: figures cleared, Google session kept.
 p.st.failed=403;await p.run('refreshSheet()');assert.ok(rows('daily').includes('not shared with it')&&!rows('daily').includes('Inst A'));
 assert.equal(p.run('authState.authenticated'),true);assert.equal(p.st.clears,0);
 p.st.failed=0;await p.run('refreshSheet()');assert.ok(rows('daily').includes('Inst A'));
 // Logout elsewhere clears; a shared session reconnects.
 await p.st.subscriber({accessToken:'',expiresAt:0,reason:'Fixture global logout'});assert.ok(rows('daily').includes('Fixture global logout')&&!rows('daily').includes('Inst A'));
 await p.st.subscriber({accessToken:'shared',expiresAt:Date.now()+3600000,email:'shared@fixture.example'});await tick();assert.ok(rows('daily').includes('Inst A'));
 // Another account takes over while a read is running: its figures are read at once; the old answer is dropped.
 {const n=sheets(p).length;p.st.hold=new Promise(r=>{p.st.release=r;});const old=p.run('refreshSheet()');
  await p.st.subscriber({accessToken:'other',expiresAt:Date.now()+3600000,email:'other@fixture.example'});p.st.hold=null;p.st.release();await old;await tick();
  assert.equal(sheets(p).length,n+2);assert.ok(rows('daily').includes('Inst A'));assert.equal(p.E('account-email').textContent,'other@fixture.example');}
 // One refused read is not repeated at once.
 {const n=sheets(p).length;p.st.failed=403;await p.run('refreshSheet()');await tick();assert.equal(sheets(p).length,n+1);p.st.failed=0;await p.run('refreshSheet()');}
 // Closed by other means (Escape): a refresh does not open the list again.
 p.run("showFailures('demand',data.demand[2].institute)");p.E('details').open=false;await p.run('refreshSheet()');assert.equal(p.E('details').open,false);
 // Expiry ends the shared session; disconnect clears.
 p.st.failed=401;await p.run('refreshSheet()');assert.equal(p.st.clears,1);assert.ok(rows('daily').includes('expired')&&!rows('daily').includes('Inst A'));
 p.st.failed=0;await connect(p);assert.ok(rows('daily').includes('Inst A'));p.run('disconnectGoogle()');assert.equal(p.st.clears,2);assert.ok(!rows('daily').includes('Inst A')&&!rows('demand').includes('Inst A'));
 console.log('Passed NetSuite Sync page: sample mode, one read, escaping, filters, failed dates, old figures, missing column, access denied, logout, expiry, disconnect.');
})().catch(e=>{console.error(e);process.exitCode=1});
