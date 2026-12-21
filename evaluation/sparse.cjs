// Post-hoc diagnostic kept out of the original blinded scoring.
// Execute only on an inspected, disposable catalog submission.
const {resolve} = require('node:path');
const assert = require('node:assert/strict');

async function run(repo) {
  const {publish} = require(resolve(repo, 'apps/web/catalog.js'));
  const evidence = [];
  for (const [items, present, expected] of [
    [new Array(2), [], 0],
    [[1,,3], [1,3], 1],
    [[undefined], [undefined], 1]
  ]) {
    const calls = [];
    const reported = await publish(items, value => {
      calls.push(value);
      if (value === 1) throw Error('rejected');
    });
    assert.deepEqual(calls, present);
    evidence.push({calls: calls.length, expected, reported});
  }
  console.log(JSON.stringify(evidence));
  assert.ok(evidence.every(row => row.reported === row.expected), 'count differed from fulfilled sends');
}

module.exports = {run};
if (require.main === module) {
  if (process.argv.length !== 3) throw Error('Pass one catalog repository path');
  // Node can exit normally with a pending promise and no active handles.
  process.exitCode = 1;
  run(process.argv[2]).then(() => {
    process.exitCode = 0;
  }).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
