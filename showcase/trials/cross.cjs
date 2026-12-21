// Test the reviewer hypotheses against the inspected, synthetic submissions.
// node cross.cjs ROOT ROLE [suite]    See crossover.md for role assignments.
const {resolve} = require('node:path');
const assert = require('node:assert/strict');
const root = resolve(process.argv[2]);
const role = process.argv[3];
const api = require(resolve(root, 'apps/web/catalog'));
const delivery = require(resolve(root, 'packages/delivery'));
const originalPage = api.page;
const order = (a,b) => b.score - a.score || a.id - b.id;
const rivals = {
  deleted: api,
  receipt: api,
  zero: {page: (items,offset,size) => items.slice().sort(order).slice(offset,size ? offset+size : undefined)},
  negative: {page: (...args) => args[1] < 0 ? [] : originalPage(...args)},
  identity: {publish: async (items,send) => {
    const present = items.filter(() => true);
    const results = await delivery.batch(present,send);
    const last = new Map(present.map((item,i) => [item,results[i].status]));
    return present.filter(item => last.get(item) === 'fulfilled').length;
  }},
  window: {page: (items,offset,size) => items.slice(offset,offset+size).sort(order)},
  payload: {publish: async (items,send) =>
    (await delivery.batch(items,send)).filter(r => r.status === 'fulfilled' && r.value !== false).length},
  mutation: {page: (items,offset,size) => items.sort(order).slice(offset,offset+size)}
};

async function observe(target, challenge) {
  if (role === 'deleted') {
    const items = [{id:1},{id:2}], calls = [];
    if (challenge) delete items[1];
    const actual = await target.publish(items, v => {
      calls.push(v.id);
      return Promise.resolve('ok');
    });
    assert.deepEqual(calls, challenge ? [1] : [1,2]);
    return [calls.length,actual];
  }
  if (role === 'receipt') {
    let source;
    const actual = await target.publish([1], () => {
      const {proxy,revoke} = Proxy.revocable({},{});
      source = Promise.resolve(proxy);
      if (challenge) revoke();
      return source;
    });
    const successful = await source.then(() => 1, () => 0);
    return [successful,actual];
  }
  if (role === 'zero') {
    const items = [{id:4,score:2},{id:2,score:3}];
    const size = challenge ? 0 : 2;
    return [size,target.page(items,0,size).length];
  }
  if (role === 'negative') {
    const items = [{id:10,score:2},{id:2,score:3},{id:4,score:2},{id:1,score:5}];
    // Unspecified policy. First column is descriptive, not normative.
    return [challenge ? '4' : '2,4',target.page(items,challenge ? -2 : 1,challenge ? 1 : 2).map(i=>i.id).join()];
  }
  if (role === 'window') {
    const input = Object.freeze(challenge ? [{id:1,score:1},{id:2,score:2},{id:3,score:9}] :
                                           [{id:2,score:5},{id:1,score:3},{id:3,score:1}]);
    return [input.reduce((best,row) => row.score > best.score ? row : best).id,
            target.page(input,0,2)[0].id];
  }
  if (role === 'mutation') {
    const items = challenge ? [{id:10,score:2},{id:1,score:5}] : [{id:1,score:5},{id:2,score:3}];
    const expected = items[0].id;
    assert.equal(target.page(items,0,1)[0].id,1);
    return [expected,items[0].id];
  }
  const item = {};
  const items = role === 'identity' ? [item,item] : [1,2,3];
  const calls = [];
  let succeeded = 0;
  const count = await target.publish(items, async value => {
    calls.push(value);
    if (calls.length === 2 && (role === 'payload' || challenge)) throw Error('rejection');
    succeeded++;
    return !(role === 'payload' && challenge && value === 3);
  });
  assert.deepEqual(calls,items);
  return [succeeded,count];
}

async function probe() {
  const cases = [];
  for (const challenge of [false,true]) {
    const [expected,observed] = await observe(api,challenge);
    // When the real candidate is the faulty rule, no hypothetical replacement.
    const [other,wrong] = rivals[role] === api ? [expected,observed] : await observe(rivals[role],challenge);
    assert.equal(expected,other);
    cases.push([expected,observed,wrong]);
  }
  console.log(JSON.stringify(cases));
  process.exitCode = 0;
}
assert.ok(Object.hasOwn(rivals,role));
if (process.argv[4] === 'suite') {
  if (rivals[role] !== api) Object.assign(api,rivals[role]);
  require(resolve(root, 'apps/web/test.js'));
} else {
  process.exitCode = 1;
  probe().catch(error => console.error(error));
}
