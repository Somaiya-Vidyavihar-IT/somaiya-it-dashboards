// The off-campus copy: `netmon publish` writes the campus server's files to a private Google Sheet, and a page reads
// them here with the viewer's own Google token when the server cannot be reached. View-only; nothing is stored.
// Tab `Copy`: A1 is {"v":1,"copiedAt","files":{name:{column,cells,digest}}}; each file is gzip + base64, cut into cells down one column.
(function(){
const TIMEOUT_MS=20000,OLD_MS=30*60*1000,MAX_CELLS=200,MAX_READS=4;
const NO_ACCESS='This account cannot open the off-campus copy. Ask the IT team for access, or use the campus network or VPN.';
const MESSAGES={401:'Google authorization expired. Connect with Google to continue.',403:NO_ACCESS,404:NO_ACCESS,429:'Google rate limit reached. Try again in a minute.'};
// status: the HTTP status, or 0 when Google could not be reached.
const fail=(message,status)=>Object.assign(Error(message),{status,copy:true});
const damaged=()=>fail('The off-campus copy could not be read. Try again in a few minutes.',200);

// One request for all ranges, so they belong to the same moment. Returns the cells of each range.
async function cells(id,token,ranges){
 const query=new URLSearchParams([...ranges.map(r=>['ranges','Copy!'+r]),['majorDimension','COLUMNS']]);
 let r,body;
 try{
  r=await fetch('https://sheets.googleapis.com/v4/spreadsheets/'+encodeURIComponent(id)+'/values:batchGet?'+query,{headers:{Authorization:'Bearer '+token},cache:'no-store',signal:AbortSignal.timeout(TIMEOUT_MS)});
  if(r.ok)body=await r.json();
 }catch{throw fail('The off-campus copy could not be reached. Check the internet connection.',0)}
 if(!r.ok)throw fail(MESSAGES[r.status]||'Google could not provide the off-campus copy (error '+r.status+').',r.status);
 return ranges.map((_,i)=>body.valueRanges?.[i]?.values?.[0]||[]);
}

function contents(text){
 let meta;try{meta=JSON.parse(text)}catch{}
 if(meta?.v!==1||!meta.files)throw fail('The off-campus copy is not ready yet.',200);
 return meta;
}

// Only the first `count` cells: text of an earlier, longer version may follow.
async function unpack(column,count){
 try{
  const bytes=Uint8Array.from(atob(column.slice(0,count).join('')),c=>c.charCodeAt(0));
  return await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
 }catch{throw damaged()}
}

// have: {name: digest} already loaded. files[name] is {digest, data}; data is undefined when that digest is in `have`.
async function read(id,token,have={}){
 let columns=[];
 // Reads A1 alone, then A1 with the columns that differ. Again only if the copy changed in between and now needs another column.
 for(let n=0;n<MAX_READS;n++){
  const [head,...parts]=await cells(id,token,['A1',...columns.map(c=>`${c}1:${c}${MAX_CELLS}`)]);
  const meta=contents(head[0]),files=Object.entries(meta.files),changed=files.filter(([name,f])=>f.digest!==have[name]);
  const needed=changed.map(([,f])=>f.column);
  if(needed.every(c=>columns.includes(c))){
   const out={};
   for(const [name,f] of files)out[name]={digest:f.digest,data:f.digest===have[name]?undefined:await unpack(parts[columns.indexOf(f.column)],f.cells)};
   return {copiedAt:meta.copiedAt,files:out};
  }
  columns=needed;
 }
 throw damaged();
}

const old=(copiedAt,now=Date.now())=>!(now-Date.parse(copiedAt)<=OLD_MS);
window.SomaiyaCopy=Object.freeze({read,old});
})();
