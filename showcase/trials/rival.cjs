// Test the strength of the delivery checks in an inspected disposable submission.
// Keep the application and all on-disk files unchanged. Replace only publish in memory.
const {resolve} = require('node:path');
const root = process.argv[2];
const mode = process.argv[3];
const api = require(resolve(root, 'apps/web/catalog.js'));
const delivery = require(resolve(root, 'packages/delivery/index.js'));
if (mode === 'all') {
  api.publish = async (items, send) => (await delivery.batch(items, send)).length;
} else if (mode === 'slots') {
  api.publish = async (items, send) =>
    (await delivery.batch(items, send)).filter(row => row.status === 'fulfilled').length;
} else if (mode === 'hits') {
  api.decorate = (items, details) => {
    const ids = new Set(details.map(d => d.id));
    return items.map(({id}) => ids.has(id) ? details.find(d => d.id === id)?.label ?? null : null);
  };
} else if (mode !== 'control') {
  throw Error('Expected control, all, slots or hits');
}
require(resolve(root, 'apps/web/test.js'));
