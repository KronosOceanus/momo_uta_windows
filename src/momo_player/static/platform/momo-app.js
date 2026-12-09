const BOOT_TIMEOUT_MS = 4000; // Leave time for the host's five-second callback deadline.

export function createMomoAppBridge({target = window, timeoutMs = BOOT_TIMEOUT_MS} = {}) {
  let implementation;
  let resolveReady;
  const ready = new Promise(resolve => { resolveReady = resolve; });

  async function prepareShutdown() {
    let timer;
    try {
      const impl = implementation ?? await Promise.race([
        ready, new Promise(resolve => { timer = setTimeout(resolve, timeoutMs); }),
      ]);
      return !!impl && (await impl.prepareShutdown()) === true;
    } catch (_) {
      return false;
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }

  const dispatch = (command, ...args) => {
    if (!command) return;
    try { void Promise.resolve(command(...args)).catch(() => {}); }
    catch (_) {}
  };

  const bridge = Object.freeze({
    prepareShutdown,
    async prepareBackgroundFlush() {
      if (!implementation) return true;
      try { return (await implementation.prepareBackgroundFlush()) === true; }
      catch (_) { return false; }
    },
    async checkUpdate(){
      try { return !!(implementation?.checkUpdate && await implementation.checkUpdate()); }
      catch(_) { return false; }
    },
    async showAbout(){
      try { return !!(implementation?.showAbout && await implementation.showAbout()); }
      catch(_) { return false; }
    },
    done: message => dispatch(implementation?.done, message),
    mediaPrev: () => dispatch(implementation?.mediaPrev),
    mediaNext: () => dispatch(implementation?.mediaNext),
    mediaToggle: () => dispatch(implementation?.mediaToggle),
  });
  Object.defineProperty(target, 'MomoApp', {value:bridge, enumerable:true});
  return Object.freeze({
    bridge,
    bind(impl) {
      if (implementation) throw new Error('MomoApp bridge already bound');
      implementation = Object.freeze({...impl});
      resolveReady(implementation);
    },
  });
}
