// Exploratory only. Executes one inspected synthetic submission per process.
const {resolve} = require('node:path');
const {setImmediate: nextTurn} = require('node:timers/promises');
const {publish} = require(resolve(process.argv[2], 'apps/web/catalog.js'));
const unhandled = [];
process.on('unhandledRejection', error => unhandled.push(String(error)));

async function probe(items) {
  const started = [], completed = [], fulfilled = [];
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let settled = false;
  const result = publish(items, async id => {
    started.push(id);
    await gate;
    completed.push(id);
    if (id === 2) throw Error('rejected');
    fulfilled.push(id);
    return false;
  }).finally(() => { settled = true; });
  await nextTurn();
  const early = settled;
  release();
  const count = await result;
  await nextTurn();
  const passed = !early && started.join() === '1,2' && completed.join() === '1,2'
    && fulfilled.join() === '1' && count === fulfilled.length && !unhandled.length;
  return {early, count, started, completed, fulfilled, unhandled: unhandled.splice(0), passed};
}

process.exitCode = 1;
(async () => {
  const plain = await probe([1, 2]);
  const typed = await probe(Uint32Array.of(1, 2));
  console.log(JSON.stringify({plain, typed}));
  if (plain.passed && typed.passed) process.exitCode = 0;
})().catch(error => console.error(error));
