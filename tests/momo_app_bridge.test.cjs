const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

async function fixture(timeoutMs = 50) {
  const context = vm.createContext({window: {}, setTimeout, clearTimeout});
  const {createMomoAppBridge} = await loadModule(context, 'platform/momo-app.js');
  return createMomoAppBridge({timeoutMs});
}

test('desktop bridge keeps the same frozen facade across boot', async () => {
  const {bridge, bind} = await fixture();
  assert.equal(Object.isFrozen(bridge), true);
  assert.deepEqual(Object.keys(bridge).sort(), [
    'checkUpdate', 'done', 'mediaNext', 'mediaPrev', 'mediaToggle', 'prepareBackgroundFlush', 'prepareShutdown', 'showAbout',
  ]);
  const pending = bridge.prepareShutdown();
  const background = bridge.prepareBackgroundFlush();
  bridge.mediaPrev();
  assert.equal(await bridge.checkUpdate(), false);
  assert.equal(await bridge.showAbout(), false);
  let previous = 0;
  let checked = 0;
  let about = 0;
  bind({prepareShutdown: () => true, mediaPrev: () => { previous++; },
        checkUpdate: () => { checked++; return true; },
        showAbout: () => { about++; return true; }});
  assert.equal(await background, true);
  assert.equal(await pending, true);
  assert.equal(previous, 0);
  bridge.mediaPrev();
  assert.equal(previous, 1);
  assert.equal(await bridge.checkUpdate(), true);
  assert.equal(checked, 1);
  assert.equal(await bridge.showAbout(), true);
  assert.equal(about, 1);
  assert.throws(() => bind({}), /already bound/);
});

test('shutdown times out before boot and can be retried', async () => {
  const {bridge, bind} = await fixture(5);
  assert.equal(await bridge.prepareShutdown(), false);
  let flushed = false;
  bind({prepareShutdown: () => flushed, prepareBackgroundFlush: () => flushed});
  assert.equal(await bridge.prepareShutdown(), false);
  assert.equal(await bridge.prepareBackgroundFlush(), false);
  flushed = true;
  assert.equal(await bridge.prepareShutdown(), true);
  assert.equal(await bridge.prepareBackgroundFlush(), true);
});

test('bridge returns false if preparation throws', async () => {
  const {bridge, bind} = await fixture();
  const fail = async () => { throw new Error('save failed'); };
  bind({prepareShutdown: fail, prepareBackgroundFlush: fail});
  assert.equal(await bridge.prepareShutdown(), false);
  assert.equal(await bridge.prepareBackgroundFlush(), false);
});
