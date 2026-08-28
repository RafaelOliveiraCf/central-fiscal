(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';
  const HEALTH_PATH = '/local/health';
  const MONITOR_INTERVAL_MS = 8000;

  let conectorOnline = false;
  let lnaConcedido = false;
  let monitorTimer = null;

  function agentUrl() {
    return (window.__LOCAL_AGENT_URL__ || DEFAULT_AGENT_URL).replace(/\/$/, '');
  }

  function isHealthPath(path) {
    const base = String(path || '').split('?')[0];
    return base === HEALTH_PATH;
  }

  /**
   * Fetch direto para localhost.
   * Primeira conexão: chamar em handler de clique (gesto do usuário — LNA do Chrome).
   */
  function localFetch(path, options) {
    const opts = Object.assign({ mode: 'cors', credentials: 'omit' }, options || {});
    opts.targetAddressSpace = 'loopback';
    let urlPath = path;
    const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '';
    if (!uid && !isHealthPath(path)) {
      return Promise.reject(new Error('Sessão sem usuário. Faça login novamente no site na nuvem.'));
    }
    if (uid) {
      const sep = urlPath.includes('?') ? '&' : '?';
      urlPath = urlPath + sep + 'x-usuario-id=' + encodeURIComponent(uid);
    }
    return fetch(agentUrl() + urlPath, opts);
  }

  function url(path) {
    if (!window.__IS_CLOUD__) {
      return path;
    }
    if (path.startsWith('/api/sistema/diagnostico/atualizar')) {
      return agentUrl() + '/local/diagnostico/atualizar';
    }
    if (path.startsWith('/api/sistema/diagnostico')) {
      return agentUrl() + '/local/diagnostico';
    }
    if (path.startsWith('/captura/')) {
      return agentUrl() + '/local' + path;
    }
    if (path.startsWith('/api/relatorios/')) {
      return agentUrl() + path.replace('/api/relatorios', '/local/relatorios');
    }
    return agentUrl() + '/local' + path;
  }

  async function apiFetch(path, options) {
    const resolved = url(path);
    if (resolved.startsWith('http')) {
      const localPath = resolved.slice(agentUrl().length);
      return localFetch(localPath, options);
    }
    return fetch(resolved, options);
  }

  function esconderBannerConector() {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    if (offline) offline.hidden = true;
    if (online) online.hidden = false;
  }

  function mostrarBannerPendente() {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    const msg = document.getElementById('conector-banner-msg');
    const btn = document.getElementById('btn-conectar-local');
    if (online) online.hidden = true;
    if (offline) offline.hidden = false;
    if (msg) {
      msg.innerHTML = '<strong>Conecte este PC ao site.</strong> Se <code>status-agente.bat</code> mostra <em>online</em>, clique em <strong>Conectar</strong> para o Chrome autorizar o acesso ao agente local.';
    }
    if (btn) {
      btn.hidden = false;
      btn.disabled = false;
      btn.textContent = 'Conectar';
    }
  }

  function mostrarBannerConector() {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    const msg = document.getElementById('conector-banner-msg');
    const btn = document.getElementById('btn-conectar-local');
    if (online) online.hidden = true;
    if (offline) offline.hidden = false;
    if (msg) {
      msg.innerHTML = '<strong>Conector local offline.</strong> Execute <code>status-agente.bat</code> ou <code>python scripts/instalar_agente.py start</code> neste PC. Depois clique em <strong>Conectar</strong>.';
    }
    if (btn) {
      btn.hidden = false;
      btn.disabled = false;
      btn.textContent = 'Conectar';
    }
  }

  function definirStatusConector(online) {
    const mudou = conectorOnline !== online;
    conectorOnline = online;
    window.__CONECTOR_ONLINE__ = online;
    if (online) {
      esconderBannerConector();
    } else {
      mostrarBannerConector();
    }
    if (mudou) {
      document.dispatchEvent(
        new CustomEvent('conector-status', { detail: { online } }),
      );
    }
  }

  async function verificarConector() {
    if (!window.__IS_CLOUD__) {
      return false;
    }

    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        lnaConcedido = true;
        definirStatusConector(true);
        return true;
      }
    } catch (_err) {
      /* LNA não concedido ou agente parado */
    }

    if (lnaConcedido) {
      definirStatusConector(false);
    } else {
      mostrarBannerPendente();
    }
    return false;
  }

  async function conectarComGesto() {
    const btn = document.getElementById('btn-conectar-local');
    const label = btn?.textContent || 'Conectar';
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Conectando…';
    }
    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        lnaConcedido = true;
        definirStatusConector(true);
        return true;
      }
    } catch (_err) {
      /* falha */
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = label;
      }
    }
    mostrarBannerConector();
    return false;
  }

  function iniciarMonitorConector() {
    if (!window.__IS_CLOUD__ || monitorTimer) {
      return;
    }
    mostrarBannerPendente();
    document.getElementById('btn-conectar-local')?.addEventListener('click', (e) => {
      e.preventDefault();
      conectarComGesto();
    });
    monitorTimer = window.setInterval(() => {
      if (lnaConcedido) {
        verificarConector();
      }
    }, MONITOR_INTERVAL_MS);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && lnaConcedido) {
        verificarConector();
      }
    });
  }

  window.LocalBridge = {
    agentUrl,
    localFetch,
    url,
    apiFetch,
    esconderBannerConector,
    mostrarBannerConector,
    mostrarBannerPendente,
    verificarConector,
    conectarComGesto,
    iniciarMonitorConector,
    isConectorOnline: () => conectorOnline,
  };

  if (window.__IS_CLOUD__) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', iniciarMonitorConector);
    } else {
      iniciarMonitorConector();
    }
  }
})();
