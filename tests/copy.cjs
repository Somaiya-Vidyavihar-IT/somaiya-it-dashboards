// Fixture-only checks for site/shared/copy.js: reading the off-campus copy from a private Google Sheet.
// A made-up sheet, packed the way `netmon publish` packs it; Google is never contacted.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path'),zlib=require('node:zlib'),{createHash}=require('node:crypto');
const plain=v=>JSON.parse(JSON.stringify(v));// objects made in the vm have other prototypes
const ID='made-up-sheet-id',COPIED='2026-12-22T10:10:00Z',COLUMN={latest:'B',reachability:'C',uplinks:'D'};
const digest=raw=>createHash('sha256').update(raw).digest('hex').slice(0,16);

// One spreadsheet: {A1, B: [cells], …}. `size` is small so that one file needs several cells.
function sheet(files,{copiedAt=COPIED,size=40,v=1}={}){
 const out={},meta={v,copiedAt,files:{}};
 for(const [name,data] of Object.entries(files)){
  const raw=JSON.stringify(data),text=zlib.gzipSync(raw).toString('base64'),cells=text.match(new RegExp(`.{1,${size}}`,'g'));
  out[COLUMN[name]]=cells;meta.files[name]={column:COLUMN[name],cells:cells.length,digest:digest(raw)};
 }
 return {...out,A1:JSON.stringify(meta)};
}

const calls=[];
let current,answer=()=>null;// answer(call number) may return another response, throw, or change `current` first
async function fetchDouble(url,options){
 const u=new URL(url),ranges=u.searchParams.getAll('ranges');
 calls.push({url:String(url),ranges,auth:options.headers.Authorization,method:options.method||'GET',cache:options.cache,signal:options.signal});
 const other=answer(calls.length);if(other)return other;
 assert.equal(u.pathname,'/v4/spreadsheets/'+ID+'/values:batchGet');
 // Like Google: blank cells at the end are left out, and a range with nothing in it has no `values`.
 const valueRanges=ranges.map(range=>{
  const [,column,from,to]=/^Copy!([A-Z]+)(\d+)(?::[A-Z]+(\d+))?$/.exec(range),cells=column==='A'?[current.A1]:(current[column]||[]).slice(from-1,to||from);
  while(cells.length&&!cells[cells.length-1])cells.pop();
  const byColumn=u.searchParams.get('majorDimension')==='COLUMNS';
  return {range,...(cells.length?{values:byColumn?[cells]:cells.map(c=>c?[c]:[])}:{})};
 });
 return {ok:true,status:200,json:async()=>({spreadsheetId:ID,valueRanges})};
}
const timeouts=[];
const ctx={window:{},fetch:fetchDouble,AbortSignal:{timeout:ms=>{timeouts.push(ms);return AbortSignal.timeout(ms)}},Blob,Response,DecompressionStream,URLSearchParams,atob};
const source=fs.readFileSync(path.join(__dirname,'../site/shared/copy.js'),'utf8');
vm.createContext(ctx);vm.runInContext(source,ctx);
const {read,old}=ctx.window.SomaiyaCopy;
const reset=(next,respond=()=>null)=>{current=next;answer=respond;calls.length=0};
const fails=async(status,message)=>{let error;try{await read(ID,'tok',{})}catch(e){error=e}assert.ok(error,'read must fail');assert.equal(error.message,message);assert.equal(error.status,status);assert.equal(error.copy,true)};
const LATEST={generatedAt:'2026-12-22T02:30:00Z',name:'Zoë <b>'},REACH={checkedAt:'2026-12-22T10:00:00Z',devices:{'192.0.2.1':'up'}};
const NOT_READY='The off-campus copy is not ready yet.',NO_ACCESS='This account cannot open the off-campus copy. Ask the IT team for access, or use the campus network or VPN.';

(async()=>{
 assert.ok(!/localStorage|sessionStorage|indexedDB|document\.|console\./.test(source),'Data and tokens stay in memory');

 // ---------- everything, then nothing changed ----------
 reset(sheet({latest:LATEST,reachability:REACH}));
 assert.ok(current.B.length>1,'The fixture file needs several cells');
 const first=await read(ID,'tok',{});
 assert.deepEqual(plain(first.files.latest.data),{generatedAt:'2026-12-22T02:30:00Z',name:'Zoë <b>'});
 assert.deepEqual(plain(first.files.reachability.data),REACH);
 assert.equal(first.files.latest.digest,digest(JSON.stringify(LATEST)));
 assert.equal(first.copiedAt,'2026-12-22T10:10:00Z');
 assert.deepEqual(Object.keys(first.files),['latest','reachability'],'A file that is not in the copy is left out');
 assert.ok(calls.every(c=>c.url.startsWith('https://sheets.googleapis.com/v4/spreadsheets/'+ID+'/')&&c.auth==='Bearer tok'));
 assert.ok(calls.every(c=>c.method==='GET'&&c.cache==='no-store'&&c.signal&&!c.url.includes('tok')),'Read-only, not cached, no token in the address');
 assert.ok(timeouts.length===2&&timeouts.every(ms=>ms===20000));
 assert.equal(calls.length,2);
 assert.equal(calls[1].ranges[0],'Copy!A1','A1 comes in the same request as the columns');assert.equal(calls[1].ranges.length,3);
 calls.length=0;
 const again=await read(ID,'tok',{latest:first.files.latest.digest,reachability:first.files.reachability.digest});
 assert.equal(again.files.latest.data,undefined);assert.equal(again.files.latest.digest,first.files.latest.digest);
 assert.equal(calls.length,1,'Nothing changed: only A1 is read');assert.deepEqual(calls[0].ranges,['Copy!A1']);

 // ---------- only the changed file is read ----------
 reset(sheet({latest:LATEST,reachability:{...REACH,checkedAt:'2026-12-22T10:15:00Z'}}));
 const part=await read(ID,'tok',{latest:first.files.latest.digest,reachability:first.files.reachability.digest});
 assert.equal(part.files.latest.data,undefined);assert.equal(part.files.reachability.data.checkedAt,'2026-12-22T10:15:00Z');
 assert.equal(calls[1].ranges.length,2);assert.ok(calls[1].ranges[1].startsWith('Copy!C1:C'));

 // ---------- a file became shorter ----------
 {const s=sheet({latest:LATEST});reset({...s,B:[...s.B,'left','over']});
  assert.deepEqual(plain((await read(ID,'tok',{})).files.latest.data),LATEST,'Text left below `cells` is ignored');}

 // ---------- the copy changes while it is read ----------
 {const later={generatedAt:'2026-12-22T10:14:00Z',devices:Array.from({length:60},(_,i)=>'switch '+i*7919)},next=sheet({latest:later},{copiedAt:'2026-12-22T10:15:00Z'});
  reset(sheet({latest:LATEST}),n=>{if(n===2)current=next});assert.ok(next.B.length>current.B.length,'The new file is longer');
  const r=await read(ID,'tok',{});
  assert.equal(r.copiedAt,'2026-12-22T10:15:00Z');assert.deepEqual(plain(r.files.latest.data),later);assert.equal(r.files.latest.digest,digest(JSON.stringify(later)));assert.equal(calls.length,2);}
 // A file that was unchanged in the first answer changes before the second: it is read too, never returned as "unchanged".
 {const later={...LATEST,generatedAt:'2026-12-22T10:14:00Z'},reach={...REACH,checkedAt:'2026-12-22T10:15:00Z'};
  reset(sheet({latest:LATEST,reachability:reach}),n=>{if(n===2)current=sheet({latest:later,reachability:reach},{copiedAt:'2026-12-22T10:15:00Z'})});
  const r=await read(ID,'tok',{latest:first.files.latest.digest});
  assert.deepEqual(plain(r.files.latest.data),later);assert.deepEqual(plain(r.files.reachability.data),reach);assert.equal(r.copiedAt,'2026-12-22T10:15:00Z');}

 // ---------- errors ----------
 const http=status=>()=>({ok:false,status,json:async()=>({error:{message:'Google text'}})});
 for(const status of [403,404]){reset(sheet({latest:LATEST}),http(status));await fails(status,NO_ACCESS);assert.equal(calls.length,1)}
 reset(sheet({latest:LATEST}),http(401));await fails(401,'Google authorization expired. Connect with Google to continue.');
 reset(sheet({latest:LATEST}),http(503));await fails(503,'Google could not provide the off-campus copy (error 503).');
 reset(sheet({latest:LATEST}),()=>{throw new TypeError('Failed to fetch')});await fails(0,'The off-campus copy could not be reached. Check the internet connection.');
 reset({A1:''});await fails(200,NOT_READY);
 reset({A1:'not JSON'});await fails(200,NOT_READY);
 reset(sheet({latest:LATEST},{v:2}));await fails(200,NOT_READY);
 {const s=sheet({latest:LATEST});reset({...s,B:s.B.slice(0,-1)});await fails(200,'The off-campus copy could not be read. Try again in a few minutes.');}

 // ---------- age ----------
 assert.equal(old('2026-12-22T10:10:00Z',Date.parse('2026-12-22T10:40:00Z')),false);
 assert.equal(old('2026-12-22T10:10:00Z',Date.parse('2026-12-22T10:40:01Z')),true);
 for(const none of [undefined,null,'','soon'])assert.equal(old(none),true,'Not a date');
 assert.equal(old(new Date().toISOString()),false,'Compared with the time now');

 console.log('Passed off-campus copy: several cells, only changed files, left-over text, a change while reading, no access, not ready, damaged, age.');
})().catch(e=>{console.error(e);process.exitCode=1});
