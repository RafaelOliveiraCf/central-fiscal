(function () {
  const DEFAULT_AGENT_URL = 'http://127.0.0.1:8765';

  function agentUrl() {
    return (window.__LOCAL_AGENT_URL__ || DEFAULT_AGENT_URL).replace(/\/$/, '');
  }

  async function solicitarPermissaoLoopback() {
    if (!window.__IS_CLOUD__ || !navigator.permissions) {
      return { ok: true, via: 'skip' };
    }

    const nomes = ['loopback-network', 'local-network'];
    for (const nome of nomes) {
      try {
        const status = await navigator.permissions.query({ name: nome });
        if (status.state === 'granted') {
          return { ok: true, via: nome, state: 'granted' };
        }
        if (status.state === 'denied') {
          return { ok: false, via: nome, state: 'denied' };
        }
        if (typeof navigator.permissions.request === 'function') {
          const pedido = await navigator.permissions.request({ name: nome });
          if (pedido.state === 'granted') {
            return { ok: true, via: nome, state: 'granted' };
          }
          if (pedido.state === 'denied') {
            return { ok: false, via: nome, state: 'denied' };
          }
        }
      } catch (_err) {
        /* Permissão não suportada neste Chrome — o prompt pode aparecer no fetch. */
      }
    }
    return { ok: true, via: 'fetch' };
  }

  function localFetch(path, options) {
    const opts = Object.assign({ mode: 'cors', credentials: 'omit' }, options || {});
    opts.targetAddressSpace = 'loopback';
    return fetch(agentUrl() + path, opts);
  }

  async function localFetchComPermissao(path, options) {
    const permissao = await solicitarPermissaoLoopback();
    if (!permissao.ok) {
      const erro = new Error(
        'Permissão de rede local negada. No Chrome, clique no ícone de cadeado na barra de endereço e permita acesso à rede local.',
      );
      erro.code = 'LNA_DENIED';
      throw erro;
    }
    return localFetch(path, options);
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
      return localFetchComPermissao(localPath, options);
    }
    return fetch(resolved, options);
  }

  async function conectorDisponivel() {
    try {
      const resp = await localFetchComPermissao('/local/health');
      return resp.ok;
    } catch (_err) {
      return false;
    }
  }

  function atualizarBannerConector() {
    const banner = document.getElementById('conector-offline-banner');
    if (!banner || !window.__IS_CLOUD__) return;
    conectorDisponivel().then((ok) => {
      banner.hidden = ok;
    });
  }

  window.LocalBridge = {
    agentUrl,
    localFetch,
    localFetchComPermissao,
    solicitarPermissaoLoopback,
    url,
    apiFetch,
    conectorDisponivel,
    atualizarBannerConector,
  };
})();
