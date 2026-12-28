const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {loadModule} = require('./helpers/frontend.cjs');

test('desktopPathBasename handles Windows, POSIX, and canceled paths', async()=>{
  const {desktopPathBasename} = await loadModule(vm.createContext({window:{}}), 'platform/desktop.js');
  assert.equal(desktopPathBasename('C:\\Music\\song.nhlrc'), 'song.nhlrc');
  assert.equal(desktopPathBasename('C:/Music/song.nhlrc'), 'song.nhlrc');
  assert.equal(desktopPathBasename('/tmp/song.nhlrc'), 'song.nhlrc');
  assert.equal(desktopPathBasename('C:\\Music\\'), 'Music');
  assert.equal(desktopPathBasename(''), '');
  assert.equal(desktopPathBasename(null), '');
});
