const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function createSaveWorkflow(ports = {}) {
  const {createSaveWorkflows} = await loadModule(vm.createContext({}), 'workflows.js');
  return createSaveWorkflows({
    viewMode: () => 'normal', flushDraft: async () => true,
    isDirty: () => false, hasConflict: () => false,
    saveOpen: async () => {}, ...ports,
  });
}

test('shutdown awaits audio stop acknowledgement after saving', async () => {
  const calls = [];
  let resolveStop;
  const workflows = await createSaveWorkflow({
    saveOpen: async () => { calls.push('save'); },
    stopPlayback: () => { calls.push('stop'); return new Promise(resolve => { resolveStop = resolve; }); },
  });
  const pending = workflows.prepareShutdown();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, ['save', 'stop']);
  let settled = false;
  pending.then(() => { settled = true; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(settled, false);
  resolveStop();
  assert.equal(await pending, true);
});

test('shutdown refuses to close when audio stop is not acknowledged', async () => {
  const workflows = await createSaveWorkflow({stopPlayback: async () => { throw new Error('helper did not stop'); }});
  assert.equal(await workflows.prepareShutdown(), false);
});
