// Local drawing terminal only. Persist dispatch intent BEFORE making the upstream request.
import fs from 'node:fs';
import {randomBytes} from 'node:crypto';

export function createWorkspaceQueue({file,save,target,available,ready,submit,lookup,reconnect,cancel,now=Date.now}) {
  let db={version:1,seq:0,tasks:[],seen:[],limit:100};
  let token=randomBytes(10).toString('hex'),revision=0, fault='',busy=false,started=false;
  const live=t=>['waiting','sending','running'].includes(t.state);
  const terminal=t=>!live(t);
  const hasWork=()=>db.tasks.some(live);
  const trim=()=>{
    let remain=db.limit;
    db.tasks=db.tasks.filter(t=>live(t)||t.state==='uncertain'||(remain-- > 0));
    db.seen=db.seen.slice(-512);
  };
  function commit(){
    trim();
    try{save(file,db);revision++;fault=''}
    catch(e){fault='任务记录保存失败，暂停后续投递，请检查磁盘';throw e}
  }
  function end(t,state,msg,images=[]){
    t.state=state;t.msg=String(msg||'').slice(0,320);t.endedAt=now();
    t.images=images.slice(0,64);delete t.payload;delete t.target;
    if(!t.mxId||state!=='done'||!t.mxGen?.snapshot)delete t.mxGen;
  }
  function sync(){
    let changed=false;
    for(const t of db.tasks){
      if(t.state!=='running')continue;
      const result=lookup(t.pid);
      if(!result)continue;
      if(result.state==='done'&&result.images?.length)end(t,'done','已完成 · '+result.images.length+' 张',result.images);
      else if(result.state==='done')end(t,'error','工作流未返回成图，请检查输出节点');
      else if(result.state==='error')end(t,result.msg==='timeout'?'uncertain':'error',result.error?.exception_message||result.error||result.msg||'任务失败');
      else continue;
      changed=true;
    }
    if(changed)commit();
  }
  function start(){
    if(started)return;
    if(fs.existsSync(file)){
      const saved=JSON.parse(fs.readFileSync(file,'utf8'));
      if(saved?.version!==1||!Array.isArray(saved.tasks)||!Array.isArray(saved.seen)||!Number.isSafeInteger(saved.seq))throw Error('任务记录格式异常，已暂停恢复');
      db=saved;
    }
    started=true;
    let dirty=false;
    for(const t of db.tasks){
      if(!live(t))continue;
      if(t.state==='sending'||t.target!==target()||!t.target||t.target.includes(':18188')||t.target.includes(':18189')){
        end(t,'uncertain','服务重启时正在提交或算力已变化，请核对图库，不会自动重发');dirty=true;
      }else if(t.state==='running'&&!reconnect(t)){
        end(t,'uncertain','原任务状态待核对，不会自动重发');dirty=true;
      }
    }
    if(dirty)commit();
    schedule();
  }
  function schedule(){if(started&&!busy&&!fault&&hasWork())setImmediate(()=>pump().catch(e=>console.warn('[workspace]',e.message)))}
  async function pump(){
    if(!started||busy||fault||!hasWork())return;
    busy=true;
    try{
      sync();
      while(available()){
        const t=db.tasks.findLast(x=>x.state==='waiting');
        if(!t)break;
        if(t.target!==target()){end(t,'uncertain','算力已切换，未提交，请核对');commit();continue}
        if(ready&&!await ready())break;
        if(!db.tasks.includes(t)||t.state!=='waiting'||!available()||t.target!==target())continue;
        t.state='sending';t.msg='正在提交';commit();
        let result;
        try{result=await submit(t.payload)}
        catch(e){end(t,'uncertain','未确认提交结果，请核对图库 · '+e.message);commit();continue}
        if(!result?.ok||!result.pid){
          const msg=String(result?.error||'无法确定提交结果');
          end(t,/连不上|超时|timeout|断开|无法确定/i.test(msg)?'uncertain':'error',msg);
        }else{
          t.pid=String(result.pid);t.runSince=now();t.state='running';t.msg='正在出图';
          if(result.presetWarning)t.msg+=' · '+String(result.presetWarning).slice(0,180);
          if(t.mxGen){t.mxGen.pos=result.pos||t.mxGen.pos;if(result.presetWarning)t.mxGen.presetPrompt=''}
          delete t.payload;
        }
        commit();
      }
    }finally{busy=false}
  }
  function add(j){
    if(typeof j.key!=='string'||!/^[a-zA-Z0-9_-]{12,80}$/.test(j.key))throw Error('缺少提交编号');
    if(db.seen.includes(j.key))return;
    if(!Array.isArray(j.items)||!j.items.length||j.items.length>50)throw Error('单批数量应为 1 到 50');
    if(db.tasks.filter(t=>live(t)||t.state==='uncertain').length+j.items.length>100)throw Error('队列已满，请等待空位或核对未确认记录');
    const batch=j.items.map(({payload:p,meta:m},i)=>{
      if(!p||!m||typeof p.pos!=='string'||typeof p.neg!=='string'||!Array.isArray(p.loras)||!p.params||!Number.isSafeInteger(p.params.seed)||p.params.seed<1)throw Error('无效的生成参数');
      if(JSON.stringify([p,m]).length>163840||JSON.stringify([p,m]).includes('data:image/'))throw Error('单条生成参数过大');
      const id=j.key+'_'+i;
      return {id,seq:db.seq+i+1,batch:j.key,target:target(),state:'waiting',startedAt:now(),msg:'等待后台投递',
        pos:p.pos.slice(0,120),computeName:String(m.computeName||'').slice(0,100),wf:String(p.params.workflow||'').slice(0,300),
        sizeLabel:String(m.sizeLabel||'').slice(0,100),steps:Number(p.params.steps)||24,
        mxId:typeof m.mxId==='string'?m.mxId:'',mxGen:m.mxGen||null,scene:String(m.scene||'').slice(0,100),
        payload:{pos:p.pos,neg:p.neg,params:p.params,loras:p.loras,modelNodeIds:p.modelNodeIds,presetId:p.presetId,
         presetPrompt:p.presetPrompt,workflowResolution:p.workflowResolution,stepsForce:p.stepsForce}};
    });
    const old=db;
    db={...db,tasks:[...batch.reverse(),...db.tasks],seq:db.seq+batch.length,seen:[...db.seen,j.key]};
    try{commit()}catch(e){db=old;throw e}
    schedule();
  }
  async function remove(id){
    const t=db.tasks.find(x=>x.id===id);
    if(!t)return;
    if(t.state==='sending')throw Error('正在提交，请稍后再取消');
    if(t.state==='running'){
      const shared=db.tasks.some(x=>x!==t&&x.pid===t.pid&&x.state==='running');
      if(!shared&&!await cancel(t.pid))throw Error('尚未确认取消，继续跟踪');
    }
    db.tasks=db.tasks.filter(x=>x!==t);commit();
  }
  function snapshot(since){
    const rev=token+'-'+revision;
    if(rev===since)return {ok:true,rev};
    let ahead=db.tasks.filter(t=>t.state==='waiting').length;
    return {ok:true,rev,limit:db.limit,tasks:db.tasks.map(({payload,target,mxGen,...t})=>{
      if(t.state==='waiting')t.msg='排队中 · 前方 '+(--ahead)+' 个待提交';
      t.link=!!mxGen;
      return t;
    })};
  }
  async function call(j){
    start();
    if(fault)commit();
    sync();
    switch(j.op){
      case 'add':add(j);break;
      case 'cancel':await remove(j.id);break;
      case 'stop':db.tasks=db.tasks.filter(t=>!(t.state==='waiting'&&t.batch===j.batch));commit();break;
      case 'clear':db.tasks=db.tasks.filter(t=>!terminal(t)||t.state==='uncertain');commit();break;
      case 'limit':if(![20,50,100].includes(j.limit))throw Error('历史条数无效');db.limit=j.limit;commit();break;
      case 'linked':{
        const t=db.tasks.find(t=>t.id===j.id&&t.state==='done');
        if(t?.mxGen){delete t.mxGen;commit()}
        return {ok:true};
      }
      case 'details':{
        const t=db.tasks.find(t=>t.id===j.id&&t.state==='done');
        return {ok:true,mxGen:t?.mxGen};
      }
      case 'list':break;
      default:throw Error('未知的工作区请求');
    }
    return snapshot(j.since);
  }
  return {start,call,pump,hasWork};
}
