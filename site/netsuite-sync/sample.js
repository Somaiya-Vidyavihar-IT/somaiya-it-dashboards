// Made-up data for the preview, in the Sheet's own form. Used only while NsSheet.SHEET_ID is blank; deleted at go-live.
window.NS_SAMPLE=(()=>{
 const at=(days,minutes=0)=>new Date(Date.now()+19800000-days*86400000-minutes*60000).toISOString(),day=n=>at(n).slice(0,10),time=(n,m)=>at(n,m).slice(0,16).replace('T',' ');
 const T=day(0),N=time(0,6);
 return {
  info:[['Data as of','Last attempt','Last result','Institutes','Records outside SVU'],[N,N,'ok','8','0']],
  daily:[['Institute','Records','Successful','Synced up to','Last sent','Counts date','Sent ok','Sent failed','Pending'],
   ['Sample Institute of Arts','64','64',day(1),time(0,40),T,'2','0','0'],
   ['Sample Institute of Commerce','72','68',day(1),time(0,55),T,'4','1','2'],
   ['Sample Institute of Design','38','38',day(12),time(12),T,'0','0','0'],
   ['Sample Institute of Education','22','22',day(47),time(46),T,'0','0','0'],
   ['Sample Institute of Engineering','90','89',day(2),time(1),T,'0','0','1'],
   ['Sample Institute of Languages and Civilisational Studies','12','12',day(3),time(2),T,'0','0','0'],
   ['Sample Institute of Management','55','55',T,time(0,20),T,'1','0','0'],
   ['Sample Institute of Sports','0','0','','',T,'0','0','0']],
  demand:[['Institute','Records','Successful','Categories','Last sent','Counts date','Sent ok','Sent failed','Pending'],
   ['Sample Institute of Arts','3','3','Domestic',time(9),T,'0','0','0'],
   ['Sample Institute of Commerce','6','6','All categories, Domestic, International',time(0,90),T,'2','0','0'],
   ['Sample Institute of Design','0','0','','',T,'0','0','0'],
   ['Sample Institute of Education','0','0','','',T,'0','0','0'],
   ['Sample Institute of Engineering','3','3','Domestic',time(1),T,'0','0','0'],
   ['Sample Institute of Languages and Civilisational Studies','0','0','','',T,'0','0','0'],
   ['Sample Institute of Management','2','2','International',time(21),T,'0','0','0'],
   ['Sample Institute of Sports','0','0','','',T,'0','0','0']],
  failures:[['Sync','Institute','Date','Bank account','Category','Last failed','Failed attempts'],
   ['Daily','Sample Institute of Commerce',day(1),'Sample Bank (RA-00001)','',time(0,55),'3'],
   ['Daily','Sample Institute of Commerce',day(1),'Sample Bank (RA-00002)','',time(0,55),'1'],
   ['Daily','Sample Institute of Engineering',day(4),'Sample Bank (RA-00003)','',time(1),'2']]};
})();
