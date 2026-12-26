// Invented assets for the preview, in the dashboard Sheet's own form. Used only while ArSheet.SHEET_ID is blank; deleted at go-live.
window.AR_SAMPLE=(()=>{
 const at=(minutes=0)=>new Date(Date.now()+19800000-minutes*60000).toISOString().slice(0,16).replace('T',' ');
 const NET='Network Infrastructure',TV='CCTV & Surveillance',VV='Vidyavihar',AV='Ayurvihar',AWS='Cloud (AWS)';
 const OK=['Compliant','',''],REVIEW=['Under review','NTP support not confirmed','Confirm whether it supports NTP'];
 const NO_SERVER=['NTP pending','No time server set','Set the approved time server'],FACTORY=['NTP pending','Only factory time servers set','Set the approved time server'];
 const OTHER_SERVER=['NTP pending','Time server not approved','Move to an approved time server, or get this one approved'];
 const NO_SYNC=['Not synced','Not syncing to the approved server','Check the path to the time server'],WRONG=['Not synced','Clock wrong by 7 minutes','Check the clock and the time zone'];
 const OLD=['Cannot verify','No good check in 48 hours','Check that it is on and that netmon can log in'],LOST=['Cannot verify','Not found by netmon','Check the address in the register'];
 const CLOCK_OK=['Cannot verify','Clock correct, NTP not confirmed','Confirm the NTP setting on the recorder'],CLOCK_BAD=['Cannot verify','Clock wrong by 12 minutes','Correct the clock and confirm the NTP setting'];
 const NO_CHECK=['Cannot verify','No check yet','Give read-only access'],OWNER=['Cannot verify','Reported by owner, not verified','Give read-only access'];
 const NO_REASON=['Under review','Exception reason missing','Add the exception reason in the register'],INACTIVE=['Inactive','',''];
 const assets=[],next={};
 const add=(prefix,name,category,type,campus,location,division,[status,reason,action],access='Accessible',checked=null,state='Active')=>{
  next[prefix]=(next[prefix]||0)+1;assets.push([`${prefix}-${String(next[prefix]).padStart(3,'0')}`,name,category,type,campus,location,division,status==='Inactive'?'Inactive':state,status,reason,action,access,checked===null?'':at(checked)]);};
 [OK,OK,OK,OK,OK,OK,OK,OK,OK,OK,OK,OK,NO_SYNC,NO_SYNC,WRONG,NO_SERVER,NO_SERVER,FACTORY,OTHER_SERVER,OTHER_SERVER,OLD,LOST].forEach((s,i)=>
  add('VV-SW',`Sample switch ${String(i+1).padStart(2,'0')}`,NET,'Switch',VV,`Sample building ${'ABCD'[i%4]}, floor ${i%5+1}`,NET,s,[OLD,LOST].includes(s)||i===3?'Not accessible':'Accessible',s===LOST||s===OLD?null:i===3?1500:62));
 for(let i=1;i<=6;i++)add('VV-AP',`Sample access point ${i}`,NET,'Wi-Fi Access Point',VV,`Sample building ${'ABC'[i%3]}`,NET,REVIEW,i===4?'Not accessible':'Accessible');
 add('VV-NET','Sample firewall',NET,'Firewall',VV,'Sample data room',NET,NO_CHECK,'Access pending');add('VV-NET','Sample wireless controller',NET,'Wireless controller',VV,'Sample data room',NET,OWNER,'Access pending');
 for(let i=1;i<=6;i++)add('VV-SRV',`Sample server ${i}`,'Servers & Storage','Virtual server',VV,'Sample data room','Server team',[NO_CHECK,NO_CHECK,OWNER,REVIEW,NO_REASON,INACTIVE][i-1],'Access pending',null,i===4?'To confirm':'Active');
 add('VV-SRV','Sample tape library','Servers & Storage','Backup device',VV,'Sample data room','Server team',['Not applicable','No network time setting on this model',''],'Access pending');
 for(let i=1;i<=3;i++)add('AWS-SRV',`Sample cloud server ${i}`,'Servers & Storage','Cloud server',AWS,'Sample region','Server team',NO_CHECK,'Access pending');
 for(let i=1;i<=4;i++)add('VV-NVR',`Sample recorder ${i}`,TV,'NVR',VV,`Sample entity ${'AB'[i%2]}`,TV,[CLOCK_OK,CLOCK_OK,CLOCK_BAD,OLD][i-1],i===4?'Not accessible':'Accessible',i===4?null:25);
 for(let i=1;i<=2;i++)add('AV-NVR',`Sample recorder ${i+4}`,TV,'NVR',AV,'Sample entity C',TV,CLOCK_OK,'Accessible',25);
 for(let i=1;i<=8;i++)add('VV-CAM',`Sample camera ${i}`,TV,'IP Camera',VV,`Sample entity ${'AB'[i%2]}`,TV,REVIEW,i===5?'Not accessible':'Accessible');
 for(let i=1;i<=4;i++)add('AV-CAM',`Sample camera ${i+8}`,TV,'IP Camera',AV,'Sample entity C',TV,REVIEW);
 add('VV-UPS','Sample UPS 1','Power Systems','UPS',VV,'Sample data room','Electrical team',['Not applicable','Has no clock',''],'Access pending');
 return {
  info:[['Data as of','Last attempt','Last result','Switches checked','CCTV checked','Register read'],[at(4),at(4),'ok',at(62),at(12),at(4)]],
  assets:[['ID','Name','Category','Type','Campus','Location','Division','Asset status','NTP status','Reason','Action','Access','Last checked'],...assets],
  pending:[['Category','Division','Contact','Asset list','Access','Due date'],
   [NET,NET,'Sample contact 1','Received','Pending','2026-12-23'],['Servers & Storage','Server team','Sample contact 2','Received','Pending','2026-12-23'],
   [TV,TV,'Sample contact 3','Received','Granted','2026-12-23'],['Power Systems','Electrical team','Sample contact 4','Received','Not needed','2026-12-23'],
   ['Desktops, Laptops & Printers','Desktop support','Sample contact 5','Not received','Pending','2026-12-23'],['AV Equipment','AV team','Sample contact 6','Not received','Pending','2026-12-23'],
   ['Biometrics & Access Control','Security systems','Sample contact 7','Not received','Pending','2026-12-23'],['Antivirus & EDR','Desktop support','Sample contact 8','Not received','Not needed','2026-12-23']]};
})();
