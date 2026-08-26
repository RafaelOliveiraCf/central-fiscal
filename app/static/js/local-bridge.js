(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';

  function agentUrl() {
    return (window.__LOCAL_AGENT_URL__ || DEFAULT_AGENT_URL).replace(/\/$/, '');
  }

  /** Fetch direto para localhost — usar somente dentro de handler de clique (gesto do usuário). */
  function localFetch(path, options) {
    const opts = Object.assign({ mode: 'cors', credentials: 'omit' }, options || {});
    opts.targetAddressSpace = 'loopback';
    return fetch(agentUrl() + path, opts);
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
    const banner = document.getElementById('conector-offline-banner');
    if (banner) banner.hidden = true;
  }

  function mostrarBannerConector() {
    const banner = document.getElementById('conector-offline-banner');
    if (banner) banner.hidden = false;
  }

  window.LocalBridge = {
    agentUrl,
    localFetch,
    url,
    apiFetch,
    esconderBannerConector,
    mostrarBannerConector,
  };
})();
