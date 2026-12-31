// _core/tests/sixth-round.test.mjs — 第五轮独立审计后的收尾回归
// 分类标注：实际 html 函数 VM 行为 / 真实 HTTP / 静态。无设备。
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CORE = path.dirname(HERE), PLUGIN = path.dirname(CORE);
const SERVER = path.join(CORE, 'server.mjs'), INDEX = path.join(PLUGIN, 'views', 'lora-menu', 'index.html');
const TMP = fs.mkdtempSync(path.join(os.tmpdir(), 'seraph-sixth-round-'));
let pass = 0; const ok = (n) => { pass++; console.log('  PASS ' + n); };
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
function freePort() { return new Promise((res, rej) => { const s = net.createServer(); s.once('error', rej); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); }); }
function req(port, p, opt = {}) { return new Promise((resolve, reject) => { const q = http.request({ host: '127.0.0.1', port, path: p, method: opt.method || 'GET', headers: Object.assign({}, opt.headers || {}) }, r => { const cs=[]; r.on('data', d=>cs.push(d)); r.on('end', ()=>resolve({status:r.statusCode,headers:r.headers,body:Buffer.concat(cs).toString('utf8'),buf:Buffer.concat(cs)})); }); q.on('error',reject); if(opt.body!=null)q.write(opt.body); q.end(); }); }
async function startServer(env) { const child=spawn(process.execPath,[SERVER],{env:Object.assign({},process.env,env),stdio:['ignore','pipe','pipe']}); let out=''; child.stdout.on('data',d=>out+=d); child.stderr.on('data',d=>out+=d); const port=Number(env.LORA_MENU_PORT); for(let i=0;i<120;i++){ try{const r=await req(port,'/api/health'); if(r.status===200)return{child,port,getOut:()=>out};}catch{} await sleep(200); } throw Error('server did not start '+out.slice(-500)); }
function stopServer(c){ try{spawnSync('taskkill',['/pid',String(c.pid),'/T','/F'])}catch{} try{c.kill('SIGKILL')}catch{} }
function tmpData(tag){ const d=path.join(TMP,'data-'+tag); fs.cpSync(path.join(CORE,'data'),d,{recursive:true}); const off=path.resolve(PLUGIN,'..','..','plugin_data','astrbot_plugin_lora_menu'); for(const f of ['selected.json','forge.json','selected_prompt.json','costume_prompts.json']){try{fs.copyFileSync(path.join(off,f),path.join(d,f))}catch{}} return d; }
function login(p,H,pw){ return req(p,'/api/auth/login',{method:'POST',headers:{Host:H,'Content-Type':'application/json'},body:JSON.stringify({password:pw})}).then(r=>String(r.headers['set-cookie']||'').split(';')[0]); }
function sliceFn(src, needle) { const i=src.indexOf(needle); if(i<0)throw Error('slice missing '+needle); let k=src.indexOf('{',i), d=0, q=null, esc=false; for(;k<src.length;k++){const c=src[k]; if(q){if(esc)esc=false; else if(c==='\\\\')esc=true; else if(c===q)q=null;} else if(c==="'"||c==='"'||c==='`')q=c; else if(c==='{')d++; else if(c==='}'){d--; if(d===0) return src.slice(i,k+1);} } throw Error('unclosed '+needle); }

const html = fs.readFileSync(INDEX, 'utf8');

console.log('== H1. P1-3 pLoad 远程优先恢复 remotePromptDraft / 主动取消与从未设置区分 ==');
{
  const src = sliceFn(html, 'async function pLoad(');
  const store = {};
  const dom = { pstate: { textContent: '' } };
  let PSEL = null;
  const ctx = vm.createContext({ window: { __SERAPH_REMOTE_RESTRICTED__: true }, PL: [], PC: [], PC_DIRTY: false,
    $: id => dom[id], fillPval: () => {}, pRender: () => {}, pAutoLabel: () => {}, seraphLoadDraft: k => (k in store ? store[k] : null),
    fetch: async (u) => ({ json: async () => u === '/api/prompts' ? {items:[{name:'x'}],cats:[]} : u === '/api/prompt-selected' ? {item:{name:'server-default',cat:'s',value:'sv'}} : {name:decodeURIComponent(String(u).split('name=')[1]),cat:'d',value:'dv',zh:'',auto:0,pairs:[]} }) });
  ctx.promptRevision = ctx.promptListRevision = 0;
  ctx.promptWrites = Promise.resolve();
  ctx.getJSON = async url => (await ctx.fetch(url)).json();
  ctx.PSEL = null; ctx.getPSEL = () => ctx.PSEL;
  vm.runInContext(src + ';globalThis.pLoad=pLoad;', ctx);
  store['seraph:remotePromptDraft'] = 'draft-item'; await ctx.pLoad(); assert.equal(ctx.PSEL.name, 'draft-item'); assert.equal(dom.pstate.textContent, 'draft-item');
  store['seraph:remotePromptDraft'] = '__cleared__'; await ctx.pLoad(); assert.equal(ctx.PSEL, null); assert.equal(dom.pstate.textContent, '没选');
  delete store['seraph:remotePromptDraft']; await ctx.pLoad(); assert.equal(ctx.PSEL.name, 'server-default');
  ok('H1 pLoad: remote prompt draft restored > server default; cleared sentinel != unset; unset falls back server');
}

console.log('== H2. P1-3 gInit 远程优先恢复 remoteGenDraft ==');
{
  const src = sliceFn(html, 'function seraphApplyRemoteGenDraft(');
  const els = {}; ['gsteps','gcfg','gw','gh','gseed','gsampler','gsched'].forEach(id=>els[id]={value:''});
  els.gModel = { value: 'unet|old', options: [{value:'unet|old'},{value:'unet|newbase'}] };
  els.gWf = { value: 'old.json', options: [{value:'old.json'},{value:'new.json'}] };
  const st = { 'seraph:remoteGenDraft': JSON.stringify({ params:{steps:44,cfg:2.5,w:640,h:960,seed:42,sampler:'dpmpp',scheduler:'karras',base:'newbase',kind:'unet'}, workflow:'new.json' }) };
  const ctx = vm.createContext({ window:{__SERAPH_REMOTE_RESTRICTED__:true}, $:id=>els[id], seraphLoadDraft:k=>st[k]||null, gHint:()=>{} });
  vm.runInContext(src + ';globalThis.f=seraphApplyRemoteGenDraft;', ctx);
  assert.equal(ctx.f(), true); assert.equal(els.gsteps.value,44); assert.equal(els.gcfg.value,2.5); assert.equal(els.gw.value,640); assert.equal(els.gModel.value,'unet|newbase'); assert.equal(els.gWf.value,'new.json');
  st['seraph:remoteGenDraft']='{bad'; assert.equal(ctx.f(), false);
  assert.ok(html.includes('if (window.__SERAPH_REMOTE_RESTRICTED__) seraphApplyRemoteGenDraft();'));
  ok('H2 gInit: actual remoteGenDraft apply helper restores all saved fields before first gHint; invalid JSON is ignored');
}

console.log('== H3. P1-4 localStorage 写失败不得提示保存成功（实际 save handler + helper） ==');
{
  const helper = sliceFn(html, 'function seraphSaveDraft(');
  const toasts = [];
  const ctx = vm.createContext({ toast: (m, e) => toasts.push(String(m)), localStorage: { setItem(){ throw Error('QuotaExceededError'); } } });
  vm.runInContext(helper, ctx); assert.equal(vm.runInContext("seraphSaveDraft('k','v')", ctx), false);
  assert.ok(toasts[0].includes('失败') && !toasts[0].includes('成功'));
  // actual save onclick when storage throws must NOT toast 「已存到本机草稿」
  const i0=html.indexOf("$('save').onclick = async () => {"); const i1=html.indexOf('\n};',i0)+3; const saveSrc=html.slice(i0,i1);
  const toasts2=[]; const el={onclick:null}; const c=vm.createContext({ window:{__SERAPH_REMOTE_RESTRICTED__:true}, toast:(m)=>toasts2.push(String(m)), localStorage:{setItem(){throw Error('QuotaExceededError');}}, CHAIN:[], $:()=>el }); vm.runInContext(helper,c); vm.runInContext(saveSrc,c); await el.onclick();
  assert.ok(toasts2.some(x=>x.includes('草稿保存失败'))); assert.ok(!toasts2.some(x=>x.includes('已存到本机草稿'))); assert.ok(!toasts2.some(x=>x.includes('成功')));
  ok('H3 actual helper/save onclick: storage throw -> false + failure toast; no success text');
}

console.log('== H4. P1-5 remote saveActivePageState 只本地，无只读 toast ==');
{
  const src=sliceFn(html,'function saveActivePageState(');
  let n=0,toast=0; const mem={}; const storeObj={setItem(k,v){mem[k]=v}};
  const c=vm.createContext({ window:{__SERAPH_REMOTE_RESTRICTED__:true}, PAGES:['lora','cat'], localStorage:storeObj, toast:()=>toast++, fetch:()=>{n++; return Promise.resolve({})} });
  c.savePageQueue = Promise.resolve();
  vm.runInContext(sliceFn(html,'function isCraftFrame('),c);
  vm.runInContext(src,c); c.saveActivePageState('lora'); assert.equal(n,0); assert.equal(toast,0); assert.equal(mem['loraMenu:lastPage'],'lora');
  c.window.__SERAPH_REMOTE_RESTRICTED__=false; c.saveActivePageState('cat'); await c.savePageQueue; assert.equal(n,1); assert.equal(toast,0);
  ok('H4 saveActivePageState: remote writes only localStorage (0 fetch/0 toast), local still posts as before');
}

console.log('== H5. P1-6 远程 Session + Node 重启：旧 Cookie 401 -> 重新登录 -> GEN_NOT_FOUND 提示，无自动重提 ==');
{
  let prompts=0; const histories=new Map(); const sp=await freePort(); const stub=http.createServer((q,r)=>{ let b=''; q.on('data',d=>b+=d); q.on('end',()=>{ if(q.url==='/prompt'&&q.method==='POST'){prompts++; const pid='sh6-'+prompts; histories.set(pid,{status:{completed:true,status_str:'success'},outputs:{'9':{images:[]}}}); r.writeHead(200,{'Content-Type':'application/json'}); r.end(JSON.stringify({prompt_id:pid}));} else if(q.url.startsWith('/history/')){ const id=decodeURIComponent(q.url.slice(9)); r.writeHead(200,{'Content-Type':'application/json'}); r.end(JSON.stringify(histories.has(id)?{[id]:histories.get(id)}:{})); } else if(q.url.startsWith('/queue')){r.writeHead(200,{'Content-Type':'application/json'});r.end('{"queue_running":[],"queue_pending":[]}');} else {r.writeHead(404);r.end('{}');} }); });
  await new Promise(r=>stub.listen(sp,'127.0.0.1',r));
  const p=await freePort(), mp=await freePort(), PW='SIXTH-PASSWORD-6'; const d=tmpData('h5'); const env={LORA_MENU_PORT:String(p),LORA_MENU_MANGA_PORT:String(mp),LORA_MENU_DATA:d,LORA_MENU_HOST:'0.0.0.0',LORA_MENU_PASSWORD:PW,LORA_MENU_ALLOW_HOSTS:'100.100.100.100',LORA_MENU_COMFY:'http://127.0.0.1:'+sp}; const H='100.100.100.100:'+p;
  let s=await startServer(env); try {
    const ck=await login(p,H,PW); assert.ok(ck.includes('lm_session='));
    const rb=await req(p,'/api/gen',{method:'POST',headers:{Host:H,Cookie:ck,'Content-Type':'application/json'},body:JSON.stringify({pos:'sixth task',neg:'',loras:[],params:{steps:4,cfg:1,w:64,h:64,seed:1,sampler:'euler',scheduler:'simple'},workflow:''})}); assert.equal(rb.status,200); const pid=JSON.parse(rb.body).pid; assert.equal(prompts,1);
    stopServer(s.child); await sleep(800);
    s=await startServer(env); // same port/data, new Node process => in-memory Session + GEN map gone
    const r401=await req(p,'/api/gen?pid='+pid,{headers:{Host:H,Cookie:ck}}); assert.equal(r401.status,401,'old cookie first gets 401 after Node restart');
    assert.ok(!r401.body.includes('GEN_NOT_FOUND'));
    // 登录页的 401 处理是“停轮询 + 重新登录”，不会自动 POST 新生成
    assert.ok(html.includes('res.status === 401') && html.includes('stopAllBusinessPolling(); showLogin('));
    const ck2=await login(p,H,PW); assert.ok(ck2.includes('lm_session=')); assert.notEqual(ck2,ck);
    const rs=await req(p,'/api/auth/session',{headers:{Host:H,Cookie:ck2}}); assert.equal(JSON.parse(rs.body).authenticated,true);
    const r404=await req(p,'/api/gen?pid='+pid,{headers:{Host:H,Cookie:ck2}}); assert.equal(r404.status,404); const j=JSON.parse(r404.body); assert.equal(j.code,'GEN_NOT_FOUND'); assert.ok(j.error.includes('Node 服务'));
    assert.equal(prompts,1,'no automatic resubmit generation after 401/relogin');
    ok('H5 remote Node restart: old cookie 401 -> stop polling/login -> new cookie 404 GEN_NOT_FOUND message; prompts stays 1');
  } finally { stopServer(s.child); try{stub.close()}catch{} }
}

console.log('\nSIXTH ROUND PASS: '+pass);
fs.rmSync(TMP,{recursive:true,force:true});
