(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';
  const HEALTH_PATH = '/local/health';
  const MONITOR_INTERVAL_MS = 8000;

  let conectorOnline = false;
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
   * Certificados/captura: chamar só em handler de clique (gesto do usuário — LNA do Chrome).
   * Usa x-usuario-id na query (sem header customizado) para evitar preflight CORS.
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

    // Somente CORS com resposta legível — no-cors gerava falso positivo (online sem agente).
    try {
      const resp = await localFetch(HEALTH_PATH, { method: 'GET' });
      if (resp.ok) {
        definirStatusConector(true);
        return true;
      }
    } catch (_err) {
      /* conector inacessível ou LNA ainda não concedido */
    }
    definirStatusConector(false);
    return false;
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
