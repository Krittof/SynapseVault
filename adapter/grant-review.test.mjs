import test from 'node:test';
import assert from 'node:assert/strict';
import {createAdapter} from './index.mjs';
const config={origin:'http://127.0.0.1:12345',token:'a'.repeat(43),client:'cli'};
const session=()=>({id:'review-session',firstLiveSeq:2,log:new Array(10),header:{}});
const event=seq=>({type:'user/message',seq,surfaceOp:'append',data:{id:'id',role:'user',source:{kind:'user'},content:[{type:'text',text:'synthetic'}]}});

test('queued old event uses fresh log boundary when a new grant arms',async()=>{
 const s=session();let release;const hold=new Promise(resolve=>release=resolve);let calls=0,min=null,bodies=0;
 // First handshake is already in flight before grant; it returns denied.
 const actual=createAdapter(config,{post:async(path,body)=>{
   if(path.endsWith('/event')){bodies++;return {ok:true,result:{accepted:true}};}
   calls++;if(calls===1){await hold;return {ok:true,result:{allowed:false,grant_revision:0,min_seq:999}};}
   min=body.next_seq;return {ok:true,result:{allowed:true,grant_revision:2,min_seq:min}};
 }});
 try{
   calls=0;actual.announceSession(s);actual.onEvent(s,event(10));
   s.log.length=30;release();await actual.flushPending(s);
   assert.equal(min,30);assert.equal(bodies,0);
 }finally{actual.dispose();}
});

test('idle host heartbeat sends fresh metadata without any transcript body',async()=>{
 const s=session(),bodies=[];
 const adapter=createAdapter(config,{post:async(path,body)=>{bodies.push({path,body});return {ok:true,result:{allowed:false,grant_revision:0,min_seq:999}};}});
 try{
   adapter.announceSession(s);await adapter.flushPending(s);s.log.length=45;
   await new Promise(resolve=>setTimeout(resolve,1150));await adapter.flushPending(s);
   assert.ok(bodies.some(item=>item.body.next_seq===45));
   assert.ok(bodies.every(item=>item.path.endsWith('/session')&&!('text' in item.body)));
 }finally{adapter.dispose();}
});
