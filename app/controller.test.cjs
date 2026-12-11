'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {EventEmitter} = require('node:events');
const http = require('node:http');
const {validHealth, probe, connect, allowedURL} = require('./controller.cjs');
const health={status:'ok',version:'0.3.0',product_version:'2.0.0-rc.1',operations_version:'1.9.0',runtime:'COREADX',runtime_version:'0.8.0',security_version:'0.9.0',security_valid:true,active:false,legacy_blocked:false};
const offline=()=>Object.assign(new Error('offline'),{code:'ECONNREFUSED'});
test('verify health and navigation scope',()=>{
  assert.ok(validHealth(health)); assert.ok(validHealth({...health,runtime:'COREADX',runtime_version:'0.8.0'})); assert.ok(!validHealth({...health,product_version:undefined})); assert.ok(!validHealth({...health,operations_version:'1.8.0'})); assert.ok(!validHealth({...health,security_version:undefined})); assert.ok(!validHealth({...health,security_valid:false})); assert.ok(!validHealth({...health,runtime:'Hermes'})); assert.ok(!validHealth({...health,version:'0.2'})); assert.ok(!validHealth({...health,active:'false'}));
  assert.ok(allowedURL('http://127.0.0.1:8765/')); assert.ok(!allowedURL('https://example.org')); assert.ok(!allowedURL('http://127.0.0.1:8765/api/health')); assert.ok(!allowedURL('http://127.0.0.1:8765.evil.com/'));
});
test('reuse existing server even if busy or legacy blocked',async()=>{
  let starts=0; const x=await connect({check:async()=>({...health,active:true,legacy_blocked:true}),launch:()=>{starts++;}}); assert.equal(x.source,'existing');assert.equal(starts,0);
});
test('start only on refusal and wait for readiness',async()=>{
  let n=0, starts=0;const x=await connect({check:async()=>{if(++n<3)throw offline();return health;},launch:()=>{starts++;return new EventEmitter();},pause:async()=>{}}); assert.equal(x.source,'started');assert.equal(starts,1);
});
test('do not launch on incompatible service or timeout',async()=>{
  await assert.rejects(connect({check:async()=>{throw Error('incompatible');},launch:()=>assert.fail('unexpected launch')}),/incompatible/);
  await assert.rejects(connect({check:async()=>{throw offline();},launch:()=>new EventEmitter(),attempts:2,pause:async()=>{}}),/did not become ready/);
});
test('actual HTTP health validation',async()=>{
  let response=health; const srv=http.createServer((req,res)=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(response));});
  try { await new Promise((r,j)=>{srv.once('error',j);srv.listen(0,'127.0.0.1',r);});const url=`http://127.0.0.1:${srv.address().port}`;assert.deepEqual(await probe(url),health);response={status:'ok'};await assert.rejects(probe(url),/identity check failed/); } finally {await new Promise(r=>srv.close(r));}
});
