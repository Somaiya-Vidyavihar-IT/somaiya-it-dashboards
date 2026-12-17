// Fixture-only checks for the SEO Monitoring prototype (made-up sites; no real Sheet data).
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
const read=p=>fs.readFileSync(path.join(__dirname,'..',p),'utf8'),html=read('site/seo-monitoring/index.html'),hub=read('site/index.html');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);assert.equal(scripts.length,3,'Mapper, sample figures and page script');
scripts.forEach(s=>new Function(s));
const same=(a,b,m)=>assert.equal(JSON.stringify(a),JSON.stringify(b),m);
const ctx=vm.createContext({console});vm.runInContext(scripts[0],ctx);const S=vm.runInContext('SeoSheet',ctx);

// Mapping: columns by name in any order, blanks stay blank (never zero), rows for unknown sites are ignored.
const fixture=()=>({
 proposal:[['Section','Heading','Text','More'],['Cost','Server','None','']],
 sites:[['Title','Address','Group','Visits estimate','Change %','Problems','Certificate ends','AI bots blocked'],['Fixture A','A.fixture.example','Institute','1200','-4.5','desc, h1','2027-04-17','none'],['','b.fixture.example','','','','','soon',''],['','','','','','']],
 checked:[['Address','Score','Addresses checked','More remain'],['a.fixture.example',88,200,'Yes']],
 problems:[['Address','Check','Count','Whole site'],['a.fixture.example','missing',3,'No'],['zzz.fixture.example','missing',9,'No']],
 pages:[['Address','Check','Page','Detail'],['a.fixture.example','missing','https://a.fixture.example/x','<b>x</b>'],['a.fixture.example','missing','javascript:alert(1)','bad']],
 details:[['Address','Page','Title','Status','Strength','Clicks from home','Links in','Links out','External links','Main address','Markup','Items','Linked from','Seconds','Problems','Words','Files','In sitemap'],['a.fixture.example','https://a.fixture.example/x','<i>X</i>','200',40,2,12,30,5,'self','Open Graph\nSchema.org (JSON-LD)','Organization (1)','/en/\n/y',0.4,'p_desc, missing',320,18,'Yes'],['a.fixture.example','https://other.fixture.example/x','X','200']],
 sample:[['Address','Kind','Label','Value','Position'],['a.fixture.example','Month','2026-01',10,''],['a.fixture.example','Top search','q',5,1.2],['a.fixture.example','Easy win','w',7,9]]});
const m=S.map(fixture());
assert.equal(m.sites.length,2,'Blank rows are skipped');
same(m.sites[0],{h:'a.fixture.example',t:'Fixture A',g:'Institute',v:1200,c:-4.5,b:['desc','h1'],cert:'2027-04-17',bots:['none']});
assert.equal(m.sites[1].cert,'','An unreadable date is left out');assert.equal(m.sites[1].bots,null,'Not read is not the same as none');assert.equal(m.sites[1].v,null,'A site without figures is not shown as zero');
assert.equal(m.deep['a.fixture.example'].problems.length,1);assert.equal(Object.keys(m.deep).length,1);
assert.equal(m.deep['a.fixture.example'].problems[0].ex.length,1,'Only https page links are kept');
same(m.deep['a.fixture.example'].pages,{'/x':{t:'<i>X</i>',status:'200',power:40,depth:2,into:12,out:30,ext:5,main:'self',mark:['Open Graph','Schema.org (JSON-LD)'],items:['Organization (1)'],from:['/en/','/y'],sec:.4,ks:['p_desc','missing'],words:320,files:18,sm:true}},'Page details are kept by path, only for the site itself');
same(m.sample['a.fixture.example'],{s:[10],top:[['q',5,1.2]],win:[['w',7,9]]});
const broken=fixture();broken.sites[0][1]='Host';assert.throws(()=>S.map(broken),/Sites tab is missing: Address/);

// Sample figures: the same on every visit, complete for every site, and never replacing a real result.
vm.runInContext(scripts[1],ctx);const G=vm.runInContext('SeoSample',ctx);
const plain={h:'b.somaiya.edu',t:'Fixture B | Home',g:'Institute',v:null,c:null,b:['soft404','desc','sitemap']},one=G.make(plain,undefined,undefined);
same(one,G.make(plain,undefined,undefined),'Figures do not change between visits');
for(const k of ['clicks','shown','pos'])assert.ok(one.months[k].length===G.MONTHS&&one.months[k].every(n=>Number.isFinite(n)&&n>=0),k);
assert.ok(one.score>=0&&one.score<=100&&!one.scoreReal);assert.ok(one.indexed<=one.pages);assert.equal(one.why.reduce((n,x)=>n+x[1],0),one.pages-one.indexed);
assert.ok(one.problems.filter(p=>p.real).every(p=>plain.b.includes(p.k)),'Only problems really found are marked Real');
assert.ok(one.problems.filter(p=>!p.real).every(p=>p.ex.length===0));
// Made-up pages: every list, count and page view agrees, for small and large sites.
for(const site of [plain,{...plain,h:'c.somaiya.edu',g:'Event',b:[]},{...plain,h:'d.somaiya.edu',g:'Admissions'},{...plain,h:'e.somaiya.edu',g:'Other',b:['title','h1','canon','hsts']}]){
 const f=G.make(site,undefined,undefined),k=f.book;same(f,G.make(site,undefined,undefined),'Nothing changes between visits');assert.equal(k.rows.length,f.pages,'As many pages as the site has');
 for(const p of f.problems){assert.equal(p.h.length,G.CHECKS);assert.equal(p.h.at(-1),p.n,'The last check is today’s');assert.ok(p.h.every(n=>n>=0&&n<=Math.max(f.pages,1)));
  if(p.real){assert.ok(G.SITEWIDE.includes(p.k),'Only site-wide results are real here');continue}
  assert.ok(!G.SITEWIDE.includes(p.k),'Site-wide results are never made up: '+p.k);const list=k.lists[p.k];assert.equal(list.length,p.n,'Every affected page is listed: '+p.k);assert.equal(new Set(list.map(x=>x.u)).size,list.length,'No page twice: '+p.k);
  assert.ok(list.every(x=>k.by[x.u].ks.includes(p.k)),'The page view shows the same problem');
  if(['p_dup','p_duptitle'].includes(p.k)){const g={};for(const x of list)g[x.g]=(g[x.g]||0)+1;assert.ok(Object.values(g).every(n=>n>1),'A shared title is on at least two pages');}}
 for(const x of k.rows){assert.ok(x.u.startsWith('/'),'Made-up addresses are paths');assert.equal(x.from.length,Math.min(x.into,10),'Linking pages match the count');assert.ok(!x.from.includes(x.u)&&x.from.every(u=>k.by[u].status==='200'),'Only working pages link to a page');
  if(x.ks.includes('missing'))assert.equal(x.ks.length,1,'A missing page has no other problem');if(x.ks.includes('p_orphan'))assert.equal(x.into,0);if(x.ks.includes('p_onelink'))assert.equal(x.into,1);if(x.ks.includes('p_title'))assert.equal(x.t,'');if(x.ks.includes('p_longtitle'))assert.ok(x.t.length>60);assert.equal(x.ks.includes('p_canon'),x.status==='200'&&!x.main);}
 const up=f.weeks.reduce((n,w)=>n+w.found-w.fixed,0);assert.equal(up,f.problems.reduce((n,p)=>n+p.h.at(-1)-p.h[0],0),'Found and fixed add up to the change');
 assert.equal(f.ranks.length,G.MONTHS);assert.ok(f.vitalsH.every(v=>v.reduce((a,b)=>a+b)===f.vitals.length));
}
const real=G.make(plain,{score:71,checked:50,problems:[{k:'missing',n:3,site:false,ex:[]}]},undefined);
same(real.problems.filter(p=>p.real).map(p=>[p.k,p.n]),[['missing',3]],'Real problems are kept exactly');assert.equal(real.score,71);assert.ok(real.scoreReal);
for(const list of [one.devices,one.countries,one.named,one.intent,one.looks])assert.ok(Math.abs(list.reduce((n,x)=>n+x[1],0)-1)<1e-9&&list.every(x=>x[1]>=0),'Shares add up to the whole');
assert.ok(one.tracked.length>=5&&one.tracked.every(x=>x.past.length===G.MONTHS&&x.past.at(-1)===x.now));
// Every check the sample or the Sheet can name has a level, a plain name, a fix and an area.
const C=vm.runInNewContext('('+/const C=(\{[\s\S]*?\n p_slow:.*?\]|\{[\s\S]*?\])\};/.exec(scripts[2])[1]+'})'),areas=Object.keys(vm.runInNewContext('('+/const AREAS=(\{.*?\})/.exec(scripts[2])[1]+')'));
assert.ok(Object.keys(C).length>=80);for(const [k,v] of Object.entries(C))assert.ok(v.length===4&&['Error','Warning','Notice'].includes(v[0])&&v[1]&&v[2]&&areas.includes(v[3]),k);
for(const k of [...new Set([...scripts[1].matchAll(/'(p_[a-z0-9]+)'/g)].map(x=>x[1])),...G.SITEWIDE])assert.ok(C[k],'Check has no text: '+k);
const away=G.make({...plain,h:'fixture.example'},undefined,undefined);assert.equal(away.access,false);assert.equal(away.clicks,null,'No access is never shown as zero');
assert.ok(html.includes('id="demo"')&&html.includes('SAMPLE DATA from the SEO Monitoring prototype'),'The page and its exports say the figures are sample data');

// The public file holds no findings: they stay in the private Sheet. Only its ID, the shared sign-in and read-only scopes are here.
assert.ok(!/%%|semrush/i.test(html),'No template marks or supplier details in public code');
assert.ok((html.match(/[a-z0-9-]+\.somaiya\.(edu|org)/g)||[]).length<=4,'No list of sites in public code');
assert.ok(!/localStorage|sessionStorage|indexedDB/.test(scripts.join('')),'Nothing is stored in the browser');
same([...new Set(html.match(/https:\/\/www\.googleapis\.com\/auth\/[a-z.]+/g))].sort(),['https://www.googleapis.com/auth/spreadsheets.readonly','https://www.googleapis.com/auth/userinfo.email']);
assert.ok(html.includes('shared/embed.js?v=')&&html.includes('html.embedded #account-email'),'Works inside the hub');
assert.ok(!/<button(?![^>]*type="button")/.test(html),'Buttons declare type="button"');

// The live hub never links to the prototype.
assert.ok(!/href="#?seo-monitoring/.test(hub),'No static link in the hub');
assert.ok(hub.includes("if(preview||location.hostname==='127.0.0.1'){\n")||hub.includes("if(preview||location.hostname==='127.0.0.1'){\r\n"));
assert.ok(hub.indexOf("routes['seo-monitoring']")>hub.indexOf("if(preview||location.hostname"),'Route exists only in the preview');
const token=t=>[...t.matchAll(/\.js\?v=([^"']+)/g)].map(x=>x[1]);assert.deepEqual([...new Set([...token(html),...token(hub)])].length,1,'Same release token as the hub');
console.log('Passed SEO Monitoring prototype: mapping, blanks, https links only, no findings in public code, read-only scopes, labelled sample figures, preview-only link.');
