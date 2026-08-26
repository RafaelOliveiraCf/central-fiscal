(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';
  const HEALTH_PATH = '/local/health';
  const MONITOR_INTERVAL_MS = 8000;

  let conectorOnline = false;
  let monitorTimer = null;

  function agentUrl() {
    return (window.__LOCAL_AGENT_URL__ || DEFAULT_AGENT_URL).replace(/\/$/, '');
  }

  /** Fetch direto para localhost — usar somente dentro de handler de clique (gesto do usuário). */
  function localFetch(path, options) {
    const opts = Object.assign({ mode: 'cors', credentials: 'omit' }, options || {});
    opts.targetAddressSpace = 'loopback';
    const headers = new Headers(opts.headers || {});
    let urlPath = path;
    const uid = window.__USER_ID__ != null ? String(window.__USER_ID__) : '';
    if (!uid && path !== HEALTH_PATH) {
      return Promise.reject(new Error('Sessão sem usuário. Faça login novamente no site na nuvem.'));
    }
    if (uid) {
      headers.set('X-Usuario-Id', uid);
      const method = (opts.method || 'GET').toUpperCase();
      if (method === 'GET' || method === 'HEAD') {
        const sep = urlPath.includes('?') ? '&' : '?';
        urlPath = urlPath + sep + 'x-usuario-id=' + encodeURIComponent(uid);
      }
    }
    opts.headers = headers;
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

  async function apiFetch(path, options, gestoUsuario) {
    const resolved = url(path);
    if (resolved.startsWith('http')) {
      const localPath = resolved.slice(agentUrl().length);
      if (gestoUsuario) {
        return localFetch(localPath, options);
      }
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

  function mostrarBannerConector() {
    const offline = document.getElementById('conector-offline-banner');
    const online = document.getElementById('conector-online-banner');
    if (offline) offline.hidden = false;
    if (online) online.hidden = true;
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

    // 1) CORS completo — lê JSON quando o agente responde com headers corretos.
    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        const data = await resp.json().catch(() => ({}));
        if (data && data.ok === true) {
          definirStatusConector(true);
          return true;
        }
      }
    } catch (_err) {
      /* tenta fallback abaixo */
    }

    // 2) Fallback: no-cors detecta conectividade mesmo sem ler o corpo (LNA já concedido).
    try {
      await fetch(agentUrl() + HEALTH_PATH, {
        method: 'GET',
        mode: 'no-cors',
        credentials: 'omit',
        targetAddressSpace: 'loopback',
      });
      definirStatusConector(true);
      return true;
    } catch (_err) {
      definirStatusConector(false);
      return false;
    }
  }

  function iniciarMonitorConector() {
    if (!window.__IS_CLOUD__ || monitorTimer) {
      return;
    }
    verificarConector();
    monitorTimer = window.setInterval(verificarConector, MONITOR_INTERVAL_MS);
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') {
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
    verificarConector,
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
