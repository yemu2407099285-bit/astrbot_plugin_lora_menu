import fs from 'node:fs';
import path from 'node:path';
import { createHash, randomUUID } from 'node:crypto';
import { childPath, requestObject, atomic } from './http-guards.mjs';

const key = s => path.normalize(s).toLowerCase();
const real = s => fs.realpathSync.native(s);
const inside = (base,p) => {
  const r = path.relative(base,p);
  return !path.isAbsolute(r) && r !== '..' && !r.startsWith('..'+path.sep);
};
function roots(loras, input) {
  const dir = String(input || '').trim().replace(/^"|"$/g,'');
  if (!path.isAbsolute(dir) || /^[\\/]{2}/.test(dir) || /(^|[\\/])_trash([\\/]|$)/i.test(dir))
    throw Error('请填写本地模型目录');
  const base = real(loras), root = real(path.resolve(dir));
  if (!fs.statSync(root).isDirectory() || root===path.parse(root).root || /(^|[\\/])_trash([\\/]|$)/i.test(root))
    throw Error('请指定模型文件夹');
  const mounts = [{target:base,prefix:''}];
  for (const entry of fs.readdirSync(base,{withFileTypes:true})) {
    if (!entry.isSymbolicLink() || /^(_trash$|\.)/i.test(entry.name)) continue;
    try {
      const target = real(path.join(base,entry.name));
      if (fs.statSync(target).isDirectory()) mounts.push({target,prefix:entry.name});
    } catch {}
  }
  const mount = mounts.filter(m=>inside(m.target,root)).sort((a,b)=>Number(b.prefix.startsWith('scan_'))-Number(a.prefix.startsWith('scan_')))[0];
  if (!mount) throw Error('此目录尚未挂到模型库，请先点「扫描入库」');
  return {root, prefix:path.join(mount.prefix,path.relative(mount.target,root))};
}
function stamp(s) {
  return [s.dev,s.ino,s.size,s.mtimeMs,s.ctimeMs,s.nlink].join(':');
}
function verify(f) {
  const s = fs.lstatSync(f.abs);
  if (!s.isFile() || s.nlink!==1 || stamp(s)!==f.stamp || key(real(f.abs))!==key(f.abs))
    throw Error('文件发生变化，请重新检测：'+f.name);
}
function check(job) { if (job.cancel) throw Error('已停止，未移动文件'); }
async function hash(f,quick,job) {
  check(job);
  verify(f);
  const handle = await fs.promises.open(f.abs,'r');
  try {
    const h = createHash('sha256');
    const block = quick ? 65536 : 1024*1024;
    const buf = Buffer.allocUnsafe(block);
    let at=0;
    while (at<f.size) {
      check(job);
      const {bytesRead:n}=await handle.read(buf,0,Math.min(block,f.size-at),at);
      if (!n) throw Error('未读完 '+f.name);
      h.update(buf.subarray(0,n));
      at+=n;
      if (quick && at===block && f.size>2*block) at=f.size-block;
    }
    verify(f);
    return h.digest('hex');
  } finally { await handle.close(); }
}
function buckets(files,field) {
  const groups=new Map();
  for (const f of files) {
    const k=f[field];
    if (!groups.has(k)) groups.set(k,[]);
    groups.get(k).push(f);
  }
  return [...groups.values()].filter(g=>g.length>1);
}

export function createDiskDedup({loras,paths,reload}) {
  let job;
  const resolveLoader = loader => {
    if (typeof loader!=='string' || !loader) return '';
    try { return key(real(path.resolve(loras,loader))); } catch { return ''; }
  };
  function snapshot() {
    const docs={}, original={};
    for (const [k,file] of Object.entries(paths)) {
      original[k]=fs.existsSync(file)?fs.readFileSync(file,'utf8'):null;
      docs[k]=original[k]==null?({items:[],accel:[],sel:{chain:[]},presets:{presets:[]},removed:{loaders:[]}})[k]:JSON.parse(original[k]);
    }
    const {items,accel,sel,presets,removed}=docs;
    if (![items,accel,sel.chain,presets.presets,removed.loaders].every(Array.isArray)) throw Error('库数据格式异常，请检查配置');
    return {docs,original};
  }
  async function scan(j,dir) {
    const {root,prefix}=roots(loras,dir);
    j.root=root;
    const files=[], stack=[root], skipped=j.out.skipped;
    while (stack.length) {
      check(j);
      const folder=stack.pop();
      let entries;
      try { entries=await fs.promises.readdir(folder,{withFileTypes:true}); }
      catch(e) { if(folder===root) throw e; skipped.push(path.relative(root,folder)+' · 无法读取目录'); continue; }
      for (const entry of entries) {
        if (entry.name.toLowerCase()==='_trash') continue;
        const abs=path.join(folder,entry.name), name=path.relative(root,abs);
        if (entry.isSymbolicLink()) { skipped.push(name+' · 链接'); continue; }
        if (entry.isDirectory()) { stack.push(abs); continue; }
        if (!entry.isFile() || !/\.safetensors$/i.test(name)) continue;
        try {
          const s=fs.lstatSync(abs);
          if (s.nlink!==1 || !s.size || !s.isFile()) throw Error('硬链接或空文件');
          const loader=path.join(prefix,name);
          if (resolveLoader(loader)!==key(abs)) throw Error('目录映射异常');
          files.push({abs,name,loader,size:s.size,stamp:stamp(s),mtime:s.mtimeMs});
        } catch(e) { skipped.push(name+' · '+e.message); }
      }
    }
    j.out.count=files.length;
    let groups=buckets(files,'size');
    for(const quick of [true,false]) {
      const candidates=groups.flat(), ok=[];
      j.out.phase=quick?'快速筛选':'核对完整 SHA-256';
      j.out.total=candidates.length; j.out.done=0;
      for(const f of candidates) {
        check(j);
        try { f.hash=await hash(f,quick,j); ok.push(f); }
        catch(e) { check(j); skipped.push(f.name+' · '+e.message); }
        j.out.done++;
      }
      groups=buckets(ok,'hash');
    }
    check(j);
    const {items,accel,sel,presets}=snapshot().docs;
    const refs=rows=>new Set(rows.map(r=>resolveLoader(r?.loader)).filter(Boolean));
    const mounted=refs(sel.chain), preset=refs(presets.presets.flatMap(p=>p.chain||[])), indexed=refs(items.concat(accel));
    for (const f of groups.flat()) {
      const id=key(f.abs), stem=f.abs.replace(/\.safetensors$/i,'');
      const preview=['.preview.png','.preview.jpg','.png','.jpg','.preview.webp'].some(ext=>fs.existsSync(stem+ext));
      const notes=['.json','.info','.civitai.info','.info.json','.txt'].filter(ext=>fs.existsSync(stem+ext)).length;
      const suffix=/(\(\d+\)|（\d+）| - 副本| - Copy|-[a-f\d]{12})$/i.test(stem);
      f.score=1000*mounted.has(id)+500*preset.has(id)+100*indexed.has(id)+10*preview+notes-20*suffix;
      f.tags=[mounted.has(id)&&'已挂载',preset.has(id)&&'预设中',indexed.has(id)?'已入库':'未入库',preview&&'有预览'].filter(Boolean);
    }
    for (const g of groups) g.sort((a,b)=>b.score-a.score || a.mtime-b.mtime || a.name.length-b.name.length);
    j.groups=groups.sort((a,b)=>b[0].size*(b.length-1)-a[0].size*(a.length-1));
    j.out.groups=j.groups.map(g=>({bytes:g[0].size,files:g.map(({name,tags})=>({name,tags}))}));
    j.out.phase='检测完成';
  }
  // Re-read the menu after hashing so concurrent edits to tags, presets or the chain survive.
  function commit(plan) {
    const {docs,original}=snapshot();
    const {sel,presets,removed}=docs;
    const moves=[], replacement=new Map(), converted=new Set(), renamed=[];
    const changes=[];
    for (const {keep,copies} of plan) {
      for(const f of [keep,...copies]) {
        verify(f);
        if(resolveLoader(f.loader)!==key(f.abs)) throw Error('挂载目录已改变，请重新检测');
      }
      const rows=docs.items.concat(docs.accel);
      let chosen=rows.find(r=>resolveLoader(r.loader)===key(keep.abs));
      const ids=new Set(copies.map(f=>key(f.abs)));
      const affected=rows.filter(r=>ids.has(resolveLoader(r.loader)));
      const old=affected.map(r=>r.loader);
      if (!chosen && affected.length) {
        chosen=affected[0];
        chosen.loader=keep.loader;
        chosen.stem=path.basename(keep.name).replace(/\.safetensors$/i,'');
      }
      for (const row of affected) if (row!==chosen) converted.add(row);
      const target=chosen?.loader||keep.loader;
      for (const f of copies) {
        const dst=childPath(path.dirname(f.abs),path.join('_trash',path.basename(f.abs)));
        if (fs.existsSync(dst)) throw Error('回收目录已有同名文件，请先处理：'+f.name);
        moves.push({f,dst});
        replacement.set(key(f.abs),target);
        const loader=old.find(l=>resolveLoader(l)===key(f.abs))||f.loader;
        renamed.push({from:loader,to:target});
        if (!removed.loaders.some(l=>resolveLoader(l)===key(f.abs))) removed.loaders.push(loader);
      }
      removed.loaders=removed.loaders.filter(l=>resolveLoader(l)!==key(keep.abs));
    }
    for(const k of ['items','accel']) docs[k]=docs[k].filter(r=>!converted.has(r));
    let remapped=0;
    for(const entry of [sel,...presets.presets]) {
      if (!Array.isArray(entry.chain)) continue;
      const targets=new Set(entry.chain.map(c=>replacement.get(resolveLoader(c.loader))).filter(Boolean));
      if (!targets.size) continue;
      const seen=new Set();
      entry.chain=entry.chain.filter(c=>{
        const loader=replacement.get(resolveLoader(c.loader));
        if(loader) { c.loader=loader; remapped++; }
        if(!targets.has(c.loader)) return true;
        if(seen.has(c.loader)) return false;
        seen.add(c.loader); return true;
      });
    }
    const moved=[];
    try {
      for (const {f,dst} of moves) {
        fs.mkdirSync(path.dirname(dst),{recursive:true});
        verify(f);
        if (fs.existsSync(dst) || key(real(path.dirname(dst)))!==key(path.dirname(dst))) throw Error('回收目录已变化');
        fs.renameSync(f.abs,dst);
        moved.push({f,dst});
      }
      for (const [k,file] of Object.entries(paths)) {
        const text=JSON.stringify(docs[k],null,1);
        if (original[k]===null && k!=='removed') continue;
        if (original[k]!=null && JSON.stringify(JSON.parse(original[k]))===JSON.stringify(docs[k])) continue;
        atomic(file,text,'utf8');
        changes.push(k);
      }
      reload();
    } catch(e) {
      const errors=[];
      for(const k of changes.reverse()) {
        try { if(original[k]!=null) atomic(paths[k],original[k],'utf8'); } catch(err) { errors.push(err.message); }
      }
      for(const {f,dst} of moved.reverse()) {
        try { if(fs.existsSync(f.abs)) throw Error(f.name); fs.renameSync(dst,f.abs); } catch(err) { errors.push(err.message); }
      }
      reload();
      throw Error(e.message+(errors.length?'；部分回滚失败，请检查 _trash：'+errors.join('，'):''));
    }
    return {moved:moved.length,remapped,changes:renamed};
  }
  async function apply(j,selected) {
    const plan=[], seen=new Set();
    if (!Array.isArray(selected)||!selected.length) throw Error('请先选择要处理的重复组');
    for(const {group,keep} of selected) {
      if (!Number.isInteger(group)||!Number.isInteger(keep)||!j.groups[group]?.[keep]||seen.has(group)) throw Error('选择已失效');
      seen.add(group);
      const files=j.groups[group];
      plan.push({keep:files[keep],copies:files.filter((_,i)=>i!==keep)});
    }
    const all=plan.flatMap(p=>[p.keep,...p.copies]);
    j.out.total=all.length; j.out.done=0;
    for(const f of all) {
      if(await hash(f,false,j)!==f.hash) throw Error('文件已改变，请重新检测：'+f.name);
      j.out.done++;
    }
    check(j);
    Object.assign(j.out,commit(plan),{phase:'已完成'});
    j.groups=null;
  }
  return function handle(raw) {
    const req=requestObject(raw);
    if (req.op==='status'||req.op==='cancel') {
      if (!job || req.id!==job.out.id) throw Error('检测记录已过期，请重新检测');
      if (req.op==='cancel') job.cancel=true;
      return job.out;
    }
    if (job?.out.busy) throw Error('已有检测或清理任务，请稍后重试');
    const start=req.op==='scan';
    if (!start && (req.op!=='apply'||!job?.groups || job.cancel || req.id!==job.out.id)) throw Error('请重新检测后再确认');
    const j=job={groups:start?null:job.groups,out:{ok:true,busy:true,id:randomUUID(),phase:start?'读取目录':'重新核对文件',skipped:[]}};
    (start?scan(j,req.dir):apply(j,req.selected)).catch(e=>{
      j.groups=null;
      Object.assign(j.out,{ok:false,error:e.message});
    }).finally(()=>{j.out.busy=false;});
    return j.out;
  };
}
