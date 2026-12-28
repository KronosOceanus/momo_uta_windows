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

test('shutdown flushes the LRC draft before saving open state', async () => {
  const calls = [];
  const workflows = await createSaveWorkflow({
    viewMode: () => 'lrc',
    flushDraft: async () => { calls.push('flush'); return true; },
    saveOpen: async () => { calls.push('save'); },
  });
  assert.equal(await workflows.prepareShutdown(), true);
  assert.deepEqual(calls, ['flush', 'save']);
});

test('shutdown refuses to close when the draft flush fails or data stays dirty', async () => {
  let saves = 0;
  const failedFlush = await createSaveWorkflow({
    viewMode: () => 'lrc', flushDraft: async () => false, saveOpen: async () => { saves++; },
  });
  assert.equal(await failedFlush.prepareShutdown(), false);

  const dirty = await createSaveWorkflow({
    isDirty: () => true, saveOpen: async () => { saves++; },
  });
  assert.equal(await dirty.prepareShutdown(), false);
  assert.equal(saves, 0);
});
