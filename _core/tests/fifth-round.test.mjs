// _core/tests/fifth-round.test.mjs — 第五轮独立复审发现的真实行为回归
// 分类：HTTP 真测 / 从实际工程文件抽取函数的模拟行为 / 静态。无设备测试（无 adb）。
import { spawn, spawnSync } from 'node:child_process';
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE); const PLUGIN = path.dirname(CORE);
const SERVER = path.join(CORE, 'server.mjs'); const INDEX = path.join(PLUGIN, 'views', 'lora-menu', 'index.html');
const ANDROID = process.env.SERAPH_ANDROID_DIR || '';
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-fifth-round-'));
let pass = 0; const ok = (n) => { pass++; console.log('  PASS ' + n); };

function freePort() { return new Promise((res, rej) => { const s = net.createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); }); }
function req(port, p, opt = {}) { return new Promise((resolve, reject) => { const q = http.request({ host: '127.0.0.1', port, path: p, method: opt.method || 'GET', headers: Object.assign({}, opt.headers || {}) }, (r) => { const chunks = []; r.on('data', d => chunks.push(d)); r.on('end', () => resolve({ status: r.statusCode, headers: r.headers, body: Buffer.concat(chunks).toString('utf8'), buf: Buffer.concat(chunks) })); }); q.on('error', reject); if (opt.body != null) q.write(opt.body); q.end(); }); }
async function startServer(env) { const child = spawn(process.execPath, [SERVER], { env: Object.assign({}, process.env, env), stdio: ['ignore', 'pipe', 'pipe'] }); let out = ''; child.stdout.on('data', d => out += d); child.stderr.on('data', d => out += d); const port = Number(env.LORA_MENU_PORT); for (let i = 0; i < 120; i++) { try { const r = await req(port, '/api/health'); if (r.status === 200) return { child, port, getOut: () => out }; } catch {} await new Promise(r => setTimeout(r, 200)); } throw new Error('server did not start: ' + out.slice(-800)); }
function stopServer(child) { try { spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F']); } catch {} try { child.kill('SIGKILL'); } catch {} }
function tmpData(tag) { const d = path.join(TMP, 'data-' + tag); fs.cpSync(path.join(CORE, 'data'), d, { recursive: true }); const off = path.resolve(PLUGIN, '..', '..', 'plugin_data', 'astrbot_plugin_lora_menu'); for (const f of ['selected.json','forge.json','selected_prompt.json','costume_prompts.json']) { try { fs.copyFileSync(path.join(off, f), path.join(d, f)); } catch {} } return d; }
function login(p, H, password) { return req(p, '/api/auth/login', { method: 'POST', headers: { Host: H, 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) }).then(r => String(r.headers['set-cookie'] || '').split(';')[0]); }
const TINY_PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PzWvWQAAAABJRU5ErkJggg==', 'base64');
function startStub() {
  const state = { prompts: 0, histories: new Map(), nextType: 'output', viewTypes: [] };
  const srv = http.createServer((q, r) => { let b=''; q.on('data', d => b += d); q.on('end', () => {
    const u=q.url||'';
    if (u==='/prompt'&&q.method==='POST') { state.prompts++; const n=state.prompts; const pid='stub5-'+n+'-'+Date.now(); const tp=state.nextType||'output'; state.nextType='output'; state.histories.set(pid,{status:{completed:true,status_str:'success'},outputs:{'9':{images:[{filename:'same.png',subfolder:'',type:tp}]}}}); setTimeout(()=>{r.writeHead(200,{'Content-Type':'application/json'});r.end(JSON.stringify({prompt_id:pid}));},30); }
    else if (u.startsWith('/history/')) { const pid=decodeURIComponent(u.slice(9)); r.writeHead(200,{'Content-Type':'application/json'}); r.end(JSON.stringify(state.histories.has(pid)?{[pid]:state.histories.get(pid)}:{})); }
    else if (u.startsWith('/queue')) { r.writeHead(200,{'Content-Type':'application/json'}); r.end('{"queue_running":[],"queue_pending":[]}'); }
    else if (u.startsWith('/view')) { try{state.viewTypes.push(new URL(u,'http://x').searchParams.get('type'));}catch{} r.writeHead(200,{'Content-Type':'image/png'}); r.end(TINY_PNG); }
    else { r.writeHead(404); r.end('{}'); }
  }); });
  return { srv, state };
}
const genBody = (pos, loras=[], extra={}) => JSON.stringify(Object.assign({ pos, neg:'', loras, params:{steps:8,cfg:1,w:512,h:512,seed:11,sampler:'euler',scheduler:'simple'}, workflow:'' }, extra));

console.log('== G1. P0-1 远程 /api/gen syncSelection 不得写共享 selected.json（HTTP） ==');
{
  const sp=await freePort(), stub=startStub(); await new Promise(r=>stub.srv.listen(sp,'127.0.0.1',r));
  const d=tmpData('sel-isolation'); fs.writeFileSync(path.join(d,'selected.json'), JSON.stringify({chain:[{loader:'original',weight:1}]}));
  const p=await freePort(), mp=await freePort(), PW='{{SECRET_fifth01pw}}';
  const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:d,LORA_MENU_HOST:'0.0.0.0',LORA_MENU_PASSWORD:PW,LORA_MENU_ALLOW_HOSTS:'100.100.100.100',LORA_MENU_COMFY:'http://127.0.0.1:'+sp});
  const H='100.100.100.100:'+p; try {
    const ck=await login(p,H,PW); const before=fs.readFileSync(path.join(d,'selected.json'),'utf8');
    const loris=[{loader:'remote-choice',weight:0.7}];
    const r=await req(p,'/api/gen',{method:'POST',headers:{Host:H,Cookie:ck,'Content-Type':'application/json'},body:genBody('remote sync',loris,{syncSelection:true})});
    assert.equal(r.status,200); assert.ok(JSON.parse(r.body).ok);
    assert.equal(fs.readFileSync(path.join(d,'selected.json'),'utf8'),before,'REMOTE gen syncSelection must NOT alter selected.json');
    const sel=await req(p,'/api/selected',{headers:{Host:H,Cookie:ck}}); assert.deepEqual(JSON.parse(sel.body).chain,[{loader:'original',weight:1}]);
    // 本机 operator 保留原功能：同一 payload 本地请求应成功且写 selected
    const rl=await req(p,'/api/gen',{method:'POST',headers:{Host:'127.0.0.1:'+p,'Content-Type':'application/json'},body:genBody('local sync',loris,{syncSelection:true})});
    assert.equal(rl.status,200); assert.ok(JSON.parse(fs.readFileSync(path.join(d,'selected.json'),'utf8')).chain.some(x=>x.loader==='remote-choice'),'local sync still writes selected');
    ok('G1 P0-1: remote /api/gen syncSelection=true leaves selected.json byte-identical; local still syncs; remote LoRA only task-local');
  } finally { stopServer(s.child); try{stub.srv.close()}catch{} }
}

console.log('== G2. P0-2 图片身份 type:rel — 同名不同输出类型隔离（HTTP） ==');
{
  const sp=await freePort(), stub=startStub(); await new Promise(r=>stub.srv.listen(sp,'127.0.0.1',r));
  const p=await freePort(), mp=await freePort(), PW='{{SECRET_fifth02pw}}';
  const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:tmpData('type'),LORA_MENU_HOST:'0.0.0.0',LORA_MENU_PASSWORD:PW,LORA_MENU_ALLOW_HOSTS:'100.100.100.100',LORA_MENU_COMFY:'http://127.0.0.1:'+sp});
  const H='100.100.100.100:'+p; try {
    const ck=await login(p,H,PW);
    const post=()=>req(p,'/api/gen',{method:'POST',headers:{Host:H,Cookie:ck,'Content-Type':'application/json'},body:genBody('type '+Math.random(),[])});
    // output 任务（只有 output type 的 same.png）
    const r1=await post(); const pid1=JSON.parse(r1.body).pid; const g1=JSON.parse((await req(p,'/api/gen?pid='+pid1,{headers:{Host:H,Cookie:ck}})).body);
    assert.equal(g1.images[0].type,'output'); const u1=g1.images[0].url; assert.ok(!u1.includes('type=temp'));
    assert.equal((await req(p,u1,{headers:{Host:H,Cookie:ck}})).status,200);
    assert.equal((await req(p,u1+'&type=temp',{headers:{Host:H,Cookie:ck}})).status,403,'output job cannot read type=temp same name');
    // temp 任务（只有 temp 的 same.png）
    stub.state.nextType='temp'; const r2=await post(); const pid2=JSON.parse(r2.body).pid; const g2=JSON.parse((await req(p,'/api/gen?pid='+pid2,{headers:{Host:H,Cookie:ck}})).body);
    assert.equal(g2.images[0].type,'temp'); const u2=g2.images[0].url; assert.ok(u2.includes('type=temp'));
    assert.equal((await req(p,u2,{headers:{Host:H,Cookie:ck}})).status,200);
    assert.equal((await req(p,u2.replace('&type=temp',''),{headers:{Host:H,Cookie:ck}})).status,403,'temp job cannot read type=output same name');
    assert.ok(stub.state.viewTypes.includes('temp'),'actual /view read used type=temp');
    ok('G2 P0-2: type:rel identity separates same-name output vs temp (cross-type 403 GEN_IMAGE_FORBIDDEN; right type 200; /view type intact)');
  } finally { stopServer(s.child); try{stub.srv.close()}catch{} }
}

console.log('== G3. P1-3 standalone tabData 顶部导航点击（实际 onclick handler） ==');
{
  const html=fs.readFileSync(INDEX,'utf8');
  const m=/\$\('tabData'\)\.onclick\s*=\s*(\(\)\s*=>[^;]+);/.exec(html); assert.ok(m,'tabData onclick found');
  const ngStart = html.indexOf('const NAV_GROUPS = {');
  const ogEnd = html.indexOf('\n// The libraries retain', ngStart);
  assert.ok(ngStart > 0 && ogEnd > ngStart, 'NAV_GROUPS..openGroup block found');
  const navSrc = html.slice(ngStart, ogEnd);
  const mk=(st)=>{ let got=null; const fn=new Function('showPage','window','seraphLoadDraft',navSrc+'\nreturn ('+m[1]+')')(x=>{got=x},{__SERAPH_STANDALONE__:st},()=>null); fn(); return got; };
  assert.ok(['cost','tag'].includes(mk(true)),'standalone tabData must go to usable cost/tag, got '+mk(true));
  assert.equal(mk(false),'char','desktop original behavior preserved');
  ok('G3 P1-3: actual tabData onclick -> standalone cost/tag; desktop char');
}

console.log('== G4. P1-4 远程权限收紧后的前端交互（actual html 函数模拟） ==');
{
  const html=fs.readFileSync(INDEX,'utf8');
  // 1) remote flag injected in HTTP page for remote session but not local
  const p=await freePort(), mp=await freePort(), PW='{{SECRET_fifth04pw}}';
  const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:tmpData('remoteui'),LORA_MENU_HOST:'0.0.0.0',LORA_MENU_PASSWORD:PW,LORA_MENU_ALLOW_HOSTS:'100.100.100.100'});
  const H='100.100.100.100:'+p; try { const ck=await login(p,H,PW); const rh=await req(p,'/',{headers:{Host:H,Cookie:ck}}); assert.ok(rh.body.includes('id="seraph-remote-flag"')&&rh.body.includes('__SERAPH_REMOTE_RESTRICTED__=true')); const rl=await req(p,'/',{headers:{Host:'127.0.0.1:'+p}}); assert.ok(!rl.body.includes('id="seraph-remote-flag"')); ok('G4a: remote HTML gets seraph-remote-flag, local does not'); } finally { stopServer(s.child); }
  // 2) actual $('save').onclick with remote flag => no fetch, writes local draft
  const i0=html.indexOf("$('save').onclick = async () => {"); const i1=html.indexOf('\n};',i0)+3; assert.ok(i0>0&&i1>3); const saveSrc=html.slice(i0,i1)+'\n';
  const c={window:{__SERAPH_REMOTE_RESTRICTED__:true},toast:()=>{},localStorage:{store:{},setItem(k,v){this.store[k]=v;},getItem(){return null;}},fetch:async()=>{throw Error('must not fetch')},CHAIN:[{loader:'l',weight:1}]};
  c.$=id=>id==='save'?saveEl:null; c.seraphSaveDraft=(k,v)=>{c.localStorage.store[k]=v;return true;}; var saveEl={onclick:null}; const ctx=vm.createContext(c); vm.runInContext(saveSrc,ctx); await saveEl.onclick();
  assert.ok(ctx.localStorage.store['seraph:remoteChainDraft'].includes('loader')); ok('G4b: actual save onclick remote -> zero fetch + local seraph:remoteChainDraft');
  // 3) actual gRun remote does NOT post /api/gen/settings; writes local draft and still posts /api/gen
  const mm=/let G_SUBMIT_LOCK = false;\s*async function gRun\(\)\{/.exec(html); const a=mm.index, b=html.indexOf('let gBusy=false',a); const gsrc=html.slice(a,b);
  const els=new Proxy({}, {get:(o,k)=>{const id=String(k); if(!o[id]) o[id]={value:id==='gpos'?'remote draft test':'',textContent:'',disabled:false}; return o[id];}}); els.gModel.value='kind|base'; els.gsteps.value='8'; els.gcfg.value='1'; els.gw.value='512'; els.gh.value='512'; els.gseed.value='2'; els.gsampler.value='euler'; els.gsched.value='simple';
  let settingsCalls=0, genCalls=0; const st={};
  const c2={$:id=>els[id],CHAIN:[],toast:()=>{},window:{__SERAPH_REMOTE_RESTRICTED__:true},localStorage:{setItem(k,v){st[k]=v},getItem(){return null}},seraphSaveDraft:(k,v)=>{st[k]=v;return true},fetch:u=>{if(String(u).includes('/api/gen/settings')){settingsCalls++; return Promise.resolve({});} if(String(u)==='/api/gen'){genCalls++; return Promise.resolve({text:async()=>JSON.stringify({ok:true,pid:'rp',nodes:1})})} return Promise.resolve({})},GPID:'',gStarted:0,gFailures:0,GTP:null,setInterval:()=>1,clearInterval:()=>{},gPoll:()=>{}};
  vm.createContext(c2); vm.runInContext(gsrc+';globalThis.__gRun=gRun;',c2); await vm.runInContext('__gRun()',c2); assert.equal(settingsCalls,0); assert.equal(genCalls,1); assert.ok(st['seraph:remoteGenDraft'].includes('steps')); ok('G4c: actual gRun remote -> no /api/gen/settings post, one /api/gen, local draft saved');
  // 4) cSavePrompt remote returns blocked toast and never post
  let toasts=0, posted=0;
  const csi=html.indexOf('async function cSavePrompt('), csj=html.indexOf('\nfunction cShow(',csi); assert.ok(csi>0&&csj>csi);
  const fn=new Function('window','toast','postJSON','CSEL', html.slice(csi,csj)+'\nreturn cSavePrompt;');
  await fn({__SERAPH_REMOTE_RESTRICTED__:true},()=>toasts++,()=>{posted++;return Promise.resolve({})},{})(); assert.equal(toasts,1); assert.equal(posted,0); ok('G4d: actual cSavePrompt remote -> blocked toast and zero post');
  assert.ok(html.includes('seraph:remoteGenDraft') && html.includes('seraph:remoteChainDraft') && html.includes('seraph:remotePromptDraft'));
}

console.log('== G5. P1-5 Android login back: no swallow, exit/switch only (static) ==');
if (ANDROID && fs.existsSync(path.join(ANDROID,'app','src','main','java','com','seraph','mobile','MainActivity.java'))) {
  const m=fs.readFileSync(path.join(ANDROID,'app','src','main','java','com','seraph','mobile','MainActivity.java'),'utf8');
  assert.ok(m.includes('showLoginBackDialog') && m.includes('尚未登录') && m.includes('切换服务器') && m.includes('退出应用'));
  assert.ok(m.includes("classList.contains('on'))return 'login'"));
  assert.ok(!/if\s*\([^\n]*seraphLoginOverlay[^\n]*\)\s*return true/.test(m));
  ok('G5 P1-5 static: login overlay back -> dialog with exit app / switch server; no bypass path');
} else {
  console.log('  SKIP G5 (SERAPH_ANDROID_DIR not set)');
}

console.log('== G6. P1-6 Node服务重启: 404 GEN_NOT_FOUND 停止轮询 + 明确提示 ==');
{
  const p=await freePort(), mp=await freePort(); const s=await startServer({LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:tmpData('nr')});
  try { const r=await req(p,'/api/gen?pid=no-such-pid',{headers:{Host:'127.0.0.1:'+p}}); assert.equal(r.status,404); const j=JSON.parse(r.body); assert.equal(j.code,'GEN_NOT_FOUND'); assert.ok(j.error.includes('Node 服务')); ok('G6a: server 404 GEN_NOT_FOUND explicitly distinguishes Node restart'); } finally { stopServer(s.child); }
  const html=fs.readFileSync(INDEX,'utf8'); const a=html.indexOf('async function gPoll(){'); const b=html.indexOf("$('gRun').onclick = gRun;",a); assert.ok(a>0&&b>a); const gsrc=html.slice(a,b);
  let stat={textContent:''}; let cleared=0; const ctx=vm.createContext({GPID:'p1',gBusy:false,gStarted:Date.now(),gFailures:0,GTP:123,$:id=>id==='gstat'?stat:{disabled:false,textContent:''},fetch:async()=>({status:404,json:async()=>({ok:false,code:'GEN_NOT_FOUND'})}),clearInterval:()=>{cleared++;},Date,setInterval:()=>0});
  vm.runInContext('let GPID="p1",gBusy=false,gStarted=Date.now(),gFailures=0,GTP=123;'+gsrc+';globalThis.__gPoll=gPoll;globalThis.__gs={get:()=>gstat};',ctx);
  await vm.runInContext('__gPoll()',ctx); assert.ok(cleared>=1); assert.ok(stat.textContent.includes('Node 服务已重启'));
  const pc=fs.readFileSync(path.join(PLUGIN,'views','prompt-craft','index.html'),'utf8'); assert.ok(pc.includes("code === 'GEN_NOT_FOUND'") && pc.includes('Node 服务已重启'));
  ok('G6b: actual gPoll stops interval and shows Node restart recovery message; prompt-craft has same branch');
}

console.log('\nFIFTH ROUND PASS: '+pass);
fs.rmSync(TMP,{recursive:true,force:true});
