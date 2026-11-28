import test from 'node:test';
import assert from 'node:assert/strict';
import {createHandshake} from './cli-handshake.mjs';
const config={origin:'http://127.0.0.1:1234',token:'x'.repeat(43),sessionId:'synthetic',timeoutMs:100};
const session=()=>({id:'synthetic',firstLiveSeq:5,log:new Array(10)});
const response=(allowed=true,revision=1)=>({ok:true,result:{allowed,grant_revision:revision,min_seq:10}});
test('waits through initial denial and requires two matching confirmations',async()=>{
 let calls=0;const h=createHandshake(config,{interval:1,post:async()=>response(++calls>1)});
 await h.waitForGrant(session());assert.equal(calls,3);h.dispose();
});
test('revocation between confirmations fails',async()=>{
 let n=0;const h=createHandshake(config,{interval:1,post:async()=>response(++n===1)});
 await assert.rejects(h.waitForGrant(session()),/revoked/);h.dispose();
});
test('changed boundary fails without reading history',async()=>{
 const s=session();const h=createHandshake(config,{post:async()=>{s.log.length++;return response();}});
 await assert.rejects(h.waitForGrant(s),/boundary_changed/);h.dispose();
});
test('denial times out and disposal aborts waiting',async()=>{
 const h=createHandshake(config,{interval:2,post:async()=>response(false)});
 await assert.rejects(h.waitForGrant(session()),/expired/);h.dispose();
 const j=createHandshake(config,{interval:2,post:async()=>response(false)});
 const pending=j.waitForGrant(session());j.dispose();await assert.rejects(pending); 
});
test('transport failure does not expose supplied error',async()=>{
 const h=createHandshake(config,{post:async()=>{throw new Error('private token');}});
 await assert.rejects(h.waitForGrant(session()),{message:'handshake_unavailable'});h.dispose();
});
