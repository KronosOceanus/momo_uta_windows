export function mountUpdate({api, done, openUrl, version = ''}){
  let active = null;

  function close(instance = active){
    if(!instance || instance.closed) return;
    instance.closed = true;
    document.removeEventListener('keydown', instance.key);
    instance.back.remove();
    if(active === instance) active = null;
  }

  function button(text, primary, onClick){
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = text;
    if(primary) b.className = 'primary';
    b.onclick = event => { event.stopPropagation(); onClick(); };
    return b;
  }

  function openModal(title, bodyText, notes, actions){
    close();
    const back = document.createElement('div');
    back.className = 'dialog-backdrop';
    const box = document.createElement('div');
    box.className = 'dialog update-dialog';
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', title);
    const h = document.createElement('div');
    h.className = 'dialog-title';
    h.textContent = title;
    box.appendChild(h);
    if(bodyText){
      const body = document.createElement('div');
      body.className = 'dialog-body';
      body.textContent = bodyText;
      box.appendChild(body);
    }
    if(notes){
      const pre = document.createElement('div');
      pre.className = 'update-notes';
      pre.textContent = notes;
      box.appendChild(pre);
    }
    const row = document.createElement('div');
    row.className = 'dialog-actions';
    actions.forEach(action => row.appendChild(action));
    box.appendChild(row);
    back.appendChild(box);
    const instance = {back, closed:false, key:null};
    instance.key = event => {
      if(event.isComposing || event.keyCode === 229) return;
      if(event.key === 'Escape'){ event.preventDefault(); close(instance); }
    };
    back.addEventListener('click', event => { if(event.target === back) close(instance); });
    box.addEventListener('click', event => event.stopPropagation());
    document.addEventListener('keydown', instance.key);
    document.body.appendChild(back);
    active = instance;
    const first = row.querySelector('button');
    if(first) first.focus();
    return instance;
  }

  async function openDownload(url){
    try{
      const result = await openUrl(url);
      if(result?.ok === false) throw new Error(result.error || '打开链接失败');
      close();
    }catch(error){
      done('打开下载页失败：' + error.message);
    }
  }

  async function check(){
    const instance = openModal(
      '检查更新',
      '正在检查更新…',
      '',
      [button('取消', false, () => close())],
    );
    let result;
    try{
      result = await api('/api/update/check', {force:true});
    }catch(error){
      result = {ok:false, error:error.message || '检查更新失败'};
    }
    if(instance.closed) return;
    close(instance);
    if(!result || result.ok === false){
      openModal(
        '无法检查更新',
        result?.error || '检查更新失败，请稍后重试。',
        '',
        [
          button('取消', false, () => close()),
          button('重试', true, check),
        ],
      );
      return;
    }
    if(!result.has_update){
      openModal(
        '检查更新',
        `当前版本 v${result.current || ''} 已是最新版本。`,
        '',
        [button('好', true, () => close())],
      );
      return;
    }
    const meta = [
      `当前版本：v${result.current || ''}`,
      `最新版本：v${result.latest || ''}`,
      result.published_at ? `发布时间：${result.published_at}` : '',
    ].filter(Boolean).join('\n');
    openModal(
      `发现新版本 v${result.latest || ''}`,
      `${meta}\n\n更新内容：`,
      result.notes || '暂无更新说明。',
      [
        button('稍后', false, () => close()),
        button('打开下载页', true, () => openDownload(result.url)),
      ],
    );
  }

  return {
    check,
    about(){
      openModal('关于 桃歌', `桃歌 v${version}`, '', [button('好', true, () => close())]);
      return true;
    },
    destroy(){ close(); },
  };
}
