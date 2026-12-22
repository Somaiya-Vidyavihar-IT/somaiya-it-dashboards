// Fixture-only checks for site/shared/campus.js: the server list and merging several servers' CCTV snapshots.
// Invented campuses (AAA North, BBB South), entities and documentation addresses; no server is contacted.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../site/shared/campus.js'),'utf8');
const plain=v=>JSON.parse(JSON.stringify(v));// objects made in the vm have other prototypes
const ctx={window:{}};vm.createContext(ctx);vm.runInContext(source,ctx);
const {servers,combine:merge}=ctx.window.SomaiyaCampus,combine=(parts,code)=>{const s=merge(parts,code);return s&&plain(s)};

assert.ok(!/fetch\(|localStorage|sessionStorage|indexedDB|document\./.test(source),'Pure functions: no requests, storage or page access');

// ---------- servers ----------
const N='https://north.test:8443',S='https://south.test:8443';
const list=(a,b)=>({campuses:[{code:'AAA',name:'North',...a},{code:'BBB',name:'South',...b}]});
assert.deepEqual(plain(servers(list({cctv:N},{cctv:N+'/'}),'cctv')),[{api:N,campuses:[{code:'AAA',name:'North'},{code:'BBB',name:'South'}]}],'One address is one server, trailing / removed');
assert.deepEqual(plain(servers(list({cctv:S},{cctv:N}),'cctv')).map(s=>s.api),[S,N],'In list order');
assert.deepEqual(plain(servers(list({cctv:N,network:N},{cctv:N,network:''}),'network')),[{api:N,campuses:[{code:'AAA',name:'North'}]}],'A blank address is not offered');
for(const none of [{campuses:[]},{},undefined])assert.deepEqual(plain(servers(none,'cctv')),[]);
// The off-campus copy: one sheet per server and page, named by any of its campuses.
{const copyOf=(a,b,kind)=>plain(servers(list(a,b),kind)).map(s=>s.copy);
 assert.deepEqual(copyOf({cctv:N,cctvCopy:''},{cctv:N,cctvCopy:' made-up-cctv '},'cctv'),['made-up-cctv'],'One campus of a shared address is enough');
 assert.deepEqual(copyOf({cctv:N,cctvCopy:'made-up-cctv'},{cctv:N,cctvCopy:''},'cctv'),['made-up-cctv']);
 assert.deepEqual(copyOf({cctv:N,cctvCopy:'made-up-cctv'},{cctv:S},'cctv'),['made-up-cctv',undefined],'Not another server\'s copy');
 assert.deepEqual(copyOf({network:N,networkCopy:'made-up-network',cctvCopy:'made-up-cctv'},{},'network'),['made-up-network'],'Each page has its own sheet');
 assert.ok(!('copy' in servers(list({cctv:N,cctvCopy:' '},{}),'cctv')[0]),'No copy: no key');}

// ---------- snapshots ----------
const CODE={Lab:'AAA',Guard:'AAA',Hall:'BBB',Gym:'BBB'},NAME={AAA:'North',BBB:'South'};
const dev=(tab,row,ip,o={})=>({kind:'camera',matchedBy:'sheet',name:tab+' '+row,ip,key:ip,institute:tab,tab,row,campus:CODE[tab],status:'up',downSince:null,downHours:null,escalated:false,sharedWith:[],recording:{verdict:'ok'},...o});
const nvr=(tab,row,ip,o={})=>dev(tab,row,ip,{kind:'nvr',recording:undefined,recordingCheck:{status:'ok',shortRetention:false},...o});
const down={status:'down',downSince:'2026-11-10T06:00:00Z',downHours:72,escalated:true};
const counts=(o)=>({total:0,up:0,warning:0,down:0,unmonitored:0,unknown:0,escalated:0,...o});
const snap=(codes,o)=>({schema:1,source:'sheet',generatedAt:'2026-11-13T06:00:00Z',sheetReadAt:'2026-11-13T05:55:00Z',sheetError:null,sheetRowsSkipped:0,
 campuses:codes.map(code=>({code,name:NAME[code]})),entityCampus:Object.fromEntries(Object.entries(CODE).filter(([,c])=>codes.includes(c))),
 nodesRead:o.devices.length,sheetProblems:[],notInSolarWinds:[],...o,
 rules:{source:'sheet',tabsFrom:'email-config',check:'ping',checkTries:5,escalateHours:48,pollMinutes:5,sheetMinutes:15,sharedTabs:[],ipamRanges:[],...o.rules},
 recording:{enabled:true,retentionMinDays:15,generatedAt:'2026-11-13T05:30:00Z',stale:false,seconds:60,nvrStatus:{ok:1},notOnNvr:[],notInSheet:[],recordedTwice:[],problems:[],...o.recording}});
const inst=(name,cameras,camerasDown,nvrs,nvrsDown,escalated)=>({name,cameras,camerasDown,nvrs,nvrsDown,escalated});
const mail=(tabs,o)=>({mailFrom:'cctv@example.com',digestTime:'09:00',lastError:null,modes:Object.fromEntries(tabs),monitored:tabs.map(t=>t[0]),recipients:Object.fromEntries(tabs.map(([t])=>[t,{to:[t.toLowerCase()+'@example.com'],cc:[],escalation:[]}])),anyActive:true,...o});
// North: one camera (192.0.2.11) is listed in Lab and in the shared Guard tab, so it counts once.
const north=snap(['AAA'],{summary:{cameras:counts({total:2,up:1,down:1,escalated:1}),nvrs:counts({total:1,up:1}),escalated:1,notInSolarWinds:0,sheetProblems:1,sharedCameras:1,recording:{notRecording:0,gaps:1,nvrsShortRetention:0,nvrsProblem:0}},
 institutes:[inst('Guard',1,1,0,0,1),inst('Lab',2,1,1,0,1)],
 devices:[nvr('Lab',2,'192.0.2.10'),dev('Guard',2,'192.0.2.11',{...down,key:'192.0.2.11@Guard',sharedWith:['Lab']}),dev('Lab',3,'192.0.2.11',{...down,sharedWith:['Guard']}),dev('Lab',4,'192.0.2.12',{recording:{verdict:'gaps'}})],
 sheetProblems:[{tab:'Lab',row:9,issue:'IP is blank',text:'x',campus:'AAA'}],rules:{sheetTabs:['Guard','Lab'],sharedTabs:['Guard']},
 recording:{notOnNvr:[{tab:'Lab',ip:'192.0.2.11',name:'Lab 3',row:3}],problems:[{tab:'Lab',nvr:'192.0.2.10',issue:'slow'}]},
 email:mail([['Guard','off'],['Lab','on']],{counts:{live:1,test:0,off:1},sentToday:2,waiting:1,lastSentAt:'2026-11-13T05:00:00Z'})});
// South: 192.0.2.11 is another camera there, and it is fine.
const south=snap(['BBB'],{generatedAt:'2026-11-13T05:50:00Z',sheetReadAt:'2026-11-13T05:58:00Z',sheetError:'Google answered 503',sheetRowsSkipped:3,
 summary:{cameras:counts({total:2,up:2}),nvrs:counts({total:1,down:1}),escalated:0,notInSolarWinds:0,sheetProblems:1,sharedCameras:0},
 institutes:[inst('Hall',2,0,1,1,0)],
 devices:[nvr('Hall',2,'192.0.2.10',{status:'down',downHours:1}),dev('Hall',3,'192.0.2.11',{recording:{verdict:'not-recording'}}),dev('Hall',4,'192.0.2.13')],
 sheetProblems:[{tab:'Email Config',row:5,issue:'Gym has no Campus, so no server checks it',text:'',campus:null}],rules:{sheetTabs:['Hall']},
 recording:{generatedAt:'2026-11-13T05:10:00Z',seconds:90,nvrStatus:{ok:2,unreachable:1},notInSheet:[{tab:'Hall',nvr:'192.0.2.10',nvrName:'x',channel:3,name:'y',ip:'192.0.2.99'}]},
 email:mail([['Hall','test']],{counts:{live:0,test:1,off:0},sentToday:3,waiting:0,lastSentAt:'2026-11-13T05:20:00Z',lastError:'SMTP refused'})});
const NP={api:N,snap:north},SP={api:S,snap:south};
const before=JSON.stringify([north,south]);

assert.equal(merge([],''),null,'No data is null, not an empty snapshot');
assert.equal(merge([{api:N,snap:null}],''),null);

// One server alone: the same numbers as the server's own.
{const c=combine([NP],'');
 assert.deepEqual(c.summary,plain(north.summary),'Same counts, the shared camera once');assert.deepEqual(c.institutes,plain(north.institutes));
 assert.equal(c.nodesRead,4);assert.equal(c.generatedAt,north.generatedAt);assert.deepEqual(c.email.counts,north.email.counts);
 assert.equal(combine([SP],'').sheetError,'Google answered 503','One server: its message as it is');assert.equal(combine([SP],'').email.lastError,'SMTP refused');}

// A SolarWinds snapshot (no sheet, no campuses) on its own is left alone.
{const sw={schema:1,generatedAt:'x',devices:[]};assert.equal(merge([{api:N,snap:sw}],''),sw);assert.equal(merge([{api:N,snap:sw}],'AAA'),sw);}

// Two servers, all campuses. The same private address on both is two cameras (review focus 3).
{const c=combine([NP,SP],'');
 assert.equal(c.summary.cameras.total,4,'An IP is counted once per server');assert.equal(c.summary.cameras.down,1);assert.equal(c.summary.nvrs.total,2);assert.equal(c.summary.nvrs.down,1);assert.equal(c.summary.escalated,1);
 const same=c.devices.filter(d=>d.ip==='192.0.2.11'&&d.tab!=='Guard');assert.deepEqual(same.map(d=>d.campus).sort(),['AAA','BBB']);
 assert.equal(new Set(c.devices.map(d=>d.uid)).size,7,'Every row has its own uid');assert.ok(c.devices.some(d=>d.uid==='AAA|192.0.2.11@Guard'));
 assert.deepEqual(c.recording.notOnNvr.map(x=>[x.ip,x.campus]),[['192.0.2.11','AAA']]);assert.equal(c.recording.notInSheet[0].campus,'BBB');assert.equal(c.recording.problems[0].campus,'AAA');
 assert.deepEqual(c.institutes.map(i=>i.name),['Guard','Hall','Lab'],'Worst first, then by name');
 assert.deepEqual(c.rules.sheetTabs,['Guard','Lab','Hall']);assert.deepEqual(c.rules.sharedTabs,['Guard']);
 assert.equal(c.generatedAt,south.generatedAt,'The oldest check');assert.equal(c.sheetReadAt,north.sheetReadAt,'The oldest sheet read');
 assert.equal(c.sheetError,'South: Google answered 503');assert.equal(c.sheetRowsSkipped,3);assert.equal(c.summary.sheetProblems,2);
 assert.deepEqual(c.campuses,[{code:'AAA',name:'North'},{code:'BBB',name:'South'}]);
 assert.deepEqual(c.summary.recording,{notRecording:1,gaps:1,nvrsShortRetention:0,nvrsProblem:0});
 assert.equal(c.recording.generatedAt,'2026-11-13T05:10:00Z');assert.deepEqual(c.recording.nvrStatus,{ok:3,unreachable:1});assert.deepEqual(c.recording.staleCampuses,[]);
 const e=c.email;assert.deepEqual(e.modes,{Guard:'off',Lab:'on',Hall:'test'});assert.deepEqual(e.monitored,['Guard','Lab','Hall']);assert.deepEqual(e.counts,{live:1,test:1,off:1});
 assert.deepEqual([e.sentToday,e.waiting,e.lastSentAt,e.lastError],[5,1,'2026-11-13T05:20:00Z','South: SMTP refused']);assert.deepEqual(Object.keys(e.recipients),['Guard','Lab','Hall']);}

// One server for both campuses, one of them chosen: nothing of the other is left.
const both=snap(['AAA','BBB'],{...plain(north),campuses:[{code:'AAA',name:'North'},{code:'BBB',name:'South'}],entityCampus:CODE,devices:[...north.devices,dev('Hall',3,'192.0.2.21'),dev('Hall',4,'192.0.2.22',{status:'down',downHours:2})],
 institutes:[...north.institutes,inst('Hall',2,1,0,0,0)],sheetProblems:[...north.sheetProblems,...south.sheetProblems],sheetRowsSkipped:4,rules:{sheetTabs:['Guard','Lab','Hall'],sharedTabs:['Guard']},
 recording:{notOnNvr:north.recording.notOnNvr,problems:[...north.recording.problems,{tab:'',nvr:'',issue:'whole check'}]},
 email:mail([['Guard','off'],['Lab','on'],['Hall','test']],{sentToday:1,waiting:0})});
{const c=combine([{api:N,snap:both}],'BBB');
 assert.deepEqual([...new Set(c.devices.map(d=>d.campus))],['BBB']);assert.deepEqual(c.institutes.map(i=>i.name),['Hall']);
 assert.deepEqual(c.summary.cameras,counts({total:2,up:1,down:1}));assert.equal(c.summary.nvrs.total,0);assert.equal(c.nodesRead,2);
 assert.deepEqual(c.rules.sheetTabs,['Hall']);assert.deepEqual(c.rules.sharedTabs,[]);
 assert.deepEqual(c.sheetProblems.map(p=>p.campus),[null],'A problem without a campus always stays');
 assert.deepEqual(c.recording.notOnNvr,[]);assert.deepEqual(c.recording.problems.map(p=>p.issue),['whole check']);
 assert.deepEqual([Object.keys(c.email.recipients),c.email.monitored,c.email.modes,c.email.counts],[['Hall'],['Hall'],{Hall:'test'},{live:0,test:1,off:0}],'No other campus\'s addresses');
 assert.equal(c.sheetRowsSkipped,null,'The server counts skipped rows for all its campuses: not known for one');
 assert.equal(combine([{api:N,snap:both}],'').sheetRowsSkipped,4);}
assert.equal(merge([NP],'BBB'),null,'A campus no server here checks has no data, not zeros');

// A server that could not read its campuses covers none: that is no data, not zero cameras.
{const nothing=snap([],{summary:{cameras:counts(),nvrs:counts(),escalated:0,notInSolarWinds:0,sheetProblems:1,sharedCameras:0},institutes:[],devices:[]});
 assert.equal(merge([{api:N,snap:nothing}],''),null);assert.deepEqual(combine([{api:N,snap:nothing},SP],'').summary,combine([SP],'').summary);
 const before={...plain(north)};delete before.campuses;delete before.entityCampus;assert.equal(combine([{api:N,snap:before}],'').summary.cameras.total,2,'A collector from before campuses still shows');}

// Recording results out of date on one server (review focus 4).
// The collector marks every NVR of such a server 'stale'.
const old=(s,o)=>({...s,devices:s.devices.map(d=>d.kind==='nvr'?{...d,recordingCheck:{status:'stale',shortRetention:false}}:d),recording:{...s.recording,stale:true,generatedAt:null,seconds:null,nvrStatus:{},problems:[{tab:'',nvr:'',issue:'The recording check has not finished'}],...o}});
{const c=combine([{api:N,snap:old(north)},SP],'');
 assert.equal(c.recording.stale,false);assert.deepEqual(c.recording.staleCampuses,['North']);
 assert.deepEqual(c.recording.notOnNvr,[],'Only the out-of-date server\'s results are hidden');assert.equal(c.recording.notInSheet.length,1);
 assert.deepEqual(c.devices.filter(d=>d.kind==='camera'&&d.campus==='AAA').map(d=>d.recording.verdict),['not-checked','not-checked','not-checked']);
 assert.equal(c.devices.find(d=>d.campus==='BBB'&&d.row===3).recording.verdict,'not-recording');
 assert.deepEqual(c.summary.recording,{notRecording:1,gaps:0,nvrsShortRetention:0,nvrsProblem:0},'Counted from the results that are in date');
 assert.deepEqual(c.recording.problems.map(p=>p.issue),['North: The recording check has not finished']);
 assert.ok(c.devices.filter(d=>d.kind==='nvr'&&d.campus==='AAA').every(d=>d.recordingCheck.status==='not-checked'),'Out-of-date NVR checks are not faults');
 const all=combine([{api:N,snap:old(north)},{api:S,snap:old(south)}],'');assert.equal(all.recording.stale,true);assert.deepEqual(all.recording.staleCampuses,['North','South']);
 const one=combine([{api:N,snap:old(both)}],'BBB');assert.equal(one.recording.stale,true);assert.deepEqual(one.recording.staleCampuses,['South'],'Only the chosen campus is named');
 const off=combine([{api:N,snap:{...north,recording:{enabled:false}}},SP],'');assert.equal(off.recording.enabled,true);assert.equal(off.recording.stale,false);assert.deepEqual(off.recording.offCampuses,['North'],'A campus whose recording check is off is named');
 assert.deepEqual(combine([NP,SP],'').recording.offCampuses,[]);
 // The round's NVR results of a server are counted again for one of its campuses; its email counts cannot be split.
 const shared={...both,devices:both.devices.map(d=>d.kind==='nvr'&&d.campus==='AAA'?{...d,recordingCheck:{status:'unreachable'}}:d),recording:{...both.recording,nvrStatus:{ok:1,unreachable:1}}},pick=x=>combine([{api:N,snap:shared}],x);
 assert.equal(pick('BBB').recording.nvrStatus.unreachable,undefined,'Not the other campus\'s NVRs');assert.ok(pick('AAA').recording.nvrStatus.unreachable>0);assert.deepEqual(pick('').recording.nvrStatus,{ok:1,unreachable:1});
 assert.equal(pick('BBB').email.wholeServer,true);assert.equal(pick('').email.wholeServer,false);assert.equal(combine([NP,SP],'BBB').email.wholeServer,false);
 const none=combine([{api:N,snap:{...north,recording:{enabled:false}}}],'');assert.equal(none.recording.enabled,false);assert.equal(none.summary.recording,undefined);}

// Email rules that failed on one server do not hide the other's.
{const bad={...north,email:{mode:'error',lastError:'KeyError: x'}},c=combine([{api:N,snap:bad},SP],'');
 assert.notEqual(c.email.mode,'error');assert.equal(c.email.lastError,'North: KeyError: x · South: SMTP refused');assert.deepEqual(c.email.modes,{Hall:'test'});
 assert.equal(combine([{api:N,snap:bad}],'').email.mode,'error');}

assert.equal(JSON.stringify([north,south]),before,'The servers\' snapshots are not changed');
console.log('Passed campus helper: server list, one server unchanged, totals per server, campus choice, same address on two campuses, recording out of date, emails, no data is null.');
