'use strict';
/**
 * 域服务器整合包进服流程：必装包强制安装/更新；
 * 原版增强包提供「本地实例 / 增强包 / 纯净原版」三选一。
 */
(function () {
  const { h, fmtSize } = window.Dom;

  function activeDomain() {
    return window.DomainContext && window.DomainContext.active ? window.DomainContext.active() : null;
  }

  function installedList() {
    return (window.Store.get('installed') || []);
  }

  async function installedPacks() {
    try { return await window.smcl.domainPackInstalled(); } catch { return []; }
  }

  // 域服务器未绑定整合包时，玩家为它手动指定的本地实例（按域 + 服务器记忆）
  const BIND_KEY = 'swustmcl.serverBindings';
  const instKey = (v) => (v && v.dir ? v.dir : '') + '|' + (v && v.id ? v.id : '');
  function bindingKey(srv) {
    const domain = activeDomain();
    return ((domain && domain.id) || 'personal') + '|'
      + (srv.id || ((srv.host || '') + ':' + (srv.port || 25565)));
  }
  function bindings() {
    try {
      const value = JSON.parse(localStorage.getItem(BIND_KEY) || '{}');
      return value && typeof value === 'object' && !Array.isArray(value) ? value : {};
    } catch { return {}; }
  }
  function remembered(srv) {
    const key = bindings()[bindingKey(srv)];
    if (!key) return null;
    return installedList().find((v) => instKey(v) === key) || null;
  }
  function remember(srv, inst) {
    if (!srv || !inst) return;
    try {
      const map = bindings();
      map[bindingKey(srv)] = instKey(inst);
      localStorage.setItem(BIND_KEY, JSON.stringify(map));
    } catch {}
  }

  function matchingLocal(pack) {
    const mc = String((pack.instance && pack.instance.mcVersion) || '');
    if (!mc) return null;
    const list = installedList().filter((inst) => String(inst.mcVersion || '') === mc);
    if (!list.length) return null;
    const loader = String((pack.instance && pack.instance.loader) || '');
    return list.find((inst) => loader && inst.loader === loader) || list[0];
  }

  function progressTask(title) {
    const text = h('div.faint', { style: { minHeight: '22px', lineHeight: '1.7' } }, '准备中…');
    const pct = h('span.pack-task-pct', null, '0%');
    const bar = h('div.progress-bar', { style: { width: '0%' } });
    const body = h('div.pack-task-body', null,
      text,
      h('div.progress', { style: { marginTop: '10px' } }, bar),
    );
    let unsub = null;
    let removeTimer = null;
    const closeBtn = h('button.iconbtn', { title: '关闭', hidden: true }, '×');
    const collapseBtn = h('button.iconbtn', { title: '收起/展开', style: { fontSize: '16px' } }, '−');
    const backgroundBtn = h('button.btn.btn-ghost.btn-xs', { title: '转入后台下载，安装继续' }, '后台下载');
    const card = h('div.task-card.pack-task-card', null,
      h('div.row', { style: { gap: '6px' } },
        h('div.task-title.grow', null, h('span.task-ico', null, '⬇'), title, pct),
        h('div.pack-task-actions', null, backgroundBtn, collapseBtn, closeBtn),
      ),
      body,
    );
    document.body.append(card);

    const setPercent = (value) => {
      const n = Math.max(0, Math.min(100, Number(value) || 0));
      bar.style.width = n + '%';
      pct.textContent = Math.round(n) + '%';
    };
    const setCollapsed = (value) => {
      card.classList.toggle('collapsed', value);
      collapseBtn.textContent = value ? '+' : '−';
      collapseBtn.title = value ? '展开安装进度' : '收起安装进度（后台继续）';
      backgroundBtn.hidden = value;
    };
    backgroundBtn.onclick = (e) => {
      e.stopPropagation();
      setCollapsed(true);
      window.Toast.info('已转入后台下载，完成后会提示');
    };
    collapseBtn.onclick = (e) => {
      e.stopPropagation();
      setCollapsed(!card.classList.contains('collapsed'));
    };
    closeBtn.onclick = (e) => {
      e.stopPropagation();
      if (unsub) unsub();
      card.remove();
    };

    unsub = window.smcl.onDomainPackProgress((p) => {
      if (!p) return;
      text.textContent = p.message || '处理中…';
      if (p.stage === 'upload') {
        setPercent(p.total ? Math.round(((p.uploaded || 0) / p.total) * 100) : 60);
      } else if (p.stage === 'files') {
        if (p.totalBytes) {
          setPercent(Math.round(((p.bytes || 0) / p.totalBytes) * 100));
        } else {
          setPercent(p.total ? Math.round(((p.done || 0) / p.total) * 100) : 60);
        }
      } else if (p.percent) {
        setPercent(Math.max(2, Number(p.percent) || 2));
      } else {
        setPercent(30);
      }
    });
    return {
      set(message) { text.textContent = message; },
      close() {
        if (unsub) { unsub(); unsub = null; }
        setPercent(100);
        text.textContent = '整合包已就绪';
        card.classList.add('done');
        if (removeTimer) clearTimeout(removeTimer);
        removeTimer = setTimeout(() => card.remove(), 2500);
      },
      fail(message) {
        if (unsub) { unsub(); unsub = null; }
        text.textContent = message;
        card.classList.add('fail');
        pct.textContent = '失败';
        closeBtn.hidden = false;
        setCollapsed(false);
      },
    };
  }

  async function runInstall(payload, title) {
    const progress = progressTask(title);
    try {
      const result = await window.smcl.domainPackInstall(payload);
      progress.close();
      window.Toast.success('整合包已就绪');
      window.app.refreshInstalled(true);
      return result;
    } catch (e) {
      const message = String(e.message || e).replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, '').replace(/^Error:\s*/, '');
      progress.fail(message);
      return null;
    }
  }

  function confirmInstall(pack, update, installed) {
    return new Promise((resolve) => {
      let modal = null;
      const size = pack.totalSize ? `，约 ${fmtSize(pack.totalSize)}` : '';
      const title = update ? '更新必装整合包' : '安装必装整合包';
      const message = update
        ? `服务器「${pack.name}」有新版本 v${pack.latestVersion}${size}。更新后才能进入服务器。`
        : `进入该服务器前必须安装「${pack.name}」v${pack.latestVersion}${size}。`;
      modal = window.Modal.open({
        title,
        body: (el) => el.append(
          h('div.muted', { style: { lineHeight: '1.8' } }, message),
          h('div.faint', { style: { marginTop: '8px' } },
            update ? '将更新该整合包管理的文件，玩家自己新增的文件会保留。' : '将新建一个实例并安装；已有的其他实例不会被覆盖。'),
        ),
        footer: [
          h('button.btn', { onclick: () => { modal.close(false); resolve(false); } }, '取消'),
          h('button.btn.btn-primary', { onclick: () => { modal.close(true); resolve(true); } }, update ? '更新并启动' : '安装并启动'),
        ],
      });
      modal.then((ok) => { if (!ok) resolve(false); });
    });
  }

  function chooseOptional(pack) {
    return new Promise((resolve) => {
      const local = matchingLocal(pack);
      let modal = null;
      const choose = (value) => { modal.close(value); };
      const buttons = [];
      if (local) {
        buttons.push(h('button.btn.btn-primary', { onclick: () => choose({ type: 'local', instance: local }) }, '本地实例启动'));
      }
      buttons.push(h('button.btn' + (local ? '.btn-ghost' : '.btn-primary'), {
        onclick: () => choose({ type: 'pack' }),
      }, '下载原版增强包'));
      buttons.push(h('button.btn.btn-ghost', { onclick: () => choose({ type: 'vanilla' }) }, '下载纯净原版'));
      modal = window.Modal.open({
        title: '进入 ' + pack.name,
        body: (el) => el.append(...[
          h('div.muted', { style: { lineHeight: '1.8' } },
            `该服务器提供「原版增强包」v${pack.latestVersion}。你可以直接使用本地对应版本实例，也可以下载增强包，或安装纯净原版。`,
          ),
          local ? h('div.faint', { style: { marginTop: '8px' } }, `本地匹配实例：${local.displayName || local.id}（${local.mcVersion || ''}）`) : null,
          h('div.faint', { style: { marginTop: '8px' } },
            '增强包会新建实例，不会覆盖你现有的实例。',
          ),
        ].filter(Boolean)),
        footer: [
          h('button.btn', { onclick: () => modal.close(null) }, '取消'),
          ...buttons,
        ],
      });
      modal.then((value) => resolve(value || null));
    });
  }

  /**
   * 同一整合包可能留下多个实例（改名/更新后），以最高已安装版本为准。
   */
  function currentInstalled(installed) {
    return installed.slice().sort((a, b) => {
      const version = (Number(b.version) || 0) - (Number(a.version) || 0);
      if (version) return version;
      return (b.active ? 1 : 0) - (a.active ? 1 : 0);
    })[0] || null;
  }

  // 缓存按钮状态，避免每次探测/重绘先显示“下载”再变回“启动”。
  const stateCache = new Map();
  const cacheKey = (srv) => `${(srv && srv.host) || ''}:${(srv && srv.port) || 25565}|${(srv && srv.pack && srv.pack.id) || ''}`;
  function cachedState(srv) {
    const hit = stateCache.get(cacheKey(srv));
    if (!hit) return null;
    if (Date.now() - hit.at > 30000) {
      stateCache.delete(cacheKey(srv));
      return null;
    }
    return hit.state;
  }

  async function installedFor(srv) {
    const pack = srv && srv.pack;
    if (!pack || !pack.id) return null;
    const installed = (await installedPacks()).filter((item) => item.packId === pack.id);
    return currentInstalled(installed);
  }

  /**
   * 处理服务器整合包，并返回用于启动的实例。
   * 必装包强制安装/更新；可选增强包只复用已安装实例，首次进服不弹下载框。
   * @returns {Promise<{id:string,dir:string}|null>}
   */
  async function prepareJoin(srv) {
    const domain = activeDomain();
    const pack = srv && srv.pack;
    if (!domain || domain.personal || !pack || !pack.id) return { id: srv.instanceId, dir: srv.dir || '' };
    const installed = (await installedPacks()).filter((item) => item.packId === pack.id);
    const current = currentInstalled(installed);

    if (pack.policy !== 'required') {
      // 可选增强包：已安装就直接用；没安装则交给未绑定流程选本地实例。
      return current ? { id: current.id, dir: current.dir } : { id: srv.instanceId, dir: srv.dir || '' };
    }

    const latest = Number(pack.latestVersion) || 0;
    if (current && (Number(current.version) || 0) >= latest) {
      return { id: current.id, dir: current.dir };
    }
    const ok = await confirmInstall(pack, Boolean(current), current);
    if (!ok) return null;
    const result = await runInstall({
      mode: 'pack',
      domainId: domain.id,
      packId: pack.id,
      serverId: srv.id,
      mcDir: current ? current.dir : '',
      instanceId: current ? current.id : '',
    }, current ? '正在更新必装整合包…' : '正在安装必装整合包…');
    return result ? { id: result.instanceId, dir: result.dir } : null;
  }

  async function state(srv) {
    const pack = srv && srv.pack;
    if (!pack || !pack.id) return { pack: null, installed: [], current: null, latest: 0, upToDate: false };
    const installed = (await installedPacks()).filter((item) => item.packId === pack.id);
    const current = currentInstalled(installed);
    const latest = Number(pack.latestVersion) || 0;
    const value = {
      pack,
      installed,
      current,
      latest,
      upToDate: Boolean(current && (Number(current.version) || 0) >= latest),
    };
    stateCache.set(cacheKey(srv), { at: Date.now(), state: value });
    return value;
  }

  async function download(srv) {
    const domain = activeDomain();
    const pack = srv && srv.pack;
    if (!domain || domain.personal || !pack || !pack.id) return null;
    const st = await state(srv);
    const current = st.current;
    const result = await runInstall({
      mode: 'pack',
      domainId: domain.id,
      packId: pack.id,
      serverId: srv.id,
      mcDir: current ? current.dir : '',
      instanceId: current ? current.id : '',
    }, st.upToDate ? '正在校验整合包…' : (current ? '正在更新整合包…' : '正在下载整合包…'));
    if (result) {
      const latest = Number(pack.latestVersion) || 0;
      stateCache.set(cacheKey(srv), {
        at: Date.now(),
        state: {
          pack, installed: [], latest,
          current: { id: result.instanceId, dir: result.dir, active: true, version: latest },
          upToDate: true,
        },
      });
      window.app.refreshInstalled(true);
      // 不调用 reloadView：只刷新实例列表和当前按钮，避免整页重新加载。
      if (window.app.refreshServerButtons) window.app.refreshServerButtons();
    }
    return result;
  }

  async function launchOnly(srv) {
    let st = await state(srv);
    let inst = st.current;
    if (!inst || !st.upToDate) {
      const result = await download(srv);
      if (!result) return false;
      inst = { id: result.instanceId, dir: result.dir };
    }
    await window.LaunchFeedback.run(
      () => window.smcl.launch(inst.id, inst.dir),
      { title: '正在启动游戏…', success: '游戏启动成功' }
    );
    window.setLaunchTarget(inst.id, inst.dir);
    return true;
  }

  async function join(srv) {
    if (srv && srv.domain && window.DomainContext && window.DomainContext.freshServer) {
      try { srv = await window.DomainContext.freshServer(srv); } catch {}
    }
    const inst = await prepareJoin(srv);
    if (!inst || !inst.id) return false;
    await window.LaunchFeedback.run(
      () => window.smcl.launch(inst.id, inst.dir, { server: { host: srv.host, port: srv.port } }),
      { title: '正在进入服务器…', success: '游戏已启动，正在进入服务器' }
    );
    window.setLaunchTarget(inst.id, inst.dir);
    return true;
  }

  window.ServerBindings = { remembered, remember };
  window.DomainPackJoin = {
    prepareJoin, state, cachedState, installedFor, download, launchOnly, join,
  };
})();
