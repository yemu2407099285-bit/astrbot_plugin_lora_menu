// Local-only LoRA management. The menu's item IDs remain stable across moves.
import fs from 'node:fs';
import path from 'node:path';
import {createHash, randomUUID} from 'node:crypto';
import {execFile} from 'node:child_process';
import {atomic,childPath} from './http-guards.mjs';

const real=fs.realpathSync.native, exists=fs.existsSync;
const stat=p=>fs.lstatSync(p,{throwIfNoEntry:false});
const key=s=>path.normalize(s).toLowerCase();
const stem=s=>path.basename(s,path.extname(s));
const weight=/\.(safetensors|ckpt|pt)$/i;
const sides=['.json','.info','.metadata.json','.safetensors.weilin-info.json','.info.json','.civitai.info','.civitai.json','.txt','.preview.png','.preview.jpg','.preview.jpeg','.preview.webp','.png','.jpg','.jpeg','.webp','.gif','.images','.preview'];
const clean=s=>String(s??'').replace(/<[^>]*>/g,' ').replace(/&nbsp;/g,' ').replace(/&amp;/g,'&').replace(/\s+/g,' ').trim().slice(0,16000);
const words=a=>(Array.isArray(a)?a:String(a||'').split('\n')).map(clean).filter(Boolean);
const number=n=>/^\d{1,15}$/.test(String(n))?Number(n):0;
function read(p,fallback){
  if(!exists(p))return fallback;
  return JSON.parse(fs.readFileSync(p,'utf8').replace(/^\uFEFF/,''));
}
function side(p){
  try{const s=stat(p);if(s?.isFile()&&s.size<16*1024**2)return read(p,{});}catch{}
  return {};
}
function leaf(s){
  if(!s||s.length>200||/^[. ]|[. ]$|[\\/:*?"<>|\x00-\x1f]|^(con|prn|aux|nul|com\d|lpt\d|_trash)(\.|$)/i.test(s))throw Error('文件名或目录不合法：'+s);
  return s;
}
function safeName(s){return leaf(String(s||'').replace(/[\\/:*?"<>|,\x00-\x1f]/g,' ').replace(/\s+/g,' ').trim().replace(/\.+$/,'').trim());}
function stamp(p){const s=stat(p);return s&&[s.dev,s.ino,s.size,s.mtimeMs].join(':');}
function pack(j,file){
  if(!j||typeof j!=='object')return {};
  if(j.civitai&&typeof j.civitai==='object')j={...j,...j.civitai};
  const v=j.version||{},files=Array.isArray(j.files)?j.files:[];
  const f=files.find(x=>x.name===file)||files.find(x=>x.primary)||(files.length===1?files[0]:null);
  const activation=j.trainedWords||j.trained_words||j.trigger_words||j.activation_text||j['activation text'];
  return {
    name:clean(j.model?.name||j.modelName||j.model_name||j.name),version:clean(v.name||j.versionName||(typeof v==='string'?v:j.model?.name?j.name:'')),
    modelId:number(j.modelId||j.model_id||j.model?.id),versionId:number(j.versionId||j.version_id||v.id||(j.model?j.id:0)),
    author:clean(j.creator?.username||j.author||j.creator?.name),type:clean(j.model?.type||j.type),
    base:clean(j.baseModel||j.base_model||v.baseModel),tags:words(j.tags).join(', '),triggers:words(activation).join('\n'),
    description:clean(j.description||j.modelDescription||j.model?.description||v.description),
    translated:clean(j.description_zh||j.description_translated),
    nsfw:!!(j.nsfw||j.model?.nsfw),
    expected:String(j.hashes?.SHA256||f?.hashes?.SHA256||j.sha256||'').toUpperCase(),
    images:(Array.isArray(j.images)?j.images:[]).filter(x=>x?.type!=='video'&&/^https:\/\/image\.civitai\.com\//i.test(x?.url)).map(x=>({url:x.url,prompt:clean(x.meta?.prompt),negative:clean(x.meta?.negativePrompt)}))
  };
}
function metadata(file){
  const out={},base=file.slice(0,-path.extname(file).length);
  for(const ext of ['.metadata.json','.json','.info','.info.json','.civitai.json','.civitai.info']){
    const info=pack(side(base+ext),path.basename(file));
    for(const [k,v] of Object.entries(info))if(v&&(!Array.isArray(v)||v.length))out[k]=v;
  }
  return out;
}
function pictures(file){
  const dir=path.dirname(file),n=stem(file),out=[];
  for(const suffix of ['.images','.preview']){
    const p=path.join(dir,n+suffix);
    if(!stat(p)?.isDirectory())continue;
    for(const e of fs.readdirSync(p,{withFileTypes:true})){
      if(e.isFile()&&/\.(png|jpe?g|webp)$/i.test(e.name))out.push({local:path.join(p,e.name)});
    }
  }
  return out;
}
function localImage(p){
  const s=stat(p);
  if(!s?.isFile()||s.size>18*1024**2||!/\.(png|webp|jpe?g|gif)$/i.test(p))throw Error('找不到图片或图片超过 18 MB');
  return {buf:fs.readFileSync(p),ext:path.extname(p).toLowerCase()};
}
function tensorHeader(file){
  const fd=fs.openSync(file,'r');
  try{
    const n=Buffer.alloc(8);
    if(fs.readSync(fd,n)!==8)throw Error('文件头过短');
    const len=Number(n.readBigUInt64LE());
    if(len<2||len>32*1024**2)throw Error('无效或过大的文件头');
    const data=Buffer.alloc(len);
    if(fs.readSync(fd,data)!==len)throw Error('文件头缺失');
    const h=JSON.parse(data.toString());
    let end=0;
    const tensors=Object.entries(h).filter(([k])=>k!=='__metadata__').map(([,t])=>t.data_offsets).sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
    for(const [a,b] of tensors){
      if(a!==end||!Number.isSafeInteger(b)||b<a)throw Error('张量范围异常');
      end=b;
    }
    if(!tensors.length||end+8+len!==fs.fstatSync(fd).size)throw Error('张量数据长度不符');
    return h.__metadata__||{};
  }finally{fs.closeSync(fd);}
}
async function digest(file,signal){
  const h=createHash('sha256');
  for await(const chunk of fs.createReadStream(file,{signal,highWaterMark:1024**2}))h.update(chunk);
  return h.digest('hex').toUpperCase();
}

export function createModelManager({root,data,paths,reload,authorized,findThumb,findCftThumb,loadCftThumbIndex,isAccelName,limited}){
  const db=path.join(data,'model-manager.json'),logs=path.join(data,'model-manager-log');
  let job,controller,preview;
  const state=()=>read(db,{records:{},history:[]});
  const write=(file,value)=>atomic(file,JSON.stringify(value,null,1),'utf8');
  function snapshot(){
    const docs={items:read(paths.items,[]),accel:read(paths.accel,[]),sel:read(paths.sel,{chain:[]}),presets:read(paths.presets,{presets:[]}),manager:state()};
    return {docs,all:docs.items.concat(docs.accel)};
  }
  function commit(docs,moves=[],label=''){
    const files={...paths,manager:db},before=[],done=[];
    let log;
    try{
      if(moves.length||label){
        fs.mkdirSync(logs,{recursive:true});
        log=path.join(logs,Date.now()+'-'+randomUUID()+'.json');
        write(log,{label,moves,status:'pending',backup:Object.fromEntries(Object.keys(docs).map(k=>[k,read(files[k],null)]))});
      }
      for(const [src,dst] of moves){
        if(stat(dst))throw Error('目标已存在：'+dst);
        fs.mkdirSync(path.dirname(dst),{recursive:true});
        fs.renameSync(src,dst);
        done.push([src,dst]);
      }
      for(const [k,v] of Object.entries(docs)){
        const p=files[k];
        before.push([p,exists(p)?fs.readFileSync(p):null]);
        write(p,v);
      }
      reload();
      if(log)write(log,{...read(log),status:'done'});
    }catch(e){
      const errors=[];
      for(const [a,b] of done.reverse())try{if(stat(a))throw Error(a);fs.renameSync(b,a);}catch(x){errors.push(x.message);}
      for(const [p,buf] of before.reverse())try{if(buf)atomic(p,buf);else if(stat(p))fs.unlinkSync(p);}catch(x){errors.push(x.message);}
      reload();
      if(errors.length)throw Error('回滚未完成，请查看 '+log+' '+errors.join('；'));
      throw e;
    }
  }
  function mounts(){
    const m=new Map([['',real(root)]]);
    for(const e of fs.readdirSync(root,{withFileTypes:true}))if(e.isSymbolicLink()&&!/^(_trash$|\.)/i.test(e.name)){
      try{const p=real(path.join(root,e.name));if(fs.statSync(p).isDirectory()&&p!==path.parse(p).root)m.set(e.name,p);}catch{}
    }
    return m;
  }
  function resolveLoader(loader,m){
    const parts=loader.split(/[\\/]/);
    parts.forEach(leaf);
    const dir=m.has(parts[0])?m.get(parts.shift()):m.get('');
    if(!parts.length||!weight.test(loader))throw Error('无效模型路径');
    return childPath(dir,parts.join(path.sep));
  }
  function row(it,m,records,detail=false){
    let file,info={},s;
    try{file=resolveLoader(it.loader,m);s=stat(file);if(s?.isFile())info=metadata(file);}catch{}
    const rec=records[it.id]||{};
    const meta={...info,...rec.remote,...rec.edit};
    const images=[...(meta.images||[])];
    if(detail&&s?.isFile())images.push(...pictures(file));
    delete meta.images;
    const valid=s?.isFile()&&rec.stamp===stamp(file);
    const up=valid?rec.update:null;
    return {id:it.id,loader:it.loader,file:path.basename(it.loader),folder:path.dirname(it.loader),cat:it.cat,
      desc:it.desc,thumb:!!(it.thumb&&exists(it.thumb)),v:it.thumb_v||0,accel:it.cat?.startsWith('加速器'),
      size:s?.size||0,date:s?.birthtimeMs||0,missing:!s?.isFile(),...meta,type:meta.type||'LoRA',
      base:meta.base||(/·(moss|krea2|anima)$/i.exec(it.cat)?.[1]||''),favorite:!!rec.favorite,ignore:!!rec.ignore,
      status:rec.ignore?'已忽略':up?.id?'有更新':up?.state||'未检查',latest:up?.name,verification:valid?rec.verification:'',
      imageCount:images.length,...(detail?{images,sha:valid?rec.sha:'',absolute:file}:{description:meta.description?.slice(0,220),translated:meta.translated?.slice(0,220)})};
  }
  function scan(){
    const {docs,all}=snapshot(),m=mounts(),known=new Set(),ids=new Set(all.map(i=>i.id));
    const skipped=[],visited=new Set(),idx=loadCftThumbIndex();
    let added=0,filled=0;
    for(const loader of [...all.map(i=>i.loader),...read(paths.removed,{loaders:[]}).loaders]){
      try{known.add(key(resolveLoader(loader,m)));}catch{}
    }
    function fill(i,file){
      if(i.thumb&&exists(i.thumb))return;
      const d=path.dirname(file),n=stem(file),p=findThumb(d,n)||findCftThumb(d,n,i.id,idx);
      if(p&&stat(p)?.isFile()){i.thumb=p;i.thumb_v=Date.now();filled++;}
    }
    for(const i of all)try{const p=resolveLoader(i.loader,m);if(stat(p)?.isFile())fill(i,p);}catch{}
    function walk(dir,prefix){
      if(visited.has(key(dir)))return;
      visited.add(key(dir));
      let entries;
      try{entries=fs.readdirSync(dir,{withFileTypes:true});}catch{skipped.push(prefix);return;}
      for(const e of entries){
        if(e.isSymbolicLink()||/^(\.|_trash$)/i.test(e.name))continue;
        const p=path.join(dir,e.name),loader=path.join(prefix,e.name);
        if(e.isDirectory()){walk(p,loader);continue;}
        if(!e.isFile()||!weight.test(e.name)||known.has(key(p)))continue;
        const info=metadata(p),n=stem(p),accel=isAccelName(n);
        let id=createHash('md5').update(loader).digest('hex').slice(0,12);
        if(ids.has(id))id=randomUUID().replaceAll('-','').slice(0,12);
        const i={id,loader,file:e.name,stem:n,folder:prefix||'根目录',src:'custom',cat:accel?'加速器·外部':'未分类',
          desc:info.description?.slice(0,180)||info.name||n,desc_full:info.description||'',size_mb:+(stat(p).size/1048576).toFixed(1)};
        fill(i,p);docs[accel?'accel':'items'].push(i);known.add(key(p));ids.add(id);added++;
      }
    }
    for(const [prefix,dir] of m)walk(dir,prefix);
    if(added||filled)commit({items:docs.items,accel:docs.accel});
    return {message:'新增 '+added+' 个模型，补齐 '+filled+' 张封面'+(skipped.length?'，无法读取 '+skipped.join('、'):'')};
  }

  function plan(j){
    const {docs,all}=snapshot(),m=mounts(),history=docs.manager.history;
    const undo=j.action==='undo'?history.at(-1):null;
    if(j.action==='undo'&&!undo)throw Error('没有可恢复的操作');
    const rows=[],moves=[],targets=new Set(),sources=new Set(),map=new Map();
    const ids=undo?undo.rows.map(x=>x.id):[...new Set(j.ids)];
    const list=ids.map(id=>all.find(i=>i.id===id));
    if(!list.length||list.some(i=>!i))throw Error('条目已变化，请刷新列表');
    const add=(src,dst)=>{
      if(stat(dst)||targets.has(key(dst))||sources.has(key(src)))throw Error('文件冲突，未执行：'+dst);
      if(stat(src).isSymbolicLink())throw Error('不能移动链接：'+src);
      targets.add(key(dst));sources.add(key(src));moves.push([src,dst,stamp(src)]);
    };
    const removed=read(paths.removed,{loaders:[]}).loaders;
    for(const [index,it] of list.entries()){
      const old=it.loader,source=resolveLoader(old,m),from=path.dirname(source),base=stem(old),ext=path.extname(old);
      if(!stat(source)?.isFile())throw Error('文件不存在：'+old);
      const r=row(it,m,docs.manager.records),rootName=m.has(old.split(path.sep)[0])?old.split(path.sep)[0]:'';
      let dest;
      if(undo){
        const rev=undo.rows[index];
        if(rev.to!==old||rev.stamp!==stamp(source))throw Error('模型已变化，无法回退：'+old);
        dest=rev.from;
      }else if(j.action==='move'){
        const dir=String(j.folder||'').trim();
        if(dir!=='.')dir.split(/[\\/]/).forEach(leaf);
        dest=path.join(rootName,dir,r.file);
      }else if(j.action==='organize'){
        let folder;
        if(j.rule==='tags')folder=[r.type,r.base||'未知底模',r.tags?.split(',')[0]||'未分类'].map(safeName);
        else if(j.rule==='keywords'){
          const text=[r.file,r.name,r.tags].join(' ').toLowerCase();
          for(const line of String(j.rules||'').split('\n')){
            const [d,w]=line.split('=');
            if(w?.split(/[,，]/).some(x=>x.trim()&&text.includes(x.trim().toLowerCase()))){folder=[leaf(d.trim())];break;}
          }
          if(!folder)continue;
        }else folder=[safeName(j.rule==='base'?r.base||'未知底模':r.cat||'未分类')];
        dest=path.join(rootName,...folder,r.file);
      }else if(['rename','cname','localize'].includes(j.action)){
        let name=j.action==='cname'?r.name:j.action==='localize'?docs.manager.records[it.id]?.zhName:String(j.pattern||'')
          .replace(/\{(name|n|version|author|base)\}/g,(_,k)=>({name:base,n:String(index+1).padStart(2,'0'),version:r.version,author:r.author,base:r.base}[k]||''));
        if(!name)throw Error('缺少名称，请先识别或翻译：'+old);
        name=name.replace(weight,'');
        if(j.includeVersion&&r.version)name+='-'+r.version;
        dest=path.join(path.dirname(old),(j.action==='rename'?leaf(name):safeName(name))+ext);
      }else throw Error('未知操作');
      const target=resolveLoader(dest,m);
      if(key(source)===key(target))continue;
      if(removed.some(l=>key(l)===key(dest))||all.some(x=>key(x.loader)===key(dest)))throw Error('库中已用过目标路径：'+dest);
      const to=path.dirname(target),next=stem(target);
      add(source,target);
      for(const suffix of sides){
        const src=path.join(from,base+suffix),dst=path.join(to,next+suffix);
        const s=stat(src);
        if(s&&(s.isFile()||s.isSymbolicLink()||['.images','.preview'].includes(suffix))){
          if(s.isDirectory()&&fs.readdirSync(src,{withFileTypes:true}).some(e=>!e.isFile()||weight.test(e.name)))throw Error('附属目录含子目录或模型：'+src);
          add(src,dst);
        }else if(stat(dst))throw Error('目标已有同名附属文件：'+dst);
      }
      rows.push({id:it.id,from:old,to:dest,stamp:stamp(source)});
      map.set(key(source),dest);
    }
    if(!rows.length)throw Error('没有需要更改的文件');
    const byName=new Map();
    for(const i of all){
      const n=stem(i.loader).toLowerCase();
      byName.set(n,byName.has(n)?null:i.loader);
    }
    function replacement(loader){
      if(!loader)return;
      try{const exact=map.get(key(resolveLoader(loader,m)));if(exact)return exact;}catch{}
      const unique=byName.get(path.basename(loader).replace(weight,'').toLowerCase());
      return rows.find(x=>x.from===unique)?.to;
    }
    for(const chain of [docs.sel.chain,...docs.presets.presets.map(p=>p.chain)])for(const c of chain||[]){
      const to=replacement(c.loader);if(to)c.loader=to;
    }
    for(const it of all){
      const change=rows.find(x=>x.id===it.id);
      if(!change)continue;
      const loader=change.to;
      const thumb=it.thumb&&exists(it.thumb)&&moves.find(([a])=>key(a)===key(real(it.thumb)));
      if(thumb)it.thumb=thumb[1];
      Object.assign(it,{loader,file:path.basename(loader),stem:stem(loader),folder:path.dirname(loader)==='.'?'根目录':path.dirname(loader)});
    }
    if(undo)history.pop();
    else history.push({rows,time:Date.now()});
    return {docs,rows,moves};
  }
  function cleanup(j){
    const {all}=snapshot(),m=mounts(),moves=[],rows=[];
    for(const i of all.filter(x=>j.ids.includes(x.id))){
      const p=resolveLoader(i.loader,m);
      if(!stat(p)?.isFile())continue;
      const base=p.slice(0,-path.extname(p).length),seen=new Set();
      // Only quarantine byte-identical redundant files, never arbitrary nearby user data.
      for(const suffix of ['.preview.png','.preview.jpg','.preview.jpeg','.preview.webp','.png','.jpg','.jpeg','.webp','.civitai.info','.info.json','.civitai.json']){
        const src=base+suffix,s=stat(src);
        if(!s?.isFile()||s.size>16*1024**2)continue;
        const hash=createHash('sha256').update(fs.readFileSync(src)).digest('hex');
        if(!seen.has(hash)){seen.add(hash);continue;}
        if(all.some(x=>x.thumb&&exists(x.thumb)&&key(real(x.thumb))===key(src)))continue;
        const dest=childPath(path.dirname(p),'_trash/redundant/'+path.basename(src));
        if(!stat(dest)){moves.push([src,dest,stamp(src)]);rows.push({from:src,to:dest});}
      }
    }
    if(!moves.length)throw Error('没有找到可安全清理的重复附属文件');
    return {docs:{},rows,moves};
  }
  const prepare=j=>j.action==='cleanup'?cleanup(j):plan(j);
  function persist(id,fields,patch){
    const {docs,all}=snapshot(),i=all.find(x=>x.id===id);
    if(!i)throw Error('模型已移除');
    const records=docs.manager.records;
    records[id]={...records[id],...fields};
    if(patch){
      Object.assign(i,patch);
      commit({items:docs.items,accel:docs.accel,manager:docs.manager});
    }else write(db,docs.manager);
  }
  function trash(ids){
    const {docs,all}=snapshot(),m=mounts(),moves=[];
    const removed=read(paths.removed,{loaders:[]}),items=all.filter(i=>ids.includes(i.id));
    if(!items.length||items.length!==ids.length)throw Error('选择已变化，请刷新');
    const used=new Set([docs.sel.chain,...docs.presets.presets.map(x=>x.chain)].flat().filter(Boolean).map(c=>path.basename(c.loader||'').replace(weight,'').toLowerCase()));
    for(const i of items){
      if(used.has(stem(i.loader).toLowerCase()))throw Error('挂载链或预设仍在使用：'+i.file);
      const src=resolveLoader(i.loader,m);
      if(!stat(src)?.isFile()||!i.loader.toLowerCase().endsWith('.safetensors'))throw Error('仅支持回收 safetensors 文件');
      const dst=childPath(path.dirname(src),'_trash/'+path.basename(src));
      if(stat(dst))throw Error('回收目录已有同名文件：'+i.file);
      moves.push([src,dst]);removed.loaders.push(i.loader);
      (docs.manager.trash??={})[i.id]=i;
    }
    commit({items:docs.items.filter(i=>!ids.includes(i.id)),accel:docs.accel.filter(i=>!ids.includes(i.id)),manager:docs.manager,removed},moves,'trash');
    return {message:'已移入 _trash，共 '+items.length+' 项'};
  }
  function restore(id){
    const {docs,all}=snapshot(),it=docs.manager.trash?.[id];
    if(!it||all.some(x=>x.id===id||key(x.loader)===key(it.loader)))throw Error('已恢复或记录已变化');
    const removed=read(paths.removed,{loaders:[]}),dst=resolveLoader(it.loader,mounts());
    const src=childPath(path.dirname(dst),'_trash/'+path.basename(dst));
    if(!stat(src)?.isFile()||stat(dst))throw Error('回收文件缺失或原路径已存在');
    removed.loaders=removed.loaders.filter(x=>x!==it.loader);
    docs[it.cat?.startsWith('加速器')?'accel':'items'].push(it);delete docs.manager.trash[id];
    commit({items:docs.items,accel:docs.accel,manager:docs.manager,removed},[[src,dst]],'restore');
    return {};
  }
  function saveSide(file,object){
    if(stat(file)&&!stat(file).isFile())throw Error('附属文件路径异常');
    if(exists(file)){
      fs.mkdirSync(logs,{recursive:true});
      fs.copyFileSync(file,path.join(logs,randomUUID()+'-'+path.basename(file)),fs.constants.COPYFILE_EXCL);
    }
    write(file,object);
  }
  function makeSD(r,file){
    const p=file.slice(0,-path.extname(file).length)+'.json';
    if(stat(p)&&!stat(p).isFile())throw Error('不能写入链接');
    const prev=read(p,{});
    if(!prev||Array.isArray(prev)||typeof prev!=='object')throw Error('已有 JSON 格式不兼容，已跳过');
    saveSide(p,{...prev,name:r.name||stem(file),version:r.version,type:r.type,base_model:r.base,author:r.author,
      model_id:r.modelId,version_id:r.versionId,description:r.description||r.desc,tags:r.tags?.split(/,\s*/),
      trainedWords:words(r.triggers),trained_words:words(r.triggers),activation_text:words(r.triggers).join(', '),'activation text':words(r.triggers).join(', ')});
  }

  const apiKey=()=>process.env.CIVITAI_API_KEY||'';
  const canTranslate=()=>!!(process.env.BAIDU_TRANSLATE_APPID&&process.env.BAIDU_TRANSLATE_KEY);
  async function request(url,signal,download=false){
    const timeout=AbortSignal.any([signal,AbortSignal.timeout(download?1800000:35000)]);
    for(let n=0;n<5;n++){
      const u=new URL(url);
      if(u.protocol!=='https:'||u.port||u.username||u.password||!/(^|\.)civitai\.(com|green)$|\.r2\.cloudflarestorage\.com$|\.civitai\.download$/i.test(u.hostname))throw Error('下载域名不在许可范围');
      const headers=u.hostname==='civitai.com'&&apiKey()?{Authorization:'Bearer '+apiKey()}:{};
      const res=await fetch(u,{headers,signal:timeout,redirect:'manual'});
      if(res.status>=300&&res.status<400&&res.headers.get('location')){
        await res.body?.cancel();url=new URL(res.headers.get('location'),u).href;continue;
      }
      if(!res.ok){await res.body?.cancel();throw Error('Civitai HTTP '+res.status+(res.status===401?'，请配置 CIVITAI_API_KEY':''));}
      return res;
    }
    throw Error('重定向次数过多');
  }
  async function civ(route,signal){
    const res=await request('https://civitai.com/api/v1/'+route,signal);
    return JSON.parse((await limited(res,16*1024**2)).toString());
  }
  async function translate(q,signal){
    if(!canTranslate())throw Error('请配置百度翻译 APPID 和 KEY');
    if(!q)throw Error('没有可翻译的内容');
    const appid=process.env.BAIDU_TRANSLATE_APPID,salt=randomUUID();
    const sign=createHash('md5').update(appid+q+salt+process.env.BAIDU_TRANSLATE_KEY).digest('hex');
    const res=await fetch('https://fanyi-api.baidu.com/api/trans/vip/translate',{method:'POST',redirect:'error',
      body:new URLSearchParams({q,appid,salt,sign,from:'auto',to:'zh'}),signal:AbortSignal.any([signal,AbortSignal.timeout(30000)])});
    const j=await res.json();
    if(!j.trans_result)throw Error('翻译失败 '+(j.error_code||res.status));
    return j.trans_result.map(s=>s.dst).join('\n');
  }
  async function image(url,signal){
    const res=await request(url,signal),buf=await limited(res,18*1024**2);
    const ext=buf[0]===255&&buf[1]===216?'.jpg':buf.readUInt32BE(0)===0x89504e47?'.png':buf.toString('ascii',8,12)==='WEBP'?'.webp':'';
    if(!ext)throw Error('示例图不是支持的图片格式');
    return {buf,ext};
  }
  async function downloadVersion(file,id,signal){
    const v=await civ('model-versions/'+number(id),signal);
    const candidates=v.files?.filter(x=>x.type==='Model'&&/\.safetensors$/i.test(x.name))||[];
    const f=candidates.find(x=>x.primary)||candidates[0];
    const expected=f?.hashes?.SHA256?.toUpperCase();
    if(!/^[0-9A-F]{64}$/.test(expected||''))throw Error('缺少可校验的 safetensors 文件');
    const dir=path.dirname(file),name=leaf(f.name);
    let target=childPath(dir,name);
    if(stat(target))target=childPath(dir,leaf(stem(name)+'-v'+id+'.safetensors'));
    if(stat(target))throw Error('目标版本已存在');
    const tmp=target+'.'+randomUUID()+'.part';
    const res=await request(f.downloadUrl,signal,true),h=createHash('sha256');
    const fd=await fs.promises.open(tmp,'wx');
    try{
      try{
        let size=0;
        for await(const chunk of res.body){
          size+=chunk.length;
          if(size>Math.min(16*1024**3,(Number(f.sizeKB)||16*1024**2)*1024*1.1+1048576))throw Error('下载文件超出预期大小');
          await fd.writeFile(chunk);h.update(chunk);job.bytes=size;
        }
      }finally{await fd.close();}
      if(h.digest('hex').toUpperCase()!==expected)throw Error('下载文件校验失败');
      tensorHeader(tmp);signal.throwIfAborted();
      fs.linkSync(tmp,target);
      const info=target.slice(0,-path.extname(target).length)+'.civitai.info';
      if(!stat(info))saveSide(info,v);
    }finally{if(stat(tmp))fs.unlinkSync(tmp);}
    return '已保留旧版，新增 '+path.basename(target);
  }
  async function runOne(j,id,signal){
    const {docs,all}=snapshot(),i=all.find(x=>x.id===id);
    if(!i)throw Error('模型已被移除');
    const file=authorized(i.loader),r=row(i,mounts(),docs.manager.records,true);
    if(file!==r.absolute&&(!r.absolute||key(file)!==key(r.absolute)))throw Error('路径已变化');
    const before=stamp(file),rec=docs.manager.records[id]||{},base=file.slice(0,-path.extname(file).length);
    const check=()=>{
      signal.throwIfAborted();
      if(before!==stamp(file))throw Error('文件已变化，请刷新后重试');
    };
    if(j.action==='json'){makeSD(r,file);return '已生成 SD JSON';}
    if(['translate','zhName'].includes(j.action)){
      const name=j.action==='zhName',text=await translate(name?stem(file):r.description||r.desc,signal);
      check();persist(id,name?{zhName:text}:{edit:{...rec.edit,translated:text}});
      return name?text:'已翻译简介';
    }
    if(['cover','images'].includes(j.action)){
      if(!r.images.length)throw Error('无图片地址，请先同步');
      const cover=j.action==='cover',images=cover?[r.images[j.index||0]]:r.images.filter(x=>x.url);
      if(!images.length)throw Error('没有可下载的远程图片');
      let count=0;
      for(const [n,x] of images.entries()){
        const {buf,ext}=x.local?localImage(x.local):await image(x.url,signal);check();
        if(cover){
          const out=childPath(path.dirname(file),stem(file)+'.preview'+ext);
          if(stat(out)){
            fs.mkdirSync(logs,{recursive:true});
            fs.copyFileSync(out,path.join(logs,randomUUID()+ext));
          }
          atomic(out,buf);persist(id,{}, {thumb:out,thumb_v:Date.now()});
        }else{
          const out=childPath(path.dirname(file),stem(file)+'.images/'+(n+1)+ext);
          fs.mkdirSync(path.dirname(out),{recursive:true});
          if(!stat(out))fs.writeFileSync(out,buf,{flag:'wx'});
        }
        count++;
      }
      return '已处理 '+count+' 张图片';
    }
    if(j.action==='download'){
      if(!rec.update?.id||rec.stamp!==before||rec.ignore)throw Error('请重新检查更新');
      const result=await downloadVersion(file,rec.update.id,signal);
      persist(id,{update:{state:'已下载'}});return result;
    }
    const sha=rec.stamp===before&&rec.sha&&j.action!=='verify'?rec.sha:await digest(file,signal);
    check();
    const fields={stamp:before,sha,...(rec.stamp!==before?{update:null,verification:''}:{})};
    if(j.action==='verify'){
      let result;
      try{
        if(!r.size)throw Error('空文件');
        if(/\.safetensors$/i.test(file))tensorHeader(file);
        if(r.expected&&r.expected!==sha)throw Error('SHA256 不一致');
        result=r.expected?'SHA256 一致':/\.safetensors$/i.test(file)?'结构正常，缺少参考哈希':'已计算 SHA256，缺少参考哈希';
      }catch(e){persist(id,{...fields,verification:'异常：'+e.message});throw e;}
      persist(id,{...fields,verification:result});return result;
    }
    if(j.action==='check'&&r.ignore)return '已忽略';
    const v=await civ('model-versions/by-hash/'+sha,signal);
    if(!number(v.modelId)||!number(v.id))throw Error('未匹配到模型');
    const model=await civ('models/'+number(v.modelId),signal);
    check();
    const full={...v,model:{name:model.name,type:model.type},tags:model.tags,creator:model.creator,description:model.description||v.description};
    const remote=pack(full,r.file);
    remote.expected=sha;
    if(j.action==='check'){
      const versions=model.modelVersions||[],pos=versions.findIndex(x=>x.id===v.id);
      const newer=versions.filter((x,k)=>x.id!==v.id&&(pos>=0?k<pos:Date.parse(x.publishedAt)>Date.parse(v.publishedAt)));
      const latest=newer.find(x=>x.baseModel===v.baseModel);
      if(pos<0&&!newer.length)throw Error('当前版本未列出，无法判断');
      fields.update=latest?{id:number(latest.id),name:clean(latest.name)}:{state:newer.length?'其他底模':'已是最新'};
    }else if(j.action==='sync'||!exists(base+'.civitai.info'))saveSide(base+'.civitai.info',full);
    const patch=(!i.desc||i.desc===i.stem||i.desc.endsWith('里的 '+i.stem))&&remote.description?{desc:remote.description.slice(0,180),desc_full:remote.description}:null;
    persist(id,{...fields,remote},patch);
    return fields.update?.name?'有更新：'+fields.update.name:fields.update?.state||'已识别 '+remote.name;
  }
  async function run(j,signal){
    try{
      for(const id of j.ids){
        if(signal.aborted)break;
        job.current=id;job.bytes=0;
        try{job.results.push({id,text:await runOne(j,id,signal)});}
        catch(e){job.results.push({id,error:signal.aborted?'已停止':e.message});}
        if(j.ids.length>1&&['translate','zhName'].includes(j.action))await new Promise(r=>setTimeout(r,1050));
      }
      if(j.action==='download'&&job.results.some(x=>!x.error))scan();
    }catch(e){job.error=e.message;}
    finally{job.busy=false;job.cancelled=signal.aborted;}
  }
  return async j=>{
    if(j.op==='status')return {job};
    if(j.op==='stop'){if(job?.id===j.id)controller.abort();return {job};}
    const {docs,all}=snapshot(),dbState=docs.manager;
    if(j.op==='list'){
      const m=mounts();
      return {rows:all.map(x=>row(x,m,dbState.records)),roots:Object.fromEntries(m),prefs:dbState.prefs||{},
        trash:Object.values(dbState.trash||{}).filter(x=>!all.some(y=>y.id===x.id)).map(x=>({id:x.id,loader:x.loader})),
        canTranslate:canTranslate(),hasToken:!!apiKey(),undo:dbState.history.length,job:job?.busy?job:null};
    }
    const it=all.find(x=>x.id===j.id);
    if(j.op==='detail'&&it)return {row:row(it,mounts(),dbState.records,true)};
    if(j.op==='image'&&it){
      const r=row(it,mounts(),dbState.records,true),pic=r.images[j.index];
      const {buf,ext}=j.index===-1?localImage(it.thumb):pic.local?localImage(pic.local):await image(pic.url,new AbortController().signal);
      return {src:'data:image/'+(ext==='.jpg'?'jpeg':ext.slice(1))+';base64,'+buf.toString('base64')};
    }
    if(j.op==='prefs'){dbState.prefs=j.prefs;write(db,dbState);return {};}
    if(job?.busy)throw Error('请等待当前任务完成');
    if(j.op==='scan')return scan();
    if(j.op==='trash')return trash(j.ids);
    if(j.op==='restore')return restore(j.id);
    if(j.op==='open'){
      fs.mkdirSync(logs,{recursive:true});
      const args=j.logs?[logs]:['/select,',authorized(it.loader)];
      execFile('explorer.exe',args,{windowsHide:true},()=>{});return {};
    }
    if(j.op==='flag'&&it&&['favorite','ignore'].includes(j.field)){
      persist(it.id,{[j.field]:!!j.value});return {};
    }
    if(j.op==='edit'&&it){
      const edit={...dbState.records[j.id]?.edit};
      for(const k of ['name','version','type','base','author','tags','description','triggers'])edit[k]=String(j.fields[k]||'').trim().slice(0,16000);
      persist(it.id,{edit},j.syncDesc?{desc:edit.description.slice(0,180),desc_full:edit.description}:null);return {};
    }
    if(j.op==='preview'){
      const {rows,moves}=prepare(j);
      preview={id:randomUUID(),j,signature:JSON.stringify(moves),time:Date.now()};
      return {id:preview.id,rows,count:moves.length};
    }
    if(j.op==='apply'){
      if(!preview||j.id!==preview.id||Date.now()-preview.time>300000)throw Error('请重新预览');
      const p=preview;preview=null;
      const {rows,moves,docs}=prepare(p.j);
      if(JSON.stringify(moves)!==p.signature)throw Error('文件已变化，请重新预览');
      commit(docs,moves,p.j.action);return {rows};
    }
    if(j.op==='run'&&['verify','check','identify','sync','cover','images','json','translate','zhName','download'].includes(j.action)){
      if(!Array.isArray(j.ids)||!j.ids.length||j.ids.length>all.length||j.ids.some(id=>!all.some(i=>i.id===id)))throw Error('选择无效');
      controller=new AbortController();
      job={id:randomUUID(),busy:true,total:j.ids.length,results:[],action:j.action};
      void run(j,controller.signal);
      return {job};
    }
    throw Error('操作无效或模型已移除');
  };
}
