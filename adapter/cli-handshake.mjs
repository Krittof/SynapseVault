// Production CLI startup barrier. No history reads or transcript/file logging.
import {ADAPTER_VERSION,createHttpPost,validateConfig} from './index.mjs';
export const name='dsh-memory-cli-handshake';
export const inject=['agents','sessions'];
const sequence=x=>Number.isSafeInteger(x)&&x>=0;
const MOUNT_ID_PATTERN=/^[0-9a-f]{32}$/;
const OLD_KEYS='origin,sessionId,timeoutMs,token';
const NEW_KEYS='mountId,origin,sessionId,timeoutMs,token';
export function createHandshake(config,{post,interval=200}={}){
  const keys=config&&typeof config==='object'?Object.keys(config).sort().join(','):'';
  const hasMountId=!!config&&typeof config==='object'&&Object.hasOwn(config,'mountId');
  if(!config||keys!==(hasMountId?NEW_KEYS:OLD_KEYS)||
    typeof config.sessionId!=='string'||!config.sessionId.trim()||config.sessionId.length>128||
    /[\u0000-\u001f\ud800-\udfff]/u.test(config.sessionId)||
    !Number.isInteger(config.timeoutMs)||config.timeoutMs<100||config.timeoutMs>120000||
    (hasMountId&&(typeof config.mountId!=='string'||!MOUNT_ID_PATTERN.test(config.mountId))))
    throw new Error('invalid_handshake_config');
  validateConfig({origin:config.origin,token:config.token,client:'cli'});
  post??=createHttpPost(config.origin,config.token);
  const metadata=(id,first,baseline)=>{
    const body={session_id:id,client:'cli',first_live_seq:first,next_seq:baseline};
    if(hasMountId){body.mount_id=config.mountId;body.adapter_version=ADAPTER_VERSION;}
    return body;
  };
  let disposed=false;
  const controllers=new Set();
  async function waitForGrant(session){
    if(session?.header?.origin==='subagent')return;
    if(session?.id!==config.sessionId)throw new Error('handshake_session_mismatch');
    if(disposed||session.invalid||session.header?.origin==='subagent'||
      !sequence(session.firstLiveSeq)||!Array.isArray(session.log))throw new Error('handshake_invalid_session');
    const baseline=session.log.length,first=session.firstLiveSeq;
    if(baseline<first)throw new Error('handshake_invalid_session');
    const controller=new AbortController();controllers.add(controller);
    const deadline=Date.now()+config.timeoutMs;
    const timer=setTimeout(()=>controller.abort(),config.timeoutMs);
    let prior=null;
    try{
      while(!disposed&&!controller.signal.aborted&&Date.now()<deadline){
        if(session.log.length!==baseline||session.firstLiveSeq!==first||session.invalid)
          throw new Error('handshake_boundary_changed');
        const reply=await post('/api/source/session',metadata(session.id,first,baseline),
          {signal:controller.signal});
        if(disposed||controller.signal.aborted||Date.now()>=deadline)throw new Error('handshake_expired');
        if(session.log.length!==baseline||session.firstLiveSeq!==first)throw new Error('handshake_boundary_changed');
        const r=reply?.result;
        if(reply?.ok!==true||typeof r?.allowed!=='boolean')throw new Error('handshake_bad_response');
        if(r.allowed){
          if(!sequence(r.grant_revision)||!sequence(r.min_seq)||r.min_seq>baseline)
            throw new Error('handshake_bad_response');
          if(prior===r.grant_revision)return;
          if(prior!==null)throw new Error('handshake_grant_changed');
          prior=r.grant_revision;
        }else if(prior!==null)throw new Error('handshake_revoked');
        await new Promise(resolve=>{const t=setTimeout(resolve,interval);
          const wake=()=>{clearTimeout(t);resolve();};controller.signal.addEventListener('abort',wake,{once:true});
          // Remove listener on normal completion to bound waiting resources.
          setTimeout(()=>controller.signal.removeEventListener('abort',wake),interval+1);
        });
      }
      throw new Error('handshake_expired');
    }catch(error){
      if(error?.message?.startsWith('handshake_'))throw error;
      throw new Error('handshake_unavailable');
    }finally{clearTimeout(timer);controllers.delete(controller);}
  }
  return {waitForGrant,dispose(){disposed=true;for(const c of controllers)c.abort();}};
}
export function apply(ctx,config){
  const barrier=createHandshake(config);
  ctx.on('agent/created',async({agent})=>{await barrier.waitForGrant(agent.session);});
  ctx.effect(()=>()=>barrier.dispose());
}
