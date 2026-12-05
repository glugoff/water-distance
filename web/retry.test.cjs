const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const src = ts.transpile(readFileSync(join(__dirname, 'retry.ts'), 'utf8'), {target:ts.ScriptTarget.ES2020});
const reply = (status, code, after) => new Response(JSON.stringify({code}), {
 status, headers: after === undefined ? {} : {'Retry-After': String(after)}
});
function fixture(responses, duringWait=()=>{}) {
 let calls=0, waits=0;
 const fetchWhenReady = vm.runInNewContext(src+'\nfetchWhenReady', {
  fetch: async () => responses[calls++],
  setTimeout: (fn, delay) => {
   assert.ok(delay>=1000 && delay<2250);
   return setTimeout(()=>{duringWait();fn()},0);
  }, clearTimeout, Math
 });
 return {stats:()=>[calls,waits], run:(signal=new AbortController().signal)=>
  fetchWhenReady('/api/route',signal,()=>{waits++})};
}
test('two busy responses then success', async () => {
 const f=fixture([reply(503,'busy',1), reply(503,'busy',1), reply(200,'ok')]);
 assert.equal((await f.run()).status, 200);
 assert.deepEqual(f.stats(),[3,2]);
});
test('bounded retry', async () => {
 const f=fixture(Array.from({length:4},()=>reply(503,'busy',1)));
 assert.equal((await f.run()).status, 503);
 assert.deepEqual(f.stats(),[4,3]);
});
test('does not retry validation errors, unexpected 503 or long Retry-After', async () => {
 for (const response of [reply(422,'point_not_in_water'),reply(503,'router_unavailable',1),reply(503,'busy',30)]) {
  const f=fixture([response]);
  assert.equal(await f.run(), response);
  assert.deepEqual(f.stats(),[1,0]);
 }
});
test('changing pins aborts while waiting, with no new request', async () => {
 const c=new AbortController();
 const f=fixture([reply(503,'busy',1)],()=>c.abort());
 await assert.rejects(f.run(c.signal),{name:'AbortError'});
 assert.deepEqual(f.stats(),[1,1]);
});
