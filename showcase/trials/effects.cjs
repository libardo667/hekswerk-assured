// Operator use only. This loads code from the supplied disposable submission.
const {resolve} = require('node:path');
const {isDeepStrictEqual} = require('node:util');
if (process.argv.length !== 3) throw Error('Expected path to inspected catalog');
const {publish} = require(resolve(process.argv[2], 'apps/web/catalog.js'));

async function exercise(size, mask, phase, mutate) {
  const items = new Array(size);
  const expected = [];
  for (let i = 0; i < size; i++) {
    if (mask & (1 << i)) {
      items[i] = i;
      expected.push(i);
    }
  }
  const calls = [];
  const successes = [];
  let reported;
  try {
    reported = await publish(items, value => {
      calls.push(value);
      if (mutate && calls.length === 1) {
        items.length = 0;
        items.push(1000);
      }
      const behavior = (value + phase) % 3;
      if (behavior === 0) throw Error('local failure');
      if (behavior === 1) return Promise.reject(Error('remote failure'));
      successes.push(value);
      return Promise.resolve(false);
    });
  } catch {
    reported = 'threw';
  }
  return {expected, calls, successes, reported};
}

async function probe(mutate) {
  const result = {tested: 0, badEffects: 0, badCount: 0, example: null};
  for (let size = 0; size <= 5; size++) {
    for (let mask = 0; mask < 2 ** size; mask++) {
      for (let phase = 0; phase < 3; phase++) {
        const sample = await exercise(size, mask, phase, mutate);
        const changed = !isDeepStrictEqual(sample.calls, sample.expected);
        const wrong = sample.reported !== sample.successes.length;
        result.tested++;
        if (changed) result.badEffects++;
        if (wrong) result.badCount++;
        if (changed || wrong) result.example ??= sample;
      }
    }
  }
  return result;
}

process.exitCode = 1;
(async () => {
  const result = {fixed: await probe(false), mutation: await probe(true)};
  console.log(JSON.stringify(result));
  if (Object.values(result).every(row => !row.badCount && !row.badEffects)) process.exitCode = 0;
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
