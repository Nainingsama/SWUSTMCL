'use strict';
/** 启动游戏时的统一加载遮罩与成功/失败提示。 */
(function () {
  const { h } = window.Dom;

  function cleanError(error) {
    return String((error && error.message) || error)
      .replace(/^Error invoking remote method '[^']+':\s*(Error:\s*)?/, '')
      .replace(/^Error:\s*/, '');
  }

  /**
   * @param {() => Promise<any>} task
   * @param {{title?: string, success?: string}} options
   */
  async function run(task, options = {}) {
    const title = options.title || '正在启动游戏…';
    const text = h('div.muted', { style: { lineHeight: '1.8' } }, title);
    const detail = h('div.faint', { style: { marginTop: '6px', minHeight: '18px' } }, '请稍候，正在准备游戏进程…');
    let canceled = false;
    let startedPid = 0;
    let cancelBtn = null;
    const offStart = window.smcl.onGameStarted ? window.smcl.onGameStarted((p) => {
      if (!p || !p.pid) return;
      startedPid = p.pid;
      if (canceled) window.smcl.kill(p.pid).catch(() => {});
    }) : () => {};
    cancelBtn = h('button.btn', {
      onclick: async () => {
        if (canceled) return;
        canceled = true;
        cancelBtn.disabled = true;
        cancelBtn.textContent = '正在取消…';
        detail.textContent = '正在取消启动，请稍候…';
        try { await window.smcl.cancelTask('launch'); } catch {}
        if (startedPid) { try { await window.smcl.kill(startedPid); } catch {} }
      },
    }, '取消');
    const modal = window.Modal.open({
      title: '启动游戏',
      dismissible: false,
      body: (el) => el.append(
        h('div.row', { style: { gap: '12px', alignItems: 'flex-start' } },
          h('span.spinner', { style: { marginTop: '3px', flex: 'none' } }),
          h('div.grow', null, text, detail),
        ),
      ),
      footer: [cancelBtn],
    });
    const off = window.smcl.onInstall((p) => {
      if (!p || !p.message) return;
      if (p.stage === 'preflight' || p.stage === 'meta' || p.stage === 'verify') detail.textContent = p.message;
    });
    try {
      const result = await task();
      off(); offStart();
      modal.close(true);
      if (canceled) window.Toast.info('已取消启动');
      else window.Toast.success(options.success || '游戏启动成功');
      return result;
    } catch (error) {
      off(); offStart();
      modal.close(false);
      const msg = cleanError(error);
      if (canceled || /取消/.test(msg)) window.Toast.info('已取消启动');
      else window.Toast.error(msg);
      // 域账号令牌失效时，进服失败后自动弹一次该域的皮肤站登录。
      try {
        const managed = window.DomainContext && window.DomainContext.managed && window.DomainContext.managed();
        if (!canceled && managed && /登录已失效|重新登录|未登录|Invalid token|无效会话|认证失败/i.test(msg)) {
          const now = Date.now();
          if (now - (window.__lastDomainLoginPrompt || 0) > 8000) {
            window.__lastDomainLoginPrompt = now;
            setTimeout(() => {
              try { window.app.goto('account'); } catch {}
              setTimeout(() => {
                try { if (window.Pages && window.Pages.account && window.Pages.account.openDomainLogin) window.Pages.account.openDomainLogin(); } catch {}
              }, 260);
            }, 320);
          }
        }
      } catch {}
      throw error;
    }
  }

  window.LaunchFeedback = { run, cleanError };
})();
