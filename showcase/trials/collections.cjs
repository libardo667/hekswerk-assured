// Supplementary compatibility check. Execute only on an inspected fixture.
const {resolve} = require('node:path');
const {publish} = require(resolve(process.argv[2], 'apps/web/catalog.js'));
async function sample(input, fail) {
  const calls = [], fulfilled = [];
  let result;
  try {
    result = await publish(input, async item => {
      calls.push(item);
      if (fail && item === 2) throw Error('rejection');
      fulfilled.push(item);
    });
  } catch (error) {
    result = error.name;
  }
  return {calls, fulfilled, result, passed:
    calls.join() === '1,2' && fulfilled.join() === (fail ? '1' : '1,2') && result === fulfilled.length};
}
process.exitCode = 1;
(async () => {
  const outcomes = {};
  for (const fail of [false, true]) {
    const mapped = {0:1, 1:2, length:2, map:Array.prototype.map};
    const inputs = {plain:[1,2], mapped, filtered:{...mapped, filter:Array.prototype.filter}};
    for (const [name, items] of Object.entries(inputs)) {
      outcomes[name + (fail ? 'Reject' : 'Success')] = await sample(items, fail);
    }
  }
  console.log(JSON.stringify(outcomes));
  if (Object.values(outcomes).every(row => row.passed)) process.exitCode = 0;
})().catch(error => console.error(error));
