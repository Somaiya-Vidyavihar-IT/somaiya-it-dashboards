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
 sites:[['Title','Address','Group','Visits estimate','Change %','Problems'],['Fixture A','A.fixture.example','Institute','1200','-4.5','desc, h1'],['','b.fixture.example','','','',''],['','','','','','']],
 checked:[['Address','Score','Addresses checked','More remain'],['a.fixture.example',88,200,'Yes']],
 problems:[['Address','Check','Count','Whole site'],['a.fixture.example','missing',3,'No'],['zzz.fixture.example','missing',9,'No']],
 pages:[['Address','Check','Page','Detail'],['a.fixture.example','missing','https://a.fixture.example/x','<b>x</b>'],['a.fixture.example','missing','javascript:alert(1)','bad']],
 sample:[['Address','Kind','Label','Value','Position'],['a.fixture.example','Month','2026-01',10,''],['a.fixture.example','Top search','q',5,1.2],['a.fixture.example','Easy win','w',7,9]]});
const m=S.map(fixture());
assert.equal(m.sites.length,2,'Blank rows are skipped');
same(m.sites[0],{h:'a.fixture.example',t:'Fixture A',g:'Institute',v:1200,c:-4.5,b:['desc','h1']});
assert.equal(m.sites[1].v,null,'A site without figures is not shown as zero');
assert.equal(m.deep['a.fixture.example'].problems.length,1);assert.equal(Object.keys(m.deep).length,1);
assert.equal(m.deep['a.fixture.example'].problems[0].ex.length,1,'Only https page links are kept');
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
for(const p of one.problems.filter(p=>!p.real&&!p.site)){const list=G.pages(plain,p);same(list,G.pages(plain,p),'Page lists do not change');
 assert.equal(list.length,Math.min(p.n,G.LIST_MAX),'Every affected page is listed: '+p.k);assert.equal(new Set(list.map(x=>x.u)).size,list.length,'No page twice: '+p.k);
 assert.ok(list.every(x=>x.u.startsWith('/')),'Made-up addresses are paths, so they cannot be links');
 if(['p_dup','p_duptitle'].includes(p.k)){const g={};for(const x of list)g[x.g]=(g[x.g]||0)+1;assert.ok(list.length<2||Object.values(g).every(n=>n>1),'A shared title is on at least two pages');}}
const real=G.make(plain,{score:71,checked:50,problems:[{k:'missing',n:3,site:false,ex:[]}]},undefined);
same(real.problems.filter(p=>p.real).map(p=>[p.k,p.n]),[['missing',3]],'Real problems are kept exactly');assert.equal(real.score,71);assert.ok(real.scoreReal);
for(const list of [one.devices,one.countries])assert.ok(Math.abs(list.reduce((n,x)=>n+x[1],0)-1)<1e-9&&list.every(x=>x[1]>=0),'Shares add up to the whole');
assert.ok(one.areas.every(x=>x[1]>=0&&x[1]<=100)&&one.tracked.length>=5);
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
