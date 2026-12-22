// Several campus servers shown as one. Each campus has a netmon server that checks only its own entities;
// the page reads every server in config.js and this script merges the answers. Pure functions: no requests, no storage.
(function(){
const list=v=>Array.isArray(v)?v:[],obj=v=>v&&typeof v==='object'?v:{};
const sum=(items,get)=>items.reduce((n,x)=>n+(Number(get(x))||0),0);
const dates=(items,get)=>items.map(get).filter(Boolean).sort((a,b)=>new Date(a)-new Date(b));
const uniq=values=>[...new Set(values)];
const lower=v=>String(v??'').toLowerCase(),byName=(a,b)=>lower(a)<lower(b)?-1:lower(a)>lower(b)?1:0;

// kind: 'cctv' or 'network'. One entry per different address, in list order; a blank address is not offered.
// copy: the sheet with that server's off-campus copy, when one of its campuses names it (see copy.js).
function servers(config,kind){
 const out=new Map();
 for(const c of list(config?.campuses)){
  const api=String(c?.[kind]||'').trim().replace(/\/+$/,'');if(!api)continue;
  if(!out.has(api))out.set(api,{api,campuses:[]});
  const server=out.get(api),copy=String(c[kind+'Copy']||'').trim();
  server.campuses.push({code:c.code,name:c.name||c.code});
  if(copy&&!server.copy)server.copy=copy;
 }
 return [...out.values()];
}

// The same counts the collector makes: one device per IP. IPs repeat between campuses, so this runs once per server.
function unique(devices){const seen=new Set();return devices.filter(d=>!seen.has(d.ip)&&seen.add(d.ip))}
function count(devices){
 const c={total:devices.length};
 for(const s of ['up','warning','down','unmonitored','unknown'])c[s]=devices.filter(d=>d.status===s).length;
 c.escalated=devices.filter(d=>d.escalated).length;return c;
}
const kindOf=(devices,kind)=>devices.filter(d=>d.kind===kind);
const recordingOn=snap=>snap.recording?.enabled===true;

// parts: [{api, snap}] for the servers that have data; code: a campus code, or '' for all. The result has the shape of one snapshot.
// null means there is no data for this choice. That is not the same as zero cameras.
function combine(parts,code){
 parts=list(parts).filter(p=>p?.snap);
 if(!parts.length)return null;
 // A server that could not read its campuses covers none of them: it has no numbers to show.
 parts=parts.filter(p=>!(p.snap.source==='sheet'&&p.snap.campuses?.length===0));
 if(!parts.length)return null;
 if(parts.length===1&&parts[0].snap.source!=='sheet')return parts[0].snap;
 if(code)parts=parts.filter(p=>list(p.snap.campuses).some(c=>c.code===code));
 if(!parts.length)return null;
 const several=parts.length>1,first=parts[0].snap,mine=campus=>!code||campus===code;
 const on=parts.filter(p=>recordingOn(p.snap)),stale=on.filter(p=>p.snap.recording.stale===true),allStale=on.length>0&&stale.length===on.length;
 // One server's work, cut down to the chosen campus.
 const views=parts.map(p=>{
  const s=p.snap,campusOf=tab=>Object.hasOwn(obj(s.entityCampus),tab)?s.entityCampus[tab]:null,here=tab=>mine(campusOf(tab)),campuses=list(s.campuses).filter(c=>mine(c.code));
  const hide=!allStale&&stale.includes(p);// its recording results are out of date and other results are not
  const devices=list(s.devices).filter(d=>mine(d.campus)).map(d=>({...d,uid:(d.campus??'')+'|'+(d.key||d.ip),...(hide?d.kind==='camera'?{recording:{verdict:'not-checked'}}:{recordingCheck:{status:'not-checked'}}:{})}));
  return {s,campusOf,here,campuses,hide,devices,unique:unique(devices),whole:campuses.length===list(s.campuses).length,names:campuses.map(c=>c.name||c.code).join(' + ')};
 });
 const say=(v,text)=>several&&v.names?v.names+': '+text:text,join=get=>views.flatMap(get);
 const said=get=>views.filter(v=>get(v)).map(v=>say(v,get(v))).join(' · ')||null;
 const same=get=>{const all=uniq(views.map(get));return all.length===1?all[0]:undefined};
 const devices=join(v=>v.devices),problems=join(v=>list(v.s.sheetProblems).filter(p=>p.campus==null||mine(p.campus))),one=join(v=>v.unique);
 if(several)devices.sort((a,b)=>(a.kind!=='nvr')-(b.kind!=='nvr')||byName(a.institute,b.institute)||(a.row||0)-(b.row||0));
 const summary={cameras:count(kindOf(one,'camera')),nvrs:count(kindOf(one,'nvr')),escalated:one.filter(d=>d.escalated).length,
  notInSolarWinds:sum(views,v=>v.s.summary?.notInSolarWinds),sheetProblems:problems.length,sharedCameras:one.filter(d=>d.sharedWith?.length).length};
 const rec=views.filter(v=>recordingOn(v.s)),fresh=rec.filter(v=>!v.hide);
 if(rec.length){const cams=fresh.flatMap(v=>kindOf(v.unique,'camera')).filter(d=>d.status!=='down'),nvrs=fresh.flatMap(v=>kindOf(v.devices,'nvr')),verdict=t=>cams.filter(d=>d.recording?.verdict===t).length;
  summary.recording={notRecording:verdict('not-recording'),gaps:verdict('gaps'),nvrsShortRetention:nvrs.filter(d=>d.recordingCheck?.shortRetention).length,nvrsProblem:nvrs.filter(d=>d.recordingCheck&&d.recordingCheck.status!=='ok').length};}
 return {...first,emailConfig:undefined,campuses:join(v=>v.campuses),entityCampus:Object.assign({},...views.map(v=>v.s.entityCampus)),
  generatedAt:dates(views,v=>v.s.generatedAt)[0]??null,sheetReadAt:dates(views,v=>v.s.sheetReadAt)[0]??null,sheetError:said(v=>v.s.sheetError),
  // Skipped rows are counted per server, so the number for one of its campuses is not known.
  sheetRowsSkipped:!code||views.every(v=>v.whole)?sum(views,v=>v.s.sheetRowsSkipped):null,
  nodesRead:devices.length,devices,summary,sheetProblems:problems,notInSolarWinds:join(v=>list(v.s.notInSolarWinds)),
  institutes:join(v=>list(v.s.institutes).filter(i=>v.here(i.name))).sort((a,b)=>b.camerasDown+b.nvrsDown-a.camerasDown-a.nvrsDown||byName(a.name,b.name)),
  rules:{...first.rules,tabsFrom:same(v=>v.s.rules?.tabsFrom),sheetTabs:join(v=>list(v.s.rules?.sheetTabs).filter(v.here)),sharedTabs:uniq(join(v=>list(v.s.rules?.sharedTabs).filter(v.here)))},
  recording:recording(rec,fresh,allStale,mine,several,views.filter(v=>!recordingOn(v.s))),email:email(views,said,same)};
}

function recording(rec,fresh,allStale,mine,several,off){
 if(!rec.length)return {enabled:false};
 const tagged=(v,rows)=>list(rows).map(x=>({...x,campus:v.campusOf(x.tab)})),pick=key=>fresh.flatMap(v=>tagged(v,v.s.recording[key]).filter(x=>mine(x.campus)));
 // A message about the whole check has no entity: it stays, and says which server it is from.
 const problems=rec.flatMap(v=>tagged(v,v.s.recording.problems).filter(x=>x.campus==null||mine(x.campus)).filter(x=>!v.hide||!x.nvr)
  .map(x=>several&&!x.tab&&!x.nvr?{...x,issue:v.names+': '+x.issue}:x));
 // The server's own counts are for all its campuses: for one of them its NVRs are counted here.
 const nvrStatus={},add=(k,n)=>{nvrStatus[k]=(nvrStatus[k]||0)+n};
 for(const v of fresh)if(v.whole)Object.entries(obj(v.s.recording.nvrStatus)).forEach(([k,n])=>add(k,n));else for(const d of kindOf(v.unique,'nvr')){const k=d.recordingCheck?.status;if(k&&k!=='not-checked')add(k,1)}
 const seconds=fresh.map(v=>v.s.recording.seconds).filter(n=>n!=null),days=rec.map(v=>Number(v.s.recording.retentionMinDays)).filter(Boolean);
 return {enabled:true,stale:allStale,staleCampuses:uniq(rec.filter(v=>v.s.recording.stale===true).flatMap(v=>v.campuses.map(c=>c.name||c.code))),
  offCampuses:uniq(off.flatMap(v=>v.campuses.map(c=>c.name||c.code))),
  retentionMinDays:days.length?Math.max(...days):undefined,generatedAt:dates(fresh,v=>v.s.recording.generatedAt)[0]??null,seconds:seconds.length?Math.max(...seconds):null,nvrStatus,
  notOnNvr:pick('notOnNvr'),notInSheet:pick('notInSheet'),recordedTwice:pick('recordedTwice'),problems};
}

function email(views,said,same){
 const has=views.filter(v=>v.s.email);if(!has.length)return undefined;
 const get=v=>v.s.email||{},own=key=>{const maps=has.filter(v=>v.s.email[key]&&typeof v.s.email[key]==='object');return maps.length?Object.fromEntries(maps.flatMap(v=>Object.entries(v.s.email[key]).filter(([entity])=>v.here(entity)))):undefined};
 const modes=own('modes'),lists=has.filter(v=>Array.isArray(v.s.email.monitored)),monitored=lists.length?lists.flatMap(v=>v.s.email.monitored.filter(v.here)):undefined;
 const n=mode=>(monitored||Object.keys(modes)).filter(e=>modes[e]===mode).length,text=key=>uniq(has.map(v=>v.s.email[key]).filter(Boolean)).join(', ')||undefined;
 return {mode:has.every(v=>v.s.email.mode)?same(v=>get(v).mode)||has[0].s.email.mode:undefined,modes,monitored,recipients:own('recipients'),
  counts:modes?{live:n('on'),test:n('test'),off:n('off')}:undefined,anyActive:has.some(v=>v.s.email.anyActive),mailFrom:text('mailFrom'),digestTime:text('digestTime'),
  wholeServer:has.some(v=>!v.whole),// sent, waiting and errors cannot be split between a server's campuses
  sentToday:sum(has,v=>v.s.email.sentToday),waiting:sum(has,v=>v.s.email.waiting),lastSentAt:dates(has,v=>v.s.email.lastSentAt).pop()??null,lastError:said(v=>get(v).lastError)};
}
window.SomaiyaCampus=Object.freeze({servers,combine});
})();
